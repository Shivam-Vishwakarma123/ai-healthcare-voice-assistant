import hmac
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.auth.security import get_current_user
from app.core.config import settings
from app.core.database import get_db
from app.models.platform_geo_ops import NotificationOutbox
from app.models.security import NotificationDelivery
from app.models.user import User
from app.schemas.patient import PatientNotificationPage, PatientNotificationRead
from app.services.notification_catalog import event_prefixes_for_category, serialize_notification

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("/me", response_model=PatientNotificationPage)
def list_my_notifications(
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    category: str | None = Query(default=None, max_length=32),
    unread_only: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    base_query = select(NotificationDelivery).where(NotificationDelivery.user_id == user.id)
    unread_count = (
        db.scalar(
            select(func.count(NotificationDelivery.id)).where(
                NotificationDelivery.user_id == user.id,
                NotificationDelivery.is_read == False,  # noqa: E712
            )
        )
        or 0
    )

    if unread_only:
        base_query = base_query.where(NotificationDelivery.is_read == False)  # noqa: E712

    if category and category.strip().lower() not in {"", "all"}:
        prefixes = event_prefixes_for_category(category)
        if prefixes:
            base_query = base_query.where(
                or_(*[NotificationDelivery.event_type.startswith(prefix) for prefix in prefixes])
            )

    total = db.scalar(select(func.count()).select_from(base_query.subquery())) or 0
    rows = db.scalars(
        base_query.order_by(NotificationDelivery.created_at.desc(), NotificationDelivery.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return PatientNotificationPage(
        items=[PatientNotificationRead.model_validate(serialize_notification(row)) for row in rows],
        total=int(total),
        unread_count=int(unread_count),
        limit=limit,
        offset=offset,
    )


@router.patch("/{notification_id}/read", response_model=PatientNotificationRead)
def mark_notification_read(
    notification_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    item = db.scalar(
        select(NotificationDelivery).where(
            NotificationDelivery.id == notification_id,
            NotificationDelivery.user_id == user.id,
        )
    )
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found.")

    if not item.is_read:
        item.is_read = True
        item.read_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(item)

    return PatientNotificationRead.model_validate(serialize_notification(item))


@router.post("/read-all")
def mark_all_notifications_read(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    now = datetime.now(timezone.utc)
    result = db.execute(
        update(NotificationDelivery)
        .where(
            NotificationDelivery.user_id == user.id,
            NotificationDelivery.is_read == False,  # noqa: E712
        )
        .values(is_read=True, read_at=now)
    )
    db.commit()
    return {"updated": int(result.rowcount or 0), "unread_count": 0}


class SmsDlrPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    provider_message_id: str = Field(min_length=1, max_length=128)
    delivery_status: str = Field(min_length=2, max_length=32)  # delivered | failed | undelivered
    error_code: str | None = Field(default=None, max_length=64)


@router.post("/webhooks/sms-dlr")
def sms_dlr_webhook(
    payload: SmsDlrPayload,
    dlr_secret: str | None = Header(default=None, alias="X-SMS-DLR-Secret"),
    db: Session = Depends(get_db),
):
    """Idempotent Delivery Report (DLR) webhook receiver (persists status beyond MSG91 3-day logs)."""
    configured_secret = (settings.sms_dlr_webhook_secret or "").strip()
    if configured_secret:
        if not dlr_secret or not hmac.compare_digest(configured_secret, dlr_secret):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid DLR webhook secret.")
    row = db.scalar(
        select(NotificationOutbox).where(
            NotificationOutbox.provider_message_id == payload.provider_message_id.strip()
        )
    )
    if row is None:
        return {"matched": False}
    norm = payload.delivery_status.strip().lower()
    if norm in {"delivered", "sent"}:
        row.status = "sent"
        row.last_error_code = None
        if row.sent_at is None:
            row.sent_at = datetime.now(timezone.utc)
    elif norm in {"failed", "undelivered", "rejected", "expired"}:
        row.status = "failed_permanent"
        row.last_error_code = (payload.error_code or norm)[:128]
    db.commit()
    return {"matched": True, "outbox_id": row.id, "status": row.status}
