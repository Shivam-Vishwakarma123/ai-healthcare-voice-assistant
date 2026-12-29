from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.clinic import CareEscalation, HospitalFAQ
from app.models.conversation import AssistantConversation, AssistantMessage
from app.models.providers import Appointment
from app.models.user import User
from app.services.llm_provider import LLMProviderError, get_llm_provider
from app.services.rag_service import scrub_phi_for_llm

logger = logging.getLogger(__name__)

_NAME_INTRO_RE = re.compile(
    r"\b(?:my name is|i am|this is|patient name[:\s]+)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\b"
)
_EMAIL_EXTRA_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_IN_PHONE_RE = re.compile(r"(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}\b")
_AADHAAR_SPACE_RE = re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b")
_PAN_RE = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.I)

_TOPIC_DEFS: list[tuple[str, str, str, str, re.Pattern[str]]] = [
    (
        "opd_timings",
        "timings",
        "OPD Timings & Walk-In Hours",
        "ओपीडी समय और वॉक-इन घंटे",
        re.compile(r"\b(?:timing|timings|hours|open|closed|sunday|saturday|opd|schedule|morning|evening|समय|कब खुलता)\b", re.I),
    ),
    (
        "fees_billing",
        "billing",
        "Consultation Fees & Billing",
        "परामर्श शुल्क और बिलिंग",
        re.compile(r"\b(?:fee|fees|cost|price|charges|payment|upi|razorpay|invoice|receipt|bill|शुल्क|फीस|भुगतान)\b", re.I),
    ),
    (
        "refund_cancellation",
        "policy",
        "Refunds & Cancellation Policy",
        "रिफंड और रद्दीकरण नीति",
        re.compile(r"\b(?:refund|cancel|cancellation|reschedule|money back|रिफंड|रद्द)\b", re.I),
    ),
    (
        "insurance_cashless",
        "insurance",
        "Insurance & Cashless Claims",
        "बीमा और कैशलेस दावे",
        re.compile(r"\b(?:insurance|cashless|tpa|ayushman|reimburse|claim|बीमा|कैशलेस)\b", re.I),
    ),
    (
        "appointments_booking",
        "appointments",
        "Appointment Booking & Follow-Ups",
        "अपॉइंटमेंट बुकिंग और फ़ॉलो-अप",
        re.compile(r"\b(?:book|slot|appointment|follow.?up|teleconsult|video|visit|अपॉइंटमेंट|बुकिंग)\b", re.I),
    ),
    (
        "prescriptions_refill",
        "pharmacy",
        "Prescriptions & Refill Requests",
        "प्रिस्क्रिप्शन और रिफिल अनुरोध",
        re.compile(r"\b(?:refill|prescription|rx|pharmacy|medicine|tablet|रिफिल|दवा|पर्चा)\b", re.I),
    ),
    (
        "location_contact",
        "contact",
        "Clinic Location, Parking & Contact",
        "क्लिनिक स्थान, पार्किंग और संपर्क",
        re.compile(r"\b(?:address|location|parking|phone|contact|directions|map|पता|संपर्क|पार्किंग)\b", re.I),
    ),
]

