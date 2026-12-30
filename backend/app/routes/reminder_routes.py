from __future__ import annotations

from datetime import datetime, timedelta, timezone

from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.security import require_roles
from app.core.database import get_db
from app.models.clinical import CareReminder
from app.models.providers import Appointment
from app.models.user import User
from app.schemas.clinical import (
    CareReminderRead,
    OverdueReminderItem,
    OverdueRemindersResponse,
    PatientReminderCreate,
    ProviderReminderCreate,
)
from app.services.audit_service import record_audit
from app.services.live_events import publish_user_event
from app.services.notification_service import notify_user
from app.services.reminder_service import (
    DEFAULT_POST_VISIT_MSG_EN,
    DEFAULT_POST_VISIT_MSG_HI,
    _as_utc,
    evaluate_due_reminders_for_patient,
    serialize_reminder,
)

patient_reminder_router = APIRouter(prefix="/patient", tags=["Care Reminders"])
provider_reminder_router = APIRouter(prefix="/providers", tags=["Care Reminders"])


# Lists patient care reminders with stateless lazy due evaluation (zero Celery/Redis).
@patient_reminder_router.get("/reminders", response_model=list[CareReminderRead])
def list_my_reminders(
    status_filter: str | None = Query(default=None, alias="status", max_length=24),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("patient")),
):
    evaluate_due_reminders_for_patient(db, user)
    query = select(CareReminder).where(CareReminder.patient_user_id == user.id)
    if status_filter and status_filter.strip().lower() not in {"", "all"}:
        allowed = {"pending", "sent", "acknowledged", "dismissed"}
        norm = status_filter.strip().lower()
        if norm not in allowed:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid reminder status filter.")
        query = query.where(CareReminder.status == norm)
    rows = db.scalars(
        query.order_by(CareReminder.scheduled_for.desc(), CareReminder.id.desc()).limit(100)
    ).all()
    now = datetime.now(timezone.utc)
    return [serialize_reminder(row, now=now) for row in rows]


# Creates a personal non-prescriptive self-reminder (hydration, BP check, pill schedule, etc.).
@patient_reminder_router.post("/reminders", response_model=CareReminderRead, status_code=status.HTTP_201_CREATED)
def create_my_reminder(
    payload: PatientReminderCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("patient")),
):
    now = datetime.now(timezone.utc)
    sched = _as_utc(payload.scheduled_for)
    msg_en = payload.message_en.strip()
    msg_hi = (payload.message_hi or "").strip() or msg_en
    initial_status = "sent" if sched <= now else "pending"
    reminder = CareReminder(
        patient_user_id=user.id,
        appointment_id=None,
        hospital_id=None,
        reminder_type=payload.reminder_type,
        scheduled_for=sched,
        channel=payload.channel,
        status=initial_status,
        message_en=msg_en,
        message_hi=msg_hi,
    )
    db.add(reminder)
    db.flush()
    record_audit(
        db,
        request,
        "reminders.self_created",
        actor=user,
        resource_type="care_reminder",
        resource_id=reminder.id,
        details={"reminder_type": reminder.reminder_type, "channel": reminder.channel},
    )
    db.commit()
    db.refresh(reminder)
    if initial_status == "sent":
        notify_user(db, user, "care_reminder_due")
    else:
        publish_user_event(user.id, "reminder_due", {"reminder_id": reminder.id, "status": initial_status})
    return serialize_reminder(reminder, now=now)


class PatientReminderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reminder_type: Literal["medication_adherence", "post_visit_checkin", "upcoming_appointment"] | None = None
    scheduled_for: datetime | None = None
    channel: Literal["in_app", "email", "sms"] | None = None
    message_en: str | None = Field(default=None, min_length=2, max_length=500)
    message_hi: str | None = Field(default=None, max_length=500)


# Updates an owned care reminder using partial PATCH semantics (omitted fields stay untouched).
@patient_reminder_router.patch("/reminders/{reminder_id}", response_model=CareReminderRead)
def update_my_reminder(
    reminder_id: int,
    payload: PatientReminderUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("patient")),
):
    reminder = db.get(CareReminder, reminder_id)
    if reminder is None or reminder.patient_user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reminder not found.")
    fields = payload.model_fields_set
    if "reminder_type" in fields and payload.reminder_type is not None:
        reminder.reminder_type = payload.reminder_type
    if "scheduled_for" in fields and payload.scheduled_for is not None:
        reminder.scheduled_for = _as_utc(payload.scheduled_for)
    if "channel" in fields and payload.channel is not None:
        reminder.channel = payload.channel
    if "message_en" in fields and payload.message_en is not None:
        reminder.message_en = payload.message_en.strip()
    if "message_hi" in fields:
        reminder.message_hi = (payload.message_hi or "").strip() or reminder.message_en
    record_audit(
        db,
        request,
        "reminders.updated",
        actor=user,
        hospital_id=reminder.hospital_id,
        resource_type="care_reminder",
        resource_id=reminder.id,
    )
    db.commit()
    db.refresh(reminder)
    return serialize_reminder(reminder)


# Hard-deletes personal self-created reminders; dismisses clinician-triggered check-ins safely.
@patient_reminder_router.delete("/reminders/{reminder_id}")
def delete_or_dismiss_my_reminder(
    reminder_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("patient")),
):
    reminder = db.get(CareReminder, reminder_id)
    if reminder is None or reminder.patient_user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reminder not found.")
    if reminder.appointment_id is not None:
        reminder.status = "dismissed"
        record_audit(
            db,
            request,
            "reminders.dismissed",
            actor=user,
            hospital_id=reminder.hospital_id,
            resource_type="care_reminder",
            resource_id=reminder.id,
        )
        db.commit()
        return {"id": reminder_id, "deleted": False, "status": "dismissed"}
    db.delete(reminder)
    record_audit(
        db,
        request,
        "reminders.deleted",
        actor=user,
        resource_type="care_reminder",
        resource_id=reminder_id,
    )
    db.commit()
    return {"id": reminder_id, "deleted": True, "status": "deleted"}


