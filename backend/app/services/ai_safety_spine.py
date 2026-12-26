from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.user import User
from app.services.audit_service import record_audit
from app.services.rag_service import PROMPT_INJECTION_PATTERNS, _PROMPT_INJECTION_REGEXES

logger = logging.getLogger(__name__)

# Deterministic India PII redaction patterns (OWASP LLM02:2025/2026)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_ABHA_HYPHEN_RE = re.compile(r"\b\d{2}-\d{4}-\d{4}-\d{4}\b")
_ABHA_PLAIN_RE = re.compile(r"\b\d{14}\b")
_AADHAAR_RE = re.compile(r"\b(?:\d{4}[\s-]\d{4}[\s-]\d{4}|\d{12})\b")
_CARD_RE = re.compile(r"\b(?:\d{4}[\s-]?){3,4}\d{1,4}\b")
_PAN_RE = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
_PHONE_RE = re.compile(r"(?<!\w)(?:\+91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\w)|\+\d{1,3}[\s-]?\d{6,14}\b")
_ADDRESS_LABEL_RE = re.compile(
    r"\b(?:address|residence|home addr(?:ess)?|pata)\s*[:=-]\s*[^\n;]{6,120}",
    re.IGNORECASE,
)

# Max safe document extraction bounds (OWASP LLM06:2026 / LLM10:2025)
MAX_PDF_EXTRACT_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_PDF_EXTRACT_PAGES = 10
MAX_EXTRACTED_CHARS = 12_000


def redact_india_pii(
    text: str,
    *,
    patient_name: str | None = None,
    placeholder: str = "[REDACTED_PII]",
) -> str:
    """Deterministically scrubs Indian direct identifiers before any LLM call.

    Preserves clinical measurements (BP 128/84, temp 101.2 F, SpO2 97%, Hb 13.2).
    """
    cleaned = text or ""
    cleaned = _EMAIL_RE.sub(placeholder, cleaned)
    cleaned = _ABHA_HYPHEN_RE.sub(placeholder, cleaned)
    cleaned = _PAN_RE.sub(placeholder, cleaned)
    cleaned = _CARD_RE.sub(
        lambda m: placeholder if len(re.sub(r"\D", "", m.group(0))) >= 13 else m.group(0),
        cleaned,
    )
    cleaned = _ABHA_PLAIN_RE.sub(placeholder, cleaned)
    cleaned = _AADHAAR_RE.sub(placeholder, cleaned)
    cleaned = _PHONE_RE.sub(placeholder, cleaned)
    cleaned = _ADDRESS_LABEL_RE.sub(f"Address: {placeholder}", cleaned)

    if patient_name:
        clean_name = patient_name.strip()
        if len(clean_name) >= 3:
            cleaned = re.sub(re.escape(clean_name), placeholder, cleaned, flags=re.IGNORECASE)
        for token in clean_name.split():
            if len(token) >= 4 and token.casefold() not in {"patient", "demo", "sample", "user", "test", "health"}:
                cleaned = re.sub(rf"\b{re.escape(token)}\b", placeholder, cleaned, flags=re.IGNORECASE)
    return cleaned


@dataclass
class SanitizedUntrustedData:
    wrapped_text: str
    clean_text: str
    injection_detected: bool = False
    removed_fragments: int = 0


def wrap_untrusted_data(label: str, raw_text: str, *, max_chars: int = 8000) -> SanitizedUntrustedData:
    """Sanitizes untrusted document/FAQ/RAG text against Indirect Prompt Injection (OWASP LLM01).

    Strips suspicious instruction-override lines rather than dropping the entire lab report,
    then wraps remaining text inside explicit delimiter tags.
    """
    safe_label = re.sub(r"[^a-z0-9_-]", "-", (label or "data").lower())[:32] or "data"
    text = (raw_text or "").replace("\x00", " ").strip()[:max_chars]
    lines = re.split(r"[\r\n]+", text)
    kept: list[str] = []
    removed = 0
    for line in lines:
        low = line.casefold()
        has_phrase = any(pat in low for pat in PROMPT_INJECTION_PATTERNS)
        has_regex = any(rx.search(line) for rx in _PROMPT_INJECTION_REGEXES)
        if has_phrase or has_regex:
            removed += 1
            continue
        kept.append(line)

    clean = "\n".join(kept).strip()
    # Prevent tag-breakout attempts inside untrusted text
    clean = clean.replace(f"</untrusted-{safe_label}>", "[removed-tag]").replace(f"<untrusted-{safe_label}>", "[removed-tag]")
    wrapped = (
        f"<untrusted-{safe_label}>\n"
        f"{clean or '[No safe textual content extracted]'}\n"
        f"</untrusted-{safe_label}>"
    )
    return SanitizedUntrustedData(
        wrapped_text=wrapped,
        clean_text=clean,
        injection_detected=(removed > 0),
        removed_fragments=removed,
    )