_FALLBACK_DRAFTS: dict[str, dict[str, str]] = {
    "opd_timings": {
        "category": "timings",
        "question_en": "What are the clinic OPD timings and walk-in hours?",
        "question_hi": "क्लिनिक के ओपीडी समय और वॉक-इन घंटे क्या हैं?",
        "answer_en": "Please check your clinic's published doctor schedule inside Find Care before visiting. Typical OPD hours vary by specialist; confirm availability or request a reception callback before walk-in visits.",
        "answer_hi": "आने से पहले 'देखभाल खोजें' में प्रकाशित डॉक्टर समय-सारणी देखें। विशेषज्ञ के अनुसार ओपीडी समय अलग हो सकता है; वॉक-इन विज़िट से पहले रिसेप्शन से पुष्टि कर लें।",
    },
    "fees_billing": {
        "category": "billing",
        "question_en": "How much is the consultation fee and how can I pay?",
        "question_hi": "परामर्श शुल्क कितना है और भुगतान कैसे करें?",
        "answer_en": "Each clinician's recorded consultation fee is shown inside Find Care before booking. You can settle invoices securely via the CareVoice Billing workspace and download PDF receipts after confirmation.",
        "answer_hi": "बुकिंग से पहले 'देखभाल खोजें' में प्रत्येक डॉक्टर का परामर्श शुल्क दिखता है। आप CareVoice बिलिंग अनुभाग से सुरक्षित भुगतान करके सत्यापित PDF रसीद डाउनलोड कर सकते हैं।",
    },
    "refund_cancellation": {
        "category": "policy",
        "question_en": "What is the cancellation and refund policy for appointments?",
        "question_hi": "अपॉइंटमेंट रद्दीकरण और रिफंड नीति क्या है?",
        "answer_en": "Cancel upcoming visits inside Appointments before the scheduled slot time. Refunds for eligible cancelled paid visits are reviewed manually by hospital administration and updated in Billing.",
        "answer_hi": "निर्धारित समय से पहले 'अपॉइंटमेंट' अनुभाग से आगामी विज़िट रद्द की जा सकती है। पात्र रद्द भुगतानों के रिफंड की समीक्षा अस्पताल प्रशासन द्वारा की जाती है और स्थिति बिलिंग में दिखती है।",
    },
    "insurance_cashless": {
        "category": "insurance",
        "question_en": "Does the clinic support insurance or cashless claims?",
        "question_hi": "क्या क्लिनिक बीमा या कैशलेस दावे स्वीकार करता है?",
        "answer_en": "Insurance and cashless TPA acceptance depends on the specific hospital facility. Please contact the clinic reception desk before your visit and download official PDF invoices/receipts from Billing for claims.",
        "answer_hi": "बीमा और कैशलेस सुविधा संबंधित अस्पताल पर निर्भर करती है। विज़िट से पहले रिसेप्शन डेस्क से पुष्टि करें और दावों के लिए बिलिंग अनुभाग से PDF रसीद डाउनलोड करें।",
    },
    "appointments_booking": {
        "category": "appointments",
        "question_en": "How do I book or reschedule an appointment?",
        "question_hi": "मैं अपॉइंटमेंट कैसे बुक या समय परिवर्तित करूँ?",
        "answer_en": "Open Find Care to choose a verified doctor and available IST slot. You can reschedule or cancel upcoming visits directly from your Appointments page.",
        "answer_hi": "सत्यापित डॉक्टर और उपलब्ध IST स्लॉट चुनने के लिए 'देखभाल खोजें' खोलें। आप 'अपॉइंटमेंट' पृष्ठ से सीधे समय बदल या रद्द कर सकते हैं।",
    },
    "prescriptions_refill": {
        "category": "pharmacy",
        "question_en": "How can I request a prescription refill or review signed notes?",
        "question_hi": "मैं दवा रिफिल अनुरोध कैसे भेजूं या हस्ताक्षरित पर्चे कहाँ देखूँ?",
        "answer_en": "Signed prescriptions are available in Health Records. Medication refill requests are routed to the clinic team for licensed clinician review — CareVoice AI never changes prescriptions automatically.",
        "answer_hi": "हस्ताक्षरित पर्चे 'स्वास्थ्य रिकॉर्ड' में उपलब्ध हैं। रिफिल अनुरोध चिकित्सक समीक्षा के लिए क्लिनिक टीम को भेजे जाते हैं — AI स्वतः दवा नहीं बदलता।",
    },
    "location_contact": {
        "category": "contact",
        "question_en": "Where is the clinic located and how do I reach the front desk?",
        "question_hi": "क्लिनिक का पता क्या है और रिसेप्शन से कैसे संपर्क करें?",
        "answer_en": "Facility address and listed phone numbers appear on the hospital profile inside Find Care. You can also request a warm callback from the CareVoice assistant if you need reception assistance.",
        "answer_hi": "अस्पताल का पता और संपर्क विवरण 'देखभाल खोजें' में प्रोफ़ाइल पर उपलब्ध हैं। सहायता के लिए आप CareVoice सहायक से कॉलबैक का अनुरोध भी कर सकते हैं।",
    },
}


