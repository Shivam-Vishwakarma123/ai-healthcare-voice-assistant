"""Canonical text & display formatters shared across routes, services, PDFs, emails, and SMS."""

from __future__ import annotations

import re

_DOCTOR_PREFIX_RE = re.compile(r"^(?:(?:dr|डॉ)(?:\.\s*|\s+))+", re.IGNORECASE)


def strip_doctor_prefix(name: str | None) -> str:
    clean = re.sub(r"\s+", " ", str(name or "")).strip()
    if not clean:
        return ""
    return _DOCTOR_PREFIX_RE.sub("", clean).strip()


def format_doctor_name(name: str | None, *, hi: bool = False) -> str:
    """Formats a clinician name with exactly ONE 'Dr. ' (or 'डॉ. ') prefix — never 'Dr. Dr.'."""
    bare = strip_doctor_prefix(name)
    if not bare:
        return "चिकित्सक" if hi else "Clinician"
    return f"डॉ. {bare}" if hi else f"Dr. {bare}"


def strip_chain_of_thought(text: str) -> str:
    """Defensively strips any leaked <think>...</think> or reasoning blocks before returning to users."""
    if not text:
        return ""
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<reasoning>.*?</reasoning>", "", cleaned, flags=re.DOTALL | re.IGNORECASE)
    return cleaned.strip()


def wrap_untrusted_content(label: str, text: str) -> str:
    """OWASP LLM01:2026 delimiter framing for untrusted PDFs, FAQs, RAG chunks, and transcripts."""
    safe_label = re.sub(r"[^a-zA-Z0-9_-]", "_", label)[:40] or "content"
    cleaned = str(text or "").replace(f"</untrusted_{safe_label}>", "[REMOVED_TAG]")
    return f"<untrusted_{safe_label}>\n{cleaned}\n</untrusted_{safe_label}>"
