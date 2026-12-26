from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.billing import Invoice
from app.models.clinic import AISessionEvent, CareEscalation, ClinicPilotConfig, HospitalFAQ
from app.models.clinical import (
    ClinicalNote,
    MedicalDocument,
    MedicalReport,
    PatientAllergy,
    PatientVital,
    Prescription,
)
from app.models.security import NotificationDelivery as Notification
from app.models.patient import Patient
from app.models.providers import Appointment, Doctor, Hospital
from app.models.user import User
from app.services.ai_safety_spine import (
    evaluate_critical_vitals,
    extract_text_3tier,
    redact_india_pii,
    wrap_untrusted_data,
)
from app.services.triage_service import evaluate_triage
from app.services.voice_agent_orchestrator import (
    _extract_city_hint,
    _extract_consultation_type,
    detect_language,
    tool_find_doctors_with_slots,
    tool_search_clinic_faqs,
)

logger = logging.getLogger(__name__)
_IST = ZoneInfo("Asia/Kolkata")

# Strictly allow-listed non-mutating UI navigation actions per role (OWASP LLM03:2026)
COPILOT_ALLOWED_PAGES: dict[str, set[str]] = {
    "patient": {"Overview", "Find care", "Appointments", "Health records", "Symptom check", "Assistant", "Profile", "Privacy", "Notifications", "Billing"},
    "doctor": {"Doctor workspace", "Appointments", "Notifications", "Find care"},
    "hospital_staff": {"Provider dashboard", "Appointments", "Notifications", "Find care", "Billing"},
    "hospital_admin": {"Provider dashboard", "Administration", "Appointments", "Notifications", "Find care", "Billing"},
    "platform_admin": {"Provider dashboard", "Administration", "Appointments", "Notifications", "Find care", "Billing"},
}

_SPECIALTY_PARSE_MAP: list[tuple[str, tuple[str, ...]]] = [
    ("Cardiology", ("cardio", "heart", "bp", "blood pressure", "dil", "हृदय")),
    ("Dermatology", ("skin", "derma", "rash", "itch", "khujli", "tvacha", "त्वचा", "acne")),
    ("Pediatrics", ("child", "baby", "infant", "kid", "pediatric", "baccha", "बच्चे", "शिशु")),
    ("Women's Health", ("women", "gynec", "gynae", "period", "pregnan", "mahila", "महिला", "स्त्री")),
    ("Orthopedics", ("bone", "joint", "knee", "back pain", "ortho", "haddi", "जोड़", "हड्डी")),
    ("Neurology", ("neuro", "migraine", "headache", "dizziness", "sirdard", "सिरदर्द")),
    ("Gastroenterology", ("stomach", "gastro", "acidity", "digestion", "pet", "पेट")),
    ("Pulmonology", ("lung", "cough", "asthma", "breathing", "pulmo", "khasi", "खांसी")),
    ("ENT", ("ear", "nose", "throat", "sinus", "ent", "kaan", "gala", "गले")),
    ("Psychiatry", ("mental", "stress", "anxiety", "sleep", "depression", "tanav", "तनाव")),
    ("General Medicine", ("fever", "general", "physician", "bukhar", "बुखार", "cold", "viral")),
]

_FREQ_PLAIN_EN: dict[str, str] = {
    "1-0-0": "Once daily in the morning",
    "0-1-0": "Once daily in the afternoon",
    "0-0-1": "Once daily at night",
    "1-0-1": "Twice daily (morning and night)",
    "1-1-1": "Three times daily (morning, afternoon, and night)",
    "sos": "Only when needed (as advised by your doctor)",
    "od": "Once daily",
    "bd": "Twice daily",
    "tds": "Three times daily",
}

_FREQ_PLAIN_HI: dict[str, str] = {
    "1-0-0": "दिन में एक बार सुबह",
    "0-1-0": "दिन में एक बार दोपहर में",
    "0-0-1": "दिन में एक बार रात में",
    "1-0-1": "दिन में दो बार (सुबह और रात)",
    "1-1-1": "दिन में तीन बार (सुबह, दोपहर और रात)",
    "sos": "केवल आवश्यकता होने पर (डॉक्टर की सलाह अनुसार)",
    "od": "दिन में एक बार",
    "bd": "दिन में दो बार",
    "tds": "दिन में तीन बार",
}