class FAQDraftLLMOutput(BaseModel):
    question_en: str = Field(min_length=5, max_length=300)
    question_hi: str = Field(min_length=5, max_length=300)
    answer_en: str = Field(min_length=10, max_length=1500)
    answer_hi: str = Field(min_length=10, max_length=1500)
    category: str = Field(default="general", max_length=32)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def scrub_topic_sample(text: str, *, known_names: list[str] | None = None) -> str:
    """Deterministically strips emails, phones, PAN, Aadhaar-like IDs, cards, and names."""
    cleaned = scrub_phi_for_llm(text or "")
    cleaned = _EMAIL_EXTRA_RE.sub("[REDACTED_EMAIL]", cleaned)
    cleaned = _PAN_RE.sub("[REDACTED_PAN]", cleaned)
    cleaned = _AADHAAR_SPACE_RE.sub("[REDACTED_ID]", cleaned)
    cleaned = _IN_PHONE_RE.sub("[REDACTED_PHONE]", cleaned)
    cleaned = _NAME_INTRO_RE.sub(lambda m: m.group(0).replace(m.group(1), "[REDACTED_NAME]"), cleaned)
    for name in known_names or []:
        tok = (name or "").strip()
        if len(tok) >= 3:
            cleaned = re.sub(rf"\b{re.escape(tok)}\b", "[REDACTED_NAME]", cleaned, flags=re.I)
    return re.sub(r"\s+", " ", cleaned).strip()[:240]


def classify_topic(text: str, fallback_reason: str | None = None) -> tuple[str, str, str, str]:
    content = (text or "").strip()
    for key, cat, title_en, title_hi, pat in _TOPIC_DEFS:
        if pat.search(content):
            return key, cat, title_en, title_hi
    if fallback_reason == "payment_help":
        return "fees_billing", "billing", "Consultation Fees & Billing", "परामर्श शुल्क और बिलिंग"
    if fallback_reason == "refill_request":
        return "prescriptions_refill", "pharmacy", "Prescriptions & Refill Requests", "प्रिस्क्रिप्शन और रिफिल अनुरोध"
    if fallback_reason == "post_visit_followup":
        return "appointments_booking", "appointments", "Appointment Booking & Follow-Ups", "अपॉइंटमेंट बुकिंग और फ़ॉलो-अप"
    return "general_clinic_support", "general", "General Clinic Support & Reception", "सामान्य क्लिनिक सहायता व रिसेप्शन"


def compute_escalation_qa_metrics(db: Session, *, scope_hospital_id: int | None = None) -> dict[str, Any]:
    """Single authoritative escalation quality formula shared across admin & pilot endpoints.

    HONESTY INVARIANT: `abandoned` and `dismissed` drop-offs are NEVER counted as resolved.
    """
    query = select(CareEscalation)
    if scope_hospital_id is not None:
        query = query.where(CareEscalation.hospital_id == scope_hospital_id)
    rows = list(db.scalars(query).all())

    counts: dict[str, int] = {}
    durations_min: list[float] = []
    complete_count = 0

    for row in rows:
        status_key = str(row.status or "unknown")
        counts[status_key] = counts.get(status_key, 0) + 1
        if row.status == "resolved" and row.created_at and row.resolved_at:
            delta = (_as_utc(row.resolved_at) - _as_utc(row.created_at)).total_seconds() / 60.0
            if delta >= 0:
                durations_min.append(delta)
        has_summary = bool((row.summary or "").strip()) and len((row.summary or "").strip()) >= 10
        has_reason = bool((row.reason or "").strip())
        has_source = bool((row.source or "").strip())
        if has_summary and has_reason and has_source:
            complete_count += 1

    total = len(rows)
    resolved_count = counts.get("resolved", 0)
    abandoned_count = counts.get("abandoned", 0)
    dismissed_count = counts.get("dismissed", 0)
    open_count = counts.get("open", 0)
    in_review_count = counts.get("in_review", 0)

    resolution_rate_pct = round((resolved_count / total) * 100, 1) if total > 0 else None
    avg_wait_minutes = round(sum(durations_min) / len(durations_min), 1) if durations_min else None
    completeness_pct = round((complete_count / total) * 100, 1) if total > 0 else None

    return {
        "total": total,
        "open": open_count,
        "in_review": in_review_count,
        "resolved": resolved_count,
        "abandoned": abandoned_count,
        "dismissed": dismissed_count,
        "abandoned_count": abandoned_count,
        "resolution_rate_percent": resolution_rate_pct,
        "resolution_rate_note": "Excludes abandoned and dismissed drop-offs from resolved count.",
        "avg_resolution_minutes": avg_wait_minutes,
        "average_handoff_wait_minutes": avg_wait_minutes,
        "context_completeness_score_percent": completeness_pct,
    }


