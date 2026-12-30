import hashlib
import hmac
import logging
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from threading import Lock
from uuid import uuid4

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.providers import Doctor
from app.models.security import AuthSession
from app.models.user import User

logger = logging.getLogger(__name__)

ALGORITHM = "HS256"
ROLE_NAMES = {"patient", "doctor", "hospital_staff", "hospital_admin", "platform_admin"}
password_hash = PasswordHash.recommended()
dummy_password_hash = password_hash.hash("not-a-real-user-password")
ACCESS_COOKIE_NAME = "cv_access_token"
CSRF_COOKIE_NAME = "cv_csrf"
_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)

# Lightweight in-memory session context binding (IP + User-Agent digest) keyed by jti.
# Avoids unmigrated DB column drift while detecting anomalous session replay across networks.
_session_fingerprints: OrderedDict[str, str] = OrderedDict()
_fingerprint_lock = Lock()
_MAX_SESSION_FINGERPRINTS = 20_000


def _compute_client_fingerprint(request: Request | None) -> str | None:
    if request is None:
        return None
    ip = request.client.host if request.client else ""
    ua = (request.headers.get("user-agent") or "")[:512]
    if not ip and not ua:
        return None
    key = settings.jwt_secret_key.encode("utf-8")
    return hmac.new(key, f"{ip}|{ua}".encode("utf-8"), hashlib.sha256).hexdigest()


def _store_session_fingerprint(session_id: str, request: Request | None) -> None:
    fp = _compute_client_fingerprint(request)
    if not fp:
        return
    with _fingerprint_lock:
        _session_fingerprints[session_id] = fp
        _session_fingerprints.move_to_end(session_id)
        while len(_session_fingerprints) > _MAX_SESSION_FINGERPRINTS:
            _session_fingerprints.popitem(last=False)


def _check_session_fingerprint(session_id: str, request: Request | None) -> None:
    fp = _compute_client_fingerprint(request)
    if not fp:
        return
    with _fingerprint_lock:
        stored = _session_fingerprints.get(session_id)
    if stored and not hmac.compare_digest(stored, fp):
        logger.warning("Session client fingerprint mismatch detected for session_id=%s", session_id[:8])


def _drop_session_fingerprint(session_id: str) -> None:
    with _fingerprint_lock:
        _session_fingerprints.pop(session_id, None)


# Derives a concise, non-identifying browser/OS label from the User-Agent header.
def summarize_user_agent(user_agent: str | None) -> str | None:
    raw = (user_agent or "").strip()
    if not raw:
        return None
    lower = raw.lower()
    if "edg/" in lower or "edge/" in lower:
        browser = "Edge"
    elif "opr/" in lower or "opera" in lower:
        browser = "Opera"
    elif "firefox/" in lower:
        browser = "Firefox"
    elif "chrome/" in lower and "chromium" not in lower:
        browser = "Chrome"
    elif "chromium" in lower:
        browser = "Chromium"
    elif "safari/" in lower:
        browser = "Safari"
    elif "playwright" in lower:
        browser = "Playwright Browser"
    elif "httpx" in lower or "python-requests" in lower or "curl" in lower or "testclient" in lower:
        browser = "API Client"
    else:
        browser = "Web Browser"

    if "iphone" in lower or "ipad" in lower or "ios" in lower:
        os_name = "iOS"
    elif "android" in lower:
        os_name = "Android"
    elif "windows" in lower:
        os_name = "Windows"
    elif "mac os x" in lower or "macintosh" in lower:
        os_name = "macOS"
    elif "cros" in lower:
        os_name = "ChromeOS"
    elif "linux" in lower:
        os_name = "Linux"
    else:
        os_name = None
    return (f"{browser} on {os_name}" if os_name else browser)[:160]


# Returns a SHA-256 hex digest of the client IP address so raw IPs are never stored on passkeys.
def hash_client_ip(request: Request | None) -> str | None:
    if request is None or not request.client or not request.client.host:
        return None
    return hashlib.sha256(request.client.host.encode("utf-8")).hexdigest()


# Hashes a plaintext password securely using the recommended Argon2 algorithm.
def hash_password(password: str) -> str:
    return password_hash.hash(password)


