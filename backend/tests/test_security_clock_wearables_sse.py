from __future__ import annotations

import asyncio
import os
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("PAYMENT_MODE", "test")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-for-security-clock-wearables-sse-123456")

from app.auth.rate_limit import reset_auth_rate_limits
from app.auth.security import hash_password
from app.core.database import Base, get_db
from app.main import app
from app.models.clinical import (
    CareReminder,
    ClinicalNote,
    PatientAllergy,
    Prescription,
    PrescriptionItem,
)
from app.models.patient import Patient
from app.models.providers import Appointment, Doctor, Hospital
from app.models.security import AuditLog, NotificationDelivery, UserPasskey
from app.models.user import User
from app.routes.events_routes import stream_live_events
from app.services import totp_service as totp
from app.services.live_events import publish_user_event


def bearer_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestingSession() as db:
        hospital = Hospital(
            name="CareVoice Test Hospital",
            city="Pune",
            state="MH",
            verified=True,
            verification_status="verified",
        )
        db.add(hospital)
        db.flush()

        doctor = Doctor(
            full_name="Dr. Asha Mehta",
            specialty="General Medicine",
            hospital_id=hospital.id,
            fee_minor=50000,
            verified=True,
            is_active=True,
        )
        db.add(doctor)
        db.flush()

        patient_a = User(
            full_name="Sneha Patient",
            email="sneha.test@example.com",
            password_hash=hash_password("StrongPass!123"),
            role="patient",
            is_active=True,
        )
        patient_b = User(
            full_name="Other Patient",
            email="other.test@example.com",
            password_hash=hash_password("StrongPass!123"),
            role="patient",
            is_active=True,
        )
        doctor_user = User(
            full_name="Dr. Asha Mehta",
            email="dr.asha.test@example.com",
            password_hash=hash_password("StrongPass!123"),
            role="doctor",
            hospital_id=hospital.id,
            doctor_id=doctor.id,
            is_active=True,
        )
        staff_user = User(
            full_name="Staff One",
            email="staff.one.test@example.com",
            password_hash=hash_password("StrongPass!123"),
            role="hospital_staff",
            hospital_id=hospital.id,
            is_active=True,
        )
        db.add_all([patient_a, patient_b, doctor_user, staff_user])
        db.flush()

        profile_a = Patient(
            owner_user_id=patient_a.id,
            full_name="Sneha Patient",
            email="sneha.test@example.com",
            age=29,
            gender="female",
            blood_group="O+",
            emergency_contact_name="Raj Patient",
            emergency_contact_relation="Brother",
            emergency_contact_phone="+919876543210",
            chronic_conditions=["Mild Asthma"],
            current_medications=["Salbutamol PRN"],
            abha_id="12-3456-7890-1234",
        )
        db.add(profile_a)

        appt = Appointment(
            patient_user_id=patient_a.id,
            doctor_id=doctor.id,
            hospital_id=hospital.id,
            scheduled_for=datetime.now(timezone.utc) + timedelta(hours=4),
            duration_minutes=30,
            consultation_type="in_person",
            status="confirmed",
        )
        db.add(appt)
        db.flush()

        ids = {
            "hospital_id": hospital.id,
            "doctor_id": doctor.id,
            "patient_a_id": patient_a.id,
            "patient_b_id": patient_b.id,
            "doctor_user_id": doctor_user.id,
            "staff_user_id": staff_user.id,
            "appt_id": appt.id,
        }
        db.commit()

    client = TestClient(app)
    reset_auth_rate_limits()
    try:
        yield client, TestingSession, ids
    finally:
        reset_auth_rate_limits()
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def _login(client: TestClient, email: str, password: str = "StrongPass!123", totp_code: str | None = None):
    body = {"email": email, "password": password}
    if totp_code is not None:
        body["totp_code"] = totp_code
    return client.post("/api/v1/auth/login", json=body)