def run_global_copilot(
    db: Session,
    *,
    user: User,
    message: str,
    current_page: str | None = None,
    language: str | None = None,
) -> dict[str, Any]:
    """Role-aware, strictly non-mutating Global AI Copilot with Stage-0 emergency preemption."""
    lang = detect_language(message, language)
    hi = lang == "hi"

    triage = evaluate_triage(message)
    if triage.urgency == "emergency" or triage.safety_block:
        return {
            "reply": triage.to_reply(),
            "urgency": triage.urgency,
            "engine_mode": "emergency_gate",
            "role": user.role,
            "language": lang,
            "actions": [],
            "helplines": list(triage.emergency_numbers or ["112", "108"]),
            "mutates_state": False,
            "disclaimer": (
                "आपातकालीन स्थिति में तुरंत 112 या 108 पर कॉल करें।" if hi else "Call 112, 108, or Tele-MANAS 14416 immediately for emergencies."
            ),
        }

    low = (message or "").lower()
    allowed = COPILOT_ALLOWED_PAGES.get(user.role, set())
    actions: list[dict[str, Any]] = []
    tips: list[str] = []

    def _add_nav(target: str, label_en: str, label_hi: str, filters: dict[str, Any] | None = None) -> None:
        if target in allowed and all(a.get("target") != target for a in actions):
            act: dict[str, Any] = {"type": "navigate", "target": target, "label": label_hi if hi else label_en}
            if filters:
                act["filters"] = filters
            actions.append(act)

    if any(k in low for k in ("doctor", "book", "slot", "find care", "specialist", "डॉक्टर", "बुक", "स्लॉट")):
        spec = next((sp for sp, kws in _SPECIALTY_PARSE_MAP if any(kw in low for kw in kws)), "")
        city = _extract_city_hint(message) or ""
        filt = {k: v for k, v in {"specialty": spec, "city": city}.items() if v}
        _add_nav("Find care", f"Open Find Care{f' ({spec})' if spec else ''}", f"देखभाल खोजें खोलें{f' ({spec})' if spec else ''}", filt)
        tips.append(
            "मैं सीधे अपॉइंटमेंट बुक नहीं कर सकता; समीक्षा और पुष्टि के लिए 'देखभाल खोजें' खोलें।"
            if hi
            else "I never auto-book appointments — click below to review verified doctors and confirm a slot yourself."
        )

    if any(k in low for k in ("appointment", "reschedule", "cancel", "अपॉइंटमेंट")):
        _add_nav("Appointments", "Open Appointments", "अपॉइंटमेंट खोलें")

    if any(k in low for k in ("record", "lab", "pdf", "report", "prescription", "rx", "vital", "रिकॉर्ड", "रिपोर्ट", "पर्ची")):
        if user.role == "patient":
            _add_nav("Health records", "Open Health Records", "स्वास्थ्य रिकॉर्ड खोलें")
        elif user.role == "doctor":
            _add_nav("Doctor workspace", "Open Doctor Workspace", "डॉक्टर कार्यक्षेत्र खोलें")

    if any(k in low for k in ("bill", "invoice", "receipt", "pay", "refund", "बिल", "भुगतान")):
        _add_nav("Billing", "Open Billing & Invoices", "बिलिंग खोलें")

    if any(k in low for k in ("privacy", "consent", "dpdp", "delete", "erasure", "गोपनीयता", "सहमति")):
        _add_nav("Privacy", "Open DPDP Privacy Center", "DPDP गोपनीयता केंद्र खोलें")

    if any(k in low for k in ("queue", "escalation", "faq", "pilot", "simulator", "admin", "एडमिन", "कतार")):
        if "Provider dashboard" in allowed:
            _add_nav("Provider dashboard", "Open Clinic Operations", "क्लिनिक संचालन खोलें")
        if "Administration" in allowed:
            _add_nav("Administration", "Open Administration", "प्रशासन खोलें")

    if any(k in low for k in ("symptom", "fever", "cough", "pain", "assistant", "voice", "लक्षण", "बुखार")):
        if "Assistant" in allowed:
            _add_nav("Assistant", "Open Specialty Voice Assistant", "वॉइस सहायक खोलें")
        if "Symptom check" in allowed:
            _add_nav("Symptom check", "Run Symptom Pre-Screen", "लक्षण जाँच करें")

    if not actions:
        # Role-aware sensible defaults
        if user.role == "patient":
            _add_nav("Find care", "Find Verified Doctor", "सत्यापित डॉक्टर खोजें")
            _add_nav("Assistant", "Open Voice Assistant", "वॉइस सहायक खोलें")
            _add_nav("Health records", "View Health Records", "स्वास्थ्य रिकॉर्ड देखें")
        elif user.role == "doctor":
            _add_nav("Doctor workspace", "Open Morning Digest & Charts", "मॉर्निंग डाइजेस्ट व चार्ट खोलें")
            _add_nav("Appointments", "Today's Appointments", "आज के अपॉइंटमेंट")
        elif user.role == "hospital_staff":
            _add_nav("Provider dashboard", "Open Escalation Queue", "कतार देखें")
            _add_nav("Appointments", "Manage Appointments", "अपॉइंटमेंट प्रबंधित करें")
        else:
            _add_nav("Administration", "Open AI Ops & Insights", "AI संचालन व इनसाइट खोलें")
            _add_nav("Provider dashboard", "Open Clinic Operations", "क्लिनिक संचालन खोलें")

    role_note_en = {
        "patient": "patient navigation and non-diagnostic health guidance",
        "doctor": "clinician pre-charting, draft SOAP review, and appointment navigation",
        "hospital_staff": "reception queue review, slot lookup, and escalation drafting",
        "hospital_admin": "hospital-scoped operations analytics and FAQ curation",
        "platform_admin": "platform-wide governance, verification queues, and non-PHI telemetry",
    }.get(user.role, "portal navigation")
    role_note_hi = {
        "patient": "रोगी नेविगेशन और गैर-निदानात्मक स्वास्थ्य मार्गदर्शन",
        "doctor": "डॉक्टर प्री-चार्टिंग, ड्राफ़्ट SOAP समीक्षा और अपॉइंटमेंट",
        "hospital_staff": "रिसेप्शन कतार समीक्षा और स्लॉट खोज",
        "hospital_admin": "अस्पताल संचालन एनालिटिक्स और FAQ प्रबंधन",
        "platform_admin": "प्लेटफ़ॉर्म प्रशासन और गैर-PHI टेलीमेट्री",
    }.get(user.role, "पोर्टल नेविगेशन")

    lead = (
        f"मैं आपकी भूमिका ({user.role}) के लिए केवल सुरक्षित {role_note_hi} कर सकता हूँ। "
        f"मैं बिना आपकी पुष्टि के कोई बुकिंग, बदलाव या संदेश नहीं भेजता।"
        if hi
        else f"Ready to assist within your {user.role} workspace ({role_note_en}). "
        f"I never make autonomous bookings, edits, or messages — pick a safe shortcut below."
    )
    reply = f"{lead} {' '.join(tips)}".strip()

    return {
        "reply": reply,
        "urgency": triage.urgency,
        "engine_mode": "deterministic_copilot",
        "role": user.role,
        "current_page": current_page,
        "language": lang,
        "actions": actions[:4],
        "helplines": [],
        "mutates_state": False,
        "disclaimer": (
            "गैर-निदानात्मक सहायक — कोई स्वचालित बदलाव नहीं करता। आपातकाल में 112/108 पर कॉल करें।"
            if hi
            else "Non-diagnostic navigation copilot — zero autonomous mutations. Call 112/108 for emergencies."
        ),
    }


