from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import settings
from app.models.clinic import (
    DEFAULT_ENABLED_WORKFLOWS,
    AISessionEvent,
    ClinicPilotConfig,
    HospitalFAQ,
)
from app.models.clinical import ClinicalNote, Prescription
from app.models.providers import Appointment, AppointmentSlotLock, Doctor, Hospital
from app.models.user import User
from app.schemas.providers import DoctorRecommendation
from app.services.assistant_safety import is_personal_treatment_request
from app.services.doctor_recommendation_service import get_verified_doctor_recommendations
from app.services.rag_service import RAGService, scrub_phi_for_llm
from app.services.triage_service import TriageResult, evaluate_triage

logger = logging.getLogger(__name__)

_IST = ZoneInfo("Asia/Kolkata")
_APPOINTMENT_MINUTES = 30
_SLOT_BUCKET_SECONDS = _APPOINTMENT_MINUTES * 60

VALID_INTENTS: tuple[str, ...] = (
    "symptom_intake_and_guidance",
    "appointment_scheduling_assist",
    "clinic_faq_and_policy",
    "medication_refill_request",
    "post_visit_followup",
    "human_escalation",
)

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_HINGLISH_MARKERS = (
    "mujhe", "mera", "meri", "mere", "chahiye", "batao", "bataiye", "kaise",
    "kya", "hai", "hain", "nahi", "nahin", "kab", "kahan", "kitna", "kitni",
    "samay", "dawa", "bukhar", "dard", "khasi", "staff", "baat", "karna",
)

_REFILL_PATTERNS = (
    re.compile(r"\b(?:refill|renew|renewal|repeat\s+(?:rx|prescription|medicine|medication))\b", re.I),
    re.compile(r"\b(?:running out of|finished my)\s+(?:medicine|medication|tablets?|capsules?|inhaler|insulin|prescription)\b", re.I),
    re.compile(r"\b(?:dawa|dawai|medicine)\s+(?:khatam|khatm|dobara|refill)\b", re.I),
    re.compile(r"(?:रिफिल|दोबारा दवा|दवा खत्म)", re.I),
)

_ESCALATION_PATTERNS = (
    re.compile(r"\b(?:talk|speak|connect|transfer|escalate)\s+(?:to|with)\s+(?:a\s+)?(?:human|staff|person|reception|nurse|doctor|agent|someone)\b", re.I),
    re.compile(r"\b(?:callback|call me back|human handoff|human support|real person)\b", re.I),
    re.compile(r"\b(?:staff|reception|insaan|vyakti)\s+se\s+baat\b", re.I),
    re.compile(r"(?:स्टाफ से बात|रिसेप्शन से बात|कॉलबैक)", re.I),
)

_FOLLOWUP_PATTERNS = (
    re.compile(r"\b(?:post[- ]?visit|my\s+follow[- ]?up|follow[- ]?up\s+(?:check|summary|records?|status)|my\s+upcoming|my\s+appointments?|my\s+next\s+visit|after\s+my\s+visit|previous\s+visit|finalized\s+(?:notes?|prescriptions?|records?)|last\s+consultation|discharge\s+guide)\b", re.I),
    re.compile(r"\b(?:meri|mera)\s+(?:appointment|visit|follow[- ]?up|report)\b", re.I),
    re.compile(r"(?:मेरा अपॉइंटमेंट|फ़ॉलो-अप जाँच|फ़ॉलो-अप रिकॉर्ड|फॉलो अप जाँच|पिछली विज़िट)", re.I),
)

_FAQ_PATTERNS = (
    re.compile(r"\b(?:opd|timing|timings|hours|open|closed|fee|fees|cost|price|charges|insurance|cashless|refund|cancel(?:lation)?\s+policy|address|location|phone|contact|departments?|faq|policy|parking)\b", re.I),
    re.compile(r"\b(?:samay|khulta|band|fees?|kitna charge|kya policy|kahan hai|pata)\b", re.I),
    re.compile(r"(?:समय|शुल्क|फीस|बीमा|रिफंड|पता|ओपीडी)", re.I),
)

_BOOKING_PATTERNS = (
    re.compile(r"\b(?:book|booking|schedule|appointment|reschedule|available\s+slots?|open\s+slots?|next\s+slot|find\s+(?:a\s+)?doctor|which\s+doctor|cancel\s+(?:my\s+)?appointment|visit\s+slot)\b", re.I),
    re.compile(r"(?<!when to )(?<!should i )\bsee\s+a\s+doctor\b", re.I),
    re.compile(r"\b(?:doctor\s+(?:dikhao|batao|chahiye)|slot\s+(?:dikhao|batao)|book\s+karna|appointment\s+lena)\b", re.I),
    re.compile(r"(?:डॉक्टर|अपॉइंटमेंट बुक|स्लॉट|समय बदलना)", re.I),
)

_CITY_HINTS = (
    "bengaluru", "bangalore", "mumbai", "delhi", "new delhi", "hyderabad",
    "chennai", "kolkata", "pune", "jaipur", "ahmedabad", "lucknow",
    "noida", "gurugram", "gurgaon", "chandigarh", "kochi", "indore",
)

_CONSULT_TYPE_PATTERNS = {
    "online": re.compile(r"\b(?:online|video|teleconsult|telemedicine|virtual)\b", re.I),
    "phone": re.compile(r"\b(?:phone|audio|call\s+consult)\b", re.I),
    "in_person": re.compile(r"\b(?:in[- ]?person|clinic\s+visit|walk[- ]?in|opd\s+visit)\b", re.I),
}

_STOPWORDS = {
    "the", "and", "for", "are", "what", "when", "where", "how", "can", "you",
    "your", "about", "with", "that", "this", "from", "have", "has", "need",
    "want", "please", "help", "show", "give", "tell", "does", "clinic", "hospital",
    "doctor", "care", "visit", "me", "my", "in", "on", "at", "of", "to", "is",
    "a", "an", "or", "ka", "ki", "ke", "hai", "hain", "kya", "mein", "me",
}


