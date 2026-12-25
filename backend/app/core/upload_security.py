"""Magic-byte upload inspection and confined filesystem storage helpers."""

from __future__ import annotations

import os
import re
from pathlib import Path
from uuid import uuid4

# Canonical (mime_type, file_extension) derived strictly from binary magic bytes.
_DOCUMENT_SIGNATURES: tuple[tuple[str, str], ...] = (
    ("application/pdf", ".pdf"),
    ("image/png", ".png"),
    ("image/jpeg", ".jpg"),
    ("image/webp", ".webp"),
)


def detect_document_type(content: bytes) -> tuple[str, str] | None:
    """Identifies safe document format purely from magic bytes (never extension or Content-Type)."""
    if len(content) < 12:
        if content.startswith(b"%PDF-"):
            return ("application/pdf", ".pdf")
        return None
    if content.startswith(b"%PDF-"):
        return ("application/pdf", ".pdf")
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("image/png", ".png")
    if content.startswith(b"\xff\xd8\xff"):
        return ("image/jpeg", ".jpg")
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return ("image/webp", ".webp")
    return None


def is_valid_audio_magic(content: bytes) -> bool:
    """Verifies common audio container signatures (WAV, WebM/EBML, OGG, FLAC, MP3, MP4/M4A)."""
    if len(content) < 4:
        return False
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WAVE":
        return True
    if content[:4] == b"\x1a\x45\xdf\xa3":  # WebM / Matroska EBML
        return True
    if content[:4] == b"OggS":
        return True
    if content[:4] == b"fLaC":
        return True
    if content[:3] == b"ID3" or content[:2] in {b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"}:  # MP3
        return True
    if len(content) >= 12 and content[4:8] == b"ftyp":  # MP4 / M4A container
        return True
    return False


def build_confined_document_path(base_dir: str, extension: str) -> Path:
    """Generates a server-controlled UUID filename strictly inside base_dir."""
    if extension not in {ext for _, ext in _DOCUMENT_SIGNATURES}:
        raise ValueError("Unsupported file extension.")
    resolved_base = Path(base_dir).resolve()
    resolved_base.mkdir(parents=True, exist_ok=True)
    target = (resolved_base / f"{uuid4().hex}{extension}").resolve()
    if target.parent != resolved_base:
        raise ValueError("Resolved upload path escapes storage directory.")
    return target


def resolve_confined_existing_path(base_dir: str, stored_path: str) -> Path | None:
    """Verifies that an existing stored document path resolves strictly inside base_dir."""
    if not stored_path:
        return None
    try:
        resolved_base = Path(base_dir).resolve()
        candidate = Path(stored_path).resolve()
        if resolved_base not in candidate.parents:
            return None
        if not candidate.is_file():
            return None
        return candidate
    except (OSError, ValueError):
        return None


def safe_download_filename(raw_name: str, fallback: str = "download") -> str:
    """Strips path separators, quotes, and CRLF control characters for Content-Disposition."""
    base = os.path.basename(str(raw_name or ""))
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base).strip("._")
    return cleaned[:100] or fallback