def build_patient_care_digest(db: Session, *, user: User, language: str = "en") -> dict[str, Any]:
    hi = language == "hi"
    now = datetime.now(timezone.utc)
    upcoming = list(
        db.scalars(
            select(Appointment)
            .where(
                Appointment.patient_user_id == user.id,
                Appointment.scheduled_for >= now - timedelta(hours=1),
                Appointment.status.in_(("scheduled", "confirmed")),
            )
            .order_by(Appointment.scheduled_for.asc())
            .limit(3)
        ).all()
    )
    unread = int(
        db.scalar(
            select(func.count(Notification.id)).where(
                Notification.user_id == user.id,
                Notification.is_read.is_(False),
            )
        )
        or 0
    )
    profile = db.scalar(select(Patient).where(Patient.owner_user_id == user.id))
    latest_vital = db.scalar(
        select(PatientVital)
        .where(PatientVital.patient_user_id == user.id)
        .order_by(PatientVital.recorded_at.desc(), PatientVital.id.desc())
        .limit(1)
    )
    critical = evaluate_critical_vitals(
        bp_systolic=latest_vital.bp_systolic if latest_vital else None,
        bp_diastolic=latest_vital.bp_diastolic if latest_vital else None,
        spo2=latest_vital.spo2 if latest_vital else None,
        heart_rate=latest_vital.heart_rate if latest_vital else None,
        temperature_f=latest_vital.temperature_f if latest_vital else None,
        blood_glucose=latest_vital.blood_glucose if latest_vital else None,
    )

    bullets: list[str] = []
    if upcoming:
        dt = upcoming[0].scheduled_for
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        lbl = dt.astimezone(_IST).strftime("%a %d %b, %I:%M %p IST")
        bullets.append(
            f"अगला अपॉइंटमेंट {lbl} पर है ({len(upcoming)} आगामी विज़िट)।"
            if hi
            else f"Next visit scheduled for {lbl} ({len(upcoming)} upcoming)."
        )
    else:
        bullets.append(
            "कोई आगामी अपॉइंटमेंट नहीं है — 'देखभाल खोजें' से सत्यापित डॉक्टर चुनें।"
            if hi
            else "No upcoming visits booked yet — explore verified clinicians in Find Care."
        )

    if unread > 0:
        bullets.append(
            f"आपके इनबॉक्स में {unread} अपाठित सूचनाएँ हैं।"
            if hi
            else f"You have {unread} unread notification(s) awaiting review."
        )
    elif not profile:
        bullets.append(
            "अपनी स्वास्थ्य प्रोफ़ाइल (आयु/लिंग) जोड़ें ताकि डॉक्टरों को सही संदर्भ मिल सके।"
            if hi
            else "Complete your Health Profile (age/gender) so clinicians see helpful demographics."
        )
    else:
        bullets.append(
            "सभी सूचनाएँ पढ़ी जा चुकी हैं और आपकी प्रोफ़ाइल सक्रिय है।"
            if hi
            else "All notifications are caught up and your health profile is ready."
        )

    if critical["has_critical_alert"]:
        bullets.append(
            f"ध्यान दें: हालिया वाइटल्स सीमा से बाहर हैं ({critical['alerts'][0]['value']}) — शीघ्र समीक्षा करें।"
            if hi
            else f"Heads-up: Your latest vitals triggered a review flag ({critical['alerts'][0]['value']})."
        )
    elif latest_vital:
        bits = []
        if latest_vital.bp_systolic and latest_vital.bp_diastolic:
            bits.append(f"BP {latest_vital.bp_systolic}/{latest_vital.bp_diastolic}")
        if latest_vital.spo2:
            bits.append(f"SpO2 {latest_vital.spo2}%")
        if latest_vital.heart_rate:
            bits.append(f"HR {latest_vital.heart_rate}")
        bullets.append(
            f"हालिया वाइटल्स: {', '.join(bits) or 'दर्ज'} (शैक्षिक संदर्भ)।"
            if hi
            else f"Latest vitals logged: {', '.join(bits) or 'recorded'} (no critical threshold flags)."
        )
    else:
        bullets.append(
            "ट्रेंड देखने के लिए अपने वाइटल्स (BP, SpO2, पल्स) दर्ज करें।"
            if hi
            else "Log resting vitals (BP, SpO2, pulse) to unlock trend safety checks."
        )

    return {
        "generated_at": now.isoformat(),
        "language": "hi" if hi else "en",
        "bullets": bullets[:3],
        "critical_vitals": critical,
        "quick_actions": [
            {"label": "देखभाल खोजें" if hi else "Find Care", "target": "Find care"},
            {"label": "वॉइस सहायक" if hi else "Voice Assistant", "target": "Assistant"},
            {"label": "स्वास्थ्य रिकॉर्ड" if hi else "Health Records", "target": "Health records"},
        ],
        "disclaimer": (
            "केवल शैक्षिक सारांश — चिकित्सीय निदान नहीं।" if hi else "Educational care digest — not a medical diagnosis."
        ),
    }


def parse_ai_care_search(db: Session, *, query: str, language: str | None = None) -> dict[str, Any]:
    """Natural-language EN/HI/Hinglish care finder with Stage-0 emergency preemption."""
    lang = detect_language(query, language)
    hi = lang == "hi"
    triage = evaluate_triage(query)
    if triage.urgency == "emergency" or triage.safety_block:
        return {
            "emergency_bypass": True,
            "urgency": triage.urgency,
            "message": triage.to_reply(),
            "helplines": list(triage.emergency_numbers or ["112", "108"]),
            "parsed_filters": {},
            "recommended_doctors": [],
            "suggested_slots": [],
        }

    low = (query or "").lower()
    specialty = next((sp for sp, kws in _SPECIALTY_PARSE_MAP if any(kw in low for kw in kws)), None)
    city = _extract_city_hint(query)
    consult_type = _extract_consultation_type(query)
    pref_lang = "Hindi" if any(k in low for k in ("hindi", "हिन्दी", "हिंदी")) else ("English" if "english" in low else None)
    time_pref = (
        "evening" if any(k in low for k in ("evening", "sham", "shaam", "शाम"))
        else "morning" if any(k in low for k in ("morning", "subah", "सुबह"))
        else "tomorrow" if any(k in low for k in ("tomorrow", "kal", "कल"))
        else None
    )

    docs, slots = tool_find_doctors_with_slots(
        db,
        query=query,
        specialty=specialty,
        city=city,
        consultation_type=consult_type,
        limit=5,
        slots_per_doctor=3,
    )
    if pref_lang:
        # Filter doctors mentioning Hindi/English only if matches exist, else keep honest fallback
        filtered = [d for d in docs if any(pref_lang.lower() in r.lower() for r in (d.match_reasons or []))]
        if filtered:
            docs = filtered

    return {
        "emergency_bypass": False,
        "urgency": triage.urgency,
        "message": (
            f"फ़िल्टर पार्स किए गए — {len(docs)} सत्यापित डॉक्टर और {len(slots)} खुले IST स्लॉट मिले।"
            if hi
            else f"Parsed your search — found {len(docs)} verified doctor(s) and {len(slots)} open IST slot(s)."
        ),
        "helplines": [],
        "parsed_filters": {
            "specialty": specialty,
            "city": city,
            "language": pref_lang,
            "consultation_type": consult_type,
            "time_preference": time_pref,
        },
        "recommended_doctors": [d.model_dump() for d in docs],
        "suggested_slots": slots,
    }


