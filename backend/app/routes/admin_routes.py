from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
import hmac
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.config import settings
from app.core.country_registry import DEFAULT_COUNTRY_CODE, get_enabled_country_codes, list_country_profiles
from app.core.email_validation import normalize_email
from app.core.validators import (
    strip_full_name as normalize_full_name,
    validate_password_confirmation,
    validate_strong_password as check_strong_password,
)
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.security import ROLE_NAMES, get_current_user, hash_password, revoke_user_sessions
from app.core.database import get_db
from app.models.billing import Invoice, Payment
from app.models.providers import Appointment, Doctor, Hospital
from app.models.security import AuditLog, NotificationDelivery
from app.models.user import User
from app.services.audit_service import record_audit
from app.services.faq_ops_service import detect_faq_gap_clusters, generate_bilingual_faq_draft
from app.services.notification_service import notify_user

router = APIRouter(prefix="/admin", tags=["Administration"])
ADMIN_ROLES = {"platform_admin", "hospital_admin"}


# Validates administrative account modification payloads for role, affiliation, or active state changes.
class UserAdminUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str | None = None
    hospital_id: int | None = Field(default=None, gt=0)
    doctor_id: int | None = Field(default=None, gt=0)
    is_active: bool | None = None

    @field_validator("role")
    @classmethod
    def validate_role(cls, value: str | None) -> str | None:
        if value is not None and value not in ROLE_NAMES:
            raise ValueError("Unsupported account role.")
        return value

    @model_validator(mode="after")
    def require_update(self):
        if not any(getattr(self, field) is not None for field in ("role", "hospital_id", "doctor_id", "is_active")):
            raise ValueError("At least one non-null account update is required.")
        return self


# Validates credential parameters and organization linkages for newly provisioned staff or clinician accounts.
class AccountCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=2, max_length=120)
    email: str
    role: str = Field(pattern="^(doctor|hospital_staff|hospital_admin)$")
    hospital_id: int = Field(gt=0)
    doctor_id: int | None = Field(default=None, gt=0)
    password: str = Field(min_length=12, max_length=128)
    password_confirmation: str = Field(min_length=12, max_length=128)

    @field_validator("full_name")
    @classmethod
    def strip_full_name(cls, value: str) -> str:
        return normalize_full_name(value)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return normalize_email(value)

    @field_validator("password")
    @classmethod
    def validate_strong_password(cls, value: str) -> str:
        return check_strong_password(value)

    @field_validator("password_confirmation")
    @classmethod
    def validate_confirmation(cls, value: str, info) -> str:
        return validate_password_confirmation(info.data.get("password"), value)

    @model_validator(mode="after")
    def validate_doctor_link(self):
        if (self.role == "doctor") != (self.doctor_id is not None):
            raise ValueError("Doctor accounts must link a doctor profile; hospital staff and administrator accounts must not.")
        return self


# Resolves the caller's hospital tenancy constraint or permits platform-wide visibility for platform admins.
def _admin_hospital(user: User) -> int | None:
    if user.role not in ADMIN_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administration access is required.")
    return user.hospital_id if user.role == "hospital_admin" else None


