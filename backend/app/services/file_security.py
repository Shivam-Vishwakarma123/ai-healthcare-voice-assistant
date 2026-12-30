"""4-Layer File Upload Security & Polyglot Disarm (Pillow>=13.0.0 EXIF strip + pypdf active-threat rejection)."""

from __future__ import annotations

import io
import os
import re
import warnings
from dataclasses import dataclass

from fastapi import HTTPException, status

MAX_DOCUMENT_BYTES = 10 * 1024 * 1024  # 10 MB hard stream cap
MAX_IMAGE_PIXELS = 25_000_000  # Decompression-bomb cap
ALLOWED_EXTENSIONS = frozenset({".pdf", ".png", ".jpg", ".jpeg"})
_PDF_FORBIDDEN_TOKENS = (
    b"/JavaScript",
    b"/JS",
    b"/OpenAction",
    b"/AA",
    b"/Launch",
    b"/EmbeddedFile",
    b"/RichMedia",
    b"/XFA",
)
_DOUBLE_EXT_DANGER_RE = re.compile(r"\.(?:php|phtml|js|mjs|html|htm|svg|xml|exe|sh|bat|cmd|py|pl|cgi)\.", re.I)


@dataclass(frozen=True)
class DisarmedUpload:
    content: bytes
    mime_type: str
    extension: str
    sanitized: bool


def validate_upload_filename(raw_name: str | None) -> str:
    """Layer 1: strict extension allowlist blocking .svg, null bytes, traversal, and double extensions."""
    name = (raw_name or "").strip()
    if not name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Filename is required.")
    if "\x00" in name or ".." in name or "/" in name or "\\" in name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid filename supplied.")
    base = os.path.basename(name)
    if _DOUBLE_EXT_DANGER_RE.search(base):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Executable or script-like double extensions are rejected.")
    _, ext = os.path.splitext(base)
    ext_lower = ext.lower()
    if ext_lower not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Unsupported file extension. Only .pdf, .png, .jpg, and .jpeg files are allowed.",
        )
    return ext_lower


def _disarm_image(content: bytes, target_fmt: str) -> bytes:
    """Layer 3: Pillow>=13.0.0 strict decode + decompression-bomb guard + EXIF/XMP/ICC metadata strip."""
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            with Image.open(io.BytesIO(content), formats=["PNG", "JPEG"]) as img:
                img.verify()
            with Image.open(io.BytesIO(content), formats=["PNG", "JPEG"]) as img:
                clean = ImageOps.exif_transpose(img)
                # Strip all metadata (EXIF, XMP, ICC, PNG text chunks) by creating clean pixel buffer
                if target_fmt == "JPEG":
                    rgb = clean.convert("RGB")
                    out = io.BytesIO()
                    rgb.save(out, format="JPEG", quality=90, optimize=True)
                    return out.getvalue()
                rgba = clean.convert("RGBA") if clean.mode in {"RGBA", "LA", "P"} else clean.convert("RGB")
                out = io.BytesIO()
                rgba.save(out, format="PNG", optimize=True)
                return out.getvalue()
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Image dimensions exceed safe processing limits.") from exc
        except Exception as exc:
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Corrupted or invalid image file content.") from exc


def _inspect_pdf_active_threats(content: bytes) -> None:
    """Layer 4: pypdf structural check rejecting active JS/OpenAction/Launch/EmbeddedFile/XFA PDFs."""
    if not content.startswith(b"%PDF-"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid PDF signature.")
    # Fast raw scan for dangerous dictionary keys (defense-in-depth alongside pypdf AST walk)
    for token in _PDF_FORBIDDEN_TOKENS:
        if token in content:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "PDF contains active or embedded content (JavaScript, actions, or attachments) and was rejected for safety.",
            )
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(content), strict=False)
        if reader.is_encrypted:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Encrypted/password-protected PDFs cannot be safely inspected.")
        if len(reader.pages) > 50:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "PDF exceeds maximum allowed page count (50 pages).")
        root = reader.trailer.get("/Root")
        if hasattr(root, "get_object"):
            root = root.get_object()
        if isinstance(root, dict):
            for key in ("/OpenAction", "/AA", "/Names", "/AcroForm"):
                val = root.get(key)
                if key in {"/OpenAction", "/AA"} and val is not None:
                    raise HTTPException(status.HTTP_400_BAD_REQUEST, "PDF contains automatic actions and was rejected for safety.")
                if key == "/Names" and val is not None:
                    names_obj = val.get_object() if hasattr(val, "get_object") else val
                    if isinstance(names_obj, dict) and any(k in names_obj for k in ("/JavaScript", "/EmbeddedFiles")):
                        raise HTTPException(status.HTTP_400_BAD_REQUEST, "PDF contains embedded files or scripts and was rejected.")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "PDF structure could not be safely validated.") from exc


def disarm_uploaded_document(raw_filename: str | None, content: bytes) -> DisarmedUpload:
    """Runs all 4 upload disarm layers and returns sanitized bytes ready for UUID-confined storage."""
    ext = validate_upload_filename(raw_filename)
    if not content:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Uploaded file is empty.")
    if len(content) > MAX_DOCUMENT_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "File size exceeds maximum allowed limit (10 MB).")

    if content.startswith(b"%PDF-"):
        if ext != ".pdf":
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "File extension does not match PDF content.")
        _inspect_pdf_active_threats(content)
        return DisarmedUpload(content=content, mime_type="application/pdf", extension=".pdf", sanitized=True)

    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        if ext != ".png":
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "File extension does not match PNG content.")
        clean_bytes = _disarm_image(content, "PNG")
        return DisarmedUpload(content=clean_bytes, mime_type="image/png", extension=".png", sanitized=True)

    if content.startswith(b"\xff\xd8\xff"):
        if ext not in {".jpg", ".jpeg"}:
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "File extension does not match JPEG content.")
        clean_bytes = _disarm_image(content, "JPEG")
        return DisarmedUpload(content=clean_bytes, mime_type="image/jpeg", extension=".jpg", sanitized=True)

    raise HTTPException(
        status.HTTP_400_BAD_REQUEST,
        "Unsupported or invalid file content. Only valid PDF, PNG, and JPEG files are allowed.",
    )
