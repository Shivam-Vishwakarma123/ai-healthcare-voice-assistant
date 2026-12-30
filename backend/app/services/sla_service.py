"""Paid-booking Doctor Acceptance SLA state machine & cold-start-proof lazy DB timeout sweep."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.billing import Invoice, Payment, Refund
from app.models.clinic import CareEscalation, ClinicPilotConfig
from app.models.platform_geo_ops import PreVisitIntakePacket
from app.models.providers import Appointment, AppointmentEvent, AppointmentSlotLock
from app.models.user import User
from app.services.outbox_service import enqueue_appointment_multi_channel

logger = logging.getLogger(__name__)

TERMINAL_APPOINTMENT_STATUSES = frozenset({"completed", "cancelled"})


def _get_sla_windows(db: Session, hospital_id: int | None) -> tuple[int, int, int]:
    """Returns (routine_sla_minutes, urgent_sla_minutes, auto_refund_grace_minutes)."""
    if hospital_id is None:
        return 60, 30, 60
    cfg = db.scalar(select(ClinicPilotConfig).where(ClinicPilotConfig.hospital_id == hospital_id))
    if cfg is None:
        return 60, 30, 60
    routine = max(5, int(getattr(cfg, "doctor_acceptance_sla_minutes", 60) or 60))
    urgent = max(5, int(getattr(cfg, "urgent_acceptance_sla_minutes", 30) or 30))
    grace = max(5, int(getattr(cfg, "auto_refund_grace_minutes", 60) or 60))
    return routine, urgent, grace


def mark_paid_appointment_pending_acceptance(
    db: Session,
    *,
    invoice: Invoice,
    trigger_tag: str = "paid",
) -> Appointment | None:
    """Transitions a newly-paid appointment to pending_acceptance and enqueues Doctor + Staff alerts."""
    if invoice.appointment_id is None:
        return None
    appointment = db.scalar(
        select(Appointment).where(Appointment.id == invoice.appointment_id).with_for_update()
    )
    if appointment is None or appointment.status in TERMINAL_APPOINTMENT_STATUSES:
        return None

    # Idempotency: if already accepted/rejected/escalated/pending with deadline, do not overwrite.
    if appointment.acceptance_status != "not_required":
        return appointment

    packet = db.scalar(
        select(PreVisitIntakePacket).where(PreVisitIntakePacket.appointment_id == appointment.id)
    )
    urgency = (packet.triage_urgency if packet and packet.triage_urgency else "routine").lower()
    routine_m, urgent_m, _ = _get_sla_windows(db, appointment.hospital_id)
    sla_minutes = urgent_m if urgency in {"urgent", "emergency"} else routine_m
    now = datetime.now(timezone.utc)

    appointment.acceptance_status = "pending_acceptance"
    appointment.acceptance_sla_deadline_at = now + timedelta(minutes=sla_minutes)
    db.add(
        AppointmentEvent(
            appointment_id=appointment.id,
            actor_user_id=invoice.owner_user_id,
            event_type="pending_acceptance",
            from_status=appointment.status,
            to_status=appointment.status,
            scheduled_for=appointment.scheduled_for,
            reason=f"Payment captured; awaiting doctor confirmation ({sla_minutes}m SLA).",
        )
    )
    db.flush()

    # Enqueue Zero-PHI Doctor alert (In-App + Email + SMS)
    doctor_user = db.scalar(
        select(User).where(User.doctor_id == appointment.doctor_id, User.is_active.is_(True))
    )
    if doctor_user is not None:
        enqueue_appointment_multi_channel(
            db,
            appointment=appointment,
            recipient=doctor_user,
            event_type="appointment.paid.doctor_alert",
            channels=("in_app", "email", "sms"),
            idempotency_suffix=f"{trigger_tag}:doctor_alert",
            sla_minutes=sla_minutes,
        )

    # Enqueue Zero-PHI Hospital Staff alert (In-App SSE)
    if appointment.hospital_id is not None:
        staff_users = db.scalars(
            select(User).where(
                User.hospital_id == appointment.hospital_id,
                User.role == "hospital_staff",
                User.is_active.is_(True),
            )
        ).all()
        for staff_user in staff_users:
            enqueue_appointment_multi_channel(
                db,
                appointment=appointment,
                recipient=staff_user,
                event_type="appointment.paid.staff_alert",
                channels=("in_app",),
                idempotency_suffix=f"{trigger_tag}:staff_alert",
                sla_minutes=sla_minutes,
            )
    return appointment


def create_guarded_refund_for_appointment(
    db: Session,
    *,
    appointment: Appointment,
    requested_by_user_id: int,
    reason: str,
    idempotency_prefix: str = "auto-refund",
) -> Refund | None:
    """Idempotently creates a guarded payment_refunds record if the appointment has a captured payment."""
    invoice = db.scalar(select(Invoice).where(Invoice.appointment_id == appointment.id).with_for_update())
    if invoice is None:
        return None
    payment = db.scalar(
        select(Payment)
        .where(Payment.invoice_id == invoice.id, Payment.status == "paid")
        .order_by(Payment.id.desc())
        .with_for_update()
    )
    if payment is None:
        return None

    idem_key = f"{idempotency_prefix}:appt:{appointment.id}:pay:{payment.id}"
    existing = db.scalar(select(Refund).where(Refund.idempotency_key == idem_key))
    if existing is not None:
        return existing

    processed_total = (
        db.scalar(
            select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(
                Refund.payment_id == payment.id,
                Refund.status == "processed",
            )
        )
        or 0
    )
    pending_total = (
        db.scalar(
            select(func.coalesce(func.sum(Refund.amount_minor), 0)).where(
                Refund.payment_id == payment.id,
                Refund.status.in_(["pending", "processing"]),
            )
        )
        or 0
    )
    remaining = int(invoice.amount_minor) - int(processed_total) - int(pending_total)
    if remaining <= 0:
        return None

    refund = Refund(
        payment_id=payment.id,
        requested_by_user_id=requested_by_user_id,
        idempotency_key=idem_key,
        amount_minor=remaining,
        currency=invoice.currency,
        status="pending",
        reason=reason[:500],
    )
    db.add(refund)
    db.flush()
    return refund


def run_sla_timeout_sweep(db: Session, *, limit: int = 25) -> dict[str, int]:
    """Cold-start-proof lazy DB sweep running FOR UPDATE SKIP LOCKED (survives Render 15m sleep)."""
    now = datetime.now(timezone.utc)
    escalated_count = 0
    refund_initiated_count = 0

    # Stage 1: overdue pending_acceptance -> sla_escalated
    overdue = list(
        db.scalars(
            select(Appointment)
            .where(
                Appointment.acceptance_status == "pending_acceptance",
                Appointment.acceptance_sla_deadline_at.is_not(None),
                Appointment.acceptance_sla_deadline_at <= now,
                Appointment.status.notin_(list(TERMINAL_APPOINTMENT_STATUSES)),
            )
            .order_by(Appointment.acceptance_sla_deadline_at.asc())
            .with_for_update(skip_locked=True)
            .limit(limit)
        ).all()
    )
    for appt in overdue:
        appt.acceptance_status = "sla_escalated"
        db.add(
            AppointmentEvent(
                appointment_id=appt.id,
                actor_user_id=None,
                event_type="sla_escalated",
                from_status=appt.status,
                to_status=appt.status,
                scheduled_for=appt.scheduled_for,
                reason="Doctor acceptance SLA exceeded; escalated to clinic desk.",
            )
        )
        existing_esc = db.scalar(
            select(CareEscalation).where(
                CareEscalation.appointment_id == appt.id,
                CareEscalation.reason == "doctor_acceptance_sla_timeout",
            )
        )
        if existing_esc is None:
            db.add(
                CareEscalation(
                    hospital_id=appt.hospital_id,
                    patient_user_id=appt.patient_user_id,
                    appointment_id=appt.id,
                    source="booking",
                    reason="doctor_acceptance_sla_timeout",
                    urgency="urgent",
                    summary=f"Paid booking CV-{appt.id} exceeded doctor acceptance SLA. Reassign doctor or initiate refund protection.",
                    status="open",
                )
            )
        if appt.hospital_id is not None:
            desk_users = db.scalars(
                select(User).where(
                    User.hospital_id == appt.hospital_id,
                    User.role.in_(("hospital_staff", "hospital_admin")),
                    User.is_active.is_(True),
                )
            ).all()
            for du in desk_users:
                enqueue_appointment_multi_channel(
                    db,
                    appointment=appt,
                    recipient=du,
                    event_type="appointment.sla_escalated",
                    channels=("in_app", "email"),
                    idempotency_suffix="sla_escalated",
                )
        escalated_count += 1

    # Stage 2: unresolved sla_escalated past auto_refund_grace_minutes -> refund_initiated
    escalated_rows = list(
        db.scalars(
            select(Appointment)
            .where(
                Appointment.acceptance_status == "sla_escalated",
                Appointment.acceptance_sla_deadline_at.is_not(None),
                Appointment.status.notin_(list(TERMINAL_APPOINTMENT_STATUSES)),
            )
            .with_for_update(skip_locked=True)
            .limit(limit)
        ).all()
    )
    for appt in escalated_rows:
        _, _, grace_m = _get_sla_windows(db, appt.hospital_id)
        deadline = appt.acceptance_sla_deadline_at
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        if now < deadline + timedelta(minutes=grace_m):
            continue
        prev_status = appt.status
        appt.acceptance_status = "refund_initiated"
        appt.status = "cancelled"
        db.execute(delete(AppointmentSlotLock).where(AppointmentSlotLock.appointment_id == appt.id))
        create_guarded_refund_for_appointment(
            db,
            appointment=appt,
            requested_by_user_id=appt.patient_user_id,
            reason="Automatic refund protection after doctor acceptance SLA expiry.",
            idempotency_prefix="sla-auto-refund",
        )
        db.add(
            AppointmentEvent(
                appointment_id=appt.id,
                actor_user_id=None,
                event_type="refund_initiated",
                from_status=prev_status,
                to_status="cancelled",
                scheduled_for=appt.scheduled_for,
                reason="SLA grace window expired; refund protection initiated.",
            )
        )
        patient = db.get(User, appt.patient_user_id)
        if patient is not None:
            enqueue_appointment_multi_channel(
                db,
                appointment=appt,
                recipient=patient,
                event_type="appointment.refund_initiated",
                channels=("in_app", "email", "sms"),
                idempotency_suffix="sla_refund_initiated",
            )
        refund_initiated_count += 1

    db.flush()
    return {"escalated": escalated_count, "refund_initiated": refund_initiated_count}
