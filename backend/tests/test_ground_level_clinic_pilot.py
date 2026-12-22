from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.database import Base, get_db
from app.main import app
from app.models.clinic import LOCKED_FORBIDDEN_ACTIONS
from app.models.providers import Doctor, DoctorSchedule, Hospital
from app.models.security import NotificationDelivery
from app.models.user import User
from tests.auth_utils import make_session_token


def _setup_test_env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)

    def override_db():
        with session_factory() as db:
            yield db

    with session_factory() as db:
        hosp_a = Hospital(
            name="Verified Clinic Alpha",
            city="Raipur",
            state="Chhattisgarh",
            departments="General Medicine, Pediatrics",
            description="Synthetic pilot clinic A",
            verified=True,
            verification_status="verified",
        )
        hosp_b = Hospital(
            name="Verified Clinic Beta",
            city="Bilaspur",
            state="Chhattisgarh",
            departments="Cardiology",
            description="Synthetic pilot clinic B",
            verified=True,
            verification_status="verified",
        )
        hosp_unverified = Hospital(
            name="Secret Pending Hospital",
            city="Raipur",
            state="Chhattisgarh",
            departments="General Medicine",
            description="Should never be public",
            verified=False,
            verification_status="pending",
        )
        db.add_all([hosp_a, hosp_b, hosp_unverified])
        db.flush()

        doc_a = Doctor(
            hospital_id=hosp_a.id,
            full_name="Dr. Asha Pilot",
            specialty="General Medicine",
            specialties=["General Medicine"],
            languages="English, Hindi",
            language_list=["English", "Hindi"],
            consultation_types=["in_person", "online"],
            fee_minor=50000,
            verified=True,
            verification_status="verified",
            is_active=True,
            experience_years=8,
            consultation_mode="in_person",
        )
        doc_pending = Doctor(
            hospital_id=hosp_a.id,
            full_name="Dr. Hidden Unverified",
            specialty="General Medicine",
            specialties=["General Medicine"],
            languages="English",
            language_list=["English"],
            consultation_types=["in_person"],
            fee_minor=40000,
            verified=False,
            verification_status="pending",
            is_active=True,
            experience_years=4,
            consultation_mode="in_person",
        )
        db.add_all([doc_a, doc_pending])
        db.flush()

        future_day = (datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(days=2)).date()
        doc_a.schedules.append(
            DoctorSchedule(
                day_of_week=future_day.weekday(),
                starts_at=datetime.strptime("09:00", "%H:%M").time(),
                ends_at=datetime.strptime("11:00", "%H:%M").time(),
                timezone="Asia/Kolkata",
                consultation_type="in_person",
                is_active=True,
            )
        )

        patient_a = User(full_name="Patient Alpha", email="pa@example.com", password_hash="x", role="patient")
        patient_b = User(full_name="Patient Beta", email="pb@example.com", password_hash="x", role="patient")
        staff_a = User(full_name="Staff Alpha", email="sa@example.com", password_hash="x", role="hospital_staff", hospital_id=hosp_a.id)
        staff_b = User(full_name="Staff Beta", email="sb@example.com", password_hash="x", role="hospital_staff", hospital_id=hosp_b.id)
        admin_a = User(full_name="Admin Alpha", email="aa@example.com", password_hash="x", role="hospital_admin", hospital_id=hosp_a.id)
        admin_b = User(full_name="Admin Beta", email="ab@example.com", password_hash="x", role="hospital_admin", hospital_id=hosp_b.id)
        platform_admin = User(full_name="Platform Admin", email="plat@example.com", password_hash="x", role="platform_admin")
        db.add_all([patient_a, patient_b, staff_a, staff_b, admin_a, admin_b, platform_admin])
        db.commit()

        tokens = {
            "patient_a": make_session_token(db, patient_a),
            "patient_b": make_session_token(db, patient_b),
            "staff_a": make_session_token(db, staff_a),
            "staff_b": make_session_token(db, staff_b),
            "admin_a": make_session_token(db, admin_a),
            "admin_b": make_session_token(db, admin_b),
            "platform_admin": make_session_token(db, platform_admin),
        }
        ids = {
            "hosp_a": hosp_a.id,
            "hosp_b": hosp_b.id,
            "hosp_unverified": hosp_unverified.id,
            "doc_a": doc_a.id,
            "doc_pending": doc_pending.id,
            "future_day": future_day.isoformat(),
        }

    app.dependency_overrides[get_db] = override_db
    return engine, session_factory, tokens, ids


