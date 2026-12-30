"""OWASP Top 10:2025 response security headers, SSE-safe GZip wrapper, and SSRF protection."""

from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlsplit

from fastapi import Request
from starlette.middleware.gzip import GZipMiddleware

from app.core.config import settings

_IS_PRODUCTION = settings.app_env.strip().lower() == "production"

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


def _extract_origin(raw_url: str | None) -> str | None:
    value = (raw_url or "").strip()
    if not value:
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return None


def build_csp_header() -> str:
    connect_sources = ["'self'", "https://api.razorpay.com", "https://checkout.razorpay.com", "https://lumberjack.razorpay.com"]
    for origin in settings.cors_origins:
        if origin not in connect_sources:
            connect_sources.append(origin)
    for extra in (
        getattr(settings, "api_public_url", ""),
        getattr(settings, "render_external_url", ""),
        os.getenv("VITE_API_BASE_URL", ""),
        os.getenv("RENDER_EXTERNAL_URL", ""),
    ):
        origin = _extract_origin(extra)
        if origin and origin not in connect_sources:
            connect_sources.append(origin)
    if not _IS_PRODUCTION:
        connect_sources.extend(["ws://localhost:*", "ws://127.0.0.1:*", "http://localhost:*", "http://127.0.0.1:*"])
    connect_src = " ".join(dict.fromkeys(connect_sources))
    return (
        "default-src 'self'; "
        "script-src 'self' https://checkout.razorpay.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "img-src 'self' data: blob: https:; "
        "frame-src 'self' https://api.razorpay.com https://checkout.razorpay.com; "
        f"connect-src {connect_src}; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none'"
    )


def apply_security_headers(headers, request: Request, request_id: str) -> None:
    headers["X-Request-ID"] = request_id
    headers["X-Content-Type-Options"] = "nosniff"
    headers["X-Frame-Options"] = "DENY"
    headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    # Preserves CareVoice voice microphone, nearest-hospital GPS, and Razorpay Checkout!
    headers["Permissions-Policy"] = 'camera=(), microphone=(self), geolocation=(self), payment=(self "https://checkout.razorpay.com")'
    path = request.url.path
    if _IS_PRODUCTION or path not in {"/docs", "/redoc", "/openapi.json"}:
        headers["Content-Security-Policy"] = build_csp_header()
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
    if _IS_PRODUCTION or request.url.scheme == "https" or forwarded_proto == "https":
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if any(path.startswith(prefix) for prefix in _SENSITIVE_PATH_PREFIXES):
        if path.startswith(f"{settings.api_v1_prefix}/events") or path.endswith("/stream"):
            headers["Cache-Control"] = "no-cache, no-transform"
            headers["X-Accel-Buffering"] = "no"
        else:
            headers["Cache-Control"] = "no-store"
        headers["Pragma"] = "no-cache"


class SSESafeGZipMiddleware:
    """Applies GZip compression (>=500B) while strictly skipping SSE event-stream responses."""

    def __init__(self, app, minimum_size: int = 500):
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path") or "")
        headers = dict(scope.get("headers") or [])
        accept = (headers.get(b"accept") or b"").decode("latin-1").lower()
        if path.endswith("/stream") or "/events/" in path or "text/event-stream" in accept:
            await self.app(scope, receive, send)
            return
        await self.gzip(scope, receive, send)


def is_safe_outbound_url(url: str, *, allow_local_in_dev: bool = False) -> bool:
    """SSRF defense (OWASP A01:2025 / API7:2023): rejects loopback, link-local, and RFC1918 targets."""
    try:
        parsed = urlsplit((url or "").strip())
    except ValueError:
        return False
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        return False
    if parsed.username or parsed.password:
        return False
    host = parsed.hostname.strip().lower()
    if allow_local_in_dev and not _IS_PRODUCTION and host in {"localhost", "127.0.0.1", "ollama", "valkey"}:
        return True
    if host in {"localhost", "metadata.google.internal"} or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast)
    except ValueError:
        # Resolve DNS carefully and verify no resolved IP is private/link-local
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
            for info in infos:
                addr = info[4][0]
                ip = ipaddress.ip_address(addr)
                if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                    return False
            return bool(infos)
        except OSError:
            return False
