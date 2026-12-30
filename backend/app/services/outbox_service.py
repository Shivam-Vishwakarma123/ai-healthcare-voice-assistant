"""Durable PostgreSQL Transactional Outbox (Render free-tier spin-down safe, zero Redis/Celery)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.country_registry import DEFAULT_COUNTRY_CODE
from app.core.formatters import format_doctor_name
from app.models.platform_geo_ops import NotificationOutbox
from app.models.providers import Appointment, Doctor, Hospital
from app.models.security import NotificationDelivery
from app.models.user import User
from app.services.live_events import publish_user_event
from app.services.messaging_service import (
    ZeroPHIViolationError,
    dispatch_email_https,
    dispatch_sms_country_aware,
    mask_email,
    mask_phone,
    render_operational_templates,
)

logger = logging.getLogger(__name__)

_BACKOFF_SECONDS = (30, 120, 600)


def _format_appt_local_time(appointment: Appointment, hospital: Hospital | None) -> str:
    tz_name = (hospital.timezone if hospital and hospital.timezone else "Asia/Kolkata")
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("Asia/Kolkata")
        tz_name = "Asia/Kolkata"
    dt = appointment.scheduled_for
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local_dt = dt.astimezone(tz)
    label = "IST" if tz_name == "Asia/Kolkata" else local_dt.tzname() or tz_name
    return local_dt.strftime(f"%d %b %Y %H:%M {label}")


def _sanitize_booking_ref(appointment_id: int) -> str:
    return f"CV-{appointment_id}"


def enqueue_outbox_event(
    db: Session,
    *,
    idempotency_key: str,
    user: User | None,
    hospital_id: int | None,
    appointment_id: int | None,
    channel: str,
    event_type: str,
    template_vars: dict[str, Any],
    country_code: str = DEFAULT_COUNTRY_CODE,
    recipient_override: str | None = None,
) -> NotificationOutbox | None:
    """Idempotently inserts a Zero-PHI outbox row inside the caller's active DB transaction."""
    existing = db.scalar(
        select(NotificationOutbox).where(NotificationOutbox.idempotency_key == idempotency_key[:128])
    )
    if existing is not None:
        return existing

    try:
        rendered = render_operational_templates(event_type, template_vars, country_code=country_code)
    except ZeroPHIViolationError as exc:
        logger.warning("Refusing to enqueue notification with potential PHI: %s", exc)
        raise

    recipient_target = ""
    recipient_masked = ""
    if channel == "email":
        recipient_target = (recipient_override or (user.email if user else "") or "").strip()
        recipient_masked = mask_email(recipient_target)
    elif channel == "sms":
        recipient_target = (recipient_override or (user.phone_number if user else "") or "").strip()
        recipient_masked = mask_phone(recipient_target)
    elif channel == "in_app" and user is not None:
        recipient_masked = f"user#{user.id}"

    status_val = "pending"
    error_code = None
    if channel == "sms" and not recipient_target:
        status_val = "skipped_unconfigured"
        error_code = "no_recipient_phone"
    elif channel == "email" and not recipient_target:
        status_val = "skipped_unconfigured"
        error_code = "no_recipient_email"

    row = NotificationOutbox(
        idempotency_key=idempotency_key[:128],
        user_id=user.id if user else None,
        hospital_id=hospital_id,
        appointment_id=appointment_id,
        country_code=country_code,
        channel=channel,
        event_type=event_type[:64],
        recipient_masked=recipient_masked,
        recipient_target=recipient_target,
        template_key=event_type[:64],
        template_vars_json=rendered["safe_vars"],
        rendered_subject=rendered["subject"],
        rendered_body=rendered["sms_body"] if channel == "sms" else rendered["email_body"],
        dlt_template_id=rendered["dlt_template_id"] if channel == "sms" else None,
        dlt_entity_id=rendered["dlt_entity_id"] if channel == "sms" else None,
        status=status_val,
        last_error_code=error_code,
        next_attempt_at=datetime.now(timezone.utc),
    )
    db.add(row)
    db.flush()
    return row


def enqueue_appointment_multi_channel(
    db: Session,
    *,
    appointment: Appointment,
    recipient: User,
    event_type: str,
    channels: tuple[str, ...] = ("in_app", "email", "sms"),
    idempotency_suffix: str,
    sla_minutes: int | None = None,
) -> dict[str, str]:
    """Enqueues Zero-PHI In-App + Email + SMS rows atomically for an appointment lifecycle event."""
    doctor = db.get(Doctor, appointment.doctor_id)
    hospital = db.get(Hospital, appointment.hospital_id) if appointment.hospital_id else None
    country_code = hospital.country_code if hospital and hospital.country_code else DEFAULT_COUNTRY_CODE
    local_time = _format_appt_local_time(appointment, hospital)

    vars_dict: dict[str, Any] = {
        "booking_ref": _sanitize_booking_ref(appointment.id),
        "doctor_name": format_doctor_name(doctor.full_name) if doctor else "Clinician",
        "hospital_name": hospital.name if hospital else "CareVoice Clinic",
        "local_time": local_time,
        "portal_url": settings.app_public_url.rstrip("/"),
    }
    if sla_minutes is not None:
        vars_dict["sla_minutes"] = str(sla_minutes)

    summary: dict[str, str] = {}
    for ch in channels:
        key = f"appt:{appointment.id}:{idempotency_suffix}:u{recipient.id}:{ch}"
        row = enqueue_outbox_event(
            db,
            idempotency_key=key,
            user=recipient,
            hospital_id=appointment.hospital_id,
            appointment_id=appointment.id,
            channel=ch,
            event_type=event_type,
            template_vars=vars_dict,
            country_code=country_code,
        )
        summary[ch] = row.status if row else "skipped"
    return summary


