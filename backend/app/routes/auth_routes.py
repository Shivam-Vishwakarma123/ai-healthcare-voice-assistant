import hashlib
import logging
import secrets
import smtplib
import hmac
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.email_validation import normalize_email
from app.core.validators import (
    strip_full_name as normalize_full_name,
    validate_password_confirmation,
    validate_strong_password as check_strong_password,
)
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.rate_limit import (
    check_account_lockout,
    clear_failed_logins,
    enforce_auth_rate_limit,
    record_failed_login,
)
from app.auth.security import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    _as_utc,
    _drop_session_fingerprint,
    dummy_password_hash,
    get_current_user,
    hash_client_ip,
    hash_password,
    issue_access_token,
    revoke_user_sessions,
    summarize_user_agent,
    verify_password,
)
from app.core.config import settings
from app.core.database import get_db
from app.models.providers import Doctor
from app.models.security import (
    AdminBootstrapState,
    AuditLog,
    AuthSession,
    PasswordResetToken,
    UserPasskey,
    UserTotpFactor,
    WebAuthnChallenge,
)
from app.models.user import User
from app.services.audit_service import record_audit
from app.services.notification_service import notify_user
from app.services import qr_svg_service as qr_svg
from app.services import totp_service as totp
from app.services import webauthn_service as wa

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["Authentication"])


# Validates registration details for new patient account self-enrollment.
class RegisterIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=2, max_length=120)
    email: str
    password: str = Field(min_length=10, max_length=128)
    password_confirmation: str | None = Field(default=None, min_length=10, max_length=128)

    @field_validator("full_name")
    @classmethod
    def strip_full_name(cls, value: str) -> str:
        return normalize_full_name(value)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return normalize_email(value)

    @field_validator("password_confirmation")
    @classmethod
    def validate_confirmation(cls, value: str | None, info) -> str | None:
        if value is None:
            return None
        return validate_password_confirmation(info.data.get("password"), value)


# Validates initial platform administrator initialization credentials and pre-shared token.
class BootstrapAdminIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=2, max_length=120)
    email: str
    password: str = Field(min_length=12, max_length=128)
    password_confirmation: str = Field(min_length=12, max_length=128)
    bootstrap_token: str = Field(min_length=32, max_length=256)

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


# Validates user login credentials supporting either email or alphanumeric username authentication.
class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str | None = None
    username: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$",
    )
    password: str = Field(min_length=1, max_length=128)
    totp_code: str | None = Field(default=None, max_length=16)

    @model_validator(mode="after")
    def normalize_login_identifier(self):
        if (self.email is None) == (self.username is None):
            raise ValueError("Provide exactly one email address or username.")
        if self.email is not None:
            self.email = normalize_email(self.email)
        else:
            self.username = self.username.strip().lower()
            if not self.username:
                raise ValueError("Username must not be empty.")
        return self

    @property
    def login_identifier(self) -> str:
        if self.email is not None:
            return self.email
        assert self.username is not None
        return self.username


# Ingests user email address for initiating an automated password reset workflow.
class PasswordResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return normalize_email(value)


# Validates a one-time password reset token along with the replacement strong password.
class PasswordResetConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=32, max_length=256)
    new_password: str = Field(min_length=10, max_length=128)


# Serializes public user profile fields, role attributes, and contact information.
class UserOut(BaseModel):
    id: int
    full_name: str
    email: str
    username: str | None = None
    role: str
    phone_number: str | None = None
    hospital_id: int | None = None
    doctor_id: int | None = None


# Validates phone number updates formatted in E.164 international standard.
class UserContactUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone_number: str | None = Field(default=None, pattern=r"^\+[1-9]\d{7,14}$")


# Packages issued JWT access tokens, expiration durations, and associated user profiles.
class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


# Returns generic confirmation messages for password reset actions to prevent account enumeration.
class ResetRequestOut(BaseModel):
    message: str


# Checks whether initial platform administrator bootstrap provisioning is pending or already finalized.
@router.get("/bootstrap/status")
def admin_bootstrap_status(db: Session = Depends(get_db)):
    state = db.get(AdminBootstrapState, 1)
    admin_exists = db.scalar(select(User.id).where(User.role == "platform_admin").limit(1)) is not None
    if state is None:
        reason = "state_unavailable"
    elif state.completed or admin_exists:
        reason = "complete"
    elif len(settings.admin_bootstrap_token) < 32:
        reason = "token_not_configured"
    else:
        reason = "available"
    return {"setup_available": reason == "available", "reason": reason}


