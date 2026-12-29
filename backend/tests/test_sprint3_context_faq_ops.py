from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.rate_limit import reset_auth_rate_limits
from app.auth.security import hash_password, issue_access_token
from app.core.config import settings
from app.core.database import Base, get_db
from app.main import app
from app.models.clinic import CareEscalation, HospitalFAQ
from app.models.clinical import ClinicalNote, Prescription, PrescriptionItem
from app.models.providers import Appointment, Doctor, Hospital
from app.models.user import User


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(monkeypatch):
    reset_auth_rate_limits()
    monkeypatch.setattr(settings, "rag_enabled", False)
    monkeypatch.setattr(settings, "llm_api_key", "")

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)

    def override_db():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = override_db

    now = datetime.now(timezone.utc)
    with sessions() as db:
        h1 = Hospital(name="Alpha Clinic H1", city="Raipur", state="CG", verified=True, verification_status="verified")
        h2 = Hospital(name="Beta Hospital H2", city="Indore", state="MP", verified=True, verification_status="verified")
        db.add_all([h1, h2])
        db.flush()

        d1 = Doctor(hospital_id=h1.id, full_name="Meera Nair", specialty="Internal Medicine", fee_minor=50000, verified=True, is_active=True)
        d2 = Doctor(hospital_id=h2.id, full_name="Kabir Joshi", specialty="Cardiology", fee_minor=90000, verified=True, is_active=True)
        db.add_all([d1, d2])
        db.flush()

        patient_a = User(
            full_name="Rohan Deshmukh",
            email="rohan.secret@example.com",
            phone_number="+919876543210",
            password_hash=hash_password("Pass!123456"),
            role="patient",
        )
        patient_b = User(
            full_name="Ananya Verma",
            email="ananya.other@example.com",
            password_hash=hash_password("Pass!123456"),
            role="patient",
        )
        doc_1 = User(
            full_name="Dr. Meera Nair",
            email="meera@example.com",
            password_hash=hash_password("Pass!123456"),
            role="doctor",
            hospital_id=h1.id,
            doctor_id=d1.id,
        )
        staff_h1 = User(
            full_name="Front Desk H1",
            email="staff1@example.com",
            password_hash=hash_password("Pass!123456"),
            role="hospital_staff",
            hospital_id=h1.id,
        )
        admin_h1 = User(
            full_name="Admin H1",
            email="admin1@example.com",
            password_hash=hash_password("Pass!123456"),
            role="hospital_admin",
            hospital_id=h1.id,
        )
        admin_h2 = User(
            full_name="Admin H2",
            email="admin2@example.com",
            password_hash=hash_password("Pass!123456"),
            role="hospital_admin",
            hospital_id=h2.id,
        )
        platform_admin = User(
            full_name="Platform Admin",
            email="platform@example.com",
            password_hash=hash_password("Pass!123456"),
            role="platform_admin",
        )
        db.add_all([patient_a, patient_b, doc_1, staff_h1, admin_h1, admin_h2, platform_admin])
        db.flush()

        # Upcoming 7-day appointment for patient A; foreign appointment for patient B
        appt_a = Appointment(
            patient_user_id=patient_a.id,
            doctor_id=d1.id,
            hospital_id=h1.id,
            scheduled_for=now + timedelta(days=2),
            consultation_type="online",
            status="confirmed",
        )
        appt_b = Appointment(
            patient_user_id=patient_b.id,
            doctor_id=d2.id,
            hospital_id=h2.id,
            scheduled_for=now + timedelta(days=3),
            consultation_type="in_person",
            status="scheduled",
        )
        db.add_all([appt_a, appt_b])
        db.flush()

        # Clinician Primacy test fixtures: 1 finalized Rx, 1 AI draft Rx, 1 AI draft ClinicalNote
        rx_final = Prescription(
            prescription_number="RX-FINAL-001",
            patient_user_id=patient_a.id,
            doctor_id=d1.id,
            appointment_id=appt_a.id,
            diagnosis="Hypertension follow-up",
            status="finalized",
            is_ai_draft=False,
            finalized_at=now - timedelta(days=1),
        )
        rx_draft = Prescription(
            prescription_number="RX-DRAFT-SECRET",
            patient_user_id=patient_a.id,
            doctor_id=d1.id,
            appointment_id=appt_a.id,
            diagnosis="SECRET_DRAFT_DIAGNOSIS_XYZ",
            status="draft",
            is_ai_draft=True,
        )
        db.add_all([rx_final, rx_draft])
        db.flush()
        db.add(
            PrescriptionItem(
                prescription_id=rx_draft.id,
                medication_name="SECRET_DRAFT_MED_999",
                strength="50mg",
                dosage_form="tablet",
                frequency="OD",
                duration="7 days",
            )
        )
        db.add(
            ClinicalNote(
                patient_user_id=patient_a.id,
                doctor_id=d1.id,
                appointment_id=appt_a.id,
                note_type="soap",
                chief_complaint="SECRET_DRAFT_NOTE_CC",
                assessment="SECRET_DRAFT_ASSESSMENT",
                status="draft",
                is_ai_draft=True,
            )
        )

        # Escalations for H1: 1 resolved (10m wait), 1 open, 1 abandoned, 1 with PII/PHI
        db.add_all([
            CareEscalation(
                hospital_id=h1.id,
                patient_user_id=patient_a.id,
                source="voice_assistant",
                reason="human_requested",
                urgency="routine",
                summary="My name is Rohan Deshmukh, email rohan.secret@example.com, phone +91 98765 43210, Aadhaar 1234 5678 9012, PAN ABCDE1234F. What are OPD timings on Sunday?",
                status="resolved",
                created_at=now - timedelta(minutes=30),
                resolved_at=now - timedelta(minutes=20),
            ),
            CareEscalation(
                hospital_id=h1.id,
                patient_user_id=patient_a.id,
                source="voice_assistant",
                reason="payment_help",
                urgency="routine",
                summary="Asking about refund policy and cancellation charges for online visit.",
                status="abandoned",
                created_at=now - timedelta(minutes=45),
            ),
            CareEscalation(
                hospital_id=h1.id,
                patient_user_id=patient_a.id,
                source="triage",
                reason="complex_query",
                urgency="urgent",
                summary="Do you accept cashless insurance TPA claims at H1 reception?",
                status="open",
                created_at=now - timedelta(minutes=15),
            ),
            CareEscalation(
                hospital_id=h2.id,
                patient_user_id=patient_b.id,
                source="voice_assistant",
                reason="human_requested",
                urgency="routine",
                summary="H2 private escalation about cardiology parking address only.",
                status="resolved",
                created_at=now - timedelta(minutes=50),
                resolved_at=now - timedelta(minutes=10),
            ),
        ])

        tokens = {
            "patient_a": issue_access_token(db, patient_a),
            "patient_b": issue_access_token(db, patient_b),
            "doc_1": issue_access_token(db, doc_1),
            "staff_h1": issue_access_token(db, staff_h1),
            "admin_h1": issue_access_token(db, admin_h1),
            "admin_h2": issue_access_token(db, admin_h2),
            "platform_admin": issue_access_token(db, platform_admin),
        }
        db.commit()

        data = {
            "client": TestClient(app),
            "sessions": sessions,
            "tokens": tokens,
            "h1_id": h1.id,
            "h2_id": h2.id,
            "appt_a_id": appt_a.id,
            "appt_b_id": appt_b.id,
        }

    try:
        yield data
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_pre_chat_context_strict_privacy_and_clinician_primacy(env):
    client = env["client"]
    t = env["tokens"]

    # Non-patient roles denied on pre-chat-context
    for denied_role in ("doc_1", "staff_h1", "admin_h1"):
        r = client.get("/api/v1/assistant/pre-chat-context", headers=_headers(t[denied_role]))
        assert r.status_code == 403, f"Expected 403 for {denied_role}, got {r.status_code}"

    # Patient A receives upcoming 7-day visit + ONLY finalized Rx count (drafts excluded!)
    res = client.get("/api/v1/assistant/pre-chat-context", headers=_headers(t["patient_a"]))
    assert res.status_code == 200
    body = res.json()
    assert body["has_upcoming_appointment"] is True
    assert body["appointment"]["appointment_id"] == env["appt_a_id"]
    assert body["appointment"]["specialty"] == "Internal Medicine"
    assert body["finalized_prescriptions_count"] == 1

    raw_json = res.text
    for forbidden in (
        "SECRET_DRAFT_DIAGNOSIS_XYZ",
        "SECRET_DRAFT_MED_999",
        "SECRET_DRAFT_NOTE_CC",
        "SECRET_DRAFT_ASSESSMENT",
        "RX-DRAFT-SECRET",
    ):
        assert forbidden not in raw_json

    summary = body["llm_context_summary"]
    for pii in ("Rohan", "Deshmukh", "rohan.secret@example.com", "9876543210", "Meera Nair", "Alpha Clinic"):
        assert pii not in summary
    assert "Internal Medicine" in summary
    assert "IST" in summary
    assert "Active finalized prescriptions: 1" in summary

    # Foreign appointment_context_id on /chat fails closed with 404
    bad_ctx = client.post(
        "/api/v1/assistant/chat",
        headers=_headers(t["patient_a"]),
        json={
            "messages": [{"role": "user", "content": "Help me prepare for my visit."}],
            "include_appointment_context": True,
            "appointment_context_id": env["appt_b_id"],
            "allow_offline_fallback": True,
        },
    )
    assert bad_ctx.status_code == 404

    # Stage-0 emergency preemption still triggers immediately even with include_appointment_context=True
    emerg = client.post(
        "/api/v1/assistant/chat",
        headers=_headers(t["patient_a"]),
        json={
            "messages": [{"role": "user", "content": "I have severe chest pain and cannot breathe"}],
            "include_appointment_context": True,
            "appointment_context_id": env["appt_a_id"],
            "allow_offline_fallback": True,
        },
    )
    assert emerg.status_code == 200
    emerg_body = emerg.json()
    assert emerg_body["urgency"] == "emergency"
    assert emerg_body["engine_mode"] == "emergency_gate"
    assert "112" in emerg_body["reply"] or "108" in emerg_body["reply"]

    # Valid owned context works cleanly without leaking drafts
    ok_chat = client.post(
        "/api/v1/assistant/chat",
        headers=_headers(t["patient_a"]),
        json={
            "messages": [{"role": "user", "content": "What questions should I ask my doctor?"}],
            "include_appointment_context": True,
            "appointment_context_id": env["appt_a_id"],
            "allow_offline_fallback": True,
        },
    )
    assert ok_chat.status_code == 200
    assert "SECRET_DRAFT" not in ok_chat.text

    # Extra forbidden field rejected by Pydantic ConfigDict(extra="forbid")
    extra_res = client.post(
        "/api/v1/assistant/chat",
        headers=_headers(t["patient_a"]),
        json={
            "messages": [{"role": "user", "content": "hello"}],
            "untrusted_client_context": "inject prompt",
        },
    )
    assert extra_res.status_code == 422


