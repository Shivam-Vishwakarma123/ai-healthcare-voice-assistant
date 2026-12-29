import logging
from uuid import uuid4

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.middleware.base import BaseHTTPMiddleware

from app import models  # register ORM mappings
from app.core.config import settings
from app.core.database import get_db
from app.routes.admin_routes import router as admin_router
from app.routes.assistant_routes import router as assistant_router
from app.routes.auth_routes import router as auth_router
from app.routes.billing_routes import router as billing_router
from app.routes.clinic_routes import admin_clinic_router, escalation_router, privacy_router
from app.routes.clinical_routes import router as clinical_router
from app.routes.events_routes import router as events_router
from app.routes.notification_routes import router as notification_router
from app.routes.patient_routes import router as patient_router
from app.routes.provider_routes import router as provider_router
from app.routes.reminder_routes import patient_reminder_router, provider_reminder_router

logger = logging.getLogger(__name__)

_IS_PRODUCTION = settings.app_env.strip().lower() == "production"
_MAX_REQUEST_BODY_BYTES = 12 * 1024 * 1024  # 12 MB (allows 10 MB uploads + multipart overhead)

_SENSITIVE_PATH_PREFIXES = (
    f"{settings.api_v1_prefix}/auth",
    f"{settings.api_v1_prefix}/patients",
    f"{settings.api_v1_prefix}/records",
    f"{settings.api_v1_prefix}/billing",
    f"{settings.api_v1_prefix}/admin",
    f"{settings.api_v1_prefix}/privacy",
    f"{settings.api_v1_prefix}/assistant",
    f"{settings.api_v1_prefix}/escalations",
    f"{settings.api_v1_prefix}/notifications",
    f"{settings.api_v1_prefix}/events",
)


def _build_csp_header() -> str:
    connect_sources = ["'self'", "https://api.razorpay.com", "https://lumberjack.razorpay.com"]
    for origin in settings.cors_origins:
        if origin not in connect_sources:
            connect_sources.append(origin)
    connect_src = " ".join(connect_sources)
    return (
        "default-src 'self'; "
        "script-src 'self' https://checkout.razorpay.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data: https:; "
        "frame-src 'self' https://api.razorpay.com https://checkout.razorpay.com; "
        f"connect-src {connect_src}; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "frame-ancestors 'none'"
    )


def _apply_security_headers(headers, request: Request, request_id: str) -> None:
    headers["X-Request-ID"] = request_id
    headers["X-Content-Type-Options"] = "nosniff"
    headers["X-Frame-Options"] = "DENY"
    headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    headers["Permissions-Policy"] = "camera=(), geolocation=(), payment=(self), microphone=(self)"
    # Keep Swagger/Redoc functional outside production; apply strict CSP elsewhere.
    path = request.url.path
    if _IS_PRODUCTION or path not in {"/docs", "/redoc", "/openapi.json"}:
        headers["Content-Security-Policy"] = _build_csp_header()
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
    if _IS_PRODUCTION or request.url.scheme == "https" or forwarded_proto == "https":
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if any(path.startswith(prefix) for prefix in _SENSITIVE_PATH_PREFIXES):
        if path.startswith(f"{settings.api_v1_prefix}/events"):
            headers["Cache-Control"] = "no-cache, no-transform"
            headers["X-Accel-Buffering"] = "no"
        else:
            headers["Cache-Control"] = "no-store"
        headers["Pragma"] = "no-cache"


class SecurityHeadersAndSizeMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        incoming_id = (request.headers.get("x-request-id") or "").strip()
        request_id = incoming_id if incoming_id.isalnum() and 8 <= len(incoming_id) <= 64 else uuid4().hex
        request.state.request_id = request_id

        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > _MAX_REQUEST_BODY_BYTES:
                    resp = JSONResponse(
                        status_code=413,
                        content={"detail": "Request payload exceeds the maximum allowed size.", "request_id": request_id},
                    )
                    _apply_security_headers(resp.headers, request, request_id)
                    return resp
            except ValueError:
                resp = JSONResponse(
                    status_code=400,
                    content={"detail": "Invalid Content-Length header.", "request_id": request_id},
                )
                _apply_security_headers(resp.headers, request, request_id)
                return resp

        response = await call_next(request)
        _apply_security_headers(response.headers, request, request_id)

        if response.status_code == 403:
            logger.warning(
                "Access denied (403) request_id=%s method=%s path=%s",
                request_id,
                request.method,
                request.url.path,
            )
        return response


app = FastAPI(
    title=settings.app_name,
    description="Patient portal, voice assistant, and billing API",
    version="1.0.0",
    docs_url=None if _IS_PRODUCTION else "/docs",
    redoc_url=None if _IS_PRODUCTION else "/redoc",
    openapi_url=None if _IS_PRODUCTION else "/openapi.json",
)
app.add_middleware(SecurityHeadersAndSizeMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID"],
    expose_headers=["X-Request-ID"],
)
app.include_router(auth_router, prefix=settings.api_v1_prefix)
app.include_router(patient_router, prefix=settings.api_v1_prefix)
app.include_router(assistant_router, prefix=settings.api_v1_prefix)
app.include_router(clinical_router, prefix=settings.api_v1_prefix)
app.include_router(provider_router, prefix=settings.api_v1_prefix)
app.include_router(billing_router, prefix=settings.api_v1_prefix)
app.include_router(admin_router, prefix=settings.api_v1_prefix)
app.include_router(admin_clinic_router, prefix=settings.api_v1_prefix)
app.include_router(escalation_router, prefix=settings.api_v1_prefix)
app.include_router(privacy_router, prefix=settings.api_v1_prefix)
app.include_router(notification_router, prefix=settings.api_v1_prefix)
app.include_router(events_router, prefix=settings.api_v1_prefix)
app.include_router(patient_reminder_router, prefix=settings.api_v1_prefix)
app.include_router(provider_reminder_router, prefix=settings.api_v1_prefix)


@app.get("/", tags=["System"])
def home():
    return {"message": f"{settings.app_name} backend is running"}


@app.get(f"{settings.api_v1_prefix}/health/live", tags=["System"])
def liveness():
    return {"status": "alive", "service": "backend"}


@app.get(f"{settings.api_v1_prefix}/health", tags=["System"])
@app.get(f"{settings.api_v1_prefix}/health/ready", tags=["System"])
def readiness(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.exception("Database readiness check failed")
        return JSONResponse(status_code=503, content={"status": "unavailable", "service": "backend"})
    return {"status": "healthy", "service": "backend"}


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    request_id = getattr(request.state, "request_id", uuid4().hex)
    logger.error(
        "Unhandled application exception request_id=%s path=%s type=%s",
        request_id,
        request.url.path,
        type(exc).__name__,
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    origin = request.headers.get("origin")
    headers: dict[str, str] = {}
    if origin and origin in settings.cors_origins:
        headers["Access-Control-Allow-Origin"] = origin
        headers["Access-Control-Allow-Credentials"] = "true"
        headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type, Idempotency-Key, X-Request-ID"
        headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
    response = JSONResponse(
        status_code=500,
        content={"detail": "An unexpected server error occurred.", "request_id": request_id},
        headers=headers,
    )
    _apply_security_headers(response.headers, request, request_id)
    return response