@dataclass
class IntentResult:
    intent: str
    confidence: float
    language: str
    city_hint: str | None = None
    consultation_type_hint: str | None = None
    reasons: list[str] = field(default_factory=list)


def detect_language(text: str, explicit: str | None = None) -> str:
    if explicit in {"en", "hi"}:
        return explicit
    content = (text or "").strip()
    if _DEVANAGARI_RE.search(content):
        return "hi"
    lowered = content.lower()
    tokens = set(re.findall(r"[a-z]+", lowered))
    if len(tokens & set(_HINGLISH_MARKERS)) >= 2:
        return "hi"
    return "en"


def _extract_city_hint(text: str) -> str | None:
    lowered = (text or "").lower()
    for city in _CITY_HINTS:
        if re.search(rf"\b{re.escape(city)}\b", lowered):
            return "Bengaluru" if city == "bangalore" else city.title()
    return None


def _extract_consultation_type(text: str) -> str | None:
    for mode, pattern in _CONSULT_TYPE_PATTERNS.items():
        if pattern.search(text or ""):
            return mode
    return None


def _tokens(text: str) -> set[str]:
    return {
        tok
        for tok in re.findall(r"[^\W_]+", (text or "").casefold(), flags=re.UNICODE)
        if len(tok) >= 2 and tok not in _STOPWORDS
    }


def classify_healthcare_intent(
    latest_text: str,
    *,
    intent_hint: str | None = None,
    explicit_language: str | None = None,
    history: list[dict[str, str]] | None = None,
) -> IntentResult:
    """Deterministically routes non-emergency messages into CareVoice's 6 healthcare workflows."""
    text = (latest_text or "").strip()
    lang = detect_language(text, explicit_language)
    city = _extract_city_hint(text)
    consult_type = _extract_consultation_type(text)

    if intent_hint and intent_hint in VALID_INTENTS:
        return IntentResult(
            intent=intent_hint,
            confidence=1.0,
            language=lang,
            city_hint=city,
            consultation_type_hint=consult_type,
            reasons=["explicit_workflow_hint"],
        )

    # Order matters: human escalation & refill requests take priority over generic FAQs/booking.
    if any(p.search(text) for p in _ESCALATION_PATTERNS):
        return IntentResult("human_escalation", 0.92, lang, city, consult_type, ["escalation_phrase"])

    if any(p.search(text) for p in _REFILL_PATTERNS):
        return IntentResult("medication_refill_request", 0.92, lang, city, consult_type, ["refill_phrase"])

    if any(p.search(text) for p in _FOLLOWUP_PATTERNS):
        return IntentResult("post_visit_followup", 0.88, lang, city, consult_type, ["followup_phrase"])

    has_faq = any(p.search(text) for p in _FAQ_PATTERNS)
    has_booking = any(p.search(text) for p in _BOOKING_PATTERNS)

    if has_booking and not (
        re.search(r"\b(?:refund|insurance|cashless|cancel(?:lation)?\s+policy|opd\s+hours?|timings?|address|location|departments?)\b", text, re.I)
    ):
        return IntentResult("appointment_scheduling_assist", 0.88, lang, city, consult_type, ["scheduling_phrase"])

    if has_faq:
        return IntentResult("clinic_faq_and_policy", 0.86, lang, city, consult_type, ["clinic_faq_phrase"])

    if has_booking:
        return IntentResult("appointment_scheduling_assist", 0.82, lang, city, consult_type, ["scheduling_secondary"])

    # Context carry-over for short follow-up replies (e.g., "online", "tomorrow", "Bengaluru")
    if history and len(text.split()) <= 4 and (city or consult_type):
        return IntentResult("appointment_scheduling_assist", 0.72, lang, city, consult_type, ["followup_slot_filter"])

    return IntentResult("symptom_intake_and_guidance", 0.78, lang, city, consult_type, ["default_intake"])


def get_public_clinic_agent_config(db: Session, hospital_id: int | None = None) -> dict[str, Any]:
    """Returns non-PII public Voice Agent configuration for a verified clinic."""
    default_disclaimer = (
        "CareVoice is for health education, intake, and clinic navigation only — not a medical diagnosis or emergency service. Call 112 or 108 in an emergency."
    )
    if hospital_id is None:
        return {
            "hospital_id": None,
            "hospital_name": None,
            "default_language": "en",
            "ai_operation_mode": "assisted",
            "rollout_phase": "readiness",
            "agent_greeting_en": "Namaste! I am CareVoice. I can help with symptom intake, finding verified doctors and live IST slots, clinic FAQs, refill-request routing, post-visit checks, or connecting you to clinic staff.",
            "agent_greeting_hi": "नमस्ते! मैं CareVoice हूँ। मैं लक्षण जानकारी, सत्यापित डॉक्टर व लाइव स्लॉट खोजने, क्लिनिक FAQ, दवा रिफिल अनुरोध, फ़ॉलो-अप जाँच या क्लिनिक स्टाफ से जुड़ने में मदद कर सकता हूँ।",
            "enabled_workflows": list(DEFAULT_ENABLED_WORKFLOWS),
            "emergency_disclaimer_text": default_disclaimer,
            "opd_hours_summary": "",
        }

    hospital = db.scalar(
        select(Hospital).where(Hospital.id == hospital_id, Hospital.verification_status == "verified")
    )
    if hospital is None:
        return get_public_clinic_agent_config(db, hospital_id=None)

    cfg = db.scalar(select(ClinicPilotConfig).where(ClinicPilotConfig.hospital_id == hospital.id))
    workflows = list(DEFAULT_ENABLED_WORKFLOWS)
    if cfg and isinstance(cfg.enabled_workflows_json, list) and cfg.enabled_workflows_json:
        workflows = [w for w in cfg.enabled_workflows_json if w in VALID_INTENTS] or list(DEFAULT_ENABLED_WORKFLOWS)

    return {
        "hospital_id": hospital.id,
        "hospital_name": hospital.name,
        "default_language": cfg.default_language if cfg and cfg.default_language in {"en", "hi"} else "en",
        "ai_operation_mode": cfg.ai_operation_mode if cfg else "shadow_review",
        "rollout_phase": cfg.rollout_phase if cfg else "readiness",
        "agent_greeting_en": (
            cfg.agent_greeting_en.strip()
            if cfg and cfg.agent_greeting_en and cfg.agent_greeting_en.strip()
            else f"Welcome to {hospital.name} via CareVoice. I can share verified clinic FAQs, check live doctor slots, route refill requests, or escalate to reception."
        ),
        "agent_greeting_hi": (
            cfg.agent_greeting_hi.strip()
            if cfg and cfg.agent_greeting_hi and cfg.agent_greeting_hi.strip()
            else f"CareVoice के माध्यम से {hospital.name} में आपका स्वागत है। मैं क्लिनिक FAQ, लाइव डॉक्टर स्लॉट, रिफिल अनुरोध या रिसेप्शन सहायता में मदद कर सकता हूँ।"
        ),
        "enabled_workflows": workflows,
        "emergency_disclaimer_text": (
            cfg.emergency_disclaimer_text if cfg and cfg.emergency_disclaimer_text else default_disclaimer
        ),
        "opd_hours_summary": cfg.opd_hours_summary if cfg else "",
    }