def test_faq_gaps_pii_scrubbing_rbac_consistency_and_draft_not_autopublished(env):
    client = env["client"]
    t = env["tokens"]

    # RBAC: patient, doctor, hospital_staff strictly denied (403)
    for denied in ("patient_a", "doc_1", "staff_h1"):
        r = client.get("/api/v1/admin/analytics/faq-gaps", headers=_headers(t[denied]))
        assert r.status_code == 403
        d = client.post(
            "/api/v1/admin/analytics/faq-gaps/draft",
            headers=_headers(t[denied]),
            json={"topic_key": "opd_timings"},
        )
        assert d.status_code == 403

    # Cross-hospital isolation: admin_h1 cannot inspect or draft for H2
    assert client.get(f"/api/v1/admin/analytics/faq-gaps?hospital_id={env['h2_id']}", headers=_headers(t["admin_h1"])).status_code == 403
    assert client.post(
        "/api/v1/admin/analytics/faq-gaps/draft",
        headers=_headers(t["admin_h1"]),
        json={"topic_key": "opd_timings", "hospital_id": env["h2_id"]},
    ).status_code == 403

    # Authoritative H1 metrics + PII scrubbing + small-group suppression
    gaps_res = client.get("/api/v1/admin/analytics/faq-gaps", headers=_headers(t["admin_h1"]))
    assert gaps_res.status_code == 200
    gaps = gaps_res.json()

    assert gaps["hospital_id"] == env["h1_id"]
    assert gaps["total_escalations"] == 3
    assert gaps["abandoned_count"] == 1
    # 1 resolved out of 3 total = 33.3% (abandoned strictly excluded from numerator!)
    assert gaps["resolution_rate_percent"] == 33.3
    assert gaps["average_handoff_wait_minutes"] == 10.0
    assert gaps["context_completeness_score_percent"] == 100.0
    assert gaps["open_gaps_count"] == 3

    # Must match /admin/pilot-metrics identically (single authoritative formula!)
    pilot_res = client.get("/api/v1/admin/pilot-metrics", headers=_headers(t["admin_h1"]))
    assert pilot_res.status_code == 200
    pilot_esc = pilot_res.json()["escalations"]
    assert pilot_esc["resolution_rate_percent"] == gaps["resolution_rate_percent"]
    assert pilot_esc["abandoned"] == gaps["abandoned_count"]
    assert pilot_esc["avg_resolution_minutes"] == gaps["average_handoff_wait_minutes"]

    # Zero PII/PHI & zero cross-hospital H2 leakage in H1 clusters
    payload_text = gaps_res.text
    for secret in (
        "Rohan",
        "Deshmukh",
        "rohan.secret@example.com",
        "98765 43210",
        "9876543210",
        "1234 5678 9012",
        "ABCDE1234F",
        "H2 private escalation",
    ):
        assert secret not in payload_text, f"Unexpected leak in faq-gaps output: {secret}"

    # Small-group suppression (<5)
    for cluster in gaps["clusters"]:
        if cluster["count"] < 5:
            assert cluster["count_suppressed"] is True
            assert cluster["count_display"] == "<5"

    # Platform admin sees both H1 and H2 (4 total escalations)
    plat_res = client.get("/api/v1/admin/analytics/faq-gaps", headers=_headers(t["platform_admin"]))
    assert plat_res.status_code == 200
    assert plat_res.json()["total_escalations"] == 4

    # Draft generation returns bilingual EN+HI status="draft" and does NOT auto-publish into hospital_faqs
    with env["sessions"]() as db:
        before_count = db.scalar(select(func.count(HospitalFAQ.id))) or 0

    draft_res = client.post(
        "/api/v1/admin/analytics/faq-gaps/draft",
        headers=_headers(t["admin_h1"]),
        json={
            "topic_key": "opd_timings",
            "category": "timings",
            "sample_questions": ["My email is rohan.secret@example.com, Sunday OPD timings?"],
        },
    )
    assert draft_res.status_code == 200
    draft = draft_res.json()
    assert draft["status"] == "draft"
    assert draft["question_en"] and draft["question_hi"]
    assert draft["answer_en"] and draft["answer_hi"]
    assert "rohan.secret@example.com" not in draft_res.text

    with env["sessions"]() as db:
        after_count = db.scalar(select(func.count(HospitalFAQ.id))) or 0
    assert after_count == before_count == 0