def _hdr(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_public_discovery_verified_only_and_no_auth_required():
    engine, _, _, ids = _setup_test_env()
    try:
        with TestClient(app) as client:
            hospitals = client.get("/api/v1/providers/hospitals")
            assert hospitals.status_code == 200
            names = [h["name"] for h in hospitals.json()["items"]]
            assert "Verified Clinic Alpha" in names
            assert "Secret Pending Hospital" not in names

            assert client.get(f"/api/v1/providers/hospitals/{ids['hosp_unverified']}").status_code == 404
            assert client.get(f"/api/v1/providers/hospitals/{ids['hosp_unverified']}/public-info").status_code == 404

            doctors = client.get("/api/v1/providers/doctors")
            assert doctors.status_code == 200
            doc_names = [d["full_name"] for d in doctors.json()["items"]]
            assert "Dr. Asha Pilot" in doc_names
            assert "Dr. Hidden Unverified" not in doc_names
            assert client.get(f"/api/v1/providers/doctors/{ids['doc_pending']}").status_code == 404

            slots = client.get(
                f"/api/v1/providers/doctors/{ids['doc_a']}/available-slots?day={ids['future_day']}&consultation_type=in_person"
            )
            assert slots.status_code == 200
            assert len(slots.json()) == 4

            recs = client.post("/api/v1/providers/recommendations", json={"symptoms": "fever", "city": "Raipur"})
            assert recs.status_code == 200
            assert recs.json()[0]["doctor_name"] == "Dr. Asha Pilot"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_public_triage_multilingual_red_flags():
    engine, _, _, _ = _setup_test_env()
    try:
        with TestClient(app) as client:
            for query in (
                "Severe chest pain and shortness of breath",
                "सीने में तेज दर्द और सांस लेने में दिक्कत",
                "seene mein dard aur saans lene mein takleef",
            ):
                resp = client.post("/api/v1/assistant/triage", json={"text": query})
                assert resp.status_code == 200
                data = resp.json()
                assert data["urgency"] == "emergency"
                assert "112" in data["emergency_numbers"]
                assert "108" in data["emergency_numbers"]

            mh = client.post("/api/v1/assistant/triage", json={"text": "I feel suicidal and hopeless tonight"})
            assert mh.status_code == 200
            assert any("14416" in num for num in mh.json()["emergency_numbers"])
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_pilot_config_faqs_rbac_and_public_slice():
    engine, _, tokens, ids = _setup_test_env()
    try:
        with TestClient(app) as client:
            # Hospital A admin configures pilot & locks forbidden actions
            upd = client.put(
                "/api/v1/admin/pilot-config",
                headers=_hdr(tokens["admin_a"]),
                json={
                    "rollout_phase": "pilot_narrow",
                    "ai_operation_mode": "shadow_review",
                    "opd_hours_summary": "Mon-Sat 9am-5pm IST",
                    "baseline_daily_calls": 40,
                    "baseline_avg_wait_minutes": 18,
                    "staff_champion_name": "Nurse Rekha",
                    "onboarding_checklist_json": {"workflow_map": True, "baseline_captured": True},
                },
            )
            assert upd.status_code == 200
            body = upd.json()
            assert body["rollout_phase"] == "pilot_narrow"
            for locked in LOCKED_FORBIDDEN_ACTIONS:
                assert locked in body["forbidden_actions_json"]

            # Cross-hospital access blocked
            assert (
                client.get(f"/api/v1/admin/pilot-config?hospital_id={ids['hosp_b']}", headers=_hdr(tokens["admin_a"])).status_code
                == 403
            )
            assert (
                client.get("/api/v1/admin/pilot-config", headers=_hdr(tokens["patient_a"])).status_code
                == 403
            )

            # Create one public FAQ and one private FAQ
            pub_faq = client.post(
                "/api/v1/admin/faqs",
                headers=_hdr(tokens["admin_a"]),
                json={
                    "category": "timings",
                    "question_en": "What are OPD timings?",
                    "answer_en": "Mon-Sat 9am to 5pm.",
                    "question_hi": "OPD समय क्या है?",
                    "answer_hi": "सोम-शनि सुबह 9 से शाम 5 बजे तक।",
                    "is_public": True,
                    "is_active": True,
                },
            )
            assert pub_faq.status_code == 201

            priv_faq = client.post(
                "/api/v1/admin/faqs",
                headers=_hdr(tokens["admin_a"]),
                json={
                    "category": "general",
                    "question_en": "Internal staff keybox?",
                    "answer_en": "Never show publicly.",
                    "is_public": False,
                    "is_active": True,
                },
            )
            assert priv_faq.status_code == 201

            # Hospital B admin cannot delete Hospital A's FAQ
            assert (
                client.delete(f"/api/v1/admin/faqs/{pub_faq.json()['id']}", headers=_hdr(tokens["admin_b"])).status_code
                == 403
            )

            # Public info exposes ONLY safe fields & public FAQs (never baseline metrics!)
            pub_info = client.get(f"/api/v1/providers/hospitals/{ids['hosp_a']}/public-info")
            assert pub_info.status_code == 200
            info_json = pub_info.json()
            assert info_json["opd_hours_summary"] == "Mon-Sat 9am-5pm IST"
            assert "baseline_daily_calls" not in info_json
            assert len(info_json["faqs"]) == 1
            assert info_json["faqs"][0]["question_en"] == "What are OPD timings?"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_escalations_isolation_notifications_and_abandoned_metrics():
    engine, session_factory, tokens, ids = _setup_test_env()
    try:
        with TestClient(app) as client:
            # Patient A creates 3 escalations for Hospital A
            e1 = client.post(
                "/api/v1/escalations",
                headers=_hdr(tokens["patient_a"]),
                json={"hospital_id": ids["hosp_a"], "source": "voice_assistant", "reason": "human_requested", "urgency": "routine", "summary": "Need OPD fee help"},
            )
            e2 = client.post(
                "/api/v1/escalations",
                headers=_hdr(tokens["patient_a"]),
                json={"hospital_id": ids["hosp_a"], "source": "voice_assistant", "reason": "low_confidence", "urgency": "routine", "summary": "Unclear reply on lab prep"},
            )
            e3 = client.post(
                "/api/v1/escalations",
                headers=_hdr(tokens["patient_a"]),
                json={"hospital_id": ids["hosp_a"], "source": "booking", "reason": "payment_help", "urgency": "routine", "summary": "Callback about receipt"},
            )
            assert e1.status_code == e2.status_code == e3.status_code == 201

            # Patient isolation: Patient B sees 0 escalations
            assert client.get("/api/v1/escalations/me", headers=_hdr(tokens["patient_b"])).json()["total"] == 0
            assert client.get("/api/v1/escalations/me", headers=_hdr(tokens["patient_a"])).json()["total"] == 3

            # Cross-hospital isolation: Staff B sees 0 and cannot patch Hospital A escalation
            assert client.get("/api/v1/escalations", headers=_hdr(tokens["staff_b"])).json()["total"] == 0
            assert (
                client.patch(
                    f"/api/v1/escalations/{e1.json()['id']}",
                    headers=_hdr(tokens["staff_b"]),
                    json={"status": "resolved"},
                ).status_code
                == 403
            )

            # Staff A resolves e1, marks e2 as abandoned (drop-off), leaves e3 open
            assert client.patch(f"/api/v1/escalations/{e1.json()['id']}", headers=_hdr(tokens["staff_a"]), json={"status": "resolved", "resolution_note": "Called patient"}).status_code == 200
            assert client.patch(f"/api/v1/escalations/{e2.json()['id']}", headers=_hdr(tokens["staff_a"]), json={"status": "abandoned", "resolution_note": "No answer"}).status_code == 200

            # Abandoned MUST NOT be counted as resolved in pilot-metrics!
            metrics = client.get("/api/v1/admin/pilot-metrics", headers=_hdr(tokens["admin_a"]))
            assert metrics.status_code == 200
            esc = metrics.json()["escalations"]
            assert esc["total"] == 3
            assert esc["resolved"] == 1
            assert esc["abandoned"] == 1
            assert esc["open"] == 1
            assert esc["resolution_rate_percent"] == 33.3

            # Patient A received escalation notifications
            with session_factory() as db:
                events = set(db.scalars(select(NotificationDelivery.event_type)).all())
                assert "escalation.created" in events
                assert "escalation.resolved" in events
                assert "escalation.abandoned" in events
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_consent_ledger_and_readiness_secret_safety():
    engine, _, tokens, _ = _setup_test_env()
    try:
        with TestClient(app) as client:
            c1 = client.post(
                "/api/v1/privacy/consents",
                headers=_hdr(tokens["patient_a"]),
                json={"purpose": "ai_chat_storage", "granted": True, "channel": "web_portal"},
            )
            c2 = client.post(
                "/api/v1/privacy/consents",
                headers=_hdr(tokens["patient_a"]),
                json={"purpose": "ai_chat_storage", "granted": False, "channel": "web_portal"},
            )
            assert c1.status_code == c2.status_code == 201

            mine = client.get("/api/v1/privacy/consents/me", headers=_hdr(tokens["patient_a"])).json()
            assert mine["latest"]["ai_chat_storage"]["granted"] is False
            assert len(mine["history"]) == 2
            # Patient B has empty ledger
            assert len(client.get("/api/v1/privacy/consents/me", headers=_hdr(tokens["patient_b"])).json()["history"]) == 0

            # Readiness endpoint NEVER exposes secrets or DB URLs
            readiness = client.get("/api/v1/admin/readiness-status", headers=_hdr(tokens["platform_admin"]))
            assert readiness.status_code == 200
            text_dump = readiness.text
            assert settings.jwt_secret_key not in text_dump
            assert "postgresql://" not in text_dump
            assert "postgresql+psycopg://" not in text_dump
            assert readiness.json()["sip_telephony_phase"] == "not_connected_phase_3"
            assert "razorpay_keys_configured" in readiness.json()
            assert "razorpay_key_secret" not in readiness.json()
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