def detect_faq_gap_clusters(
    db: Session,
    *,
    scope_hospital_id: int | None = None,
    max_clusters: int = 10,
) -> dict[str, Any]:
    esc_metrics = compute_escalation_qa_metrics(db, scope_hospital_id=scope_hospital_id)

    esc_q = select(CareEscalation).order_by(CareEscalation.created_at.desc()).limit(250)
    if scope_hospital_id is not None:
        esc_q = esc_q.where(CareEscalation.hospital_id == scope_hospital_id)
    escalations = list(db.scalars(esc_q).all())

    faq_q = select(HospitalFAQ).where(HospitalFAQ.is_active.is_(True))
    if scope_hospital_id is not None:
        faq_q = faq_q.where(HospitalFAQ.hospital_id == scope_hospital_id)
    active_faqs = list(db.scalars(faq_q).all())
    covered_categories = {str(f.category or "").strip().lower() for f in active_faqs}

    # Build known patient names list strictly in memory for deterministic redaction only (never returned!)
    patient_ids = {e.patient_user_id for e in escalations if e.patient_user_id}
    known_names: list[str] = []
    if patient_ids:
        for full_name in db.scalars(select(User.full_name).where(User.id.in_(patient_ids))).all():
            if full_name:
                known_names.append(full_name)
                for part in full_name.split():
                    if len(part) >= 4:
                        known_names.append(part)

    clusters: dict[str, dict[str, Any]] = {}

    def _add_signal(raw_text: str, *, fallback_reason: str | None = None):
        topic_key, category, title_en, title_hi = classify_topic(raw_text, fallback_reason=fallback_reason)
        scrubbed = scrub_topic_sample(raw_text, known_names=known_names)
        entry = clusters.setdefault(
            topic_key,
            {
                "topic_key": topic_key,
                "category": category,
                "title_en": title_en,
                "title_hi": title_hi,
                "count": 0,
                "sample_questions": [],
                "covered_by_faq": category.lower() in covered_categories,
            },
        )
        entry["count"] += 1
        if scrubbed and scrubbed not in entry["sample_questions"] and len(entry["sample_questions"]) < 3:
            entry["sample_questions"].append(scrubbed)

    for esc in escalations:
        _add_signal(esc.summary or "", fallback_reason=esc.reason)

    # Also inspect unanswered/low-confidence patient conversation turns within scope
    conv_q = (
        select(AssistantMessage.content, AssistantConversation.user_id)
        .join(AssistantConversation, AssistantConversation.id == AssistantMessage.conversation_id)
        .where(AssistantMessage.role == "user")
        .order_by(AssistantMessage.created_at.desc())
        .limit(150)
    )
    if scope_hospital_id is not None:
        linked_users_subq = (
            select(Appointment.patient_user_id)
            .where(Appointment.hospital_id == scope_hospital_id)
            .distinct()
        )
        conv_q = conv_q.where(AssistantConversation.user_id.in_(linked_users_subq))
    for content, _uid in db.execute(conv_q).all():
        if content and any(pat.search(content) for *_, pat in _TOPIC_DEFS):
            _add_signal(content)

    ranked = sorted(clusters.values(), key=lambda c: (c["covered_by_faq"], -c["count"], c["topic_key"]))[:max_clusters]
    serialized_clusters = []
    open_gaps_count = 0
    for c in ranked:
        if not c["covered_by_faq"]:
            open_gaps_count += 1
        suppressed = c["count"] < 5
        serialized_clusters.append(
            {
                "topic_key": c["topic_key"],
                "category": c["category"],
                "title_en": c["title_en"],
                "title_hi": c["title_hi"],
                "count": c["count"],
                "count_display": "<5" if suppressed else str(c["count"]),
                "count_suppressed": suppressed,
                "covered_by_faq": c["covered_by_faq"],
                "sample_questions": c["sample_questions"],
            }
        )

    return {
        "hospital_id": scope_hospital_id,
        "average_handoff_wait_minutes": esc_metrics["average_handoff_wait_minutes"],
        "resolution_rate_percent": esc_metrics["resolution_rate_percent"],
        "abandoned_count": esc_metrics["abandoned_count"],
        "context_completeness_score_percent": esc_metrics["context_completeness_score_percent"],
        "total_escalations": esc_metrics["total"],
        "open_gaps_count": open_gaps_count,
        "active_faqs_count": len(active_faqs),
        "escalations_breakdown": esc_metrics,
        "clusters": serialized_clusters,
        "privacy_note": "Topic samples are deterministically scrubbed of PII/PHI; cluster counts below 5 are marked suppressed for privacy.",
    }


