from __future__ import annotations

import asyncio
import json
import threading
from datetime import datetime, timezone
from typing import Any

_lock = threading.Lock()
_subscribers: dict[int, set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]]] = {}
_MAX_QUEUE_SIZE = 64


def subscribe_user_events(user_id: int) -> tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]:
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=_MAX_QUEUE_SIZE)
    entry = (loop, queue)
    with _lock:
        _subscribers.setdefault(int(user_id), set()).add(entry)
    return entry


def unsubscribe_user_events(user_id: int, entry: tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]) -> None:
    with _lock:
        bucket = _subscribers.get(int(user_id))
        if not bucket:
            return
        bucket.discard(entry)
        if not bucket:
            _subscribers.pop(int(user_id), None)


def _enqueue_safely(queue: asyncio.Queue[dict[str, Any]], payload: dict[str, Any]) -> None:
    if queue.full():
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
    try:
        queue.put_nowait(payload)
    except asyncio.QueueFull:
        pass


def publish_user_event(user_id: int | None, event_type: str, data: dict[str, Any] | None = None) -> int:
    """Publishes a lightweight NON-PHI real-time signal event to active SSE connections for a user.

    Safe to call from synchronous FastAPI/SQLAlchemy endpoints as well as async contexts.
    Zero Redis/Celery dependencies.
    """
    if user_id is None:
        return 0
    payload: dict[str, Any] = {
        "event": str(event_type)[:64],
        "ts": datetime.now(timezone.utc).isoformat(),
    }
    if data:
        # Keep payloads strictly non-PHI metadata only (ids, event codes, statuses).
        payload["data"] = data

    with _lock:
        targets = list(_subscribers.get(int(user_id), ()))
    if not targets:
        return 0

    delivered = 0
    for loop, queue in targets:
        if loop.is_closed():
            unsubscribe_user_events(int(user_id), (loop, queue))
            continue
        try:
            loop.call_soon_threadsafe(_enqueue_safely, queue, payload)
            delivered += 1
        except RuntimeError:
            unsubscribe_user_events(int(user_id), (loop, queue))
    return delivered


def format_sse_frame(event_type: str, payload: dict[str, Any]) -> str:
    safe_event = "".join(ch for ch in str(event_type) if ch.isalnum() or ch in {"_", "-", "."}) or "message"
    return f"event: {safe_event}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n"