def test_passkey_exclude_credentials_and_totp_2fa_full_lifecycle(env):
    client, SessionLocal, ids = env

    # Login patient A
    res = _login(client, "sneha.test@example.com")
    assert res.status_code == 200
    token = res.json()["access_token"]
    headers = bearer_headers(token)

    # Seed an active passkey and verify excludeCredentials includes it
    with SessionLocal() as db:
        pk = UserPasskey(
            user_id=ids["patient_a_id"],
            credential_id="YWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4eXo",
            public_key="cHVibGljLWtleQ",
            sign_count=1,
            transports=["internal"],
            device_label="Ubuntu Laptop",
        )
        db.add(pk)
        db.commit()

    opts_res = client.post(
        "/api/v1/auth/passkeys/register/options",
        headers=headers,
        json={"current_password": "StrongPass!123", "device_label": "Pixel Phone"},
    )
    assert opts_res.status_code == 200
    excluded = opts_res.json()["options"].get("excludeCredentials") or []
    assert any(item["id"] == "YWJjZGVmZ2hpamtsbW5vcHFyc3R1dnd4eXo" for item in excluded)

    # TOTP 2FA setup rejects wrong password
    bad_setup = client.post(
        "/api/v1/auth/2fa/setup",
        headers=headers,
        json={"current_password": "WrongPassword!"},
    )
    assert bad_setup.status_code == 403

    # TOTP 2FA setup succeeds with valid password and returns otpauth URI + inline SVG QR
    setup_res = client.post(
        "/api/v1/auth/2fa/setup",
        headers=headers,
        json={"current_password": "StrongPass!123"},
    )
    assert setup_res.status_code == 200
    setup_data = setup_res.json()
    assert setup_data["otpauth_uri"].startswith("otpauth://totp/")
    assert setup_data["qr_svg"].startswith("<svg")
    secret = setup_data["secret_base32"]

    # Rejects invalid 6-digit code on verify-enable
    bad_enable = client.post(
        "/api/v1/auth/2fa/verify-enable",
        headers=headers,
        json={"code": "000000"},
    )
    assert bad_enable.status_code == 400

    # Valid code enables 2FA and returns 8 one-time recovery codes ONCE
    current_step = int(time.time() // 30)
    valid_code = totp.compute_totp(secret, current_step)
    enable_res = client.post(
        "/api/v1/auth/2fa/verify-enable",
        headers=headers,
        json={"code": valid_code},
    )
    assert enable_res.status_code == 200
    enable_data = enable_res.json()
    assert enable_data["enabled"] is True
    backup_codes = enable_data["backup_codes"]
    assert len(backup_codes) == 8
    assert enable_data["backup_codes_remaining"] == 8

    # Password login now requires 2FA
    login_no_2fa = _login(client, "sneha.test@example.com")
    assert login_no_2fa.status_code == 401
    assert login_no_2fa.headers.get("x-2fa-required") == "true"

    # Replaying the exact same step code is rejected
    login_replay = _login(client, "sneha.test@example.com", totp_code=valid_code)
    assert login_replay.status_code == 401

    # Single-use backup recovery code works once and cannot be reused
    first_backup = backup_codes[0]
    login_backup_ok = _login(client, "sneha.test@example.com", totp_code=first_backup)
    assert login_backup_ok.status_code == 200
    login_backup_reuse = _login(client, "sneha.test@example.com", totp_code=first_backup)
    assert login_backup_reuse.status_code == 401

    # Status reflects 7 remaining backup codes
    status_res = client.get("/api/v1/auth/2fa/status", headers=headers)
    assert status_res.status_code == 200
    assert status_res.json()["enabled"] is True
    assert status_res.json()["backup_codes_remaining"] == 7

    # Disable rejects wrong password, succeeds with second backup code
    bad_disable = client.post(
        "/api/v1/auth/2fa/disable",
        headers=headers,
        json={"current_password": "wrong", "code": backup_codes[1]},
    )
    assert bad_disable.status_code == 403

    disable_res = client.post(
        "/api/v1/auth/2fa/disable",
        headers=headers,
        json={"current_password": "StrongPass!123", "code": backup_codes[1]},
    )
    assert disable_res.status_code == 200
    assert disable_res.json()["enabled"] is False

    # Verify audit + notification logs recorded
    with SessionLocal() as db:
        actions = set(
            db.scalars(select(AuditLog.action).where(AuditLog.actor_user_id == ids["patient_a_id"])).all()
        )
        assert "auth.totp.enabled" in actions
        assert "auth.totp.disabled" in actions
        assert "auth.totp.backup_code_used" in actions
        notifs = set(
            db.scalars(
                select(NotificationDelivery.event_type).where(
                    NotificationDelivery.user_id == ids["patient_a_id"]
                )
            ).all()
        )
        assert "totp_enabled" in notifs
        assert "totp_disabled" in notifs


def test_wearables_sync_thresholds_reminders_and_self_reminder(env):
    client, SessionLocal, ids = env
    p_a_headers = bearer_headers(_login(client, "sneha.test@example.com").json()["access_token"])
    p_b_headers = bearer_headers(_login(client, "other.test@example.com").json()["access_token"])
    doc_headers = bearer_headers(_login(client, "dr.asha.test@example.com").json()["access_token"])
    staff_headers = bearer_headers(_login(client, "staff.one.test@example.com").json()["access_token"])

    # Wearable batch sync with normal + anomaly readings
    batch = {
        "readings": [
            {
                "recorded_at": "2026-12-29T08:00:00Z",
                "spo2": 98,
                "heart_rate": 72,
                "systolic_bp": 118,
                "diastolic_bp": 76,
                "blood_glucose": 94,
                "source": "apple_health",
                "device_name": "Watch 9",
                "external_reading_id": "w-norm-1",
            },
            {
                "recorded_at": "2026-12-29T09:00:00Z",
                "spo2": 89,
                "heart_rate": 142,
                "systolic_bp": 186,
                "diastolic_bp": 122,
                "blood_glucose": 320,
                "source": "google_health_connect",
                "device_name": "Band Pro",
                "external_reading_id": "w-anom-1",
            },
        ]
    }
    sync1 = client.post("/api/v1/records/vitals/sync", headers=p_a_headers, json=batch)
    assert sync1.status_code == 200
    d1 = sync1.json()
    assert d1["inserted_count"] == 2
    assert d1["skipped_duplicates_count"] == 0
    assert len(d1["anomalies"]) == 1
    assert "112" in (d1["urgent_guidance_banner"] or "")

    # Idempotent replay inserts 0 and skips 2
    sync2 = client.post("/api/v1/records/vitals/sync", headers=p_a_headers, json=batch)
    assert sync2.status_code == 200
    assert sync2.json()["inserted_count"] == 0
    assert sync2.json()["skipped_duplicates_count"] == 2
    assert sync2.json()["anomalies"] == []

    # Complete appointment -> auto-creates ONE idempotent +24h bilingual post-visit reminder
    comp = client.post(f"/api/v1/providers/appointments/{ids['appt_id']}/complete", headers=doc_headers)
    assert comp.status_code == 200
    client.post(f"/api/v1/providers/appointments/{ids['appt_id']}/complete", headers=doc_headers)

    with SessionLocal() as db:
        rems = db.scalars(
            select(CareReminder).where(CareReminder.appointment_id == ids["appt_id"])
        ).all()
        assert len(rems) == 1
        assert rems[0].message_en and rems[0].message_hi

    # Patient creates a personal self-reminder due immediately -> lazy eval transitions to sent
    past_due = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    self_rem = client.post(
        "/api/v1/patient/reminders",
        headers=p_a_headers,
        json={
            "reminder_type": "medication_adherence",
            "scheduled_for": past_due,
            "channel": "in_app",
            "message_en": "Hydration and evening BP check",
            "message_hi": "पानी पिएँ और शाम का BP जाँचें",
        },
    )
    assert self_rem.status_code == 201
    self_rem_id = self_rem.json()["id"]

    # Foreign patient cannot acknowledge patient A's reminder -> 404
    foreign_ack = client.post(f"/api/v1/patient/reminders/{self_rem_id}/acknowledge", headers=p_b_headers)
    assert foreign_ack.status_code == 404

    # Owner acknowledges reminder
    own_ack = client.post(f"/api/v1/patient/reminders/{self_rem_id}/acknowledge", headers=p_a_headers)
    assert own_ack.status_code == 200
    assert own_ack.json()["status"] == "acknowledged"

    # Overdue reminders counter (>48h) visible to staff/doctor
    with SessionLocal() as db:
        old_rem = CareReminder(
            patient_user_id=ids["patient_a_id"],
            appointment_id=ids["appt_id"],
            hospital_id=ids["hospital_id"],
            reminder_type="post_visit_checkin",
            scheduled_for=datetime.now(timezone.utc) - timedelta(hours=72),
            channel="in_app",
            status="sent",
            message_en="Overdue check-in",
            message_hi="अतिदेय चेक-इन",
        )
        db.add(old_rem)
        db.commit()

    overdue = client.get("/api/v1/providers/reminders/overdue", headers=staff_headers)
    assert overdue.status_code == 200
    assert overdue.json()["overdue_count"] >= 1


def test_emergency_health_card_excludes_drafts_and_returns_valid_pdf(env):
    client, SessionLocal, ids = env
    p_a_headers = bearer_headers(_login(client, "sneha.test@example.com").json()["access_token"])
    staff_headers = bearer_headers(_login(client, "staff.one.test@example.com").json()["access_token"])

    with SessionLocal() as db:
        db.add(
            PatientAllergy(
                patient_user_id=ids["patient_a_id"],
                allergen_or_condition="Penicillin",
                category="allergy",
                severity="severe",
                reaction="Anaphylaxis risk",
                is_active=True,
            )
        )
        # Draft AI prescription MUST NEVER appear
        draft_rx = Prescription(
            patient_user_id=ids["patient_a_id"],
            doctor_id=ids["doctor_id"],
            diagnosis="DRAFT_SECRET_DIAGNOSIS",
            is_ai_draft=True,
            status="draft",
        )
        db.add(draft_rx)
        db.flush()
        db.add(
            PrescriptionItem(
                prescription_id=draft_rx.id,
                medication_name="DRAFT_HIDDEN_MED",
                strength="999mg",
                frequency="OD",
                duration="3 days",
            )
        )
        # Finalized prescription MUST appear
        signed_rx = Prescription(
            patient_user_id=ids["patient_a_id"],
            doctor_id=ids["doctor_id"],
            diagnosis="Seasonal allergic rhinitis",
            is_ai_draft=False,
            status="finalized",
            finalized_at=datetime.now(timezone.utc),
        )
        db.add(signed_rx)
        db.flush()
        db.add(
            PrescriptionItem(
                prescription_id=signed_rx.id,
                medication_name="Cetirizine",
                strength="10mg",
                frequency="0-0-1",
                duration="7 days",
            )
        )
        db.add(
            ClinicalNote(
                patient_user_id=ids["patient_a_id"],
                doctor_id=ids["doctor_id"],
                assessment="DRAFT_NOTE_SECRET",
                is_ai_draft=True,
                status="draft",
            )
        )
        db.commit()

    # Non-patient forbidden
    assert client.get("/api/v1/patients/me/emergency-card/pdf", headers=staff_headers).status_code == 403

    # Default QR omits medication names
    card_no_meds = client.get("/api/v1/patients/me/emergency-card?include_medications=false", headers=p_a_headers)
    assert card_no_meds.status_code == 200
    body = card_no_meds.json()
    assert body["blood_group"] == "O+"
    assert body["qr_svg"].startswith("<svg")
    assert "Cetirizine" not in body["qr_payload_text"]
    assert "DRAFT_HIDDEN_MED" not in str(body)
    assert "DRAFT_NOTE_SECRET" not in str(body)
    assert any(m["medication_name"] == "Cetirizine" for m in body["finalized_medications"])

    # Opt-in QR includes finalized med name only (still never draft)
    card_with_meds = client.get("/api/v1/patients/me/emergency-card?include_medications=true", headers=p_a_headers)
    assert card_with_meds.status_code == 200
    assert "Cetirizine" in card_with_meds.json()["qr_payload_text"]
    assert "DRAFT_HIDDEN_MED" not in card_with_meds.json()["qr_payload_text"]

    # Pocket PDF returns %PDF- bytes with explicit /Title metadata
    pdf_res = client.get("/api/v1/patients/me/emergency-card/pdf?include_medications=true", headers=p_a_headers)
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"].startswith("application/pdf")
    assert pdf_res.headers.get("cache-control") == "no-store"
    pdf_bytes = pdf_res.content
    assert pdf_bytes.startswith(b"%PDF-")
    assert b"CareVoice Emergency Health Card" in pdf_bytes
    assert b"DRAFT_HIDDEN_MED" not in pdf_bytes


def test_sse_stream_auth_and_headers(env):
    client, SessionLocal, ids = env

    # Unauthenticated -> 401
    unauth = client.get("/api/v1/events/stream")
    assert unauth.status_code == 401

    # Direct async verification of StreamingResponse headers & live event delivery (non-blocking)
    class _FakeRequest:
        async def is_disconnected(self):
            return False

    with SessionLocal() as db:
        user = db.get(User, ids["patient_a_id"])

    async def _run_sse_check():
        resp = await stream_live_events(_FakeRequest(), user)
        assert resp.media_type == "text/event-stream"
        assert resp.headers.get("x-accel-buffering") == "no"
        assert "no-cache" in (resp.headers.get("cache-control") or "")
        gen = resp.body_iterator
        first_chunk = await asyncio.wait_for(gen.__anext__(), timeout=2.0)
        assert "event: connected" in first_chunk
        delivered = publish_user_event(user.id, "reminder_due", {"reminder_id": 42})
        assert delivered == 1
        second_chunk = await asyncio.wait_for(gen.__anext__(), timeout=2.0)
        assert "event: reminder_due" in second_chunk
        assert '"reminder_id":42' in second_chunk
        await gen.aclose()

    asyncio.run(_run_sse_check())