# Lists hospitals accessible within the calling administrator's operational jurisdiction.
@router.get("/hospitals")
def list_account_hospitals(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    hospital_id = _admin_hospital(user)
    query = select(Hospital).order_by(Hospital.name.asc(), Hospital.id.asc())
    if hospital_id is not None:
        query = query.where(Hospital.id == hospital_id)
    return [
        {"id": item.id, "name": item.name, "city": item.city, "verification_status": item.verification_status}
        for item in db.scalars(query).all()
    ]


# Lists doctors affiliated with the administrator's authorized hospital or across all facilities.
@router.get("/doctors")
def list_account_doctors(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    hospital_id = _admin_hospital(user)
    query = select(Doctor).order_by(Doctor.full_name.asc(), Doctor.id.asc())
    if hospital_id is not None:
        query = query.where(Doctor.hospital_id == hospital_id)
    return [
        {
            "id": item.id,
            "hospital_id": item.hospital_id,
            "full_name": item.full_name,
            "specialty": item.specialty,
            "is_active": item.is_active,
        }
        for item in db.scalars(query).all()
    ]


# Provisions new doctor or hospital administrator accounts with tenancy boundaries and audit trail recording.
@router.post("/accounts", status_code=status.HTTP_201_CREATED)
def create_managed_account(
    payload: AccountCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    hospital_id = _admin_hospital(user)
    if user.role == "platform_admin" and payload.role not in {"hospital_admin", "hospital_staff", "doctor"}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Platform administrators may only provision hospital admin, hospital staff, or doctor accounts.")
    if user.role == "hospital_admin" and payload.role not in {"doctor", "hospital_staff"}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Hospital administrators may only create doctor or hospital staff accounts.")
    hospital = db.get(Hospital, payload.hospital_id)
    if hospital is None or (hospital_id is not None and hospital.id != hospital_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Hospital not found in your administrative scope.")
    doctor = None
    if payload.role == "doctor":
        doctor = db.get(Doctor, payload.doctor_id)
        if (
            doctor is None
            or doctor.hospital_id != hospital.id
            or not doctor.is_active
        ):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Active clinician profile not found at this hospital.")
        existing_doctor_user = db.scalar(select(User.id).where(User.doctor_id == doctor.id))
        if existing_doctor_user is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "This clinician profile is already linked to another login account.")
    normalized_email = str(payload.email).lower()
    if db.scalar(select(User.id).where(User.email == normalized_email)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with that email already exists.")
    account = User(
        full_name=payload.full_name,
        email=normalized_email,
        password_hash=hash_password(payload.password),
        role=payload.role,
        hospital_id=hospital.id,
        doctor_id=doctor.id if doctor is not None else None,
    )
    db.add(account)
    try:
        db.flush()
        record_audit(
            db,
            request,
            "account.provisioned",
            actor=user,
            hospital_id=hospital.id,
            resource_type="user",
            resource_id=account.id,
            details={"role": account.role},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "The account could not be created because it conflicts with an existing account.") from exc
    db.refresh(account)
    return {
        "id": account.id,
        "full_name": account.full_name,
        "email": account.email,
        "role": account.role,
        "hospital_id": account.hospital_id,
        "doctor_id": account.doctor_id,
        "is_active": account.is_active,
        "created_at": account.created_at,
    }


# Suppresses low cell counts (<5) in administrative aggregate statistics to protect patient privacy.
def _visible_count(value: int) -> dict[str, int | bool | None]:
    return {"count": None if 0 < value < 5 else value, "suppressed": 0 < value < 5}


# Aggregates model status counts scoped to a specific facility or the entire platform with privacy masking.
def _status_counts(db: Session, model, column, hospital_id: int | None) -> dict[str, dict[str, int | bool | None]]:
    query = select(column, func.count()).select_from(model)
    if hospital_id is not None:
        if model is Payment:
            query = query.join(Invoice, Invoice.id == Payment.invoice_id).where(Invoice.hospital_id == hospital_id)
        elif model is Hospital:
            query = query.where(Hospital.id == hospital_id)
        else:
            query = query.where(model.hospital_id == hospital_id)
    return {str(key or "unknown"): _visible_count(count) for key, count in db.execute(query.group_by(column))}


# Returns high-level operational statistics including user roles, appointments, payments, and verifications.
@router.get("/overview")
def admin_overview(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    hospital_id = _admin_hospital(user)
    role_query = select(User.role, func.count()).where(User.is_active.is_(True))
    if hospital_id is not None:
        role_query = role_query.where(User.hospital_id == hospital_id)
    user_counts = {
        role: _visible_count(count)
        for role, count in db.execute(role_query.group_by(User.role))
    }
    return {
        "data_source": "database",
        "demo_records": False,
        "users_by_role": user_counts,
        "appointments_by_status": _status_counts(db, Appointment, Appointment.status, hospital_id),
        "payments_by_status": _status_counts(db, Payment, Payment.status, hospital_id),
        "invoices_by_status": _status_counts(db, Invoice, Invoice.status, hospital_id),
        "doctors_by_verification": _status_counts(db, Doctor, Doctor.verification_status, hospital_id),
        "hospitals_by_verification": _status_counts(db, Hospital, Hospital.verification_status, hospital_id),
    }


# Queries managed user accounts with role filtering within the administrator's authorized facility scope.
@router.get("/users")
def list_admin_users(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    role: str | None = Query(default=None, pattern="^(patient|doctor|hospital_staff|hospital_admin|platform_admin)$"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    hospital_id = _admin_hospital(user)
    query = select(User)
    if hospital_id is not None:
        query = query.where(
            User.hospital_id == hospital_id,
            User.role.in_(("doctor", "hospital_staff")),
        )
    if role:
        query = query.where(User.role == role)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    users = db.scalars(query.order_by(User.id.asc()).limit(limit).offset(offset)).all()
    return {
        "items": [
            {
                "id": item.id,
                "full_name": item.full_name,
                "email": item.email,
                "role": item.role,
                "hospital_id": item.hospital_id,
                "doctor_id": item.doctor_id,
                "is_active": item.is_active,
                "created_at": item.created_at,
            }
            for item in users
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


# Updates user roles, facility associations, or active states with last-admin protection and session invalidation.
@router.patch("/users/{user_id}")
def update_admin_user(
    user_id: int,
    payload: UserAdminUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if user.role not in ADMIN_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administration access is required.")
    if not payload.model_fields_set:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Provide an account role or active-state update.")
    if user.role == "platform_admin":
        locked_platform_admin_ids = db.scalars(
            select(User.id)
            .where(User.role == "platform_admin", User.is_active.is_(True))
            .order_by(User.id.asc())
            .with_for_update()
        ).all()
    else:
        locked_platform_admin_ids = []
    target = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Managed account not found.")
    previous_role = target.role
    previous_hospital_id = target.hospital_id
    previous_doctor_id = target.doctor_id

    if user.role == "hospital_admin":
        if target.hospital_id != user.hospital_id or target.role not in {"doctor", "hospital_staff"}:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Managed account not found in this hospital.")
        if payload.role is not None and payload.role not in {"doctor", "hospital_staff"}:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Hospital administrators may assign only doctor or hospital staff roles.")
        if payload.hospital_id is not None and payload.hospital_id != user.hospital_id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Hospital administrators cannot assign accounts to another hospital.")
    else:
        if payload.role is not None and payload.role not in ROLE_NAMES:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unsupported account role.")

    next_role = payload.role or target.role
    next_hospital_id = payload.hospital_id
    next_doctor_id = payload.doctor_id
    role_changed = payload.role is not None and payload.role != target.role

    if next_role == "doctor":
        if next_doctor_id is None and not role_changed:
            next_doctor_id = target.doctor_id
        doctor = db.scalar(
            select(Doctor).where(Doctor.id == next_doctor_id).with_for_update()
        ) if next_doctor_id is not None else None
        if doctor is None or not doctor.is_active:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Doctor accounts must be linked to an active clinician profile.")
        assigned_doctor = db.scalar(
            select(User.id).where(
                User.doctor_id == doctor.id,
                User.id != target.id,
            )
        )
        if assigned_doctor is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "This clinician profile is already linked to another account.")
        if next_hospital_id is None:
            next_hospital_id = doctor.hospital_id
        if doctor.hospital_id != next_hospital_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Doctor profile and account must belong to the same hospital.")
    elif next_role in {"hospital_admin", "hospital_staff"}:
        if next_hospital_id is None:
            next_hospital_id = target.hospital_id
        if next_hospital_id is None or db.get(Hospital, next_hospital_id) is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Hospital accounts must be assigned to an existing hospital.")
        next_doctor_id = None
    else:
        if payload.hospital_id is not None or payload.doctor_id is not None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Patient and platform administrator accounts cannot be assigned to a hospital or clinician.")
        next_hospital_id = None
        next_doctor_id = None

    if user.role == "hospital_admin" and (
        next_hospital_id != user.hospital_id
        or next_role not in {"doctor", "hospital_staff"}
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Hospital administrators may manage only doctor and staff accounts in their hospital.")

    removes_platform_admin = target.role == "platform_admin" and (
        next_role != "platform_admin" or payload.is_active is False
    )
    if removes_platform_admin and target.is_active:
        if len(locked_platform_admin_ids) <= 1:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "The last active platform administrator cannot be removed or downgraded.",
            )

    target.role = next_role
    target.hospital_id = next_hospital_id
    target.doctor_id = next_doctor_id
    if payload.is_active is not None:
        target.is_active = payload.is_active

    scope_changed = (
        previous_hospital_id != target.hospital_id
        or previous_doctor_id != target.doctor_id
    )
    if role_changed or scope_changed or payload.is_active is not None:
        revoke_user_sessions(db, target.id)
    record_audit(
        db,
        request,
        "admin.user.update",
        actor=user,
        hospital_id=target.hospital_id,
        resource_type="user",
        resource_id=target.id,
        details={
            "previous_role": previous_role,
            "role": target.role,
            "is_active": target.is_active,
        },
    )
    db.commit()
    db.refresh(target)
    notify_user(
        db,
        target,
        "admin.account.updated",
        hospital_id=target.hospital_id,
    )
    return {
        "id": target.id,
        "role": target.role,
        "hospital_id": target.hospital_id,
        "doctor_id": target.doctor_id,
        "is_active": target.is_active,
    }


# Lists consultation appointments across the administrative scope with doctor info and status filters.
@router.get("/appointments")
def list_admin_appointments(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    appointment_status: str | None = Query(default=None, alias="status", max_length=20),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    hospital_id = _admin_hospital(user)
    query = select(Appointment, Doctor).join(Doctor, Doctor.id == Appointment.doctor_id)
    if hospital_id is not None:
        query = query.where(Appointment.hospital_id == hospital_id)
    if appointment_status:
        query = query.where(Appointment.status == appointment_status)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(
        query.order_by(Appointment.scheduled_for.desc(), Appointment.id.desc()).limit(limit).offset(offset)
    ).all()
    return {
        "items": [
            {
                "id": appointment.id,
                "doctor_id": appointment.doctor_id,
                "doctor_name": doctor.full_name,
                "hospital_id": appointment.hospital_id,
                "scheduled_for": appointment.scheduled_for,
                "duration_minutes": appointment.duration_minutes,
                "consultation_type": appointment.consultation_type,
                "status": appointment.status,
            }
            for appointment, doctor in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


# Lists billing payments and associated invoices for financial auditing within the administrative scope.
@router.get("/payments")
def list_admin_payments(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    hospital_id = _admin_hospital(user)
    query = select(Payment, Invoice).join(Invoice, Invoice.id == Payment.invoice_id)
    if hospital_id is not None:
        query = query.where(Invoice.hospital_id == hospital_id)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.execute(
        query.order_by(Payment.created_at.desc(), Payment.id.desc()).limit(limit).offset(offset)
    ).all()
    return {
        "items": [
            {
                "id": payment.id,
                "invoice_id": invoice.id,
                "invoice_number": invoice.invoice_number,
                "amount_minor": invoice.amount_minor,
                "currency": invoice.currency,
                "invoice_status": invoice.status,
                "payment_status": payment.status,
                "failure_code": payment.failure_code,
                "created_at": payment.created_at,
                "updated_at": payment.updated_at,
            }
            for payment, invoice in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


# Queries immutable system audit trail records filtered by action, date range, or facility tenancy.
@router.get("/audit-logs")
def list_admin_audit_logs(
    request: Request,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    action: str | None = Query(default=None, max_length=80),
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    hospital_id = _admin_hospital(user)
    query = select(AuditLog)
    if hospital_id is not None:
        query = query.where(AuditLog.hospital_id == hospital_id)
    if action:
        query = query.where(AuditLog.action == action)
    if since:
        query = query.where(AuditLog.created_at >= since)
    if until:
        query = query.where(AuditLog.created_at <= until)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    entries = db.scalars(
        query.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit).offset(offset)
    ).all()
    record_audit(
        db,
        request,
        "admin.audit_logs.read",
        actor=user,
        hospital_id=hospital_id,
        details={"count": len(entries)},
    )
    db.commit()
    return {
        "items": [
            {
                "id": entry.id,
                "actor_user_id": entry.actor_user_id,
                "hospital_id": entry.hospital_id,
                "action": entry.action,
                "resource_type": entry.resource_type,
                "resource_id": entry.resource_id,
                "created_at": entry.created_at,
            }
            for entry in entries
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


# Lists SMS and email notification dispatch logs with delivery status and failure reasons.
@router.get("/notifications")
def list_admin_notification_deliveries(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    event_type: str | None = Query(default=None, max_length=80),
    delivery_status: str | None = Query(default=None, alias="status", max_length=20),
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    hospital_id = _admin_hospital(user)
    query = select(NotificationDelivery)
    if hospital_id is not None:
        query = query.where(NotificationDelivery.hospital_id == hospital_id)
    if event_type:
        query = query.where(NotificationDelivery.event_type == event_type.strip())
    if delivery_status:
        query = query.where(NotificationDelivery.status == delivery_status.strip())
    if since is not None:
        query = query.where(NotificationDelivery.created_at >= since)
    if until is not None:
        query = query.where(NotificationDelivery.created_at <= until)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    deliveries = db.scalars(
        query.order_by(NotificationDelivery.created_at.desc(), NotificationDelivery.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "items": [
            {
                "id": item.id,
                "user_id": item.user_id,
                "hospital_id": item.hospital_id,
                "channel": item.channel,
                "event_type": item.event_type,
                "status": item.status,
                "failure_code": item.failure_code,
                "is_read": bool(getattr(item, "is_read", False)),
                "created_at": item.created_at,
            }
            for item in deliveries
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


# ---------------- Unified Escalation QA & Auto-FAQ Gap Detector ----------------

class FAQGapDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic_key: str = Field(min_length=2, max_length=80)
    category: str | None = Field(default=None, max_length=32)
    sample_questions: list[str] = Field(default_factory=list, max_length=5)
    hospital_id: int | None = Field(default=None, gt=0)


# Aggregates escalated & unanswered clinic queries (PII-scrubbed) plus authoritative escalation QA metrics.
@router.get("/analytics/faq-gaps")
def get_faq_gap_analytics(
    hospital_id: int | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if user.role not in ADMIN_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administration access is required.")
    if user.role == "hospital_admin":
        if user.hospital_id is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account is not linked to a hospital.")
        if hospital_id is not None and hospital_id != user.hospital_id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot access another hospital's FAQ analytics.")
        scope_hospital_id = user.hospital_id
    else:
        scope_hospital_id = hospital_id
    return detect_faq_gap_clusters(db, scope_hospital_id=scope_hospital_id)


# Generates a bilingual EN+HI FAQ draft (status='draft', NEVER auto-published).
@router.post("/analytics/faq-gaps/draft")
async def create_faq_gap_draft(
    payload: FAQGapDraftRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if user.role not in ADMIN_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administration access is required.")
    if user.role == "hospital_admin":
        if user.hospital_id is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account is not linked to a hospital.")
        if payload.hospital_id is not None and payload.hospital_id != user.hospital_id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot draft FAQs for another hospital.")
        scope_hospital_id = user.hospital_id
    else:
        scope_hospital_id = payload.hospital_id

    hospital = db.get(Hospital, scope_hospital_id) if scope_hospital_id is not None else None
    draft = await generate_bilingual_faq_draft(
        topic_key=payload.topic_key,
        category=payload.category,
        sample_questions=payload.sample_questions,
        hospital_name=hospital.name if hospital else None,
    )
    record_audit(
        db,
        request,
        "admin.faq_gap.draft_generated",
        actor=user,
        hospital_id=scope_hospital_id,
        details={"topic_key": payload.topic_key, "generated_by": draft["generated_by"]},
    )
    db.commit()
    return draft


# ---------------- Global Geo, TRAI DLT, Outbox & DPDP 2025 Readiness Diagnostics ----------------

@router.get("/readiness/geo-messaging")
def get_geo_messaging_readiness(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Non-secret readiness scorecard for geolocation, country registry, HTTPS email, TRAI DLT, outbox, and DPDP logs.

    STRICT SECURITY INVARIANT: ZERO API keys, auth tokens, passwords, raw recipient emails/phones, or DB URLs.
    """
    from app.models.platform_geo_ops import ClinicalAccessLog, NotificationOutbox, PostalCentroid
    from app.services.messaging_service import DLT_TEMPLATE_SPECS

    hospital_id = _admin_hospital(user)

    centroid_rows = db.execute(
        select(PostalCentroid.country_code, func.count(PostalCentroid.id)).group_by(PostalCentroid.country_code)
    ).all()
    centroids_by_country = {cc: int(cnt) for cc, cnt in centroid_rows}

    hosp_q = select(Hospital)
    if hospital_id is not None:
        hosp_q = hosp_q.where(Hospital.id == hospital_id)
    hospitals = list(db.scalars(hosp_q).all())
    geocoded_hospitals = sum(1 for h in hospitals if h.latitude is not None and h.longitude is not None)
    missing_postal_hospitals = sum(1 for h in hospitals if not h.postal_code)

    outbox_q = select(NotificationOutbox.status, func.count(NotificationOutbox.id))
    if hospital_id is not None:
        outbox_q = outbox_q.where(NotificationOutbox.hospital_id == hospital_id)
    outbox_counts = {st: int(cnt) for st, cnt in db.execute(outbox_q.group_by(NotificationOutbox.status)).all()}

    dlq_q = select(NotificationOutbox).where(NotificationOutbox.status.in_(["failed_permanent", "retry_scheduled"]))
    if hospital_id is not None:
        dlq_q = dlq_q.where(NotificationOutbox.hospital_id == hospital_id)
    dlq_rows = list(db.scalars(dlq_q.order_by(NotificationOutbox.updated_at.desc()).limit(25)).all())

    sla_q = select(Appointment.acceptance_status, func.count(Appointment.id))
    if hospital_id is not None:
        sla_q = sla_q.where(Appointment.hospital_id == hospital_id)
    sla_counts = {st: int(cnt) for st, cnt in db.execute(sla_q.group_by(Appointment.acceptance_status)).all()}

    access_log_q = select(func.count(ClinicalAccessLog.id))
    if hospital_id is not None:
        access_log_q = access_log_q.where(ClinicalAccessLog.hospital_id == hospital_id)
    access_log_count = int(db.scalar(access_log_q) or 0)

    email_provider = (settings.email_provider or "none").strip().lower()
    effective_email_provider = "smtp" if (email_provider == "none" and settings.smtp_host and settings.smtp_from_email) else email_provider
    email_api_configured = (
        bool(settings.email_api_key and settings.email_from)
        if effective_email_provider in {"resend", "brevo", "zeptomail", "ses"}
        else bool(settings.smtp_host and settings.smtp_from_email)
    )
    smtp_cloud_warning = effective_email_provider == "smtp"

    dlt_templates_configured = {
        "appt_paid_doctor": bool(settings.dlt_template_id_appt_paid_doctor),
        "appt_confirmed": bool(settings.dlt_template_id_appt_confirmed),
        "appt_rejected": bool(settings.dlt_template_id_appt_rejected),
        "appt_rescheduled": bool(settings.dlt_template_id_appt_rescheduled),
        "sla_escalated": bool(settings.dlt_template_id_sla_escalated),
    }

    return {
        "country_registry": {
            "default_country_code": DEFAULT_COUNTRY_CODE,
            "enabled_countries": list(get_enabled_country_codes()),
            "profiles": list_country_profiles(include_disabled=True),
        },
        "geolocation": {
            "centroids_by_country": centroids_by_country,
            "total_centroids": sum(centroids_by_country.values()),
            "total_hospitals_in_scope": len(hospitals),
            "geocoded_hospitals": geocoded_hospitals,
            "missing_coordinates_count": len(hospitals) - geocoded_hospitals,
            "missing_postal_count": missing_postal_hospitals,
            "spatial_engine": "composite_btree_bbox_plus_haversine_zero_postgis",
            "attribution": "GeoNames (www.geonames.org, CC BY 4.0)",
        },
        "email_delivery": {
            "provider": effective_email_provider,
            "configured": email_api_configured,
            "https_port_443_safe": effective_email_provider in {"resend", "brevo", "zeptomail", "ses"},
            "render_smtp_block_warning": smtp_cloud_warning,
        },
        "sms_dlt": {
            "provider": settings.sms_provider,
            "entity_id_set": bool(settings.dlt_entity_id),
            "sender_id_set": bool(settings.dlt_sender_id or settings.fast2sms_sender_id),
            "msg91_authkey_set": bool(settings.msg91_authkey),
            "fast2sms_key_set": bool(settings.fast2sms_api_key),
            "twilio_configured": bool(settings.twilio_account_sid and settings.twilio_auth_token),
            "templates_configured": dlt_templates_configured,
            "dlr_webhook_secret_set": bool(settings.sms_dlr_webhook_secret),
            "reference_templates": DLT_TEMPLATE_SPECS,
        },
        "outbox": {
            "counts_by_status": outbox_counts,
            "dlq_items": [
                {
                    "id": row.id,
                    "channel": row.channel,
                    "event_type": row.event_type,
                    "country_code": row.country_code,
                    "recipient_masked": row.recipient_masked,
                    "status": row.status,
                    "attempt_count": row.attempt_count,
                    "provider_name": row.provider_name,
                    "last_error_code": row.last_error_code,
                    "updated_at": row.updated_at.isoformat() if row.updated_at else None,
                }
                for row in dlq_rows
            ],
        },
        "sla_protection": {
            "appointments_by_acceptance_status": sla_counts,
        },
        "dpdp_2025": {
            "clinical_access_logs_count": access_log_count,
            "minimum_retention_days_in": 365,
            "standalone_consent_purposes": [
                "cross_hospital_history_sharing",
                "ai_chat_doctor_sharing",
                "transactional_sms_email_alerts",
            ],
        },
    }


@router.post("/outbox/{outbox_id}/retry")
def admin_retry_outbox_item(
    outbox_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if user.role != "platform_admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Platform administrator access is required.")
    from app.services.outbox_service import drain_notification_outbox, retry_outbox_row

    row = retry_outbox_row(db, outbox_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Outbox entry not found.")
    drain_summary = drain_notification_outbox(db, limit=10)
    record_audit(
        db,
        request,
        "admin.outbox.retry",
        actor=user,
        resource_type="notification_outbox",
        resource_id=outbox_id,
    )
    db.commit()
    db.refresh(row)
    return {"id": row.id, "status": row.status, "drain_summary": drain_summary}


@router.post("/maintenance/run-sweeps")
def run_maintenance_sweeps(
    request: Request,
    maintenance_token: str | None = Header(default=None, alias="X-Maintenance-Token"),
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    """Runs cold-start-proof SLA timeout sweep & transactional outbox drain.

    Authorized via either matching X-Maintenance-Token (Render Cron) or platform_admin Bearer token.
    """
    from app.auth.security import get_current_user
    from app.services.outbox_service import drain_notification_outbox
    from app.services.sla_service import run_sla_timeout_sweep

    authorized = False
    configured_token = (settings.maintenance_sweep_token or "").strip()
    if configured_token and maintenance_token and hmac.compare_digest(configured_token, maintenance_token):
        authorized = True
    elif authorization and authorization.startswith("Bearer "):
        token = authorization.split(" ", 1)[1].strip()
        try:
            actor = get_current_user(request=request, token=token, db=db)
            if actor is not None and actor.is_active and actor.role == "platform_admin":
                authorized = True
        except Exception:
            authorized = False
    if not authorized:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Platform admin auth or valid X-Maintenance-Token required.")

    sla_summary = run_sla_timeout_sweep(db, limit=50)
    outbox_summary = drain_notification_outbox(db, limit=50)
    db.commit()
    return {"sla": sla_summary, "outbox": outbox_summary}
