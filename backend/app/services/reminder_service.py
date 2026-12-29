from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.clinical import CareReminder
from app.models.user import User
from app.schemas.clinical import CareReminderRead
from app.services.notification_service import notify_user

DEFAULT_POST_VISIT_MSG_EN = (
    "How are you feeling after your recent visit? Review your signed care summary in Health Records "
    "and contact your clinic if symptoms change. For emergencies, call 112 or 108."
)
DEFAULT_POST_VISIT_MSG_HI = (
    "अपनी हाल की विज़िट के बाद आप कैसा महसूस कर रहे हैं? स्वास्थ्य रिकॉर्ड में अपना हस्ताक्षरित देखभाल सारांश देखें "
    "और लक्षण बदलने पर क्लिनिक से संपर्क करें। आपातकाल में 112 या 108 पर कॉल करें।"
)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def create_post_visit_reminder_idempotent(
    db: Session,
    *,
    appointment_id: int | None,
    patient_user_id: int,
    hospital_id: int | None,
    base_time: datetime | None = None,
    reminder_type: str = "post_visit_checkin",
    channel: str = "in_app",
    message_en: str | None = None,
    message_hi: str | None = None,
) -> tuple[CareReminder, bool]:
    """Creates ONE safe, non-prescriptive +24h bilingual reminder per (appointment_id, reminder_type)."""
    if appointment_id is not None:
        existing = db.scalar(
            select(CareReminder)
            .where(
                CareReminder.appointment_id == appointment_id,
                CareReminder.reminder_type == reminder_type,
            )
            .order_by(CareReminder.id.asc())
            .limit(1)
        )
        if existing is not None:
            return existing, False

    anchor = _as_utc(base_time) if base_time is not None else datetime.now(timezone.utc)
    reminder = CareReminder(
        patient_user_id=patient_user_id,
        appointment_id=appointment_id,
        hospital_id=hospital_id,
        reminder_type=reminder_type,
        scheduled_for=anchor + timedelta(hours=24),
        channel=channel,
        status="pending",
        message_en=(message_en or DEFAULT_POST_VISIT_MSG_EN).strip(),
        message_hi=(message_hi or DEFAULT_POST_VISIT_MSG_HI).strip(),
    )
    db.add(reminder)
    db.flush()
    return reminder, True


def evaluate_due_reminders_for_patient(db: Session, patient_user: User) -> int:
    """Stateless lazy due evaluation: marks pending reminders with scheduled_for <= now as sent."""
    now = datetime.now(timezone.utc)
    due_rows = list(
        db.scalars(
            select(CareReminder)
            .where(
                CareReminder.patient_user_id == patient_user.id,
                CareReminder.status == "pending",
                CareReminder.scheduled_for <= now,
            )
            .order_by(CareReminder.scheduled_for.asc())
        ).all()
    )
    if not due_rows:
        return 0
    for row in due_rows:
        row.status = "sent"
    db.commit()
    for row in due_rows:
        notify_user(db, patient_user, "care_reminder_due", hospital_id=row.hospital_id)
    return len(due_rows)


def serialize_reminder(row: CareReminder, now: datetime | None = None) -> CareReminderRead:
    current = now or datetime.now(timezone.utc)
    sched = _as_utc(row.scheduled_for)
    is_due = sched <= current and row.status in {"pending", "sent"}
    is_overdue = (
        row.status in {"pending", "sent"}
        and (current - sched) > timedelta(hours=48)
    )
    return CareReminderRead(
        id=row.id,
        patient_user_id=row.patient_user_id,
        appointment_id=row.appointment_id,
        hospital_id=row.hospital_id,
        reminder_type=row.reminder_type,
        scheduled_for=sched,
        channel=row.channel,
        status=row.status,
        message_en=row.message_en,
        message_hi=row.message_hi,
        acknowledged_at=_as_utc(row.acknowledged_at) if row.acknowledged_at else None,
        created_at=_as_utc(row.created_at),
        is_due=is_due,
        is_overdue=is_overdue,
    )
