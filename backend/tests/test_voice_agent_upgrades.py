from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.security import get_current_user
from app.core.config import settings
from app.core.database import Base, get_db
from app.main import app
from app.models.clinic import AISessionEvent, CareEscalation, ClinicPilotConfig, HospitalFAQ
from app.models.clinical import ClinicalNote, PatientAllergy, PatientVital, Prescription
from app.models.conversation import AssistantConversation, AssistantMessage
from app.models.providers import Appointment, AppointmentSlotLock, Doctor, DoctorSchedule, Hospital
from app.models.user import User
from app.routes import assistant_routes
from app.services.clinical_service import draft_clinical_note_with_ai
from app.services.voice_agent_orchestrator import (
    classify_healthcare_intent,
    tool_build_warm_handoff_summary,
    tool_find_doctors_with_slots,
    tool_get_patient_followup_context,
    tool_search_clinic_faqs,
)


def _make_env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)

    def override_db():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = override_db

    with sessions() as db:
        h1 = Hospital(
            id=1,
            name="Sunrise Care Clinic",
            city="Bengaluru",
            state="Karnataka",
            departments="General Medicine, Cardiology",
            address="MG Road",
            phone="080-5555-0100",
            verified=True,
            verification_status="verified",
        )
        h2 = Hospital(
            id=2,
            name="Metro Health Hospital",
            city="Mumbai",
            state="Maharashtra",
            departments="Orthopedics",
            verified=True,
            verification_status="verified",
        )
        h_pending = Hospital(
            id=3,
            name="Unverified Clinic",
            city="Delhi",
            state="Delhi",
            verified=False,
            verification_status="pending",
        )
        doc1 = Doctor(
            id=1,
            hospital_id=1,
            full_name="Ananya Rao",
            specialty="General Medicine",
            fee_minor=60000,
            experience_years=10,
            verified=True,
            is_active=True,
            verification_status="verified",
        )
        doc_unverified = Doctor(
            id=2,
            hospital_id=1,
            full_name="Pending Doc",
            specialty="General Medicine",
            fee_minor=40000,
            verified=False,
            is_active=True,
            verification_status="pending",
        )
        db.add_all([h1, h2, h_pending, doc1, doc_unverified])
        db.flush()

        # Schedule across all days of week so IST open slots always exist
        for dow in range(7):
            db.add(
                DoctorSchedule(
                    doctor_id=1,
                    day_of_week=dow,
                    starts_at=time(9, 0),
                    ends_at=time(13, 0),
                    timezone="Asia/Kolkata",
                    consultation_type="in_person",
                    is_active=True,
                )
            )
            db.add(
                DoctorSchedule(
                    doctor_id=1,
                    day_of_week=dow,
                    starts_at=time(14, 0),
                    ends_at=time(17, 0),
                    timezone="Asia/Kolkata",
                    consultation_type="online",
                    is_active=True,
                )
            )

        db.add(
            ClinicPilotConfig(
                hospital_id=1,
                rollout_phase="pilot_narrow",
                ai_operation_mode="assisted",
                opd_hours_summary="Mon-Sun 9:00 AM - 5:00 PM IST",
                refund_policy_text="Manual review refund policy within 3 business days.",
                agent_greeting_en="Namaste from Sunrise Care Clinic.",
                agent_greeting_hi="सनराइज केयर क्लिनिक में आपका स्वागत है।",
                default_language="en",
                saas_plan_tier="clinic_starter",
                monthly_ai_session_quota=250,
            )
        )
        db.add(
            HospitalFAQ(
                hospital_id=1,
                category="insurance",
                question_en="Do you support cashless insurance?",
                answer_en="Yes, selected TPAs are supported at reception with ID proof.",
                question_hi="क्या कैशलेस बीमा उपलब्ध है?",
                answer_hi="हाँ, चयनित TPA रिसेप्शन पर उपलब्ध हैं।",
                is_active=True,
                is_public=True,
            )
        )
        db.add(
            HospitalFAQ(
                hospital_id=1,
                category="general",
                question_en="Internal staff only protocol",
                answer_en="Secret internal escalation phone tree.",
                is_active=True,
                is_public=False,
            )
        )

        patient1 = User(id=10, full_name="Riya Patient", email="riya@example.com", password_hash="x", role="patient")
        patient2 = User(id=11, full_name="Other Patient", email="other@example.com", password_hash="x", role="patient")
        staff1 = User(id=20, full_name="Desk Staff", email="staff1@example.com", password_hash="x", role="hospital_staff", hospital_id=1)
        admin1 = User(id=30, full_name="Clinic Admin 1", email="admin1@example.com", password_hash="x", role="hospital_admin", hospital_id=1)
        admin2 = User(id=31, full_name="Clinic Admin 2", email="admin2@example.com", password_hash="x", role="hospital_admin", hospital_id=2)
        padmin = User(id=40, full_name="Platform Admin", email="padmin@example.com", password_hash="x", role="platform_admin")
        db.add_all([patient1, patient2, staff1, admin1, admin2, padmin])
        db.commit()

    return engine, sessions, TestClient(app)