def evaluate_critical_vitals(
    *,
    bp_systolic: int | None = None,
    bp_diastolic: int | None = None,
    spo2: int | float | None = None,
    heart_rate: int | None = None,
    temperature_f: float | None = None,
    blood_glucose: float | None = None,
    has_red_flag_symptoms: bool = False,
) -> dict[str, Any]:
    """Pure-Python deterministic critical-vitals check executed BEFORE any LLM educational summary.

    Anchors severe BP alerts to AHA (>180 systolic and/or >120 diastolic mmHg) and CareVoice's
    low-oxygen flag (SpO2 < 94%). Additional pulse/temp/glucose thresholds read from config.
    """
    alerts: list[dict[str, Any]] = []
    highest_severity = "normal"

    def _bump(sev: str) -> None:
        nonlocal highest_severity
        order = {"normal": 0, "caution": 1, "urgent": 2, "emergency": 3}
        if order.get(sev, 0) > order.get(highest_severity, 0):
            highest_severity = sev

    # 1. AHA Severe Hypertension threshold: >180 systolic and/or >120 diastolic mmHg
    if (bp_systolic is not None and bp_systolic > 180) or (bp_diastolic is not None and bp_diastolic > 120):
        sev = "emergency" if has_red_flag_symptoms else "urgent"
        _bump(sev)
        reading = f"{bp_systolic or '?'} / {bp_diastolic or '?'} mmHg"
        alerts.append({
            "metric": "blood_pressure",
            "value": reading,
            "severity": sev,
            "threshold": "AHA >180 systolic and/or >120 diastolic mmHg",
            "helplines": ["112", "108"] if sev == "emergency" else [],
            "message_en": (
                f"Blood pressure reading ({reading}) exceeds the AHA severe threshold (>180/120 mmHg). "
                + (
                    "Because warning symptoms are present, call 112 or 108 immediately."
                    if has_red_flag_symptoms
                    else "If you have chest pain, shortness of breath, numbness, weakness, vision change, or trouble speaking, call 112/108 immediately; otherwise contact a clinician urgently."
                )
            ),
            "message_hi": (
                f"रक्तचाप रीडिंग ({reading}) AHA गंभीर सीमा (>180/120 mmHg) से अधिक है। "
                "यदि सीने में दर्द, सांस फूलना, सुन्नपन, दृष्टि में बदलाव या बोलने में दिक्कत हो तो तुरंत 112/108 पर कॉल करें; अन्यथा तुरंत डॉक्टर से संपर्क करें।"
            ),
        })

    # 2. CareVoice Low-Oxygen return threshold: SpO2 < 94% (<90% emergency)
    if spo2 is not None and spo2 < 94:
        sev = "emergency" if spo2 < 90 else "urgent"
        _bump(sev)
        alerts.append({
            "metric": "spo2",
            "value": f"{spo2}%",
            "severity": sev,
            "threshold": "SpO2 < 94% (emergency < 90%)",
            "helplines": ["112", "108"] if sev == "emergency" else [],
            "message_en": (
                f"Oxygen saturation ({spo2}%) is below 94%. "
                + ("Call 112 or 108 immediately for urgent emergency evaluation." if sev == "emergency" else "Recheck properly and arrange prompt medical evaluation; call 112/108 if breathing worsens.")
            ),
            "message_hi": (
                f"ऑक्सीजन स्तर ({spo2}%) 94% से कम है। "
                + ("तुरंत 112 या 108 पर कॉल करें।" if sev == "emergency" else "दोबारा जांच करें और शीघ्र डॉक्टर से सलाह लें; सांस फूलने पर तुरंत 112/108 पर कॉल करें।")
            ),
        })

    # 3. Configurable pulse, temperature, and blood glucose educational flags
    if heart_rate is not None and (heart_rate > settings.vitals_pulse_high or heart_rate < settings.vitals_pulse_low):
        _bump("caution")
        alerts.append({
            "metric": "heart_rate",
            "value": f"{heart_rate} bpm",
            "severity": "caution",
            "threshold": f"Configured review range {settings.vitals_pulse_low}-{settings.vitals_pulse_high} bpm",
            "helplines": [],
            "message_en": f"Heart rate ({heart_rate} bpm) is outside the configured review range; discuss with a clinician if persistent or accompanied by dizziness/chest discomfort.",
            "message_hi": f"हृदय गति ({heart_rate} bpm) निर्धारित समीक्षा सीमा से बाहर है; चक्कर या असहजता होने पर डॉक्टर से संपर्क करें।",
        })

    if temperature_f is not None and temperature_f >= settings.vitals_temp_high_f:
        _bump("caution")
        alerts.append({
            "metric": "temperature_f",
            "value": f"{temperature_f:.1f} °F",
            "severity": "caution",
            "threshold": f"Configured fever review >= {settings.vitals_temp_high_f} °F",
            "helplines": [],
            "message_en": f"Elevated temperature ({temperature_f:.1f} °F) recorded. Maintain hydration and consult a clinician if fever persists or worsens.",
            "message_hi": f"बढ़ा हुआ तापमान ({temperature_f:.1f} °F) दर्ज है। तरल पदार्थ लें और बुखार बढ़ने या बने रहने पर डॉक्टर को दिखाएँ।",
        })

    if blood_glucose is not None and (blood_glucose < settings.vitals_glucose_low or blood_glucose >= settings.vitals_glucose_high):
        sev = "urgent" if blood_glucose < 54 else "caution"
        _bump(sev)
        alerts.append({
            "metric": "blood_glucose",
            "value": f"{blood_glucose:.1f} mg/dL",
            "severity": sev,
            "threshold": f"Configured review range {settings.vitals_glucose_low}-{settings.vitals_glucose_high} mg/dL",
            "helplines": ["112", "108"] if blood_glucose < 54 else [],
            "message_en": f"Blood glucose ({blood_glucose:.1f} mg/dL) is outside the configured review band; confirm with a qualified clinician.",
            "message_hi": f"ब्लड ग्लूकोज़ ({blood_glucose:.1f} mg/dL) निर्धारित सीमा से बाहर है; डॉक्टर से परामर्श लें।",
        })

    return {
        "has_critical_alert": highest_severity in {"emergency", "urgent"},
        "highest_severity": highest_severity,
        "alerts": alerts,
        "helplines": ["112", "108"] if highest_severity == "emergency" else [],
        "preempt_llm_summary": highest_severity == "emergency",
    }


