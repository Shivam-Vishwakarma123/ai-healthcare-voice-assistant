from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.auth.security import get_current_user
from app.core.database import get_db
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