def explain_medical_document_ai(
    *,
    doc: MedicalDocument,
    patient_user: User,
    language: str = "en",
) -> dict[str, Any]:
    """3-Tier non-AGPL Lab Report & Document Explainer with OWASP LLM01 + India PII redaction."""
    hi = language == "hi"
    extracted = extract_text_3tier(doc.file_path, doc.mime_type)
    safe_raw = redact_india_pii(extracted.text, patient_name=patient_user.full_name)
    wrapped = wrap_untrusted_data("medical-document", safe_raw, max_chars=8000)

    # Extract simple numeric lab values deterministically (only when text truly came from the document)
    verified_values: list[dict[str, str]] = []
    flagged_items: list[str] = []
    if wrapped.clean_text:
        for line in wrapped.clean_text.splitlines():
            m = re.search(
                r"\b(Hemoglobin|Hb|WBC|Platelets?|RBC|Glucose|HbA1c|Creatinine|TSH|Cholesterol|LDL|HDL|Triglycerides?|SpO2|CRP)\b[^0-9]{0,20}(\d+(?:\.\d+)?)\s*([a-zA-Z%/µu]+)?",
                line,
                re.I,
            )
            if m:
                verified_values.append({
                    "parameter": m.group(1),
                    "value": f"{m.group(2)} {m.group(3) or ''}".strip(),
                    "source": extracted.extraction_mode,
                })
            if re.search(r"\b(high|low|elevated|abnormal|positive|critical|borderline)\b", line, re.I):
                flagged_items.append(line.strip()[:160])

    # Fallback: honor pre-existing metadata notes (scrubbed & wrapped)
    if not verified_values and doc.extracted_data and isinstance(doc.extracted_data, dict):
        for flag in (doc.extracted_data.get("abnormal_flags") or [])[:5]:
            flagged_items.append(redact_india_pii(str(flag), patient_name=patient_user.full_name)[:160])

    term_glossary = {
        "Hemoglobin": "Iron-rich protein in red blood cells that carries oxygen." if not hi else "लाल रक्त कोशिकाओं में ऑक्सीजन ले जाने वाला प्रोटीन।",
        "WBC": "White blood cells that help defend against infections." if not hi else "संक्रमण से लड़ने वाली श्वेत रक्त कोशिकाएँ।",
        "Platelet": "Cells that help blood clot properly." if not hi else "रक्त का थक्का बनाने में मदद करने वाली कोशिकाएँ।",
        "Glucose": "Blood sugar level used for energy." if not hi else "ऊर्जा के लिए रक्त शर्करा का स्तर।",
        "HbA1c": "Average blood sugar trend over ~2–3 months." if not hi else "पिछले 2–3 महीनों का औसत ब्लड शुगर स्तर।",
        "TSH": "Thyroid-stimulating hormone regulating metabolism." if not hi else "मेटाबॉलिज़्म नियंत्रित करने वाला थायरॉइड हार्मोन।",
        "Creatinine": "Waste marker often reviewed to assess kidney function." if not hi else "किडनी कार्य के संदर्भ में देखा जाने वाला मार्कर।",
    }
    definitions = [
        {"term": term, "definition": desc}
        for term, desc in term_glossary.items()
        if any(term.lower() in v["parameter"].lower() for v in verified_values)
        or term.lower() in (doc.title + " " + wrapped.clean_text).lower()
    ][:5]

    if extracted.text:
        summary = (
            f"यह दस्तावेज़ ({doc.title}) {extracted.extraction_mode} के माध्यम से पढ़ा गया ({extracted.pages_processed} पृष्ठ)। "
            f"{len(verified_values)} स्रोत-सत्यापित पैरामीटर पहचाने गए। अंतिम व्याख्या केवल आपके डॉक्टर करेंगे।"
            if hi
            else f"Extracted text from '{doc.title}' via {extracted.extraction_mode} ({extracted.pages_processed} page(s)). "
            f"Found {len(verified_values)} source-verified numeric marker(s). Only a licensed clinician can interpret these results in your clinical context."
        )
    else:
        summary = (
            extracted.honest_note
            or "इस फ़ाइल से डिजिटल पाठ नहीं निकाला जा सका — CareVoice कोई मान गढ़ता नहीं है।"
        )

    questions = (
        [
            "मेरे हालिया लक्षणों के संदर्भ में ये मान क्या दर्शाते हैं?",
            "क्या इनमें से किसी मान के लिए दोबारा जांच या फ़ॉलो-अप आवश्यक है?",
            "क्या मुझे अपनी जीवनशैली या आहार में कोई सामान्य बदलाव चर्चा करनी चाहिए?",
        ]
        if hi
        else [
            "How do these readings relate to my symptoms and overall health history?",
            "Do any markers need repeat testing or follow-up monitoring?",
            "Are there routine nutrition or lifestyle topics we should discuss based on this report?",
        ]
    )

    return {
        "document_id": doc.id,
        "title": doc.title,
        "document_type": doc.document_type,
        "extraction_mode": extracted.extraction_mode,
        "pages_processed": extracted.pages_processed,
        "truncated": extracted.truncated,
        "indirect_injection_blocked": wrapped.injection_detected,
        "removed_injection_fragments": wrapped.removed_fragments,
        "pii_redacted": True,
        "language": "hi" if hi else "en",
        "summary": summary,
        "honest_note": extracted.honest_note,
        "verified_values": verified_values[:20],
        "discussion_flags": list(dict.fromkeys(flagged_items))[:6],
        "medical_term_definitions": definitions,
        "questions_for_doctor": questions,
        "disclaimer": (
            "गैर-निदानात्मक शैक्षिक व्याख्या — यह किसी बीमारी का निदान या दवा सलाह नहीं है। मूल रिपोर्ट अपने डॉक्टर को दिखाएँ।"
            if hi
            else "Non-diagnostic educational explanation only — never a disease diagnosis, prescription, or dosage advice. Review the original file with a qualified clinician."
        ),
    }


def explain_finalized_record_ai(
    *,
    note: ClinicalNote | None = None,
    prescription: Prescription | None = None,
    language: str = "en",
) -> dict[str, Any]:
    """Explains ONLY doctor-signed finalized records (strictly rejects drafts)."""
    hi = language == "hi"
    if note is not None:
        if note.is_ai_draft or note.status != "finalized":
            raise PermissionError("Draft clinical notes cannot be explained to patients until E-signed by the doctor.")
        items = []
        if note.chief_complaint:
            items.append({"label": "मुख्य समस्या" if hi else "Visit Reason", "detail": note.chief_complaint})
        if note.assessment:
            items.append({"label": "डॉक्टर का आकलन" if hi else "Clinician Assessment", "detail": note.assessment})
        if note.plan:
            items.append({"label": "उपचार योजना" if hi else "Agreed Plan", "detail": note.plan})
        if note.follow_up_instructions:
            items.append({"label": "फ़ॉलो-अप निर्देश" if hi else "Follow-Up Checklist", "detail": note.follow_up_instructions})
        return {
            "record_type": "clinical_note",
            "record_id": note.id,
            "status": note.status,
            "language": "hi" if hi else "en",
            "headline": f"डॉक्टर-हस्ताक्षरित नोट #{note.id} का सरल सारांश" if hi else f"Plain-Language Guide: Signed Note #{note.id}",
            "checklist": items,
            "disclaimer": (
                "यह डॉक्टर के हस्ताक्षरित नोट का सरल अनुवाद है; इसमें कोई निदान या दवा नहीं जोड़ी गई है।"
                if hi
                else "Plain-language summary of your doctor-signed note. CareVoice never modifies clinical instructions or recommends medications."
            ),
        }

    if prescription is not None:
        if prescription.is_ai_draft or prescription.status != "finalized":
            raise PermissionError("Draft prescriptions cannot be explained to patients until E-signed by the doctor.")
        checklist = []
        freq_map = _FREQ_PLAIN_HI if hi else _FREQ_PLAIN_EN
        for item in (prescription.items or []):
            raw_freq = str(item.frequency or "").strip().lower()
            plain_freq = freq_map.get(raw_freq, str(item.frequency or "As directed by doctor"))
            checklist.append({
                "medication": item.medication_name,
                "strength": item.strength or "",
                "schedule_plain": plain_freq,
                "duration": item.duration or "",
                "instructions": item.instructions or ("डॉक्टर के निर्देश अनुसार" if hi else "As directed by your clinician"),
            })
        return {
            "record_type": "prescription",
            "record_id": prescription.id,
            "prescription_number": prescription.prescription_number,
            "status": prescription.status,
            "language": "hi" if hi else "en",
            "headline": f"हस्ताक्षरित पर्ची {prescription.prescription_number} की सरल मार्गदर्शिका" if hi else f"Plain-Language Schedule: Signed Rx {prescription.prescription_number}",
            "checklist": checklist,
            "disclaimer": (
                "CareVoice दवा की खुराक कभी नहीं बदलता। किसी भी संदेह पर अपने डॉक्टर या फ़ार्मासिस्ट से पूछें।"
                if hi
                else "CareVoice never alters or recommends dosages. Confirm any medication question with your prescribing doctor or pharmacist."
            ),
        }

    raise ValueError("Specify either note_id or prescription_id.")


