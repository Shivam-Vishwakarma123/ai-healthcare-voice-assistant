from fastapi import Request
from sqlalchemy.orm import Session

from app.models.security import AuditLog
from app.models.user import User

_SENSITIVE_DETAIL_KEYS = {
    "password",
    "new_password",
    "password_confirmation",
    "token",
    "reset_token",
    "bootstrap_token",
    "access_token",
    "authorization",
    "secret",
    "api_key",
    "razorpay_signature",
    "webhook_secret",
    "pin",
    "aadhaar",
    "pan",
    "card_number",
    "cvv",
}


def _scrub_details(details: dict | None) -> dict | None:
    if details is None or not isinstance(details, dict):
        return None
    scrubbed: dict = {}
    for key, value in details.items():
        if str(key).casefold() in _SENSITIVE_DETAIL_KEYS:
            scrubbed[key] = "[redacted]"
        elif isinstance(value, dict):
            scrubbed[key] = _scrub_details(value)
        else:
            scrubbed[key] = value
    return scrubbed


# Persists immutable audit log records capturing security actions, actor identity, and network context.
def record_audit(
    db: Session,
    request: Request,
    action: str,
    *,
    actor: User | None = None,
    hospital_id: int | None = None,
    resource_type: str | None = None,
    resource_id: str | int | None = None,
    details: dict | None = None,
    ip_address_override: str | None = None,
    user_agent_override: str | None = None,
) -> None:
    client = request.client
    user_agent = request.headers.get("user-agent", "")
    resolved_ip = ip_address_override if ip_address_override is not None else (client.host if client else None)
    resolved_ua = user_agent_override if user_agent_override is not None else (user_agent[:512] or None)
    db.add(
        AuditLog(
            actor_user_id=actor.id if actor else None,
            hospital_id=hospital_id if hospital_id is not None else (actor.hospital_id if actor else None),
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id)[:80] if resource_id is not None else None,
            ip_address=resolved_ip[:64] if resolved_ip else None,
            user_agent=resolved_ua[:512] if resolved_ua else None,
            details=_scrub_details(details),
        )
    )