def _mirror_delivery_log(db: Session, outbox: NotificationOutbox, final_status: str) -> None:
    if outbox.user_id is None:
        return
    mapped_status = "sent" if final_status == "sent" else (
        "unconfigured" if final_status == "skipped_unconfigured" else (
            "queued" if final_status in {"pending", "retry_scheduled"} else "failed"
        )
    )
    db.add(
        NotificationDelivery(
            user_id=outbox.user_id,
            hospital_id=outbox.hospital_id,
            channel=outbox.channel,
            event_type=outbox.event_type[:80],
            status=mapped_status,
            failure_code=outbox.last_error_code[:80] if outbox.last_error_code else None,
        )
    )


def drain_notification_outbox(db: Session, *, limit: int = 20) -> dict[str, int]:
    """Drains pending/retryable outbox items safely across sleeping Render instances via SKIP LOCKED."""
    now = datetime.now(timezone.utc)
    rows = list(
        db.scalars(
            select(NotificationOutbox)
            .where(
                NotificationOutbox.status.in_(["pending", "retry_scheduled"]),
                NotificationOutbox.next_attempt_at <= now,
            )
            .order_by(NotificationOutbox.created_at.asc(), NotificationOutbox.id.asc())
            .with_for_update(skip_locked=True)
            .limit(max(1, min(50, limit)))
        ).all()
    )
    counts = {"processed": 0, "sent": 0, "retry_scheduled": 0, "skipped_unconfigured": 0, "failed_permanent": 0}
    sse_events: list[tuple[int, str, dict[str, Any]]] = []

    for row in rows:
        counts["processed"] += 1
        row.attempt_count += 1
        if row.channel == "in_app":
            row.status = "sent"
            row.provider_name = "carevoice_sse"
            row.sent_at = now
            row.last_error_code = None
            _mirror_delivery_log(db, row, "sent")
            counts["sent"] += 1
            if row.user_id is not None:
                sse_events.append(
                    (
                        row.user_id,
                        "notification_created",
                        {"event_type": row.event_type, "appointment_id": row.appointment_id},
                    )
                )
                if row.appointment_id is not None:
                    sse_events.append(
                        (
                            row.user_id,
                            "appointment_updated",
                            {"event_type": row.event_type, "appointment_id": row.appointment_id},
                        )
                    )
            continue

        if row.channel == "email":
            result = dispatch_email_https(
                to_email=row.recipient_target,
                subject=row.rendered_subject or "CareVoice update",
                body_text=row.rendered_body,
            )
        elif row.channel == "sms":
            result = dispatch_sms_country_aware(
                to_phone=row.recipient_target,
                sms_body=row.rendered_body,
                country_code=row.country_code,
                template_vars=row.template_vars_json or {},
                dlt_template_id=row.dlt_template_id,
                dlt_entity_id=row.dlt_entity_id,
            )
        else:
            row.status = "failed_permanent"
            row.last_error_code = "unsupported_channel"
            counts["failed_permanent"] += 1
            continue

        row.provider_name = result.provider_name
        row.provider_message_id = result.provider_message_id
        row.last_error_code = result.error_code

        if result.status == "sent":
            row.status = "sent"
            row.sent_at = now
            counts["sent"] += 1
            _mirror_delivery_log(db, row, "sent")
        elif result.status == "skipped_unconfigured":
            row.status = "skipped_unconfigured"
            counts["skipped_unconfigured"] += 1
            _mirror_delivery_log(db, row, "skipped_unconfigured")
        elif result.status == "failed_permanent" or row.attempt_count >= row.max_attempts:
            row.status = "failed_permanent"
            counts["failed_permanent"] += 1
            _mirror_delivery_log(db, row, "failed_permanent")
        else:
            backoff_idx = min(len(_BACKOFF_SECONDS) - 1, max(0, row.attempt_count - 1))
            row.status = "retry_scheduled"
            row.next_attempt_at = now + timedelta(seconds=_BACKOFF_SECONDS[backoff_idx])
            counts["retry_scheduled"] += 1

    db.flush()
    for user_id, evt_name, payload in sse_events:
        try:
            publish_user_event(user_id, evt_name, payload)
        except Exception:
            pass
    return counts


def retry_outbox_row(db: Session, outbox_id: int) -> NotificationOutbox | None:
    row = db.scalar(select(NotificationOutbox).where(NotificationOutbox.id == outbox_id).with_for_update())
    if row is None:
        return None
    if row.status in {"failed_permanent", "retry_scheduled", "skipped_unconfigured"}:
        row.status = "pending"
        row.next_attempt_at = datetime.now(timezone.utc)
        row.attempt_count = 0
        row.last_error_code = None
        db.flush()
    return row