def build_vitals_ai_insights(
    db: Session,
    *,
    patient_user_id: int,
    language: str = "en",
) -> dict[str, Any]:
    hi = language == "hi"
    rows = list(
        db.scalars(
            select(PatientVital)
            .where(PatientVital.patient_user_id == patient_user_id)
            .order_by(PatientVital.recorded_at.desc(), PatientVital.id.desc())
            .limit(14)
        ).all()
    )
    if not rows:
        return {
            "patient_user_id": patient_user_id,
            "observations_count": 0,
            "critical_evaluation": {"has_critical_alert": False, "highest_severity": "normal", "alerts": [], "helplines": [], "preempt_llm_summary": False},
            "summary": "कोई वाइटल्स दर्ज नहीं हैं। रुझान देखने के लिए कम से कम एक रीडिंग दर्ज करें।" if hi else "No vital sign observations logged yet. Record a resting reading to see threshold safety checks.",
            "follow_up_prompts": ["क्या मुझे घर पर नियमित BP/पल्स मॉनिटरिंग शुरू करनी चाहिए?" if hi else "Should I track resting BP or pulse at home?"],
            "disclaimer": "केवल शैक्षिक रुझान जानकारी — निदान नहीं।" if hi else "Educational vitals overview only — not a medical diagnosis.",
        }

    latest = rows[0]
    crit = evaluate_critical_vitals(
        bp_systolic=latest.bp_systolic,
        bp_diastolic=latest.bp_diastolic,
        spo2=latest.spo2,
        heart_rate=latest.heart_rate,
        temperature_f=latest.temperature_f,
        blood_glucose=latest.blood_glucose,
    )

    bp_vals = [(r.bp_systolic, r.bp_diastolic) for r in rows if r.bp_systolic and r.bp_diastolic]
    spo2_vals = [r.spo2 for r in rows if r.spo2]
    notes: list[str] = []
    if crit["has_critical_alert"]:
        notes.append(crit["alerts"][0]["message_hi" if hi else "message_en"])
    if bp_vals:
        avg_sys = round(sum(x[0] for x in bp_vals) / len(bp_vals))
        avg_dia = round(sum(x[1] for x in bp_vals) / len(bp_vals))
        notes.append(
            f"हालिया {len(bp_vals)} रीडिंग में औसत BP {avg_sys}/{avg_dia} mmHg रहा।"
            if hi
            else f"Across your {len(bp_vals)} recent BP reading(s), average is {avg_sys}/{avg_dia} mmHg."
        )
    if spo2_vals:
        notes.append(
            f"ऑक्सीजन स्तर (SpO2) सीमा {min(spo2_vals)}%–{max(spo2_vals)}% रही।"
            if hi
            else f"Recorded SpO2 ranged from {min(spo2_vals)}% to {max(spo2_vals)}%."
        )

    return {
        "patient_user_id": patient_user_id,
        "observations_count": len(rows),
        "latest_recorded_at": latest.recorded_at.isoformat() if latest.recorded_at else None,
        "critical_evaluation": crit,
        "summary": " ".join(notes),
        "follow_up_prompts": (
            [
                "क्या मेरी हालिया रीडिंग मेरे व्यक्तिगत लक्ष्य के अनुरूप हैं?",
                "अगली विज़िट पर कौन से लक्षण या रीडिंग साथ लाऊँ?",
            ]
            if hi
            else [
                "How do these readings compare with my personal health targets?",
                "Should I keep a morning/evening log before my next consultation?",
            ]
        ),
        "disclaimer": (
            "गैर-निदानात्मक सुरक्षा जाँच — गंभीर सीमा (>180/120 BP या SpO2 <94%) पर तुरंत चिकित्सक / 112-108 से संपर्क करें।"
            if hi
            else "Non-diagnostic threshold check — absolute cutoffs (AHA BP >180/120, SpO2 <94%) are escalation conventions, not standalone diagnoses."
        ),
    }


def build_appointment_ai_prep(
    db: Session,
    *,
    appt: Appointment,
    doctor: Doctor | None,
    language: str = "en",
) -> dict[str, Any]:
    hi = language == "hi"
    allergies = list(
        db.scalars(
            select(PatientAllergy).where(PatientAllergy.patient_user_id == appt.patient_user_id, PatientAllergy.is_active.is_(True))
        ).all()
    )
    docs = list(
        db.scalars(
            select(MedicalDocument)
            .where(MedicalDocument.patient_user_id == appt.patient_user_id)
            .order_by(MedicalDocument.created_at.desc())
            .limit(4)
        ).all()
    )
    latest_vital = db.scalar(
        select(PatientVital)
        .where(PatientVital.patient_user_id == appt.patient_user_id)
        .order_by(PatientVital.recorded_at.desc())
        .limit(1)
    )
    spec = doctor.specialty if doctor else "General Medicine"
    questions = (
        [
            f"{spec} परामर्श के लिए: मेरे लक्षणों की शुरुआत व गंभीरता में क्या पैटर्न महत्वपूर्ण है?",
            "क्या मेरी वर्तमान दवाओं या एलर्जी को देखते हुए कोई सावधानी आवश्यक है?",
            "अगले कदम या फ़ॉलो-अप के लिए मुझे किन चेतावनी संकेतों पर ध्यान देना चाहिए?",
        ]
        if hi
        else [
            f"For {spec}: which symptom changes or triggers are most important to track?",
            "Are there precautions related to my active allergies or current medicines?",
            "Which red-flag signs should prompt an earlier follow-up or urgent care?",
        ]
    )
    checklist = [
        f"Active allergies on chart: {', '.join(a.allergen_or_condition for a in allergies)}" if allergies else "Confirm any drug/food allergies verbally",
        f"Latest vital snapshot: BP {latest_vital.bp_systolic}/{latest_vital.bp_diastolic}" if (latest_vital and latest_vital.bp_systolic) else "Bring recent home BP / temperature log if available",
        *(f"Bring report: {d.title}" for d in docs[:3]),
    ]
    return {
        "appointment_id": appt.id,
        "doctor_name": doctor.full_name if doctor else "Clinician",
        "specialty": spec,
        "language": "hi" if hi else "en",
        "questions_to_ask": questions,
        "checklist_to_bring": checklist,
        "disclaimer": "केवल विज़िट तैयारी मार्गदर्शिका — चिकित्सीय निदान नहीं।" if hi else "Pre-visit preparation checklist only — not medical advice or diagnosis.",
    }


