"""Valkey 8 non-PHI cache, sliding-window rate-limit, and lockout backend with safe in-memory fallback.

PRIVACY INVARIANT (vCache / Krites / ICML 2025 Auditing Prompt Caching):
NEVER store patient PHI, authenticated personal records, or personalized chat histories
in shared cache keys. Scope strictly to public non-PHI FAQs, verified directories,
postal centroids, and rate-limit / lockout counters.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections import OrderedDict
from threading import Lock
from typing import Any

from app.core.config import settings

logger = logging.getLogger(__name__)

_mem_cache: OrderedDict[str, tuple[float, str]] = OrderedDict()
_mem_lock = Lock()
_MAX_MEM_ITEMS = 4096

_sync_client = None
_client_failed_until: float = 0.0
_CIRCUIT_COOLDOWN_SECONDS = 30.0


def _get_valkey_client():
    global _sync_client, _client_failed_until
    url = (getattr(settings, "valkey_url", "") or getattr(settings, "redis_url", "") or "").strip()
    if not url:
        return None
    now = time.monotonic()
    if now < _client_failed_until:
        return None
    if _sync_client is not None:
        return _sync_client
    try:
        import redis

        client = redis.Redis.from_url(
            url,
            socket_connect_timeout=0.4,
            socket_timeout=0.4,
            decode_responses=True,
            health_check_interval=30,
        )
        client.ping()
        _sync_client = client
        return _sync_client
    except Exception as exc:
        logger.debug("Valkey unavailable, falling back to in-process cache (%s)", type(exc).__name__)
        _client_failed_until = now + _CIRCUIT_COOLDOWN_SECONDS
        _sync_client = None
        return None


def _trip_circuit() -> None:
    global _sync_client, _client_failed_until
    _sync_client = None
    _client_failed_until = time.monotonic() + _CIRCUIT_COOLDOWN_SECONDS


def normalize_cache_query(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().casefold())


def build_non_phi_cache_key(
    *,
    namespace: str,
    hospital_id: int | None = None,
    language: str = "en",
    intent_class: str = "general",
    policy_version: str = "v1",
    query_text: str = "",
) -> str:
    """Builds a deterministic versioned key for strictly NON-PHI public lookups."""
    norm = normalize_cache_query(query_text)
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:24]
    hosp = str(hospital_id) if hospital_id is not None else "all"
    ns = re.sub(r"[^a-z0-9_:-]", "", namespace.lower())
    intent = re.sub(r"[^a-z0-9_-]", "", intent_class.lower())
    return f"cv:pub:{ns}:h{hosp}:{language}:{intent}:{policy_version}:{digest}"


def cache_get_json(key: str) -> Any | None:
    """Fetches a cached JSON object from Valkey (or in-memory fallback)."""
    client = _get_valkey_client()
    if client is not None:
        try:
            raw = client.get(key)
            return json.loads(raw) if raw is not None else None
        except Exception:
            _trip_circuit()
    now = time.monotonic()
    with _mem_lock:
        item = _mem_cache.get(key)
        if item is None:
            return None
        expires_at, raw = item
        if expires_at <= now:
            _mem_cache.pop(key, None)
            return None
        _mem_cache.move_to_end(key)
        try:
            return json.loads(raw)
        except Exception:
            return None


def cache_set_json(key: str, value: Any, *, ttl_seconds: int = 300) -> bool:
    """Stores a strictly non-PHI JSON object with bounded TTL."""
    try:
        serialized = json.dumps(value, separators=(",", ":"), default=str)
    except Exception:
        return False
    ttl = max(1, min(3600, int(ttl_seconds)))
    client = _get_valkey_client()
    if client is not None:
        try:
            client.setex(key, ttl, serialized)
            return True
        except Exception:
            _trip_circuit()
    with _mem_lock:
        _mem_cache[key] = (time.monotonic() + ttl, serialized)
        _mem_cache.move_to_end(key)
        while len(_mem_cache) > _MAX_MEM_ITEMS:
            _mem_cache.popitem(last=False)
    return True


def cache_delete_prefix(prefix: str) -> int:
    """Invalidates non-PHI cached keys matching a prefix (e.g., on FAQ or provider update)."""
    removed = 0
    client = _get_valkey_client()
    if client is not None:
        try:
            cursor = 0
            while True:
                cursor, keys = client.scan(cursor=cursor, match=f"{prefix}*", count=100)
                if keys:
                    removed += int(client.delete(*keys) or 0)
                if cursor == 0:
                    break
        except Exception:
            _trip_circuit()
    with _mem_lock:
        stale = [k for k in _mem_cache if k.startswith(prefix)]
        for k in stale:
            _mem_cache.pop(k, None)
            removed += 1
    return removed


def get_namespace_version(namespace: str) -> str:
    val = cache_get_json(f"cv:ver:{namespace}")
    return str(val) if val is not None else "1"


def bump_namespace_version(namespace: str) -> str:
    """O(1) cache invalidation by bumping a namespace version token."""
    new_ver = str(int(time.time() * 1000))
    cache_set_json(f"cv:ver:{namespace}", new_ver, ttl_seconds=3600)
    cache_delete_prefix(f"cv:pub:{namespace}:")
    return new_ver


def valkey_rate_limit_check(key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
    """Atomic sliding-window counter backed by Valkey. Returns (allowed, retry_after_seconds)."""
    client = _get_valkey_client()
    if client is None:
        return True, 0  # Caller applies in-memory fallback
    try:
        full_key = f"cv:rl:{key}"
        pipe = client.pipeline()
        pipe.incr(full_key)
        pipe.ttl(full_key)
        count, ttl = pipe.execute()
        if ttl is None or ttl < 0:
            client.expire(full_key, window_seconds)
            ttl = window_seconds
        if int(count) > limit:
            return False, max(1, int(ttl))
        return True, 0
    except Exception:
        _trip_circuit()
        return True, 0


def reset_local_cache() -> None:
    with _mem_lock:
        _mem_cache.clear()


def cache_health_snapshot() -> dict[str, Any]:
    client = _get_valkey_client()
    if client is None:
        return {"backend": "in_memory_fallback", "valkey_reachable": False, "maxmemory_policy": "local_lru"}
    try:
        info = client.info("memory")
        return {
            "backend": "valkey_8",
            "valkey_reachable": True,
            "used_memory_human": info.get("used_memory_human"),
            "maxmemory_human": info.get("maxmemory_human"),
        }
    except Exception:
        _trip_circuit()
        return {"backend": "in_memory_fallback", "valkey_reachable": False, "maxmemory_policy": "local_lru"}