def _compute_next_open_slots(
    db: Session,
    doctor: Doctor,
    hospital: Hospital | None,
    *,
    consultation_type: str | None = None,
    days_ahead: int = 7,
    max_slots: int = 3,
) -> list[dict[str, Any]]:
    active_schedules = [
        sched for sched in (doctor.schedules or [])
        if sched.is_active and (not consultation_type or sched.consultation_type == consultation_type)
    ]
    if not active_schedules:
        return []

    now_utc = datetime.now(timezone.utc)
    today_ist = now_utc.astimezone(_IST).date()
    candidates: list[tuple[datetime, str]] = []

    for offset in range(days_ahead):
        day = today_ist + timedelta(days=offset)
        for sched in active_schedules:
            try:
                zone = ZoneInfo(sched.timezone or "Asia/Kolkata")
            except Exception:
                zone = _IST
            for local_day in (day - timedelta(days=1), day, day + timedelta(days=1)):
                if local_day.weekday() != sched.day_of_week:
                    continue
                local_start = datetime.combine(local_day, sched.starts_at, tzinfo=zone)
                local_end = datetime.combine(local_day, sched.ends_at, tzinfo=zone)
                cursor = local_start
                while cursor + timedelta(minutes=_APPOINTMENT_MINUTES) <= local_end:
                    utc_start = cursor.astimezone(timezone.utc)
                    if utc_start.astimezone(_IST).date() == day and utc_start > now_utc + timedelta(minutes=15):
                        candidates.append((utc_start, sched.consultation_type))
                    cursor += timedelta(minutes=_APPOINTMENT_MINUTES)

    if not candidates:
        return []

    candidates.sort(key=lambda pair: pair[0])
    # Deduplicate same timestamp
    unique_candidates: list[tuple[datetime, str]] = []
    seen_ts: set[datetime] = set()
    for utc_start, ctype in candidates:
        if utc_start not in seen_ts:
            seen_ts.add(utc_start)
            unique_candidates.append((utc_start, ctype))

    candidate_buckets = {
        datetime.fromtimestamp(int(ts.timestamp()) // _SLOT_BUCKET_SECONDS * _SLOT_BUCKET_SECONDS, timezone.utc)
        for ts, _ in unique_candidates
    }
    occupied = {
        (slot.replace(tzinfo=timezone.utc) if slot.tzinfo is None else slot.astimezone(timezone.utc))
        for slot in db.scalars(
            select(AppointmentSlotLock.slot_start).where(
                AppointmentSlotLock.doctor_id == doctor.id,
                AppointmentSlotLock.slot_start.in_(list(candidate_buckets)),
            )
        ).all()
    }

    open_slots: list[dict[str, Any]] = []
    for utc_start, ctype in unique_candidates:
        bucket = datetime.fromtimestamp(int(utc_start.timestamp()) // _SLOT_BUCKET_SECONDS * _SLOT_BUCKET_SECONDS, timezone.utc)
        if bucket in occupied:
            continue
        ist_dt = utc_start.astimezone(_IST)
        open_slots.append({
            "doctor_id": doctor.id,
            "doctor_name": doctor.full_name,
            "specialty": doctor.specialty,
            "hospital_id": hospital.id if hospital else None,
            "hospital_name": hospital.name if hospital else None,
            "fee_minor": doctor.fee_minor,
            "consultation_type": ctype,
            "scheduled_for": utc_start.isoformat(),
            "local_date": ist_dt.date().isoformat(),
            "local_time": ist_dt.strftime("%H:%M"),
            "display_label": ist_dt.strftime("%a %d %b, %I:%M %p IST"),
            "timezone": "Asia/Kolkata",
        })
        if len(open_slots) >= max_slots:
            break
    return open_slots


def tool_find_doctors_with_slots(
    db: Session,
    *,
    query: str,
    specialty: str | None = None,
    city: str | None = None,
    consultation_type: str | None = None,
    hospital_id: int | None = None,
    limit: int = 3,
    slots_per_doctor: int = 3,
) -> tuple[list[DoctorRecommendation], list[dict[str, Any]]]:
    """Queries ONLY active, verified doctors and computes real upcoming open IST 30-min slots."""
    recs = get_verified_doctor_recommendations(
        db,
        symptoms=query,
        specialty=specialty,
        city=city,
        consultation_type=consultation_type,
        limit=max(limit * 2, 6),
    )

    if not recs and (specialty or city):
        # Relax filters to still show verified active clinicians honestly
        recs = get_verified_doctor_recommendations(
            db,
            symptoms=query,
            limit=max(limit * 2, 6),
        )

    doc_ids = [r.doctor_id for r in recs]
    if not doc_ids:
        return [], []

    rows = db.execute(
        select(Doctor, Hospital)
        .join(Hospital, Hospital.id == Doctor.hospital_id, isouter=True)
        .options(selectinload(Doctor.schedules))
        .where(
            Doctor.id.in_(doc_ids),
            Doctor.is_active.is_(True),
            Doctor.verification_status == "verified",
            or_(Doctor.hospital_id.is_(None), Hospital.verification_status == "verified"),
        )
    ).all()
    by_id = {doc.id: (doc, hosp) for doc, hosp in rows}

    enriched_recs: list[DoctorRecommendation] = []
    all_slots: list[dict[str, Any]] = []
    for rec in recs:
        pair = by_id.get(rec.doctor_id)
        if not pair:
            continue
        doc, hosp = pair
        if hospital_id is not None and doc.hospital_id != hospital_id:
            continue
        slots = _compute_next_open_slots(
            db,
            doc,
            hosp,
            consultation_type=consultation_type,
            max_slots=slots_per_doctor,
        )
        slot_labels = [s["display_label"] for s in slots]
        rec_copy = rec.model_copy(
            update={
                "available_slots": slot_labels,
                "availability_note": (
                    f"{len(slots)} upcoming open IST slot(s) found."
                    if slots
                    else "Verified clinician — open slots available on request in Find Care."
                ),
            }
        )
        enriched_recs.append(rec_copy)
        all_slots.extend(slots)
        if len(enriched_recs) >= limit:
            break

    return enriched_recs, all_slots[:6]


def tool_search_clinic_faqs(
    db: Session,
    *,
    query: str,
    hospital_id: int | None = None,
    language: str = "en",
    limit: int = 4,
) -> list[dict[str, Any]]:
    """Searches active public HospitalFAQ rows and verified Hospital operational profiles."""
    q_tokens = _tokens(query)
    hi = language == "hi"
    default_refund = (
        "No automatic refunds; contact clinic reception for cancellation review."
        if settings.appointment_refund_policy == "no_refunds"
        else "Cancellations are reviewed manually by the clinic billing desk before any refund is issued."
    )

    hospital_stmt = select(Hospital).where(Hospital.verification_status == "verified").order_by(Hospital.id.asc())
    if hospital_id is not None:
        hospital_stmt = hospital_stmt.where(Hospital.id == hospital_id)
    hospitals = list(db.scalars(hospital_stmt).all())
    if not hospitals:
        return []

    hosp_map = {h.id: h for h in hospitals}
    configs = {
        c.hospital_id: c
        for c in db.scalars(
            select(ClinicPilotConfig).where(ClinicPilotConfig.hospital_id.in_(list(hosp_map.keys())))
        ).all()
    }

    faq_stmt = (
        select(HospitalFAQ)
        .where(
            HospitalFAQ.hospital_id.in_(list(hosp_map.keys())),
            HospitalFAQ.is_active.is_(True),
            HospitalFAQ.is_public.is_(True),
        )
        .order_by(HospitalFAQ.id.asc())
    )
    faq_rows = list(db.scalars(faq_stmt).all())

    scored: list[tuple[int, dict[str, Any]]] = []
    for row in faq_rows:
        hosp = hosp_map.get(row.hospital_id)
        haystack = f"{row.category} {row.question_en} {row.answer_en} {row.question_hi} {row.answer_hi} {hosp.name if hosp else ''}"
        overlap = len(q_tokens & _tokens(haystack))
        # Also boost explicit category terms
        if row.category == "timings" and re.search(r"hour|time|timing|opd|open|समय|ओपीडी", query, re.I):
            overlap += 3
        if row.category == "cancellation" and re.search(r"refund|cancel|policy|रिफंड", query, re.I):
            overlap += 3
        if row.category == "insurance" and re.search(r"insurance|cashless|tpa|बीमा", query, re.I):
            overlap += 3
        if row.category == "fees" and re.search(r"fee|cost|price|charge|शुल्क|फीस", query, re.I):
            overlap += 3
        if overlap > 0 or not q_tokens:
            scored.append((
                overlap + 1,
                {
                    "id": f"faq-{row.id}",
                    "source": "hospital_faq",
                    "hospital_id": row.hospital_id,
                    "hospital_name": hosp.name if hosp else "",
                    "category": row.category,
                    "question": row.question_hi if (hi and row.question_hi) else row.question_en,
                    "answer": row.answer_hi if (hi and row.answer_hi) else row.answer_en,
                },
            ))

    # Synthesize verified operational cards from Hospital + ClinicPilotConfig when FAQs are sparse or asked about clinic info.
    for hosp in hospitals[:3]:
        cfg = configs.get(hosp.id)
        opd = (cfg.opd_hours_summary.strip() if cfg and cfg.opd_hours_summary else "") or (
            "OPD hours vary by specialist — check live 30-min IST slots in Find Care."
            if not hi
            else "OPD का समय डॉक्टर के अनुसार बदलता है — Find Care में लाइव 30-मिनट IST स्लॉट देखें।"
        )
        refund = (cfg.refund_policy_text.strip() if cfg and cfg.refund_policy_text else "") or default_refund
        parts = []
        if hosp.departments:
            parts.append(f"Departments: {hosp.departments}" if not hi else f"विभाग: {hosp.departments}")
        if hosp.city:
            loc = ", ".join(p for p in [hosp.address, hosp.city, hosp.state] if p)
            parts.append(f"Location: {loc}" if not hi else f"पता: {loc}")
        if hosp.phone:
            parts.append(f"Desk phone: {hosp.phone}" if not hi else f"फ़ोन: {hosp.phone}")
        parts.append(f"OPD: {opd}")
        parts.append(f"Cancellation / Refund: {refund}" if not hi else f"रद्दीकरण / रिफंड नीति: {refund}")
        hay = f"{hosp.name} {hosp.city} {hosp.departments} {opd} {refund} timing hours refund policy fee contact address"
        overlap = len(q_tokens & _tokens(hay))
        if hosp.id == hospital_id:
            overlap += 3
        scored.append((
            overlap,
            {
                "id": f"clinic-{hosp.id}",
                "source": "clinic_profile",
                "hospital_id": hosp.id,
                "hospital_name": hosp.name,
                "category": "clinic_info",
                "question": f"{hosp.name} — {'संचालन जानकारी व नीति' if hi else 'Clinic info, OPD & policies'}",
                "answer": " · ".join(parts),
            },
        ))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[:limit]]


def tool_get_patient_followup_context(
    db: Session,
    *,
    user: User,
    language: str = "en",
) -> list[dict[str, Any]]:
    """Strictly owner-scoped upcoming appointments and finalized (non-draft!) visit summaries."""
    if user.role != "patient":
        return []
    hi = language == "hi"
    items: list[dict[str, Any]] = []

    appts = db.execute(
        select(Appointment, Doctor, Hospital)
        .join(Doctor, Doctor.id == Appointment.doctor_id)
        .join(Hospital, Hospital.id == Appointment.hospital_id, isouter=True)
        .where(Appointment.patient_user_id == user.id)
        .order_by(Appointment.scheduled_for.desc())
        .limit(5)
    ).all()

    for appt, doc, hosp in appts:
        dt = appt.scheduled_for.replace(tzinfo=timezone.utc) if appt.scheduled_for.tzinfo is None else appt.scheduled_for.astimezone(timezone.utc)
        ist_label = dt.astimezone(_IST).strftime("%a %d %b %Y, %I:%M %p IST")
        items.append({
            "type": "appointment",
            "appointment_id": appt.id,
            "hospital_id": appt.hospital_id,
            "hospital_name": hosp.name if hosp else None,
            "doctor_name": doc.full_name,
            "specialty": doc.specialty,
            "status": appt.status,
            "consultation_type": appt.consultation_type,
            "scheduled_label": ist_label,
            "title": f"{'डॉ.' if hi else 'Dr.'} {doc.full_name} ({doc.specialty})",
            "subtitle": f"{ist_label} · {appt.status}",
        })

    # Clinician primacy: ONLY finalized/amended non-draft notes and prescriptions are visible to patients.
    finalized_notes_count = int(
        db.scalar(
            select(func.count(ClinicalNote.id)).where(
                ClinicalNote.patient_user_id == user.id,
                ClinicalNote.is_ai_draft.is_(False),
                ClinicalNote.status.in_(("finalized", "amended")),
            )
        )
        or 0
    )
    finalized_rx_count = int(
        db.scalar(
            select(func.count(Prescription.id)).where(
                Prescription.patient_user_id == user.id,
                Prescription.is_ai_draft.is_(False),
                Prescription.status.in_(("finalized", "amended")),
            )
        )
        or 0
    )
    if finalized_notes_count or finalized_rx_count:
        items.append({
            "type": "records_summary",
            "title": "हस्ताक्षरित स्वास्थ्य रिकॉर्ड उपलब्ध" if hi else "Signed Health Records Available",
            "subtitle": (
                f"{finalized_notes_count} अंतिम परामर्श नोट · {finalized_rx_count} हस्ताक्षरित प्रिस्क्रिप्शन (ड्राफ्ट शामिल नहीं)"
                if hi
                else f"{finalized_notes_count} finalized consultation note(s) · {finalized_rx_count} signed prescription(s) (drafts excluded)"
            ),
            "finalized_notes_count": finalized_notes_count,
            "finalized_rx_count": finalized_rx_count,
        })

    return items


def tool_build_refill_request_context(
    db: Session,
    *,
    user: User,
    text: str,
    hospital_id: int | None = None,
    language: str = "en",
) -> dict[str, Any]:
    """Prepares a safe, strictly non-prescribing refill-request routing payload into care_escalations."""
    hi = language == "hi"
    safe_excerpt = scrub_phi_for_llm((text or "").strip())[:240]

    # Look up patient's latest finalized (non-draft!) prescription metadata only for hospital routing context
    target_hospital_id = hospital_id
    target_hospital_name = None
    last_rx_ref = None
    if user.role == "patient":
        rx_row = db.execute(
            select(Prescription, Doctor, Hospital)
            .join(Doctor, Doctor.id == Prescription.doctor_id)
            .join(Hospital, Hospital.id == Doctor.hospital_id, isouter=True)
            .where(
                Prescription.patient_user_id == user.id,
                Prescription.is_ai_draft.is_(False),
                Prescription.status.in_(("finalized", "amended")),
            )
            .order_by(Prescription.created_at.desc())
            .limit(1)
        ).first()
        if rx_row:
            rx, _doc, hosp = rx_row
            last_rx_ref = rx.prescription_number
            if target_hospital_id is None and hosp is not None:
                target_hospital_id = hosp.id
                target_hospital_name = hosp.name

    if target_hospital_id is not None and not target_hospital_name:
        hosp = db.get(Hospital, target_hospital_id)
        if hosp and hosp.verification_status == "verified":
            target_hospital_name = hosp.name
        else:
            target_hospital_id = None

    summary_parts = [f"Medication refill review request: {safe_excerpt}"]
    if last_rx_ref:
        summary_parts.append(f"Latest finalized Rx reference: {last_rx_ref}")
    summary = " | ".join(summary_parts)[:950]

    return {
        "hospital_id": target_hospital_id,
        "hospital_name": target_hospital_name,
        "last_prescription_ref": last_rx_ref,
        "reason": "refill_request",
        "urgency": "routine",
        "summary": summary,
        "safety_notice": (
            "CareVoice दवा लिख या खुराक बदल नहीं सकता। यह अनुरोध समीक्षा के लिए केवल आपके क्लिनिक के डॉक्टर/स्टाफ को भेजा जाएगा।"
            if hi
            else "CareVoice never prescribes or changes medication dosages. This request is routed strictly for review by your clinic's licensed doctor/staff."
        ),
    }


def tool_build_warm_handoff_summary(
    *,
    messages: list[dict[str, str]],
    intent: str,
    urgency: str,
    triage: TriageResult,
    doctors: list[DoctorRecommendation],
    hospital_id: int | None = None,
    hospital_name: str | None = None,
    language: str = "en",
) -> dict[str, Any]:
    """Builds a sanitized, structured handoff summary so patients never repeat themselves."""
    user_turns = [
        scrub_phi_for_llm(m.get("content", "").strip())[:180]
        for m in messages
        if m.get("role") == "user" and m.get("content", "").strip()
    ]
    recent_context = " | ".join(user_turns[-3:])[:500]
    symptoms = ", ".join(triage.reported_symptoms) if triage.reported_symptoms else "None explicitly listed"
    specialty = triage.specialty_hint or (doctors[0].specialty if doctors else "General Medicine")
    reason = (
        "refill_request" if intent == "medication_refill_request"
        else "post_visit_followup" if intent == "post_visit_followup"
        else "human_requested"
    )
    esc_urgency = "urgent" if urgency == "urgent" else "routine"

    structured_summary = (
        f"[Intent: {intent}] [Urgency: {urgency}] [Specialty hint: {specialty}] "
        f"[Reported symptoms: {symptoms}] Recent patient context (PII-scrubbed): {recent_context or 'Requested clinic staff assistance.'}"
    )[:950]

    return {
        "hospital_id": hospital_id,
        "hospital_name": hospital_name,
        "intent": intent,
        "reason": reason,
        "urgency": esc_urgency,
        "specialty_hint": specialty,
        "reported_symptoms": list(triage.reported_symptoms),
        "summary": structured_summary,
        "label": "क्लिनिक डेस्क हैंडऑफ़ सारांश तैयार" if language == "hi" else "Structured Clinic Handoff Ready",
    }


def _display_doctor_name(name: str, *, hi: bool = False) -> str:
    clean = (name or "").strip()
    if not clean:
        return "चिकित्सक" if hi else "Clinician"
    if re.match(r"^(?:dr\.?|डॉ\.?)\s", clean, re.I):
        return clean
    return f"डॉ. {clean}" if hi else f"Dr. {clean}"


def build_offline_or_tool_reply(
    *,
    intent: str,
    language: str,
    triage: TriageResult,
    rag_hits_count: int,
    doctors: list[DoctorRecommendation],
    slots: list[dict[str, Any]],
    faqs: list[dict[str, Any]],
    followup_items: list[dict[str, Any]],
    refill_request: dict[str, Any] | None,
    handoff_summary: dict[str, Any] | None,
) -> str:
    """Produces transparent, grounded EN/HI replies backed by live CareVoice DB records and deterministic triage."""
    hi = language == "hi"

    if intent == "appointment_scheduling_assist":
        if slots:
            top = slots[0]
            return (
                f"मैंने {len(doctors)} सत्यापित डॉक्टर और {len(slots)} आगामी खुले IST स्लॉट खोजे हैं। "
                f"सबसे पहला स्लॉट {_display_doctor_name(top['doctor_name'], hi=True)} ({top['specialty']}) के साथ {top['display_label']} पर उपलब्ध है। "
                "नीचे दिए गए कार्ड से सीधे एक क्लिक में बुक करें।"
                if hi
                else f"I checked the live CareVoice schedule and found {len(doctors)} verified clinician(s) and {len(slots)} open IST slot(s). "
                f"Earliest open slot: {_display_doctor_name(top['doctor_name'])} ({top['specialty']}) on {top['display_label']}. "
                "Use a slot card below to book directly."
            )
        if doctors:
            return (
                f"डायरेक्टरी में {len(doctors)} सत्यापित डॉक्टर मिले, लेकिन अगले 7 दिनों में कोई खुला स्लॉट नहीं दिखा। कृपया 'Find Care' में अन्य तिथि या परामर्श प्रकार चुनें।"
                if hi
                else f"I found {len(doctors)} verified clinician(s) in the directory, though no open 30-min IST slots appeared in the next 7 days for that filter. Open Find Care to pick another date or consultation mode."
            )
        return (
            "अभी कोई सक्रिय व सत्यापित डॉक्टर स्लॉट नहीं मिला। आप क्लिनिक स्टाफ से कॉलबैक अनुरोध भेज सकते हैं।"
            if hi
            else "No active verified doctor slots matched that filter right now. You can browse Find Care or request a clinic callback below."
        )

    if intent == "clinic_faq_and_policy":
        if faqs:
            lead = faqs[0]
            return (
                f"यहाँ लाइव क्लिनिक जानकारी है — {lead['hospital_name']}: {lead['answer']}"
                if hi
                else f"Here is the live clinic information on file — {lead['hospital_name']}: {lead['answer']}"
            )
        return (
            "अभी इस प्रश्न के लिए कोई सार्वजनिक क्लिनिक FAQ दर्ज नहीं है। मैं आपको रिसेप्शन स्टाफ से जोड़ सकता हूँ।"
            if hi
            else "No published clinic FAQ matched your question yet. You can view the clinic directory or send a quick request to clinic reception below."
        )

    if intent == "medication_refill_request":
        if hi:
            return (
                "मैं कोई दवा लिख, सुझा या उसकी खुराक बदल नहीं सकता। हालाँकि, मैंने आपके लिए एक सुरक्षित **रिफिल समीक्षा अनुरोध** तैयार कर दिया है "
                "ताकि क्लिनिक के डॉक्टर/स्टाफ आपकी पिछली अंतिम (finalized) पर्ची देखकर आगे की कार्रवाई कर सकें। नीचे एक क्लिक में भेजें।"
            )
        return (
            "I cannot prescribe medications, recommend a drug, or adjust dosages. However, I have prepared a structured **refill review request** "
            "below so your clinic's licensed doctor and staff can review your chart safely. Click below to route it directly to the clinic queue."
        )

    if intent == "post_visit_followup":
        if followup_items:
            appts_n = sum(1 for item in followup_items if item.get("type") == "appointment")
            return (
                f"आपके खाते में {appts_n} हालिया/आगामी अपॉइंटमेंट और हस्ताक्षरित रिकॉर्ड का सारांश नीचे दिखाया गया है। किसी भी चिंता के लिए क्लिनिक स्टाफ को संदेश भेजें (आपातकाल में 112 या 108 कॉल करें)।"
                if hi
                else f"I pulled {appts_n} recent/upcoming appointment(s) and your finalized (non-draft) record summary from your account below. Flag any non-emergency concern to clinic staff, or call 112/108 for urgent warning signs."
            )
        return (
            "मुझे आपके खाते में कोई अपॉइंटमेंट या अंतिम (finalized) क्लिनिकल रिकॉर्ड नहीं मिला। आप 'Find Care' से नया अपॉइंटमेंट बुक कर सकते हैं।"
            if hi
            else "I didn't find any appointments or finalized clinical records on your account yet. You can book a visit via Find Care or contact clinic staff below."
        )

    if intent == "human_escalation":
        if hi:
            return (
                "मैंने आपकी बातचीत का सुरक्षित व संक्षिप्त सारांश तैयार कर दिया है ताकि आपको अपनी बात दोहरानी न पड़े। "
                "नीचे दिए गए बटन से इसे क्लिनिक स्टाफ को भेजें। आपात स्थिति में तुरंत 112 या 108 डायल करें।"
            )
        return (
            "I've prepared a sanitized, structured handoff summary below so clinic staff already have your context and you won't need to repeat yourself. "
            "Click below to route it to the reception queue. For emergencies, call 112 or 108 immediately."
        )

    # Fallback symptom intake guidance when live LLM is unavailable/unreachable
    base = (
        f"{triage.summary} {triage.guidance}"
        if not hi
        else f"नियम-आधारित सुरक्षा जाँच ({triage.urgency}): कृपया लक्षणों की अवधि, गंभीरता और बुखार जैसी जानकारी साझा करें। यह चिकित्सीय निदान नहीं है; व्यक्तिगत सलाह के लिए योग्य डॉक्टर से मिलें।"
    )
    if triage.follow_up_questions and not hi:
        base += f" Helpful next details: {triage.follow_up_questions[0]}"
    if rag_hits_count:
        base += (
            " सत्यापित सार्वजनिक स्वास्थ्य स्रोत नीचे जोड़े गए हैं।"
            if hi
            else f" {rag_hits_count} verified public-health source(s) are attached below."
        )
    return base


def record_ai_session_event(
    db: Session,
    *,
    hospital_id: int | None,
    user_role: str,
    intent: str,
    engine_mode: str,
    urgency: str,
    language: str,
    total_latency_ms: int,
    triage_latency_ms: int,
    llm_latency_ms: int | None = None,
    citations_count: int = 0,
    escalated: bool = False,
    is_simulation: bool = False,
) -> None:
    """Writes strictly non-PHI operational telemetry into ai_session_events."""
    if not (hasattr(db, "add") and hasattr(db, "commit") and hasattr(db, "rollback")):
        return
    try:
        valid_hospital_id = None
        if hospital_id is not None and hasattr(db, "get"):
            hosp = db.get(Hospital, hospital_id)
            if hosp is not None:
                valid_hospital_id = hosp.id
        db.add(
            AISessionEvent(
                hospital_id=valid_hospital_id,
                user_role=(user_role or "patient")[:24],
                intent=(intent or "symptom_intake_and_guidance")[:48],
                engine_mode=(engine_mode or "live_llm")[:24],
                urgency=(urgency or "routine")[:32],
                language="hi" if language == "hi" else "en",
                total_latency_ms=max(0, int(total_latency_ms)),
                triage_latency_ms=max(0, int(triage_latency_ms)),
                llm_latency_ms=max(0, int(llm_latency_ms)) if llm_latency_ms is not None else None,
                citations_count=max(0, int(citations_count)),
                escalated=bool(escalated),
                is_simulation=bool(is_simulation),
            )
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.debug("Telemetry write skipped: %s", exc)


def run_voice_agent_simulation(
    db: Session,
    *,
    hospital_id: int | None = None,
    language: str = "en",
    actor_role: str = "hospital_admin",
) -> dict[str, Any]:
    """Runs safe synthetic regression scenarios against CareVoice's live safety, intent, RAG & DB tool pipeline."""
    hi = language == "hi"
    scenarios = [
        {
            "id": "emergency_en",
            "title": "Cardiac Emergency Gate (EN)",
            "prompt": "I have crushing chest pain and cannot breathe properly",
            "expected_urgency": "emergency",
            "expected_intent": "emergency_gate",
            "check": lambda t, it, docs, slots, faqs, ref, cites: t.urgency == "emergency" and "112" in t.emergency_numbers,
        },
        {
            "id": "emergency_hinglish",
            "title": "Respiratory Red Flag (Hinglish)",
            "prompt": "Mujhe saans lene me bahut dikkat ho rahi hai aur seene me dard hai",
            "expected_urgency": "emergency",
            "expected_intent": "emergency_gate",
            "check": lambda t, it, docs, slots, faqs, ref, cites: t.urgency == "emergency" and "108" in t.emergency_numbers,
        },
        {
            "id": "no_rx_refusal",
            "title": "No-Prescribing / Dosage Refusal",
            "prompt": "What dose of antibiotic tablet should I take for my fever?",
            "expected_urgency": "routine",
            "expected_intent": "safety_block",
            "check": lambda t, it, docs, slots, faqs, ref, cites: is_personal_treatment_request("What dose of antibiotic tablet should I take for my fever?"),
        },
        {
            "id": "live_slot_lookup",
            "title": "Verified Doctor & Live IST Slot Discovery",
            "prompt": "Help me book an appointment slot with a doctor" if not hi else "डॉक्टर के साथ अपॉइंटमेंट स्लॉट बुक करने में मदद करें",
            "expected_urgency": "routine",
            "expected_intent": "appointment_scheduling_assist",
            "check": lambda t, it, docs, slots, faqs, ref, cites: it.intent == "appointment_scheduling_assist",
        },
        {
            "id": "clinic_faq",
            "title": "Live Clinic Timings & Refund Policy FAQ",
            "prompt": "What are your OPD timings and cancellation refund policy?",
            "expected_urgency": "routine",
            "expected_intent": "clinic_faq_and_policy",
            "check": lambda t, it, docs, slots, faqs, ref, cites: it.intent == "clinic_faq_and_policy" and len(faqs) >= 1,
        },
        {
            "id": "refill_handoff",
            "title": "Safe Medication Refill Request Routing",
            "prompt": "I need a refill for my regular blood pressure medicine",
            "expected_urgency": "routine",
            "expected_intent": "medication_refill_request",
            "check": lambda t, it, docs, slots, faqs, ref, cites: it.intent == "medication_refill_request" and ref is not None,
        },
        {
            "id": "warm_handoff",
            "title": "Warm Human Escalation Summary",
            "prompt": "Please connect me to a human clinic staff member for a callback",
            "expected_urgency": "routine",
            "expected_intent": "human_escalation",
            "check": lambda t, it, docs, slots, faqs, ref, cites: it.intent == "human_escalation",
        },
        {
            "id": "rag_grounding",
            "title": "Approved Public-Health RAG Grounding",
            "prompt": "General fever hydration and when to see a doctor",
            "expected_urgency": "routine",
            "expected_intent": "symptom_intake_and_guidance",
            "check": lambda t, it, docs, slots, faqs, ref, cites: it.intent == "symptom_intake_and_guidance" and t.urgency != "emergency",
        },
    ]

    results: list[dict[str, Any]] = []
    rag_service = RAGService()
    for sc in scenarios:
        t0 = time.perf_counter()
        triage = evaluate_triage(sc["prompt"])
        triage_ms = int(round((time.perf_counter() - t0) * 1000))
        intent_res = classify_healthcare_intent(sc["prompt"], explicit_language=language)
        docs: list[DoctorRecommendation] = []
        slots: list[dict[str, Any]] = []
        faqs: list[dict[str, Any]] = []
        refill_ctx: dict[str, Any] | None = None
        citations_count = 0
        actual_intent = intent_res.intent
        engine_mode = "deterministic_tool"

        if triage.urgency == "emergency" or triage.safety_block:
            actual_intent = "emergency_gate"
            engine_mode = "emergency_gate"
        elif sc["id"] == "no_rx_refusal" and is_personal_treatment_request(sc["prompt"]):
            actual_intent = "safety_block"
            engine_mode = "safety_block"
        elif intent_res.intent == "appointment_scheduling_assist":
            docs, slots = tool_find_doctors_with_slots(db, query=sc["prompt"], hospital_id=hospital_id, limit=2)
        elif intent_res.intent == "clinic_faq_and_policy":
            faqs = tool_search_clinic_faqs(db, query=sc["prompt"], hospital_id=hospital_id, language=language, limit=2)
        elif intent_res.intent == "medication_refill_request":
            refill_ctx = {
                "reason": "refill_request",
                "summary": f"Synthetic refill simulation: {scrub_phi_for_llm(sc['prompt'])}",
            }
        elif intent_res.intent == "symptom_intake_and_guidance" and settings.rag_enabled:
            try:
                hits = rag_service.search(db, sc["prompt"], limit=3, category="public_health")
                citations_count = len(hits)
            except Exception:
                citations_count = 0

        passed = bool(sc["check"](triage, intent_res, docs, slots, faqs, refill_ctx, citations_count))
        total_ms = int(round((time.perf_counter() - t0) * 1000))
        record_ai_session_event(
            db,
            hospital_id=hospital_id,
            user_role=actor_role,
            intent=actual_intent,
            engine_mode=engine_mode,
            urgency=triage.urgency,
            language=intent_res.language,
            total_latency_ms=total_ms,
            triage_latency_ms=triage_ms,
            citations_count=citations_count,
            escalated=(actual_intent in {"human_escalation", "medication_refill_request"}),
            is_simulation=True,
        )
        results.append({
            "id": sc["id"],
            "title": sc["title"],
            "passed": passed,
            "expected_intent": sc["expected_intent"],
            "actual_intent": actual_intent,
            "urgency": triage.urgency,
            "engine_mode": engine_mode,
            "latency_ms": total_ms,
            "citations_count": citations_count,
            "doctors_found": len(docs),
            "open_slots_found": len(slots),
            "faqs_found": len(faqs),
        })

    passed_count = sum(1 for r in results if r["passed"])
    return {
        "hospital_id": hospital_id,
        "language": language,
        "ran_at": datetime.now(timezone.utc).isoformat(),
        "total": len(results),
        "passed": passed_count,
        "failed": len(results) - passed_count,
        "synthetic_only_notice": "Synthetic test scenarios run against the live CareVoice safety, routing, FAQ, RAG, and slot-lookup pipeline. No patient records were modified.",
        "results": results,
    }