# Provisions the initial platform administrator account during first-time system bootstrap.
@router.post("/bootstrap/platform-admin", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def bootstrap_platform_admin(
    payload: BootstrapAdminIn,
    request: Request,
    db: Session = Depends(get_db),
):
    normalized_email = str(payload.email).lower()
    enforce_auth_rate_limit(request, normalized_email)
    configured_token = settings.admin_bootstrap_token
    if len(configured_token) < 32 or not hmac.compare_digest(payload.bootstrap_token, configured_token):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Initial administrator setup is not authorized.")

    state = db.scalar(select(AdminBootstrapState).where(AdminBootstrapState.id == 1).with_for_update())
    if state is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Administrator setup state is unavailable.")
    if state.completed or db.scalar(select(User.id).where(User.role == "platform_admin").limit(1)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Initial administrator setup has already been completed.")

    user = User(
        full_name=payload.full_name,
        email=normalized_email,
        password_hash=hash_password(payload.password),
        role="platform_admin",
    )
    db.add(user)
    state.completed = True
    state.completed_at = datetime.now(timezone.utc)
    try:
        db.flush()
        access_token = issue_access_token(db, user, request)
        record_audit(db, request, "auth.bootstrap_platform_admin", actor=user, resource_type="user", resource_id=user.id)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with that email already exists.") from exc
    db.refresh(user)
    return _token_response(user, access_token)


# Self-registers a new patient user account and issues an authenticated session token.
@router.post("/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db)):
    email = str(payload.email).lower()
    enforce_auth_rate_limit(request, email)
    user = User(
        full_name=payload.full_name,
        email=email,
        password_hash=hash_password(payload.password),
        role="patient",
    )
    db.add(user)
    try:
        db.flush()
        access_token = issue_access_token(db, user, request)
        record_audit(db, request, "auth.register", actor=user, resource_type="user", resource_id=user.id)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered.") from exc
    db.refresh(user)
    _set_auth_cookies(response, access_token)
    return _token_response(user, access_token)


# Authenticates user credentials with timing-safe hash comparison, lockout protection, and role validation.
@router.post("/login", response_model=TokenOut)
def login(payload: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    identifier = payload.login_identifier
    try:
        enforce_auth_rate_limit(request, identifier)
        check_account_lockout(identifier)
    except HTTPException as exc:
        action = "auth.account_locked" if exc.status_code == status.HTTP_423_LOCKED else "auth.rate_limited"
        record_audit(db, request, action, details={"reason": action})
        db.commit()
        raise
    user = db.scalar(
        select(User).where(or_(User.email == identifier, User.username == identifier))
    )
    stored_hash = user.password_hash if user else dummy_password_hash
    password_valid = verify_password(payload.password, stored_hash)
    if not user or not password_valid or not user.is_active:
        locked_now = record_failed_login(identifier)
        record_audit(
            db,
            request,
            "auth.account_locked" if locked_now else "auth.login_failed",
            actor=user,
            details={"reason": "invalid_credentials", "lockout_triggered": locked_now},
        )
        db.commit()
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Incorrect email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    doctor = db.get(Doctor, user.doctor_id) if user.role == "doctor" and user.doctor_id is not None else None
    if user.role not in {"patient", "platform_admin"} and (
        user.hospital_id is None
        or (
            user.role == "doctor"
            and (doctor is None or doctor.hospital_id != user.hospital_id or not doctor.is_active)
        )
    ):
        record_audit(db, request, "auth.login_denied", actor=user, details={"reason": "role_not_provisioned"})
        db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account has not been assigned to its organization.")

    totp_factor = db.scalar(select(UserTotpFactor).where(UserTotpFactor.user_id == user.id))
    if totp_factor is not None and totp_factor.enabled:
        provided_code = (payload.totp_code or "").strip()
        if not provided_code:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Two-factor authentication code required. Enter your 6-digit authenticator code or a recovery code.",
                headers={"WWW-Authenticate": "Bearer", "X-2FA-Required": "true"},
            )
        secret_plain = totp.decrypt_totp_secret(totp_factor.secret_encrypted)
        matched_step = totp.verify_totp_code(
            secret_plain,
            provided_code,
            last_used_step=totp_factor.last_used_step,
        )
        if matched_step is not None:
            totp_factor.last_used_step = matched_step
            record_audit(db, request, "auth.totp.login_verified", actor=user, resource_type="totp")
        else:
            ok, remaining_hashes = totp.consume_backup_code(totp_factor.backup_codes_hashes, provided_code)
            if not ok:
                record_audit(db, request, "auth.totp.login_failed", actor=user, resource_type="totp")
                db.commit()
                raise HTTPException(
                    status.HTTP_401_UNAUTHORIZED,
                    "Invalid authenticator or recovery code.",
                    headers={"WWW-Authenticate": "Bearer", "X-2FA-Required": "true"},
                )
            totp_factor.backup_codes_hashes = remaining_hashes
            record_audit(
                db,
                request,
                "auth.totp.backup_code_used",
                actor=user,
                resource_type="totp",
                details={"remaining_codes": len(remaining_hashes)},
            )

    clear_failed_logins(identifier)
    access_token = issue_access_token(db, user, request)
    record_audit(db, request, "auth.login", actor=user, resource_type="session")
    db.commit()
    _set_auth_cookies(response, access_token)
    return _token_response(user, access_token)


# Revokes the active session token and records a sign-out audit trail entry.
@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session_id = getattr(request.state, "auth_session_id", None)
    auth_session = db.get(AuthSession, session_id) if session_id else None
    if auth_session and auth_session.user_id == user.id and auth_session.revoked_at is None:
        auth_session.revoked_at = datetime.now(timezone.utc)
        _drop_session_fingerprint(session_id)
    record_audit(db, request, "auth.logout", actor=user, resource_type="session", resource_id=session_id)
    db.commit()
    _clear_auth_cookies(response)
    return None


# ---------------- Active Session Governance (All 5 Roles) ----------------

class SessionItemOut(BaseModel):
    id: str
    created_at: datetime
    expires_at: datetime
    is_current: bool
    user_agent_summary: str | None = None


class RevokeOthersOut(BaseModel):
    revoked_count: int


# Lists active (non-revoked, non-expired) sessions owned by the current authenticated user.
@router.get("/sessions", response_model=list[SessionItemOut])
def list_my_sessions(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    current_session_id = getattr(request.state, "auth_session_id", None)
    rows = db.scalars(
        select(AuthSession)
        .where(
            AuthSession.user_id == user.id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > now,
        )
        .order_by(AuthSession.created_at.desc(), AuthSession.id.desc())
    ).all()
    return [
        SessionItemOut(
            id=row.id,
            created_at=_as_utc(row.created_at),
            expires_at=_as_utc(row.expires_at),
            is_current=row.id == current_session_id,
            user_agent_summary=row.user_agent_summary,
        )
        for row in rows
    ]


# Revokes all active sessions for the current user except the current session.
@router.post("/sessions/revoke-others", response_model=RevokeOthersOut)
def revoke_other_sessions(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    current_session_id = getattr(request.state, "auth_session_id", None)
    now = datetime.now(timezone.utc)
    others = list(
        db.scalars(
            select(AuthSession).where(
                AuthSession.user_id == user.id,
                AuthSession.revoked_at.is_(None),
                AuthSession.id != current_session_id,
            )
        ).all()
    )
    for session in others:
        session.revoked_at = now
        _drop_session_fingerprint(session.id)
    revoked_count = len(others)
    record_audit(
        db,
        request,
        "auth.sessions.revoked_others",
        actor=user,
        resource_type="session",
        details={"revoked_count": revoked_count},
    )
    db.commit()
    if revoked_count > 0:
        notify_user(db, user, "sessions_revoked_others")
    return RevokeOthersOut(revoked_count=revoked_count)


# Revokes a specific session owned by the current authenticated user (404 for foreign sessions).
@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_my_session(
    session_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = db.get(AuthSession, session_id)
    if session is None or session.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found.")
    if session.revoked_at is None:
        session.revoked_at = datetime.now(timezone.utc)
        _drop_session_fingerprint(session.id)
        record_audit(
            db,
            request,
            "auth.session.revoked",
            actor=user,
            resource_type="session",
            resource_id=session.id,
        )
        db.commit()
    return None


# ---------------- FIDO2 / WebAuthn Passkeys (All 5 Roles) ----------------

_SECURITY_AUDIT_ACTIONS = (
    "auth.passkey.registered",
    "auth.passkey.revoked",
    "auth.passkey.login",
    "auth.passkey.clone_suspected",
    "auth.passkey.register_reauth_failed",
    "auth.totp.enabled",
    "auth.totp.disabled",
    "auth.totp.setup_reauth_failed",
    "auth.totp.backup_code_used",
    "auth.session.revoked",
    "auth.sessions.revoked_others",
)

_SECURITY_EVENT_LABELS = {
    "auth.passkey.registered": "Passkey registered",
    "auth.passkey.revoked": "Passkey revoked",
    "auth.passkey.login": "Signed in with passkey",
    "auth.passkey.clone_suspected": "Suspicious passkey counter rejected",
    "auth.passkey.register_reauth_failed": "Passkey setup password check failed",
    "auth.totp.enabled": "Authenticator 2FA enabled",
    "auth.totp.disabled": "Authenticator 2FA disabled",
    "auth.totp.setup_reauth_failed": "2FA setup password check failed",
    "auth.totp.backup_code_used": "2FA recovery code used",
    "auth.session.revoked": "Device session revoked",
    "auth.sessions.revoked_others": "Other device sessions revoked",
}


class PasskeyItemOut(BaseModel):
    id: int
    device_label: str
    transports: list[str] | None = None
    user_agent_summary: str | None = None
    created_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None
    status: str


class SecurityEventOut(BaseModel):
    id: int
    action: str
    label: str
    resource_type: str | None = None
    resource_id: str | None = None
    created_at: datetime
    device_label: str | None = None
    revoked_count: int | None = None


class PasskeyListOut(BaseModel):
    passkeys: list[PasskeyItemOut]
    recent_events: list[SecurityEventOut]
    rp_id: str
    rp_name: str
    allowed_origins: list[str]


class PasskeyRegisterOptionsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=128)
    device_label: str = Field(default="My passkey device", min_length=1, max_length=120)


class PasskeyRegisterVerifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    credential: dict
    device_label: str = Field(default="My passkey device", min_length=1, max_length=120)
    challenge: str | None = Field(default=None, max_length=255)


class PasskeyLoginOptionsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    identifier: str | None = Field(default=None, max_length=254)


class PasskeyLoginVerifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    credential: dict


def _serialize_passkey(row: UserPasskey) -> PasskeyItemOut:
    return PasskeyItemOut(
        id=row.id,
        device_label=row.device_label,
        transports=row.transports if isinstance(row.transports, list) else None,
        user_agent_summary=row.user_agent_summary,
        created_at=_as_utc(row.created_at),
        last_used_at=_as_utc(row.last_used_at) if row.last_used_at else None,
        revoked_at=_as_utc(row.revoked_at) if row.revoked_at else None,
        status="revoked" if row.revoked_at is not None else "active",
    )


def _check_user_role_provisioning(db: Session, user: User) -> bool:
    if user.role in {"patient", "platform_admin"}:
        return True
    if user.hospital_id is None:
        return False
    if user.role == "doctor":
        doctor = db.get(Doctor, user.doctor_id) if user.doctor_id is not None else None
        return doctor is not None and doctor.hospital_id == user.hospital_id and doctor.is_active
    return True


# Lists owner-scoped active & recently revoked passkeys plus non-PHI security events.
@router.get("/passkeys", response_model=PasskeyListOut)
def list_my_passkeys(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    recent_cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    passkeys = db.scalars(
        select(UserPasskey)
        .where(
            UserPasskey.user_id == user.id,
            or_(UserPasskey.revoked_at.is_(None), UserPasskey.revoked_at >= recent_cutoff),
        )
        .order_by(UserPasskey.revoked_at.is_not(None), UserPasskey.created_at.desc(), UserPasskey.id.desc())
        .limit(50)
    ).all()
    events = db.scalars(
        select(AuditLog)
        .where(
            AuditLog.actor_user_id == user.id,
            AuditLog.action.in_(_SECURITY_AUDIT_ACTIONS),
        )
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(20)
    ).all()
    serialized_events = []
    for ev in events:
        details = ev.details if isinstance(ev.details, dict) else {}
        dev_label = details.get("device_label")
        rev_count = details.get("revoked_count")
        serialized_events.append(
            SecurityEventOut(
                id=ev.id,
                action=ev.action,
                label=_SECURITY_EVENT_LABELS.get(ev.action, ev.action),
                resource_type=ev.resource_type,
                resource_id=ev.resource_id,
                created_at=_as_utc(ev.created_at),
                device_label=str(dev_label)[:120] if isinstance(dev_label, str) else None,
                revoked_count=rev_count if type(rev_count) is int else None,
            )
        )
    return PasskeyListOut(
        passkeys=[_serialize_passkey(item) for item in passkeys],
        recent_events=serialized_events,
        rp_id=settings.webauthn_rp_id,
        rp_name=settings.webauthn_rp_name,
        allowed_origins=settings.webauthn_origins,
    )


# Issues a short-lived WebAuthn registration challenge after mandatory Argon2 password re-auth.
@router.post("/passkeys/register/options")
def passkey_register_options(
    payload: PasskeyRegisterOptionsIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    enforce_auth_rate_limit(request, f"passkey-reg:{user.id}")
    if not verify_password(payload.current_password, user.password_hash):
        ip_hash = hash_client_ip(request)
        ua_summary = summarize_user_agent(request.headers.get("user-agent"))
        record_audit(
            db,
            request,
            "auth.passkey.register_reauth_failed",
            actor=user,
            resource_type="passkey",
            details={"ip_hash": ip_hash, "user_agent_summary": ua_summary},
            ip_address_override=ip_hash,
            user_agent_override=ua_summary,
        )
        db.commit()
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Current password verification failed. Re-enter your password to add a passkey.",
        )

    existing = list(
        db.scalars(
            select(UserPasskey).where(UserPasskey.user_id == user.id, UserPasskey.revoked_at.is_(None))
        ).all()
    )
    challenge_bytes = wa.generate_challenge_bytes()
    challenge_b64 = wa.b64url_encode(challenge_bytes)
    now = datetime.now(timezone.utc)
    # Invalidate prior unused register challenges for this user to reduce replay window.
    db.execute(
        update(WebAuthnChallenge)
        .where(
            WebAuthnChallenge.user_id == user.id,
            WebAuthnChallenge.purpose == "register",
            WebAuthnChallenge.used_at.is_(None),
        )
        .values(used_at=now)
    )
    challenge_row = WebAuthnChallenge(
        user_id=user.id,
        challenge=challenge_b64,
        purpose="register",
        expires_at=now + timedelta(minutes=5),
    )
    db.add(challenge_row)
    db.commit()

    clean_label = wa.sanitize_device_label(payload.device_label)
    options = wa.build_registration_options(
        user=user,
        existing_passkeys=existing,
        challenge_bytes=challenge_bytes,
    )
    return {
        "options": options,
        "challenge": challenge_b64,
        "device_label": clean_label,
        "rp_id": settings.webauthn_rp_id,
        "expires_in": 300,
    }


# Verifies a WebAuthn registration attestation, persists the passkey, audits, and notifies.
@router.post("/passkeys/register/verify", response_model=PasskeyItemOut, status_code=status.HTTP_201_CREATED)
def passkey_register_verify(
    payload: PasskeyRegisterVerifyIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    enforce_auth_rate_limit(request, f"passkey-reg-verify:{user.id}")
    try:
        challenge_b64 = wa.extract_challenge_from_credential(payload.credential)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid passkey registration response.") from exc
    if payload.challenge and not hmac.compare_digest(payload.challenge, challenge_b64):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Passkey challenge mismatch.")

    now = datetime.now(timezone.utc)
    challenge_row = db.scalar(
        select(WebAuthnChallenge)
        .where(WebAuthnChallenge.challenge == challenge_b64, WebAuthnChallenge.purpose == "register")
        .with_for_update()
    )
    if (
        challenge_row is None
        or challenge_row.user_id != user.id
        or challenge_row.used_at is not None
        or _as_utc(challenge_row.expires_at) <= now
    ):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Passkey registration challenge is invalid, expired, or already used.")

    try:
        verified = wa.verify_registration(
            credential=payload.credential,
            expected_challenge_bytes=wa.b64url_decode(challenge_b64),
        )
    except (wa.InvalidRegistrationResponse, wa.WebAuthnException, ValueError, TypeError) as exc:
        logger.warning("WebAuthn registration verification failed: %s", type(exc).__name__)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Passkey attestation could not be verified.") from exc

    cred_id_b64 = wa.b64url_encode(verified.credential_id)
    pub_key_b64 = wa.b64url_encode(verified.credential_public_key)
    sign_count = int(getattr(verified, "sign_count", 0) or 0)
    if db.scalar(select(UserPasskey.id).where(UserPasskey.credential_id == cred_id_b64).limit(1)) is not None:
        challenge_row.used_at = now
        db.commit()
        raise HTTPException(status.HTTP_409_CONFLICT, "This passkey is already registered.")

    ip_hash = hash_client_ip(request)
    ua_summary = summarize_user_agent(request.headers.get("user-agent"))
    clean_label = wa.sanitize_device_label(payload.device_label)
    passkey = UserPasskey(
        user_id=user.id,
        credential_id=cred_id_b64,
        public_key=pub_key_b64,
        sign_count=sign_count,
        transports=wa.transports_from_credential(payload.credential),
        device_label=clean_label,
        ip_hash=ip_hash,
        user_agent_summary=ua_summary,
    )
    challenge_row.used_at = now
    db.add(passkey)
    try:
        db.flush()
        record_audit(
            db,
            request,
            "auth.passkey.registered",
            actor=user,
            resource_type="passkey",
            resource_id=passkey.id,
            details={
                "device_label": clean_label,
                "ip_hash": ip_hash,
                "user_agent_summary": ua_summary,
            },
            ip_address_override=ip_hash,
            user_agent_override=ua_summary,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "This passkey is already registered.") from exc
    db.refresh(passkey)
    notify_user(db, user, "passkey_registered")
    return _serialize_passkey(passkey)


# Issues a short-lived WebAuthn authentication challenge for passkey login (anti-enumeration safe).
@router.post("/passkeys/login/options")
def passkey_login_options(
    payload: PasskeyLoginOptionsIn,
    request: Request,
    db: Session = Depends(get_db),
):
    identifier = (payload.identifier or "").strip().lower()
    enforce_auth_rate_limit(request, f"passkey-login:{identifier or 'discoverable'}")
    target_user = None
    allow_passkeys: list[UserPasskey] = []
    if identifier:
        target_user = db.scalar(
            select(User).where(
                or_(User.email == identifier, User.username == identifier),
                User.is_active.is_(True),
            )
        )
        if target_user is not None:
            allow_passkeys = list(
                db.scalars(
                    select(UserPasskey).where(
                        UserPasskey.user_id == target_user.id,
                        UserPasskey.revoked_at.is_(None),
                    )
                ).all()
            )
    challenge_bytes = wa.generate_challenge_bytes()
    challenge_b64 = wa.b64url_encode(challenge_bytes)
    now = datetime.now(timezone.utc)
    db.add(
        WebAuthnChallenge(
            user_id=target_user.id if target_user is not None else None,
            challenge=challenge_b64,
            purpose="authenticate",
            expires_at=now + timedelta(minutes=5),
        )
    )
    db.commit()
    options = wa.build_authentication_options(
        allow_passkeys=allow_passkeys,
        challenge_bytes=challenge_bytes,
    )
    return {"options": options, "expires_in": 300}


# Verifies a WebAuthn assertion, enforces sign_count anti-clone protection, and issues a session JWT.
@router.post("/passkeys/login/verify", response_model=TokenOut)
def passkey_login_verify(
    payload: PasskeyLoginVerifyIn,
    request: Request,
    db: Session = Depends(get_db),
):
    enforce_auth_rate_limit(request, "passkey-login-verify")
    ip_hash = hash_client_ip(request)
    ua_summary = summarize_user_agent(request.headers.get("user-agent"))
    try:
        challenge_b64 = wa.extract_challenge_from_credential(payload.credential)
        cred_id_b64 = wa.extract_credential_id(payload.credential)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid passkey sign-in response.") from exc

    now = datetime.now(timezone.utc)
    challenge_row = db.scalar(
        select(WebAuthnChallenge)
        .where(WebAuthnChallenge.challenge == challenge_b64, WebAuthnChallenge.purpose == "authenticate")
        .with_for_update()
    )
    if (
        challenge_row is None
        or challenge_row.used_at is not None
        or _as_utc(challenge_row.expires_at) <= now
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Passkey challenge is invalid, expired, or already used.")

    passkey = db.scalar(
        select(UserPasskey)
        .where(UserPasskey.credential_id == cred_id_b64, UserPasskey.revoked_at.is_(None))
        .with_for_update()
    )
    if passkey is None or (challenge_row.user_id is not None and challenge_row.user_id != passkey.user_id):
        challenge_row.used_at = now
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Passkey could not be verified.")

    user = db.get(User, passkey.user_id)
    if user is None or not user.is_active:
        challenge_row.used_at = now
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Passkey could not be verified.")
    if not _check_user_role_provisioning(db, user):
        challenge_row.used_at = now
        record_audit(
            db,
            request,
            "auth.login_denied",
            actor=user,
            details={"reason": "role_not_provisioned", "method": "passkey"},
            ip_address_override=ip_hash,
            user_agent_override=ua_summary,
        )
        db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account has not been assigned to its organization.")

    try:
        verified = wa.verify_authentication(
            credential=payload.credential,
            expected_challenge_bytes=wa.b64url_decode(challenge_b64),
            credential_public_key_bytes=wa.b64url_decode(passkey.public_key),
            current_sign_count=passkey.sign_count,
        )
    except (wa.InvalidAuthenticationResponse, wa.WebAuthnException, ValueError, TypeError) as exc:
        err_text = str(exc).lower()
        challenge_row.used_at = now
        if "sign count" in err_text or "counter" in err_text or "cloned" in err_text:
            record_audit(
                db,
                request,
                "auth.passkey.clone_suspected",
                actor=user,
                resource_type="passkey",
                resource_id=passkey.id,
                details={
                    "device_label": passkey.device_label,
                    "stored_sign_count": passkey.sign_count,
                    "ip_hash": ip_hash,
                    "user_agent_summary": ua_summary,
                },
                ip_address_override=ip_hash,
                user_agent_override=ua_summary,
            )
            db.commit()
            notify_user(db, user, "passkey_clone_suspected")
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "Passkey signature counter anomaly detected. Sign-in rejected for account safety.",
            ) from exc
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Passkey assertion could not be verified.") from exc

    new_sign_count = int(getattr(verified, "new_sign_count", 0) or 0)
    # Explicit anti-clone safeguard: reject if stored sign_count > 0 and counter did not strictly increase.
    if passkey.sign_count > 0 and new_sign_count <= passkey.sign_count:
        challenge_row.used_at = now
        record_audit(
            db,
            request,
            "auth.passkey.clone_suspected",
            actor=user,
            resource_type="passkey",
            resource_id=passkey.id,
            details={
                "device_label": passkey.device_label,
                "stored_sign_count": passkey.sign_count,
                "returned_sign_count": new_sign_count,
                "ip_hash": ip_hash,
                "user_agent_summary": ua_summary,
            },
            ip_address_override=ip_hash,
            user_agent_override=ua_summary,
        )
        db.commit()
        notify_user(db, user, "passkey_clone_suspected")
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Passkey signature counter anomaly detected. Sign-in rejected for account safety.",
        )

    passkey.sign_count = new_sign_count
    passkey.last_used_at = now
    challenge_row.used_at = now
    access_token = issue_access_token(db, user, request)
    record_audit(
        db,
        request,
        "auth.passkey.login",
        actor=user,
        resource_type="passkey",
        resource_id=passkey.id,
        details={
            "device_label": passkey.device_label,
            "ip_hash": ip_hash,
            "user_agent_summary": ua_summary,
        },
        ip_address_override=ip_hash,
        user_agent_override=ua_summary,
    )
    db.commit()
    notify_user(db, user, "passkey_login")
    return _token_response(user, access_token)


class PasskeyRenameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device_label: str = Field(min_length=1, max_length=120)


# Updates an owned passkey's human-readable device label without altering its cryptographic material.
@router.patch("/passkeys/{passkey_id}", response_model=PasskeyItemOut)
def rename_my_passkey(
    passkey_id: int,
    payload: PasskeyRenameIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    passkey = db.get(UserPasskey, passkey_id)
    if passkey is None or passkey.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Passkey not found.")
    if passkey.revoked_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Revoked passkeys cannot be renamed.")
    passkey.device_label = wa.sanitize_device_label(payload.device_label)
    record_audit(
        db,
        request,
        "auth.passkey.renamed",
        actor=user,
        resource_type="passkey",
        resource_id=passkey.id,
        details={"device_label": passkey.device_label},
    )
    db.commit()
    db.refresh(passkey)
    return _serialize_passkey(passkey)


# Revokes an owned passkey after confirming the account retains active password login.
@router.delete("/passkeys/{passkey_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_my_passkey(
    passkey_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    passkey = db.get(UserPasskey, passkey_id)
    if passkey is None or passkey.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Passkey not found.")
    if not user.password_hash or not user.password_hash.startswith("$"):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Set an active account password before revoking this passkey so you do not get locked out.",
        )
    if passkey.revoked_at is None:
        passkey.revoked_at = datetime.now(timezone.utc)
        ip_hash = hash_client_ip(request)
        ua_summary = summarize_user_agent(request.headers.get("user-agent"))
        record_audit(
            db,
            request,
            "auth.passkey.revoked",
            actor=user,
            resource_type="passkey",
            resource_id=passkey.id,
            details={
                "device_label": passkey.device_label,
                "ip_hash": ip_hash,
                "user_agent_summary": ua_summary,
            },
            ip_address_override=ip_hash,
            user_agent_override=ua_summary,
        )
        db.commit()
        notify_user(db, user, "passkey_revoked")
    return None


# ---------------- Authenticator App 2FA (TOTP + Backup Codes, All 5 Roles) ----------------

class TotpStatusOut(BaseModel):
    enabled: bool
    verified_at: datetime | None = None
    backup_codes_remaining: int = 0
    pending_setup: bool = False


class TotpSetupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=128)


class TotpSetupOut(BaseModel):
    otpauth_uri: str
    secret_base32: str
    qr_svg: str
    issuer: str
    account_name: str


class TotpVerifyEnableIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=6, max_length=12)


class TotpVerifyEnableOut(BaseModel):
    enabled: bool
    verified_at: datetime
    backup_codes: list[str]
    backup_codes_remaining: int


class TotpDisableIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=128)
    code: str = Field(min_length=6, max_length=16)


@router.get("/2fa/status", response_model=TotpStatusOut)
def get_totp_status(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    factor = db.scalar(select(UserTotpFactor).where(UserTotpFactor.user_id == user.id))
    if factor is None:
        return TotpStatusOut(enabled=False, verified_at=None, backup_codes_remaining=0, pending_setup=False)
    hashes = factor.backup_codes_hashes if isinstance(factor.backup_codes_hashes, list) else []
    return TotpStatusOut(
        enabled=bool(factor.enabled),
        verified_at=_as_utc(factor.verified_at) if factor.verified_at else None,
        backup_codes_remaining=len(hashes) if factor.enabled else 0,
        pending_setup=not bool(factor.enabled),
    )


@router.post("/2fa/setup", response_model=TotpSetupOut)
def setup_totp_2fa(
    payload: TotpSetupIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    enforce_auth_rate_limit(request, f"totp-setup:{user.id}")
    if not verify_password(payload.current_password, user.password_hash):
        ip_hash = hash_client_ip(request)
        ua_summary = summarize_user_agent(request.headers.get("user-agent"))
        record_audit(
            db,
            request,
            "auth.totp.setup_reauth_failed",
            actor=user,
            resource_type="totp",
            details={"ip_hash": ip_hash, "user_agent_summary": ua_summary},
            ip_address_override=ip_hash,
            user_agent_override=ua_summary,
        )
        db.commit()
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Current password verification failed. Re-enter your password to set up Authenticator 2FA.",
        )

    existing = db.scalar(
        select(UserTotpFactor).where(UserTotpFactor.user_id == user.id).with_for_update()
    )
    if existing is not None and existing.enabled:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Authenticator 2FA is already enabled. Disable it first to enroll a new authenticator.",
        )

    secret_base32 = totp.generate_totp_secret()
    encrypted = totp.encrypt_totp_secret(secret_base32)
    if existing is None:
        factor = UserTotpFactor(
            user_id=user.id,
            secret_encrypted=encrypted,
            enabled=False,
            backup_codes_hashes=[],
            verified_at=None,
            last_used_step=None,
        )
        db.add(factor)
    else:
        existing.secret_encrypted = encrypted
        existing.enabled = False
        existing.backup_codes_hashes = []
        existing.verified_at = None
        existing.last_used_step = None
    record_audit(db, request, "auth.totp.setup_started", actor=user, resource_type="totp")
    db.commit()

    issuer = settings.webauthn_rp_name or "CareVoice Health"
    otpauth_uri = totp.build_otpauth_uri(secret_base32, user.email, issuer=issuer)
    svg = qr_svg.generate_qr_svg(otpauth_uri, box_size=4, border=2, ec_level="M")
    return TotpSetupOut(
        otpauth_uri=otpauth_uri,
        secret_base32=secret_base32,
        qr_svg=svg,
        issuer=issuer,
        account_name=user.email,
    )


@router.post("/2fa/verify-enable", response_model=TotpVerifyEnableOut)
def verify_and_enable_totp(
    payload: TotpVerifyEnableIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    enforce_auth_rate_limit(request, f"totp-enable:{user.id}")
    factor = db.scalar(
        select(UserTotpFactor).where(UserTotpFactor.user_id == user.id).with_for_update()
    )
    if factor is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Start Authenticator 2FA setup first before verifying a code.",
        )
    if factor.enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "Authenticator 2FA is already enabled.")

    secret_plain = totp.decrypt_totp_secret(factor.secret_encrypted)
    matched_step = totp.verify_totp_code(secret_plain, payload.code, last_used_step=factor.last_used_step)
    if matched_step is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Invalid 6-digit authenticator code. Check your device clock and try again.",
        )

    now = datetime.now(timezone.utc)
    plain_codes, hashed_codes = totp.generate_backup_codes(8)
    factor.enabled = True
    factor.verified_at = now
    factor.last_used_step = matched_step
    factor.backup_codes_hashes = hashed_codes
    ip_hash = hash_client_ip(request)
    ua_summary = summarize_user_agent(request.headers.get("user-agent"))
    record_audit(
        db,
        request,
        "auth.totp.enabled",
        actor=user,
        resource_type="totp",
        details={"backup_codes_issued": len(plain_codes), "ip_hash": ip_hash, "user_agent_summary": ua_summary},
        ip_address_override=ip_hash,
        user_agent_override=ua_summary,
    )
    db.commit()
    notify_user(db, user, "totp_enabled")
    return TotpVerifyEnableOut(
        enabled=True,
        verified_at=now,
        backup_codes=plain_codes,
        backup_codes_remaining=len(plain_codes),
    )


@router.post("/2fa/disable", response_model=TotpStatusOut)
def disable_totp_2fa(
    payload: TotpDisableIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    enforce_auth_rate_limit(request, f"totp-disable:{user.id}")
    if not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Current password verification failed.")

    factor = db.scalar(
        select(UserTotpFactor).where(UserTotpFactor.user_id == user.id).with_for_update()
    )
    if factor is None or not factor.enabled:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Authenticator 2FA is not currently enabled.")

    secret_plain = totp.decrypt_totp_secret(factor.secret_encrypted)
    matched_step = totp.verify_totp_code(
        secret_plain, payload.code, last_used_step=factor.last_used_step
    )
    used_backup = False
    if matched_step is None:
        ok, _ = totp.consume_backup_code(factor.backup_codes_hashes, payload.code)
        if not ok:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Invalid 6-digit authenticator code or recovery code.",
            )
        used_backup = True

    db.delete(factor)
    ip_hash = hash_client_ip(request)
    ua_summary = summarize_user_agent(request.headers.get("user-agent"))
    record_audit(
        db,
        request,
        "auth.totp.disabled",
        actor=user,
        resource_type="totp",
        details={"used_backup_code": used_backup, "ip_hash": ip_hash, "user_agent_summary": ua_summary},
        ip_address_override=ip_hash,
        user_agent_override=ua_summary,
    )
    db.commit()
    notify_user(db, user, "totp_disabled")
    return TotpStatusOut(enabled=False, verified_at=None, backup_codes_remaining=0, pending_setup=False)


# Initiates a password reset workflow by dispatching a time-limited one-time link via email.
@router.post("/password-reset/request", response_model=ResetRequestOut, status_code=status.HTTP_202_ACCEPTED)
def request_password_reset(
    payload: PasswordResetRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    normalized_email = str(payload.email).lower()
    enforce_auth_rate_limit(request, normalized_email)
    if not settings.smtp_host or not settings.smtp_from_email:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Password reset email is not configured. Contact the platform administrator.",
        )

    user = db.scalar(select(User).where(User.email == normalized_email, User.is_active.is_(True)))
    record_audit(
        db,
        request,
        "auth.password_reset_requested",
        actor=user,
        details={"account_found": bool(user)},
    )
    if user is None:
        db.commit()
        return ResetRequestOut(message=_reset_request_message())

    now = datetime.now(timezone.utc)
    for previous in db.scalars(
        select(PasswordResetToken).where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
    ).all():
        previous.used_at = now

    raw_token = secrets.token_urlsafe(48)
    reset_token = PasswordResetToken(
        user_id=user.id,
        token_hash=_token_digest(raw_token),
        expires_at=now + timedelta(minutes=settings.password_reset_minutes),
    )
    db.add(reset_token)
    db.commit()
    try:
        _send_password_reset_email(user.email, raw_token)
    except (OSError, smtplib.SMTPException):
        logger.exception("Password-reset email delivery failed")
        reset_token.used_at = datetime.now(timezone.utc)
        record_audit(
            db,
            request,
            "auth.password_reset_delivery_failed",
            actor=user,
            details={"reason": "smtp_delivery_failed"},
        )
        db.commit()
        return ResetRequestOut(message=_reset_request_message())
    return ResetRequestOut(message=_reset_request_message())


# Verifies the one-time reset token, updates the password hash, and revokes prior active sessions.
@router.post("/password-reset/confirm", response_model=ResetRequestOut)
def confirm_password_reset(payload: PasswordResetConfirm, request: Request, db: Session = Depends(get_db)):
    enforce_auth_rate_limit(request, "reset-confirm")
    now = datetime.now(timezone.utc)
    reset_token = db.scalar(
        select(PasswordResetToken).where(PasswordResetToken.token_hash == _token_digest(payload.token))
    )
    if (
        reset_token is None
        or reset_token.used_at is not None
        or _as_utc(reset_token.expires_at) <= now
    ):
        record_audit(db, request, "auth.password_reset_failed", details={"reason": "invalid_or_expired_token"})
        db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Password reset link is invalid or expired.")

    user = db.get(User, reset_token.user_id)
    if user is None or not user.is_active:
        reset_token.used_at = now
        record_audit(db, request, "auth.password_reset_failed", details={"reason": "account_unavailable"})
        db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Password reset link is invalid or expired.")

    user.password_hash = hash_password(payload.new_password)
    reset_token.used_at = now
    revoke_user_sessions(db, user.id, now)
    for other_token in db.scalars(
        select(PasswordResetToken).where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.id != reset_token.id,
            PasswordResetToken.used_at.is_(None),
        )
    ).all():
        other_token.used_at = now
    record_audit(db, request, "auth.password_reset_completed", actor=user, resource_type="user", resource_id=user.id)
    db.commit()
    return ResetRequestOut(message="Password changed. Sign in with your new password.")


# Returns the current authenticated user's profile and assigned role.
@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


# Updates the current user's contact telephone number for notification dispatch.
@router.patch("/me", response_model=UserOut)
def update_my_contact(
    payload: UserContactUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    user.phone_number = payload.phone_number
    record_audit(
        db,
        request,
        "auth.contact.update",
        actor=user,
        resource_type="user",
        resource_id=user.id,
        details={"phone_number_configured": bool(payload.phone_number)},
    )
    db.commit()
    db.refresh(user)
    return user


def _set_auth_cookies(response: Response, access_token: str) -> None:
    if not getattr(settings, "csrf_cookie_enabled", True):
        return
    is_prod = str(settings.app_env).lower() in {"prod", "production", "staging"}
    max_age = int(settings.access_token_minutes) * 60
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=access_token,
        max_age=max_age,
        httponly=True,
        secure=is_prod,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=secrets.token_urlsafe(24),
        max_age=max_age,
        httponly=False,
        secure=is_prod,
        samesite="lax",
        path="/",
    )


def _clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(key=ACCESS_COOKIE_NAME, path="/")
    response.delete_cookie(key=CSRF_COOKIE_NAME, path="/")


# Constructs a formatted dictionary response containing bearer access token and user metadata.
def _token_response(user: User, access_token: str) -> dict:
    return {
        "access_token": access_token,
        "expires_in": settings.access_token_minutes * 60,
        "user": user,
    }


# Computes a SHA-256 cryptographic digest of a reset token string for secure database storage.
def _token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# Returns a consistent confirmation string to prevent account discovery via password reset endpoints.
def _reset_request_message() -> str:
    return "If an active account matches that address, reset instructions will be sent if email delivery succeeds. If they do not arrive, contact support."


# Sends transactional password recovery email containing a secure one-time reset link.
def _send_password_reset_email(email: str, token: str) -> None:
    reset_url = f"{settings.app_public_url.rstrip('/')}/reset-password?{urlencode({'token': token})}"
    message = EmailMessage()
    message["Subject"] = "Reset your CareVoice password"
    message["From"] = settings.smtp_from_email
    message["To"] = email
    message.set_content(
        "A password reset was requested for your CareVoice account.\n\n"
        f"Use this one-time link within {settings.password_reset_minutes} minutes:\n{reset_url}\n\n"
        "If you did not request this, you can ignore this email."
    )
    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=10) as server:
            if settings.smtp_username:
                server.login(settings.smtp_username, settings.smtp_password)
            server.send_message(message)
        return
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
        server.ehlo()
        if settings.smtp_starttls:
            server.starttls()
            server.ehlo()
        if settings.smtp_username:
            server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(message)