@dataclass
class ExtractedDocumentResult:
    text: str
    tables: list[list[list[str]]] = field(default_factory=list)
    extraction_mode: str = "metadata_only_no_ocr"
    pages_processed: int = 0
    truncated: bool = False
    honest_note: str | None = None


def extract_text_3tier(
    file_path: str | Path,
    mime_type: str = "",
    *,
    vision_fn: Callable[[bytes, str], str] | None = None,
) -> ExtractedDocumentResult:
    """3-Tier non-AGPL document extraction cascade:

    1. pdfplumber (MIT) — digital PDFs with ruled tables + text (<=10 pages / 10 MB).
    2. pypdf (BSD) — pure-Python digital PDF fallback.
    3. Image PNG/JPEG or scanned PDF (<30 chars) — optional vision model callback,
       otherwise returns honest metadata_only_no_ocr without fabricating values.
    """
    path = Path(file_path)
    if not path.exists() or not path.is_file():
        return ExtractedDocumentResult(
            text="",
            extraction_mode="metadata_only_missing_file",
            honest_note="The original file could not be read from disk; showing stored document metadata only.",
        )

    size = path.stat().st_size
    if size > MAX_PDF_EXTRACT_BYTES:
        return ExtractedDocumentResult(
            text="",
            extraction_mode="metadata_only_too_large",
            honest_note="Document exceeds the 10 MB AI extraction limit; showing stored metadata only.",
        )

    mime = (mime_type or "").lower()
    suffix = path.suffix.lower()
    is_image = mime.startswith("image/") or suffix in {".png", ".jpg", ".jpeg", ".webp"}
    is_pdf = mime == "application/pdf" or suffix == ".pdf"

    if is_pdf:
        # Tier 1: pdfplumber (MIT license)
        try:
            import pdfplumber  # type: ignore

            parts: list[str] = []
            tables: list[list[list[str]]] = []
            with pdfplumber.open(str(path)) as pdf:
                total_pages = len(pdf.pages)
                cap = min(total_pages, MAX_PDF_EXTRACT_PAGES)
                for page in pdf.pages[:cap]:
                    txt = page.extract_text() or ""
                    if txt.strip():
                        parts.append(txt.strip())
                    for tbl in (page.extract_tables() or [])[:5]:
                        clean_tbl = [[str(c or "").strip() for c in row] for row in tbl if row]
                        if clean_tbl:
                            tables.append(clean_tbl)
                combined = "\n\n".join(parts).strip()
                if len(combined) >= 30:
                    return ExtractedDocumentResult(
                        text=combined[:MAX_EXTRACTED_CHARS],
                        tables=tables[:10],
                        extraction_mode="pdfplumber",
                        pages_processed=cap,
                        truncated=(total_pages > MAX_PDF_EXTRACT_PAGES or len(combined) > MAX_EXTRACTED_CHARS),
                    )
        except ImportError:
            logger.debug("pdfplumber not installed; falling back to pypdf.")
        except Exception as exc:
            logger.warning("pdfplumber extraction failed on %s: %s", os.path.basename(path), type(exc).__name__)

        # Tier 2: pypdf (BSD license)
        try:
            from pypdf import PdfReader  # type: ignore

            reader = PdfReader(str(path))
            total_pages = len(reader.pages)
            cap = min(total_pages, MAX_PDF_EXTRACT_PAGES)
            parts = []
            for page in reader.pages[:cap]:
                txt = page.extract_text() or ""
                if txt.strip():
                    parts.append(txt.strip())
            combined = "\n\n".join(parts).strip()
            if len(combined) >= 30:
                return ExtractedDocumentResult(
                    text=combined[:MAX_EXTRACTED_CHARS],
                    extraction_mode="pypdf",
                    pages_processed=cap,
                    truncated=(total_pages > MAX_PDF_EXTRACT_PAGES or len(combined) > MAX_EXTRACTED_CHARS),
                )
        except ImportError:
            logger.debug("pypdf not installed.")
        except Exception as exc:
            logger.warning("pypdf extraction failed on %s: %s", os.path.basename(path), type(exc).__name__)

        # Tier 2b: Lightweight stdlib PDF raw text notice for tiny/synthetic PDFs (<30 chars)
        return ExtractedDocumentResult(
            text="",
            extraction_mode="metadata_only_no_ocr",
            honest_note=(
                "No extractable digital text was found (this may be a scanned PDF or image-only document, "
                "and local OCR/vision is not active). CareVoice refuses to invent missing lab values — please discuss the original file with your clinician."
            ),
        )

    if is_image:
        if vision_fn is not None:
            try:
                raw_bytes = path.read_bytes()
                vision_text = (vision_fn(raw_bytes, mime or "image/png") or "").strip()
                if len(vision_text) >= 10:
                    return ExtractedDocumentResult(
                        text=vision_text[:MAX_EXTRACTED_CHARS],
                        extraction_mode="local_vision",
                        pages_processed=1,
                    )
            except Exception as exc:
                logger.warning("Local vision extraction failed: %s", type(exc).__name__)
        return ExtractedDocumentResult(
            text="",
            extraction_mode="metadata_only_no_ocr",
            honest_note=(
                "Uploaded image/PNG detected, and a local vision-capable model (e.g., qwen3.5:2b) is not active on this 8 GB RAM host. "
                "CareVoice will NOT guess or fabricate values from screenshots — review the image directly with your doctor."
            ),
        )

    return ExtractedDocumentResult(
        text="",
        extraction_mode="metadata_only_unsupported_format",
        honest_note="Unsupported file format for automatic AI text extraction; showing stored metadata only.",
    )


def audit_ai_event(
    db: Session,
    request: Request,
    action: str,
    *,
    actor: User,
    resource_type: str,
    resource_id: str | int | None = None,
    outcome: str = "ok",
    extra_non_phi: dict[str, Any] | None = None,
) -> None:
    """Writes immutable non-PHI audit entries supporting DPDP Rules 2025 (>=1-year retention)."""
    details: dict[str, Any] = {
        "outcome": outcome,
        "endpoint": request.url.path,
        "actor_role": actor.role,
    }
    if extra_non_phi:
        for k, v in extra_non_phi.items():
            # Never store raw message text, notes, transcripts, or PII
            if str(k).lower() in {"text", "prompt", "message", "transcript", "summary", "content", "email", "phone", "name"}:
                continue
            details[k] = v
    record_audit(
        db,
        request,
        action,
        actor=actor,
        resource_type=resource_type,
        resource_id=resource_id,
        details=details,
    )