def explain_invoice_ai(*, invoice: Invoice, hospital: Hospital | None, language: str = "en") -> dict[str, Any]:
    hi = language == "hi"
    amount_inr = round((invoice.amount_minor or 0) / 100.0, 2)
    status_map = {
        "paid": ("भुगतान पूर्ण" if hi else "Paid & settled"),
        "unpaid": ("भुगतान लंबित" if hi else "Unpaid — payment due"),
        "refund_requested": ("रिफंड समीक्षा लंबित" if hi else "Refund review requested"),
        "refunded": ("रिफंड पूर्ण" if hi else "Refunded"),
    }
    return {
        "invoice_id": invoice.id,
        "invoice_number": invoice.invoice_number,
        "amount_inr": amount_inr,
        "currency": invoice.currency,
        "status": invoice.status,
        "status_plain": status_map.get(invoice.status, invoice.status),
        "hospital_name": hospital.name if hospital else "CareVoice Clinical Network",
        "summary": (
            f"यह इनवॉइस ({invoice.invoice_number}) ₹{amount_inr:,.2f} ({invoice.currency}) के लिए है। "
            f"सेवा: {invoice.description}। स्थिति: {status_map.get(invoice.status, invoice.status)}।"
            if hi
            else f"Invoice {invoice.invoice_number} is for ₹{amount_inr:,.2f} ({invoice.currency}) covering '{invoice.description}'. "
            f"Verified server status: {status_map.get(invoice.status, invoice.status)}."
        ),
        "refund_policy_note": (
            "किसी भी रद्दीकरण या रिफंड की समीक्षा क्लिनिक बिलिंग डेस्क द्वारा मैन्युअल रूप से की जाती है।"
            if hi
            else "Cancellation and refund requests are reviewed manually by the clinic billing desk before any refund is processed."
        ),
        "disclaimer": "सर्वर-सत्यापित राशि — AI बिल राशि कभी नहीं बदलता।" if hi else "Grounded strictly in verified server-calculated billing totals — AI never modifies or invents charges.",
    }


def build_doctor_morning_digest(db: Session, *, doctor: Doctor, language: str = "en") -> dict[str, Any]:
    hi = language == "hi"
    today_ist = datetime.now(timezone.utc).astimezone(_IST).date()
    start_utc = datetime(today_ist.year, today_ist.month, today_ist.day, 0, 0, tzinfo=_IST).astimezone(timezone.utc)
    end_utc = start_utc + timedelta(days=1)

    appts = list(
        db.scalars(
            select(Appointment)
            .where(
                Appointment.doctor_id == doctor.id,
                Appointment.scheduled_for >= start_utc,
                Appointment.scheduled_for < end_utc,
                Appointment.status.in_(("scheduled", "confirmed")),
            )
            .order_by(Appointment.scheduled_for.asc())
        ).all()
    )
    items = []
    for appt in appts:
        puser = db.get(User, appt.patient_user_id)
        alg_count = int(db.scalar(select(func.count(PatientAllergy.id)).where(PatientAllergy.patient_user_id == appt.patient_user_id, PatientAllergy.is_active.is_(True))) or 0)
        doc_count = int(db.scalar(select(func.count(MedicalDocument.id)).where(MedicalDocument.patient_user_id == appt.patient_user_id)) or 0)
        rep_count = int(db.scalar(select(func.count(MedicalReport.id)).where(MedicalReport.patient_user_id == appt.patient_user_id, MedicalReport.status == "generated")) or 0)
        dt = appt.scheduled_for.replace(tzinfo=timezone.utc) if appt.scheduled_for.tzinfo is None else appt.scheduled_for.astimezone(timezone.utc)
        items.append({
            "appointment_id": appt.id,
            "patient_user_id": appt.patient_user_id,
            "patient_name": puser.full_name if puser else "Patient",
            "scheduled_ist": dt.astimezone(_IST).strftime("%I:%M %p IST"),
            "consultation_type": appt.consultation_type,
            "status": appt.status,
            "active_allergies_count": alg_count,
            "uploaded_docs_count": doc_count,
            "pending_ai_reports_count": rep_count,
            "citations": [
                f"Appointment #{appt.id}",
                *([f"{alg_count} active allergy record(s)"] if alg_count else []),
                *([f"{doc_count} uploaded doc(s)"] if doc_count else []),
                *([f"{rep_count} unreviewed AI report(s)"] if rep_count else []),
            ],
        })
    return {
        "doctor_id": doctor.id,
        "doctor_name": doctor.full_name,
        "date_ist": today_ist.isoformat(),
        "total_appointments_today": len(items),
        "appointments": items,
        "summary": (
            f"आज ({today_ist.isoformat()}) आपके {len(items)} निर्धारित अपॉइंटमेंट हैं।"
            if hi
            else f"You have {len(items)} scheduled/confirmed appointment(s) today ({today_ist.isoformat()} IST)."
        ),
        "disclaimer": "प्री-चार्टिंग सारांश — केवल आपके असाइन किए गए रोगियों के रिकॉर्ड।" if hi else "Draft pre-charting digest grounded strictly in your assigned appointments and records.",
    }


