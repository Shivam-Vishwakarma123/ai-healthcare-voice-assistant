"""Shared persistent HTTP/2 httpx client pool, fast-model selector, and SSE token streaming helper."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, AsyncIterator

import httpx

from app.core.config import settings
from app.core.formatters import strip_chain_of_thought

logger = logging.getLogger(__name__)

_shared_client: httpx.AsyncClient | None = None
_client_lock = asyncio.Lock()
_sse_semaphore: asyncio.Semaphore | None = None


def get_sse_semaphore() -> asyncio.Semaphore:
    global _sse_semaphore
    if _sse_semaphore is None:
        _sse_semaphore = asyncio.Semaphore(max(1, int(getattr(settings, "llm_max_concurrent_streams", 4) or 4)))
    return _sse_semaphore


async def get_shared_llm_client(timeout_seconds: float | None = None) -> httpx.AsyncClient:
    """Reuses a single HTTP/2 keep-alive pool across requests (eliminates TLS handshake stalls)."""
    global _shared_client
    async with _client_lock:
        if _shared_client is None or _shared_client.is_closed:
            timeout = httpx.Timeout(timeout_seconds or float(settings.llm_timeout_seconds), connect=3.0)
            _shared_client = httpx.AsyncClient(
                http2=True,
                timeout=timeout,
                limits=httpx.Limits(max_connections=32, max_keepalive_connections=16, keepalive_expiry=60.0),
            )
        return _shared_client


async def close_shared_llm_client() -> None:
    global _shared_client
    if _shared_client is not None and not _shared_client.is_closed:
        await _shared_client.aclose()
    _shared_client = None


def resolve_chat_model(*, task: str = "interactive") -> str:
    """Routes interactive turns to AI_FAST_MODEL (e.g., gpt-oss-20b) and complex clinical synthesis to AI_MODEL."""
    primary = (settings.ai_model or settings.llm_model or "qwen2.5:1.5b").strip()
    fast = (getattr(settings, "ai_fast_model", "") or "").strip()
    if task == "interactive" and fast:
        return fast
    return primary


async def stream_openai_compatible_tokens(
    messages: list[dict[str, str]],
    *,
    model: str | None = None,
    max_tokens: int | None = None,
    temperature: float | None = None,
) -> AsyncIterator[str]:
    """Yields clean text deltas from an OpenAI-compatible/Ollama SSE endpoint, stripping any CoT <think> tags."""
    base_url = (settings.llm_base_url or "").rstrip("/")
    url = f"{base_url}/chat/completions" if base_url.endswith("/v1") else f"{base_url}/v1/chat/completions"
    headers = {"Content-Type": "application/json"}
    if settings.llm_api_key:
        headers["Authorization"] = f"Bearer {settings.llm_api_key}"

    chosen_model = model or resolve_chat_model(task="interactive")
    payload: dict[str, Any] = {
        "model": chosen_model,
        "messages": messages,
        "stream": True,
        "max_tokens": max_tokens or min(512, int(settings.llm_max_tokens)),
        "temperature": temperature if temperature is not None else float(settings.llm_temperature),
    }
    reasoning_effort = (getattr(settings, "ai_reasoning_effort", "") or "").strip().lower()
    if reasoning_effort in {"low", "medium", "high"} and "gpt-oss" in chosen_model.lower():
        payload["reasoning_effort"] = reasoning_effort

    client = await get_shared_llm_client()
    in_think = False
    async with client.stream("POST", url, headers=headers, json=payload) as resp:
        resp.raise_for_status()
        async for line in resp.aiter_lines():
            if not line or not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            token = delta.get("content") or ""
            if not token:
                continue
            # Filter out <think>...</think> blocks on the fly (never leak raw CoT!)
            if "<think>" in token.lower():
                in_think = True
                token = token.split("<think>", 1)[0]
            if in_think:
                if "</think>" in token.lower():
                    in_think = False
                    token = token.split("</think>", 1)[-1]
                else:
                    continue
            cleaned = strip_chain_of_thought(token)
            if cleaned:
                yield cleaned
