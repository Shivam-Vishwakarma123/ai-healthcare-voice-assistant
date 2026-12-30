"""Valkey-backed sliding-window rate limiting & progressive account brute-force lockout."""

from __future__ import annotations

from collections import OrderedDict, deque
from threading import Lock
from time import monotonic

from fastapi import HTTPException, Request, status

from app.core.cache import cache_delete_prefix, cache_get_json, cache_set_json, valkey_rate_limit_check
from app.core.config import settings

_attempts: OrderedDict[str, deque[float]] = OrderedDict()
_failed_logins: dict[str, tuple[int, float]] = {}
_lock = Lock()
_MAX_BUCKETS = 10_000


def _client_address(request: Request | None) -> str:
    if request is None or request.client is None:
        return "unknown"
    return request.client.host or "unknown"


# Enforces a reusable sliding-window rate limit backed by Valkey 8 (with bounded in-memory fallback).
def enforce_rate_limit(
    request: Request | None,
    identity: str,
    *,
    limit: int,
    window_seconds: int,
    message: str = "Too many requests. Please wait before trying again.",
    bucket_prefix: str | None = None,
) -> None:
    address = _client_address(request)
    path = bucket_prefix or (request.url.path if request is not None else "global")
    safe_identity = str(identity or "anon").casefold()[:254]
    keys = (
        f"{path}:ip:{address}",
        f"{path}:identity:{safe_identity}",
    )

    # First check atomic Valkey 8 counter when available
    for key in keys:
        allowed, retry_after = valkey_rate_limit_check(key, limit=limit, window_seconds=window_seconds)
        if not allowed:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                message,
                headers={"Retry-After": str(retry_after)},
            )

    # In-process fallback (guarantees enforcement during isolated tests / Valkey outage)
    now = monotonic()
    with _lock:
        attempt_windows = [_attempts.setdefault(key, deque()) for key in keys]
        for attempts in attempt_windows:
            while attempts and now - attempts[0] >= window_seconds:
                attempts.popleft()
        blocked = [attempts for attempts in attempt_windows if len(attempts) >= limit]
        if blocked:
            retry_after = max(max(1, int(window_seconds - (now - attempts[0]))) for attempts in blocked)
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                message,
                headers={"Retry-After": str(retry_after)},
            )
        for attempts in attempt_windows:
            attempts.append(now)
        for key in keys:
            _attempts.move_to_end(key)
        while len(_attempts) > _MAX_BUCKETS:
            _attempts.popitem(last=False)


def check_account_lockout(identifier: str) -> None:
    """Progressive brute-force lockout without revealing whether the account exists."""
    key = f"cv:lockout:{(identifier or '').strip().casefold()[:128]}"
    state = cache_get_json(key)
    if isinstance(state, dict) and state.get("locked"):
        raise HTTPException(
            status.HTTP_423_LOCKED,
            "Account temporarily locked due to repeated failed sign-in attempts. Please wait and try again.",
            headers={"Retry-After": str(int(settings.auth_lockout_seconds))},
        )
    with _lock:
        entry = _failed_logins.get(key)
        if entry and entry[0] >= settings.auth_lockout_threshold and monotonic() < entry[1]:
            retry = max(1, int(entry[1] - monotonic()))
            raise HTTPException(
                status.HTTP_423_LOCKED,
                "Account temporarily locked due to repeated failed sign-in attempts. Please wait and try again.",
                headers={"Retry-After": str(retry)},
            )


def record_failed_login(identifier: str) -> bool:
    """Increments failed-login counter; returns True when progressive lockout triggers."""
    key = f"cv:lockout:{(identifier or '').strip().casefold()[:128]}"
    threshold = max(3, int(settings.auth_lockout_threshold))
    lock_secs = max(60, int(settings.auth_lockout_seconds))
    now = monotonic()
    with _lock:
        prev_count, prev_until = _failed_logins.get(key, (0, 0.0))
        if prev_until and now >= prev_until:
            prev_count = 0
        count = prev_count + 1
        locked = count >= threshold
        _failed_logins[key] = (count, now + lock_secs if locked else now + 900)
    if locked:
        cache_set_json(key, {"locked": True, "count": count}, ttl_seconds=lock_secs)
    return locked


def clear_failed_logins(identifier: str) -> None:
    key = f"cv:lockout:{(identifier or '').strip().casefold()[:128]}"
    with _lock:
        _failed_logins.pop(key, None)
    cache_delete_prefix(key)


# Enforces sliding-window rate limits by IP address and user identity to prevent brute-force attacks.
def enforce_auth_rate_limit(request: Request, identity: str) -> None:
    enforce_rate_limit(
        request,
        identity,
        limit=settings.auth_rate_limit_attempts,
        window_seconds=settings.auth_rate_limit_window_seconds,
        message="Too many authentication attempts. Please wait before trying again.",
    )


# Clears all in-memory & Valkey rate-limiting buckets and lockout state, primarily used in test teardowns.
def reset_auth_rate_limits() -> None:
    with _lock:
        _attempts.clear()
        _failed_logins.clear()
    cache_delete_prefix("cv:lockout:")
    cache_delete_prefix("cv:rl:")