# Marks an owned care reminder as acknowledged (foreign reminder ID -> 404).
@patient_reminder_router.post("/reminders/{reminder_id}/acknowledge", response_model=CareReminderRead)
def acknowledge_my_reminder(
    reminder_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("patient")),
):
    reminder = db.get(CareReminder, reminder_id)
    if reminder is None or reminder.patient_user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reminder not found.")
    if reminder.status != "acknowledged":
        reminder.status = "acknowledged"
        reminder.acknowledged_at = datetime.now(timezone.utc)
        record_audit(
            db,
            request,
            "reminders.acknowledged",
            actor=user,
            hospital_id=reminder.hospital_id,
            resource_type="care_reminder",
            resource_id=reminder.id,
        )
        db.commit()
        db.refresh(reminder)
    return serialize_reminder(reminder)


def _check_provider_appointment_access(db: Session, appointment_id: int, user: User) -> Appointment:
    appointment = db.get(Appointment, appointment_id)
    if appointment is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Appointment not found.")
    if user.role == "platform_admin":
        return appointment
    if user.role == "doctor":
        if appointment.doctor_id != user.doctor_id or appointment.hospital_id != user.hospital_id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have access to this appointment.")
        return appointment
    if user.role in {"hospital_staff", "hospital_admin"}:
        if appointment.hospital_id != user.hospital_id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Appointment belongs to another hospital.")
        return appointment
    raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized.")


# Dispatches an immediate safe follow-up check-in reminder linked to an authorized appointment.
@provider_reminder_router.post(
    "/appointments/{appointment_id}/reminders",
    response_model=CareReminderRead,
    status_code=status.HTTP_201_CREATED,
)
def send_appointment_followup_reminder(
    appointment_id: int,
    request: Request,
    payload: ProviderReminderCreate = Body(default=ProviderReminderCreate()),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("doctor", "hospital_staff", "hospital_admin", "platform_admin")),
):
    appointment = _check_provider_appointment_access(db, appointment_id, user)
    now = datetime.now(timezone.utc)
    # If an un-dispatched pending reminder exists for this appointment+type, promote it instead of duplicating.
    existing_pending = db.scalar(
        select(CareReminder)
        .where(
            CareReminder.appointment_id == appointment.id,
            CareReminder.reminder_type == payload.reminder_type,
            CareReminder.status == "pending",
        )
        .limit(1)
    )
    if existing_pending is not None:
        reminder = existing_pending
        reminder.status = "sent"
        reminder.scheduled_for = now
        reminder.channel = payload.channel
        if payload.message_en:
            reminder.message_en = payload.message_en.strip()
        if payload.message_hi:
            reminder.message_hi = payload.message_hi.strip()
    else:
        reminder = CareReminder(
            patient_user_id=appointment.patient_user_id,
            appointment_id=appointment.id,
            hospital_id=appointment.hospital_id,
            reminder_type=payload.reminder_type,
            scheduled_for=now,
            channel=payload.channel,
            status="sent",
            message_en=(payload.message_en or DEFAULT_POST_VISIT_MSG_EN).strip(),
            message_hi=(payload.message_hi or DEFAULT_POST_VISIT_MSG_HI).strip(),
        )
        db.add(reminder)
    db.flush()
    record_audit(
        db,
        request,
        "reminders.provider_sent",
        actor=user,
        hospital_id=appointment.hospital_id,
        resource_type="care_reminder",
        resource_id=reminder.id,
        details={"appointment_id": appointment.id, "reminder_type": reminder.reminder_type, "channel": reminder.channel},
    )
    db.commit()
    db.refresh(reminder)

    patient_user = db.get(User, appointment.patient_user_id)
    if patient_user is not None:
        notify_user(db, patient_user, "care_reminder_due", hospital_id=appointment.hospital_id)
    return serialize_reminder(reminder, now=now)


# Returns non-PHI overdue follow-up check-in counts (>48h unacknowledged) scoped to hospital/doctor.
@provider_reminder_router.get("/reminders/overdue", response_model=OverdueRemindersResponse)
def list_overdue_reminders(
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("hospital_staff", "hospital_admin", "doctor")),
):
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=48)
    query = (
        select(CareReminder)
        .where(
            CareReminder.status.in_(["pending", "sent"]),
            CareReminder.scheduled_for <= cutoff,
        )
        .order_by(CareReminder.scheduled_for.asc(), CareReminder.id.asc())
    )
    if user.role in {"hospital_staff", "hospital_admin"}:
        query = query.where(CareReminder.hospital_id == user.hospital_id)
    elif user.role == "doctor":
        query = query.join(Appointment, Appointment.id == CareReminder.appointment_id).where(
            Appointment.doctor_id == user.doctor_id,
            Appointment.hospital_id == user.hospital_id,
        )
    rows = list(db.scalars(query.limit(200)).all())
    items = [
        OverdueReminderItem(
            reminder_id=r.id,
            appointment_id=r.appointment_id,
            hospital_id=r.hospital_id,
            reminder_type=r.reminder_type,
            scheduled_for=_as_utc(r.scheduled_for),
            hours_overdue=max(48, int((now - _as_utc(r.scheduled_for)).total_seconds() // 3600)),
            status=r.status,
        )
        for r in rows
    ]
    return OverdueRemindersResponse(overdue_count=len(items), items=items)