# Verifies that a plaintext password matches an existing secure hash.
def verify_password(password: str, hashed: str) -> bool:
    try:
        return password_hash.verify(password, hashed)
    except (ValueError, TypeError):
        return False


# Encodes a signed JWT bearer token containing user identity and session claims.
def create_access_token(user_id: int, role: str, session_id: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "role": role,
        "jti": session_id,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.access_token_minutes)).timestamp()),
        "type": "access",
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=ALGORITHM)


# Creates a persistent database authentication session and returns its signed JWT.
def issue_access_token(db: Session, user: User, request: Request | None = None) -> str:
    now = datetime.now(timezone.utc)
    ua_summary = summarize_user_agent(request.headers.get("user-agent")) if request is not None else None
    session = AuthSession(
        id=str(uuid4()),
        user_id=user.id,
        expires_at=now + timedelta(minutes=settings.access_token_minutes),
        user_agent_summary=ua_summary,
    )
    db.add(session)
    db.flush()
    _store_session_fingerprint(session.id, request)
    return create_access_token(user.id, user.role, session.id)


# Revokes all active database authentication sessions for the specified user.
def revoke_user_sessions(db: Session, user_id: int, now: datetime | None = None) -> None:
    revoked_at = now or datetime.now(timezone.utc)
    sessions = db.scalars(
        select(AuthSession).where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
    ).all()
    for session in sessions:
        session.revoked_at = revoked_at
        _drop_session_fingerprint(session.id)


# Validates bearer header (preferred) or HttpOnly cookie + Double-Submit CSRF token.
def get_current_user(
    request: Request,
    token: str | None = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired access token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    using_cookie = False
    if not token:
        cookie_tok = request.cookies.get(ACCESS_COOKIE_NAME)
        if cookie_tok:
            token = cookie_tok
            using_cookie = True
    if not token:
        raise unauthorized
    if using_cookie and settings.csrf_cookie_enabled and request.method.upper() in _UNSAFE_METHODS:
        csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME) or ""
        csrf_header = request.headers.get("x-csrf-token") or ""
        if not csrf_cookie or not csrf_header or not hmac.compare_digest(csrf_cookie, csrf_header):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="CSRF verification failed. Refresh the page and retry.",
            )
    try:
        header = jwt.get_unverified_header(token)
        if not isinstance(header, dict) or header.get("alg") != ALGORITHM:
            raise unauthorized
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[ALGORITHM],
            options={"require_exp": True, "require_iat": True, "require_sub": True},
        )
        user_id = int(payload.get("sub", ""))
        session_id = str(payload.get("jti", ""))
        if payload.get("type") != "access" or not session_id or len(session_id) > 64:
            raise unauthorized
        # Reject tokens whose iat is significantly in the future (clock skew tolerance 60s)
        iat_val = int(payload.get("iat"))
        if iat_val > int(datetime.now(timezone.utc).timestamp()) + 60:
            raise unauthorized
    except (JWTError, ValueError, TypeError):
        raise unauthorized

    auth_session = db.get(AuthSession, session_id)
    now = datetime.now(timezone.utc)
    if (
        auth_session is None
        or auth_session.user_id != user_id
        or auth_session.revoked_at is not None
        or _as_utc(auth_session.expires_at) <= now
    ):
        raise unauthorized

    _check_session_fingerprint(session_id, request)

    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise unauthorized
    if payload.get("role") != user.role:
        raise unauthorized
    if user.role not in ROLE_NAMES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account has no valid application role.")
    if user.role in {"doctor", "hospital_staff", "hospital_admin"} and user.hospital_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account is not assigned to a hospital.")
    if user.role == "doctor":
        doctor = db.get(Doctor, user.doctor_id) if user.doctor_id is not None else None
        if doctor is None or doctor.hospital_id != user.hospital_id or not doctor.is_active:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "This doctor account is not linked to a clinician profile.")

    request.state.auth_session_id = session_id
    return user


# Returns a FastAPI dependency that enforces role-based access control for endpoints.
def require_roles(*roles: str):
    invalid = set(roles) - ROLE_NAMES
    if invalid:
        raise ValueError(f"Unknown role(s): {', '.join(sorted(invalid))}")

    def dependency(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account is not permitted to perform this action.")
        return user

    return dependency


# Normalizes any datetime object into an explicit UTC timezone representation.
def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


_as_utc = as_utc