async def generate_bilingual_faq_draft(
    *,
    topic_key: str,
    category: str | None = None,
    sample_questions: list[str] | None = None,
    hospital_name: str | None = None,
) -> dict[str, Any]:
    """Generates a bilingual EN+HI FAQ draft (status='draft', NEVER auto-published)."""
    scrubbed_samples = [scrub_topic_sample(q) for q in (sample_questions or []) if (q or "").strip()][:3]
    fallback = _FALLBACK_DRAFTS.get(
        topic_key,
        {
            "category": (category or "general")[:32],
            "question_en": "How can I reach clinic reception for general questions?",
            "question_hi": "सामान्य प्रश्नों के लिए मैं क्लिनिक रिसेप्शन से कैसे संपर्क करूँ?",
            "answer_en": "For non-urgent clinic questions, request a callback via the CareVoice assistant or use the hospital contact details inside Find Care. For medical emergencies, call 112 or 108.",
            "answer_hi": "गैर-आपातकालीन प्रश्नों के लिए CareVoice सहायक से कॉलबैक अनुरोध करें या 'देखभाल खोजें' में अस्पताल संपर्क विवरण देखें। आपातकाल में 112 या 108 पर कॉल करें।",
        },
    )

    try:
        provider = get_llm_provider()
        local_provider = provider.name == "ollama"
        if settings.llm_api_key or local_provider:
            sample_block = "\n".join(f"- {s}" for s in scrubbed_samples) or f"- Topic: {topic_key}"
            messages = [
                {
                    "role": "system",
                    "content": (
                        "You draft non-diagnostic bilingual (English + Hindi) clinic FAQs for CareVoice Health. "
                        "Never give medical diagnoses, drug dosages, or emergency dismissal. "
                        "Keep answers concise, helpful, and operational. Return structured JSON only."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Hospital: {hospital_name or 'CareVoice Partner Clinic'}\n"
                        f"Topic key: {topic_key}\n"
                        f"Category: {category or fallback['category']}\n"
                        f"Redacted sample queries:\n{sample_block}\n"
                        "Draft one accurate bilingual FAQ (question_en, question_hi, answer_en, answer_hi, category)."
                    ),
                },
            ]
            async with httpx.AsyncClient(timeout=min(float(getattr(provider, "timeout", 10.0) or 10.0), 10.0)) as client:
                out = await provider.complete_structured(client, messages, FAQDraftLLMOutput)
            return {
                "topic_key": topic_key,
                "category": (out.category or fallback["category"])[:32],
                "question_en": scrub_topic_sample(out.question_en)[:300],
                "question_hi": out.question_hi.strip()[:300],
                "answer_en": scrub_topic_sample(out.answer_en)[:1500],
                "answer_hi": out.answer_hi.strip()[:1500],
                "status": "draft",
                "generated_by": "llm",
            }
    except (LLMProviderError, httpx.HTTPError, httpx.RequestError, ValueError, Exception) as exc:
        logger.info("FAQ draft falling back to deterministic template (%s)", type(exc).__name__)

    return {
        "topic_key": topic_key,
        "category": (category or fallback["category"])[:32],
        "question_en": fallback["question_en"],
        "question_hi": fallback["question_hi"],
        "answer_en": fallback["answer_en"],
        "answer_hi": fallback["answer_hi"],
        "status": "draft",
        "generated_by": "deterministic_fallback",
    }
