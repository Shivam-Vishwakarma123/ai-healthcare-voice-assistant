from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.auth.security import get_current_user
from app.models.user import User
from app.services.live_events import (
    format_sse_frame,
    subscribe_user_events,
    unsubscribe_user_events,
)

router = APIRouter(prefix="/events", tags=["Live Events"])

_HEARTBEAT_SECONDS = 25.0


# Authenticated Server-Sent Events (SSE) stream emitting lightweight non-PHI signal events.
# Uses Bearer Authorization header (never URL query tokens) and zero Redis/Celery overhead.
@router.get("/stream")
async def stream_live_events(
    request: Request,
    user: User = Depends(get_current_user),
):
    user_id = user.id

    async def event_generator():
        entry = subscribe_user_events(user_id)
        _, queue = entry
        try:
            yield format_sse_frame(
                "connected",
                {"status": "ok", "ts": datetime.now(timezone.utc).isoformat()},
            )
            while True:
                if await request.is_disconnected():
                    break
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=_HEARTBEAT_SECONDS)
                    yield format_sse_frame(payload.get("event", "message"), payload)
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            unsubscribe_user_events(user_id, entry)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