def build_doctor_patient_brief(db: Session, *, doctor: Doctor, patient_user: User, language: str = "en") -> dict[str, Any]:
    hi = language == "hi"
    allergies = list(db.scalars(select(PatientAllergy).where(PatientAllergy.patient_user_id == patient_user.id, PatientAllergy.is_active.is_(True))).all())
    vitals = list(db.scalars(select(PatientVital).where(PatientVital.patient_user_id == patient_user.id).order_by(PatientVital.recorded_at.desc()).limit(3)).all())
    docs = list(db.scalars(select(MedicalDocument).where(MedicalDocument.patient_user_id == patient_user.id).order_by(MedicalDocument.created_at.desc()).limit(5)).all())
    reports = list(db.scalars(select(MedicalReport).where(MedicalReport.patient_user_id == patient_user.id).order_by(MedicalReport.created_at.desc()).limit(3)).all())
    last_note = db.scalar(
        select(ClinicalNote)
        .where(ClinicalNote.patient_user_id == patient_user.id, ClinicalNote.status == "finalized", ClinicalNote.is_ai_draft.is_(False))
        .order_by(ClinicalNote.finalized_at.desc(), ClinicalNote.id.desc())
        .limit(1)
    )
    citations: list[dict[str, str]] = []
    for a in allergies:
        citations.append({"type": "allergy", "ref": f"Allergy #{a.id}", "detail": f"{a.allergen_or_condition} ({a.severity})"})
    for v in vitals[:1]:
        crit = evaluate_critical_vitals(bp_systolic=v.bp_systolic, bp_diastolic=v.bp_diastolic, spo2=v.spo2, heart_rate=v.heart_rate, temperature_f=v.temperature_f, blood_glucose=v.blood_glucose)
        citations.append({"type": "vital", "ref": f"Vital #{v.id}", "detail": f"BP {v.bp_systolic or '?'}/{v.bp_diastolic or '?'}, SpO2 {v.spo2 or '?'}% ({crit['highest_severity']})"})
    for d in docs[:3]:
        citations.append({"type": "document", "ref": f"Doc #{d.id}", "detail": d.title})
    for r in reports[:2]:
        citations.append({"type": "ai_report", "ref": f"Report {r.report_id[:8]}", "detail": f"{r.title} ({r.urgency_level})"})
    if last_note:
        citations.append({"type": "finalized_note", "ref": f"Note #{last_note.id}", "detail": (last_note.assessment or last_note.chief_complaint or "Signed note")[:120]})

    return {
        "patient_user_id": patient_user.id,
        "patient_name": patient_user.full_name,
        "doctor_id": doctor.id,
        "allergies": [f"{a.allergen_or_condition} ({a.severity})" for a in allergies],
        "latest_vitals": (
            {"bp": f"{vitals[0].bp_systolic}/{vitals[0].bp_diastolic}" if (vitals[0].bp_systolic and vitals[0].bp_diastolic) else None, "spo2": vitals[0].spo2, "heart_rate": vitals[0].heart_rate, "temperature_f": vitals[0].temperature_f}
            if vitals else None
        ),
        "pending_ai_reports_count": sum(1 for r in reports if r.status == "generated"),
        "documents_count": len(docs),
        "last_finalized_note_summary": (last_note.assessment or last_note.chief_complaint) if last_note else None,
        "citations": citations,
        "brief_text": (
            f"{patient_user.full_name}: {len(allergies)} सक्रिय एलर्जी, {len(docs)} दस्तावेज़, {sum(1 for r in reports if r.status == 'generated')} लंबित AI रिपोर्ट।"
            if hi
            else f"{patient_user.full_name}: {len(allergies)} active allergy(ies), {len(docs)} uploaded document(s), {sum(1 for r in reports if r.status == 'generated')} pending AI assessment(s)."
        ),
        "disclaimer": "प्री-विज़िट संक्षिप्त संदर्भ — अंतिम नैदानिक निर्णय चिकित्सक का है।" if hi else "Draft clinician pre-visit brief cited directly to DB records — attending clinician holds final judgment.",
    }


def answer_doctor_chart_qa(db: Session, *, patient_user: User, question: str, language: str = "en") -> dict[str, Any]:
    """Strictly grounded Q&A over ONE assigned patient's DB records."""
    low = (question or "").lower()
    hi = language == "hi"
    parts: list[str] = []
    citations: list[str] = []

    if any(k in low for k in ("allergy", "allergies", "reaction", "एलर्जी")) or not parts:
        algs = list(db.scalars(select(PatientAllergy).where(PatientAllergy.patient_user_id == patient_user.id, PatientAllergy.is_active.is_(True))).all())
        if algs and any(k in low for k in ("allergy", "allergies", "reaction", "drug", "एलर्जी")):
            parts.append("Active allergies: " + ", ".join(f"{a.allergen_or_condition} ({a.severity})" for a in algs))
            citations.extend(f"Allergy #{a.id}" for a in algs)
        elif any(k in low for k in ("allergy", "allergies", "एलर्जी")):
            parts.append("No active allergies documented in chart.")

    if any(k in low for k in ("bp", "blood pressure", "vital", "spo2", "pulse", "temp", "glucose", "trend", "वाइटल")):
        vits = list(db.scalars(select(PatientVital).where(PatientVital.patient_user_id == patient_user.id).order_by(PatientVital.recorded_at.desc()).limit(5)).all())
        if vits:
            snaps = [f"{v.bp_systolic or '?'}/{v.bp_diastolic or '?'} mmHg, SpO2 {v.spo2 or '?'}%" for v in vits[:3]]
            parts.append("Recent vitals (newest first): " + " | ".join(snaps))
            citations.extend(f"Vital #{v.id}" for v in vits[:3])
        else:
            parts.append("No vitals logged yet for this patient.")

    if any(k in low for k in ("rx", "prescription", "medication", "medicine", "note", "visit", "दवा", "पर्ची")):
        rxs = list(db.scalars(select(Prescription).where(Prescription.patient_user_id == patient_user.id, Prescription.status == "finalized").order_by(Prescription.created_at.desc()).limit(3)).all())
        if rxs:
            parts.append("Signed Rx: " + ", ".join(f"{r.prescription_number} ({r.diagnosis or 'consult'})" for r in rxs))
            citations.extend(f"Rx #{r.id}" for r in rxs)
        else:
            parts.append("No finalized prescriptions on record.")

    if any(k in low for k in ("lab", "report", "pdf", "doc", "cbc", "ecg", "रिपोर्ट")):
        docs = list(db.scalars(select(MedicalDocument).where(MedicalDocument.patient_user_id == patient_user.id).order_by(MedicalDocument.created_at.desc()).limit(4)).all())
        if docs:
            parts.append("Documents: " + ", ".join(d.title for d in docs))
            citations.extend(f"Doc #{d.id}" for d in docs)

    if not parts:
        parts.append(
            "मैं एलर्जी, हालिया वाइटल्स/BP ट्रेंड, हस्ताक्षरित Rx या अपलोड किए गए लैब दस्तावेज़ों के बारे में उत्तर दे सकता हूँ।"
            if hi
            else "Ask about this patient's active allergies, recent BP/SpO2/vitals trend, signed prescriptions, or uploaded lab documents."
        )

    return {
        "patient_user_id": patient_user.id,
        "answer": " ".join(parts),
        "citations": citations,
        "grounded_in_db": True,
        "disclaimer": "सत्यापित रोगी रिकॉर्ड पर आधारित — AI कोई नया निदान नहीं जोड़ता।" if hi else "Strictly grounded in stored chart records — zero invented clinical facts.",
    }


def assist_staff_escalation(db: Session, *, escalation: CareEscalation, language: str = "en") -> dict[str, Any]:
    hi = language == "hi"
    safe_summary = redact_india_pii(escalation.summary or "")
    docs, slots = tool_find_doctors_with_slots(
        db,
        query=safe_summary,
        hospital_id=escalation.hospital_id,
        limit=2,
        slots_per_doctor=2,
    )
    priority = "high" if escalation.urgency == "urgent" or escalation.reason == "emergency" else "normal"
    draft_en = (
        f"Hello from the clinic desk. We received your {escalation.reason.replace('_', ' ')} request and are reviewing it with our team. "
        + (f"Earliest open IST slot: {slots[0]['display_label']}." if slots else "Our reception team will share the next available slot shortly.")
        + " For medical emergencies, please call 112 or 108 immediately."
    )
    draft_hi = (
        f"क्लिनिक डेस्क से नमस्ते। हमें आपका अनुरोध प्राप्त हुआ है और हमारी टीम इसकी समीक्षा कर रही है। "
        + (f"सबसे पहला खुला IST स्लॉट: {slots[0]['display_label']}।" if slots else "रिसेप्शन टीम शीघ्र ही अगला उपलब्ध स्लॉट साझा करेगी।")
        + " आपातकाल में तुरंत 112 या 108 पर कॉल करें।"
    )
    return {
        "escalation_id": escalation.id,
        "hospital_id": escalation.hospital_id,
        "recommended_priority": priority,
        "sanitized_summary": safe_summary,
        "suggested_slots": slots,
        "draft_reply_en": draft_en,
        "draft_reply_hi": draft_hi,
        "requires_human_send": True,
        "auto_sent": False,
        "disclaimer": "केवल ड्राफ़्ट सुझाव — मानव समीक्षा और क्लिक के बिना कुछ भी भेजा नहीं जाता।" if hi else "Draft reply only — never auto-sent. Review before sending.",
    }