def test_intent_router_multilingual_six_workflows():
    assert classify_healthcare_intent("I have fever since 2 days").intent == "symptom_intake_and_guidance"
    assert classify_healthcare_intent("Book an online appointment slot in Bengaluru").intent == "appointment_scheduling_assist"
    assert classify_healthcare_intent("What are your OPD timings and refund policy?").intent == "clinic_faq_and_policy"
    assert classify_healthcare_intent("I need a refill for my blood pressure medicine").intent == "medication_refill_request"
    assert classify_healthcare_intent("Show my upcoming appointments and post-visit summary").intent == "post_visit_followup"
    assert classify_healthcare_intent("Please connect me to human staff for a callback").intent == "human_escalation"
    assert classify_healthcare_intent("मुझे दवा रिफिल करवानी है").intent == "medication_refill_request"
    assert classify_healthcare_intent("OPD का समय क्या है?").intent == "clinic_faq_and_policy"
    assert classify_healthcare_intent("Mujhe staff se baat karna hai").intent == "human_escalation"


def test_emergency_preemption_overrides_workflow_hint():
    engine, sessions, client = _make_env()
    with sessions() as db:
        patient = db.get(User, 10)
    app.dependency_overrides[get_current_user] = lambda: patient
    try:
        resp = client.post(
            "/api/v1/assistant/chat",
            json={
                "messages": [{"role": "user", "content": "I have chest pain and trouble breathing"}],
                "intent_hint": "appointment_scheduling_assist",
                "allow_offline_fallback": True,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["urgency"] == "emergency"
        assert body["intent"] == "emergency_gate"
        assert body["engine_mode"] == "emergency_gate"
        assert "112" in body["reply"]
        assert body["suggested_slots"] == []
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_live_slot_lookup_clinic_faq_refill_and_followup_isolation():
    engine, sessions, client = _make_env()
    with sessions() as db:
        patient1 = db.get(User, 10)
        # Add finalized note and hidden AI draft for patient 1, plus another patient's appointment
        appt_p1 = Appointment(
            patient_user_id=10,
            doctor_id=1,
            hospital_id=1,
            scheduled_for=datetime.now(timezone.utc) + timedelta(days=1),
            consultation_type="in_person",
            status="confirmed",
        )
        appt_p2 = Appointment(
            patient_user_id=11,
            doctor_id=1,
            hospital_id=1,
            scheduled_for=datetime.now(timezone.utc) + timedelta(days=2),
            consultation_type="in_person",
            status="confirmed",
        )
        db.add_all([
            appt_p1,
            appt_p2,
            ClinicalNote(
                patient_user_id=10,
                doctor_id=1,
                chief_complaint="Finalized note",
                assessment="Reviewed",
                is_ai_draft=False,
                status="finalized",
            ),
            ClinicalNote(
                patient_user_id=10,
                doctor_id=1,
                chief_complaint="Hidden AI draft",
                assessment="Draft only",
                is_ai_draft=True,
                status="draft",
            ),
            Prescription(
                prescription_number="RX-20261226-ABC123",
                patient_user_id=10,
                doctor_id=1,
                diagnosis="Routine follow-up",
                is_ai_draft=False,
                status="finalized",
            ),
        ])
        db.commit()

        docs, slots = tool_find_doctors_with_slots(db, query="online doctor slot", consultation_type="online", hospital_id=1)
        assert len(docs) == 1
        assert docs[0].doctor_name == "Ananya Rao"
        assert all(d.doctor_name != "Pending Doc" for d in docs)
        assert len(slots) >= 1
        assert slots[0]["timezone"] == "Asia/Kolkata"

        faqs = tool_search_clinic_faqs(db, query="cashless insurance policy", hospital_id=1)
        assert any(f["category"] == "insurance" for f in faqs)
        assert all("Secret internal" not in f["answer"] for f in faqs)

        followups = tool_get_patient_followup_context(db, user=patient1)
        appt_ids = [i["appointment_id"] for i in followups if i["type"] == "appointment"]
        assert appt_ids == [appt_p1.id]
        rec_summary = next(i for i in followups if i["type"] == "records_summary")
        assert rec_summary["finalized_notes_count"] == 1  # excludes AI draft!
        assert rec_summary["finalized_rx_count"] == 1

    app.dependency_overrides[get_current_user] = lambda: patient1
    try:
        # Booking intent runs live DB slot lookup
        book_resp = client.post(
            "/api/v1/assistant/chat",
            json={"messages": [{"role": "user", "content": "Help me book an appointment slot with a doctor"}]},
        )
        assert book_resp.status_code == 200
        assert book_resp.json()["intent"] == "appointment_scheduling_assist"
        assert book_resp.json()["engine_mode"] == "deterministic_tool"
        assert len(book_resp.json()["suggested_slots"]) >= 1

        # Refill request routes safely without prescribing
        refill_resp = client.post(
            "/api/v1/assistant/chat",
            json={"messages": [{"role": "user", "content": "I need a refill for my regular BP medicine"}]},
        )
        assert refill_resp.status_code == 200
        refill_body = refill_resp.json()
        assert refill_body["intent"] == "medication_refill_request"
        assert refill_body["refill_request"]["reason"] == "refill_request"
        assert refill_body["refill_request"]["last_prescription_ref"] == "RX-20261226-ABC123"
        assert "cannot prescribe" in refill_body["reply"].lower()

        # Verify PII scrubbing in warm handoff summary
        handoff = tool_build_warm_handoff_summary(
            messages=[{"role": "user", "content": "Call me at 9876543210 or email foo@bar.com aadhaar 1234 5678 9012"}],
            intent="human_escalation",
            urgency="routine",
            triage=classify_healthcare_intent("hi") and __import__("app.services.triage_service", fromlist=["evaluate_triage"]).evaluate_triage("mild fever"),
            doctors=[],
        )
        assert "9876543210" not in handoff["summary"]
        assert "foo@bar.com" not in handoff["summary"]
        assert "1234 5678 9012" not in handoff["summary"]
        assert "[REDACTED_PHONE]" in handoff["summary"]
        assert "[REDACTED_EMAIL]" in handoff["summary"]
        assert "[REDACTED_ID]" in handoff["summary"]

        # Verify zero-PHI telemetry events were recorded
        with sessions() as db:
            events = list(db.scalars(select(AISessionEvent)).all())
            assert len(events) >= 2
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_offline_fallback_opt_in_when_llm_unreachable(monkeypatch):
    engine, sessions, client = _make_env()
    with sessions() as db:
        patient = db.get(User, 10)
    app.dependency_overrides[get_current_user] = lambda: patient
    monkeypatch.setattr(settings, "rag_enabled", False)

    def fail_client(*args, **kwargs):
        raise httpx.ConnectError("ollama offline")

    monkeypatch.setattr(assistant_routes.httpx, "AsyncClient", fail_client)
    try:
        resp = client.post(
            "/api/v1/assistant/chat",
            json={
                "messages": [{"role": "user", "content": "Mild headache since morning"}],
                "allow_offline_fallback": True,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["engine_mode"] == "offline_fallback"
        assert body["offline_notice"] is not None
        assert len(body["recommended_doctors"]) >= 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_voice_studio_simulator_followup_reminder_and_cross_tenant_rbac():
    engine, sessions, client = _make_env()
    with sessions() as db:
        admin1 = db.get(User, 30)
        admin2 = db.get(User, 31)
        staff1 = db.get(User, 20)
        patient = db.get(User, 10)
        esc = CareEscalation(
            hospital_id=1,
            patient_user_id=10,
            source="voice_assistant",
            reason="refill_request",
            urgency="routine",
            summary="Synthetic refill request review",
            status="open",
        )
        db.add(esc)
        db.commit()
        esc_id = esc.id

    try:
        # Cross-tenant negative test: Hospital 2 admin cannot run Hospital 1 simulator
        app.dependency_overrides[get_current_user] = lambda: admin2
        cross_resp = client.post("/api/v1/admin/voice-simulator/run", json={"hospital_id": 1, "language": "en"})
        assert cross_resp.status_code == 403

        # Patient cannot run admin simulator
        app.dependency_overrides[get_current_user] = lambda: patient
        pat_resp = client.post("/api/v1/admin/voice-simulator/run", json={"language": "en"})
        assert pat_resp.status_code == 403

        # Hospital 1 admin runs simulator successfully
        app.dependency_overrides[get_current_user] = lambda: admin1
        sim_resp = client.post("/api/v1/admin/voice-simulator/run", json={"language": "en"})
        assert sim_resp.status_code == 200
        sim_body = sim_resp.json()
        assert sim_body["total"] == 8
        assert sim_body["passed"] == 8
        assert sim_body["failed"] == 0

        # Check SaaS AI usage telemetry in pilot-metrics (zero-PHI)
        metrics_resp = client.get("/api/v1/admin/pilot-metrics")
        assert metrics_resp.status_code == 200
        ai_usage = metrics_resp.json()["ai_usage"]
        assert ai_usage["saas_plan_tier"] == "clinic_starter"
        assert ai_usage["monthly_quota"] == 250
        assert ai_usage["simulation_runs_this_month"] == 8

        # Cross-tenant follow-up reminder blocked for Hospital 2 admin
        app.dependency_overrides[get_current_user] = lambda: admin2
        cross_remind = client.post(f"/api/v1/escalations/{esc_id}/send-followup-reminder")
        assert cross_remind.status_code == 403

        # Hospital 1 staff can send non-PHI follow-up reminder
        app.dependency_overrides[get_current_user] = lambda: staff1
        remind_ok = client.post(f"/api/v1/escalations/{esc_id}/send-followup-reminder")
        assert remind_ok.status_code == 200
        assert remind_ok.json()["sent"] is True
        assert remind_ok.json()["event_type"] == "followup.reminder"

        # Verify public clinic-agent-config returns greeting & workflows without secrets
        pub_cfg = client.get("/api/v1/assistant/clinic-agent-config?hospital_id=1")
        assert pub_cfg.status_code == 200
        assert pub_cfg.json()["agent_greeting_en"] == "Namaste from Sunrise Care Clinic."
        assert pub_cfg.json()["hospital_id"] == 1
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_ai_soap_draft_includes_allergies_vitals_previsit_and_stays_draft():
    engine, sessions, _ = _make_env()
    try:
        with sessions() as db:
            db.add(
                PatientAllergy(
                    patient_user_id=10,
                    allergen_or_condition="Penicillin",
                    category="allergy",
                    severity="severe",
                    is_active=True,
                )
            )
            db.add(
                PatientVital(
                    patient_user_id=10,
                    recorded_at=datetime.now(timezone.utc),
                    bp_systolic=128,
                    bp_diastolic=84,
                    heart_rate=76,
                    spo2=98,
                    temperature_f=99.4,
                    source="clinical_encounter",
                )
            )
            conv = AssistantConversation(
                user_id=10,
                title="Mild fever 2 days",
                urgency_level="routine",
                consent_given=True,
            )
            db.add(conv)
            db.flush()
            db.add(AssistantMessage(conversation_id=conv.id, role="user", content="I have mild fever since 2 days"))
            db.commit()

            draft = draft_clinical_note_with_ai(
                db,
                patient_user_id=10,
                doctor_id=1,
                symptoms_context="Fever 2 days",
                clinician_notes="Mild throat erythema, clear chest.",
            )
            assert draft["is_ai_draft"] is True
            assert draft["status"] == "draft"
            assert "Penicillin (severe)" in draft["allergies_considered"]
            assert any("128/84" in v for v in draft["vitals_included"])
            assert "Mild throat erythema" in draft["history_of_present_illness"]
            assert draft["previsit_source"] is not None
            assert "Penicillin" in draft["plan"]
    finally:
        engine.dispose()
