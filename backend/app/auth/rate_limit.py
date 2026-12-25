from collections import OrderedDict, deque
from threading import Lock
from time import monotonic

from fastapi import HTTPException, Request, status

from app.core.config import settings

_attempts: OrderedDict[str, deque[float]] = OrderedDict()
_lock = Lock()
_MAX_BUCKETS = 10_000


def _client_address(request: Request | None) -> str:
    if request is None or request.client is None:
        return "unknown"
    return request.client.host or "unknown"


# Enforces a reusable sliding-window rate limit keyed by route path, IP, and optional identity/scope.
def enforce_rate_limit(
    request: Request | None,
    identity: str,
    *,
    limit: int,
    window_seconds: int,
    message: str = "Too many requests. Please wait before trying again.",
    bucket_prefix: str | None = None,
) -> None:
    now = monotonic()
    address = _client_address(request)
    path = bucket_prefix or (request.url.path if request is not None else "global")
    safe_identity = str(identity or "anon").casefold()[:254]
    keys = (
        f"{path}:ip:{address}",
        f"{path}:identity:{safe_identity}",
    )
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


# Enforces sliding-window rate limits by IP address and user identity to prevent brute-force attacks.
def enforce_auth_rate_limit(request: Request, identity: str) -> None:
    enforce_rate_limit(
        request,
        identity,
        limit=settings.auth_rate_limit_attempts,
        window_seconds=settings.auth_rate_limit_window_seconds,
        message="Too many authentication attempts. Please wait before trying again.",
    )


# Clears all in-memory rate-limiting buckets, primarily used in test teardowns.
def reset_auth_rate_limits() -> None:
    with _lock:
        _attempts.clear()