def build_admin_ai_insights(db: Session, *, hospital_id: int | None, language: str = "en") -> dict[str, Any]:
    """Aggregate non-PHI analytics (resolution rate strictly EXCLUDES abandoned drop-offs, <5 suppression)."""
    hi = language == "hi"
    esc_stmt = select(CareEscalation)
    appt_stmt = select(Appointment)
    ev_stmt = select(AISessionEvent).where(AISessionEvent.is_simulation.is_(False))
    if hospital_id is not None:
        esc_stmt = esc_stmt.where(CareEscalation.hospital_id == hospital_id)
        appt_stmt = appt_stmt.where(Appointment.hospital_id == hospital_id)
        ev_stmt = ev_stmt.where(AISessionEvent.hospital_id == hospital_id)

    escalations = list(db.scalars(esc_stmt).all())
    appts_total = len(list(db.scalars(appt_stmt).all()))
    events = list(db.scalars(ev_stmt).all())

    resolved = sum(1 for e in escalations if e.status == "resolved")
    non_abandoned = sum(1 for e in escalations if e.status not in {"abandoned"})
    resolution_rate = round((resolved / non_abandoned) * 100.0, 1) if non_abandoned > 0 else None
    abandoned_count = sum(1 for e in escalations if e.status == "abandoned")
    low_evidence_events = sum(1 for e in events if e.citations_count == 0 and e.intent == "symptom_intake_and_guidance")

    def _suppress(n: int) -> dict[str, Any]:
        return {"count": None if (0 < n < 5) else n, "suppressed": (0 < n < 5)}

    insights: list[str] = []
    if resolution_rate is not None:
        insights.append(
            f"सक्रिय समाधान दर {resolution_rate}% है ({abandoned_count} abandoned मामले गणना से बाहर)।"
            if hi
            else f"Escalation resolution rate is {resolution_rate}% (excluding {abandoned_count} abandoned drop-offs)."
        )
    if low_evidence_events > 0:
        insights.append(
            f"{low_evidence_events} सामान्य प्रश्न बिना RAG उद्धरण के आए — FAQ या सार्वजनिक स्वास्थ्य दस्तावेज़ बढ़ाएँ।"
            if hi
            else f"{low_evidence_events} symptom-intake turn(s) had 0 RAG citations — review approved knowledge coverage & clinic FAQs."
        )
    if not insights:
        insights.append("डेटा संग्रहण जारी है — पर्याप्त गैर-PHI सत्र आने पर स्वचालित सुझाव दिखेंगे।" if hi else "Telemetry is collecting — actionable non-PHI insights will sharpen as session volume grows.")

    return {
        "hospital_id": hospital_id,
        "scope": "hospital" if hospital_id is not None else "platform_global",
        "metrics": {
            "appointments_total": _suppress(appts_total),
            "escalations_total": _suppress(len(escalations)),
            "ai_sessions_total": _suppress(len(events)),
            "low_evidence_sessions": _suppress(low_evidence_events),
            "resolution_rate_pct": resolution_rate,
            "excluded_abandoned_count": _suppress(abandoned_count),
        },
        "insights": insights,
        "privacy_note": "Strictly non-PHI aggregate counts (<5 suppressed, abandoned drop-offs excluded from resolution rate).",
    }


def suggest_admin_faqs(db: Session, *, hospital_id: int, language: str = "en") -> list[dict[str, str]]:
    """Generates reviewable draft bilingual HospitalFAQ cards for missing common clinic topics."""
    hosp = db.get(Hospital, hospital_id)
    h_name = hosp.name if hosp else "Our Clinic"
    existing = list(db.scalars(select(HospitalFAQ).where(HospitalFAQ.hospital_id == hospital_id)).all())
    existing_cats = {e.category.lower() for e in existing}
    cfg = db.scalar(select(ClinicPilotConfig).where(ClinicPilotConfig.hospital_id == hospital_id))

    candidates = [
        {
            "category": "timings",
            "question_en": f"What are the OPD timings at {h_name}?",
            "answer_en": (cfg.opd_hours_summary if cfg and cfg.opd_hours_summary else "Please check live 30-min IST slots in Find Care or contact reception."),
            "question_hi": f"{h_name} में OPD का समय क्या है?",
            "answer_hi": (cfg.opd_hours_summary if cfg and cfg.opd_hours_summary else "कृपया 'देखभाल खोजें' में लाइव 30-मिनट IST स्लॉट देखें या रिसेप्शन से संपर्क करें।"),
        },
        {
            "category": "cancellation",
            "question_en": "What is the cancellation and refund policy?",
            "answer_en": (cfg.refund_policy_text if cfg and cfg.refund_policy_text else "Cancellations are reviewed manually by the clinic billing desk before any refund is processed."),
            "question_hi": "अपॉइंटमेंट रद्दीकरण और रिफंड नीति क्या है?",
            "answer_hi": (cfg.refund_policy_text if cfg and cfg.refund_policy_text else "किसी भी रिफंड से पहले क्लिनिक बिलिंग डेस्क द्वारा मैन्युअल समीक्षा की जाती है।"),
        },
        {
            "category": "insurance",
            "question_en": "Which insurance / cashless options are accepted?",
            "answer_en": "Please confirm your TPA/insurer eligibility directly with reception before your scheduled visit.",
            "question_hi": "कौन से बीमा / कैशलेस विकल्प स्वीकार किए जाते हैं?",
            "answer_hi": "अपनी विज़िट से पहले रिसेप्शन पर TPA/बीमा पात्रता की पुष्टि करें।",
        },
        {
            "category": "emergency",
            "question_en": "What should I do in a medical emergency?",
            "answer_en": "Do not wait for an online reply. Call 112 (Emergency), 108 (Ambulance), or Tele-MANAS 14416 immediately.",
            "question_hi": "आपातकालीन स्थिति में मुझे क्या करना चाहिए?",
            "answer_hi": "ऑनलाइन उत्तर की प्रतीक्षा न करें। तुरंत 112 (आपातकाल), 108 (एम्बुलेंस), या टेली-मानस 14416 पर कॉल करें।",
        },
    ]
    missing = [c for c in candidates if c["category"] not in existing_cats]
    return missing or candidates[:2]
