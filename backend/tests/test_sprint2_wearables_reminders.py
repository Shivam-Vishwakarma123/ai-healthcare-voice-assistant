from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.rate_limit import reset_auth_rate_limits
from app.auth.security import hash_password, issue_access_token
from app.core.database import Base, get_db
from app.main import app
from app.models.clinical import CareReminder, ClinicalNote, PatientVital, Prescription, PrescriptionItem
from app.models.providers import Appointment, Doctor, Hospital
from app.models.security import AuditLog, NotificationDelivery
from app.models.user import User


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env():
    reset_auth_rate_limits()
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

    with sessions() as db:
        h1 = Hospital(name="CareVoice Central H1", city="Raipur", state="CG", verified=True, verification_status="verified")
        h2 = Hospital(name="Other Hospital H2", city="Indore", state="MP", verified=True, verification_status="verified")
        db.add_all([h1, h2])
        db.flush()

        d1 = Doctor(hospital_id=h1.id, full_name="Dr. Asha Rao", specialty="Internal Medicine", fee_minor=50000, verified=True, is_active=True)
        d2 = Doctor(hospital_id=h2.id, full_name="Dr. Vikram Sen", specialty="Cardiology", fee_minor=80000, verified=True, is_active=True)
        db.add_all([d1, d2])
        db.flush()

        patient_a = User(full_name="Patient A", email="pa@example.com", password_hash=hash_password("Pass!123456"), role="patient")
        patient_b = User(full_name="Patient B", email="pb@example.com", password_hash=hash_password("Pass!123456"), role="patient")
        doc_1 = User(full_name="Dr. Asha Rao", email="d1@example.com", password_hash=hash_password("Pass!123456"), role="doctor", hospital_id=h1.id, doctor_id=d1.id)
        staff_h1 = User(full_name="Staff H1", email="s1@example.com", password_hash=hash_password("Pass!123456"), role="hospital_staff", hospital_id=h1.id)
        staff_h2 = User(full_name="Staff H2", email="s2@example.com", password_hash=hash_password("Pass!123456"), role="hospital_staff", hospital_id=h2.id)
        admin_h1 = User(full_name="Admin H1", email="a1@example.com", password_hash=hash_password("Pass!123456"), role="hospital_admin", hospital_id=h1.id)
        admin_h2 = User(full_name="Admin H2", email="a2@example.com", password_hash=hash_password("Pass!123456"), role="hospital_admin", hospital_id=h2.id)
        db.add_all([patient_a, patient_b, doc_1, staff_h1, staff_h2, admin_h1, admin_h2])
        db.flush()

        appt_1 = Appointment(
            patient_user_id=patient_a.id,
            doctor_id=d1.id,
            hospital_id=h1.id,
            scheduled_for=datetime.now(timezone.utc) + timedelta(days=1),
            status="confirmed",
        )
        appt_2 = Appointment(
            patient_user_id=patient_b.id,
            doctor_id=d2.id,
            hospital_id=h2.id,
            scheduled_for=datetime.now(timezone.utc) + timedelta(days=1),
            status="confirmed",
        )
        db.add_all([appt_1, appt_2])
        db.flush()

        tokens = {
            "patient_a": issue_access_token(db, patient_a),
            "patient_b": issue_access_token(db, patient_b),
            "doc_1": issue_access_token(db, doc_1),
            "staff_h1": issue_access_token(db, staff_h1),
            "staff_h2": issue_access_token(db, staff_h2),
            "admin_h1": issue_access_token(db, admin_h1),
            "admin_h2": issue_access_token(db, admin_h2),
        }
        db.commit()

        data = {
            "sessions": sessions,
            "client": TestClient(app),
            "tokens": tokens,
            "h1_id": h1.id,
            "h2_id": h2.id,
            "d1_id": d1.id,
            "d2_id": d2.id,
            "patient_a_id": patient_a.id,
            "patient_b_id": patient_b.id,
            "appt_1_id": appt_1.id,
            "appt_2_id": appt_2.id,
        }

    try:
        yield data
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


# ---------------------------------------------------------------------------
# PART 1: Idempotent Wearable Vitals Sync & Deterministic Threshold Flagging
# ---------------------------------------------------------------------------

def test_wearable_sync_idempotency_thresholds_alerts_and_isolation(env):
    client = env["client"]
    tok_pa = env["tokens"]["patient_a"]
    tok_pb = env["tokens"]["patient_b"]
    tok_doc = env["tokens"]["doc_1"]

    # Non-patient forbidden from patient wearable sync endpoint
    assert client.post(
        "/api/v1/records/vitals/sync",
        json={"readings": [{"recorded_at": "2026-12-29T10:00:00Z", "spo2": 98, "source": "apple_health"}]},
        headers=_headers(tok_doc),
    ).status_code == 403

    # Unknown extra field rejected (extra="forbid")
    assert client.post(
        "/api/v1/records/vitals/sync",
        json={"readings": [{"recorded_at": "2026-12-29T10:00:00Z", "spo2": 98, "bogus": 1}]},
        headers=_headers(tok_pa),
    ).status_code == 422

    batch = {
        "readings": [
            {
                "recorded_at": "2026-12-29T08:00:00Z",
                "spo2": 98,
                "heart_rate": 72,
                "systolic_bp": 118,
                "diastolic_bp": 76,
                "source": "apple_health",
                "device_name": "Apple Watch 9",
                "external_reading_id": "aw-norm-001",
            },
            {
                "recorded_at": "2026-12-29T08:15:00Z",
                "spo2": 89,
                "source": "apple_health",
                "device_name": "Apple Watch 9",
                "external_reading_id": "aw-crit-spo2",
            },
            {
                "recorded_at": "2026-12-29T08:30:00Z",
                "spo2": 93,
                "source": "google_health_connect",
                "device_name": "Pixel Watch",
                "external_reading_id": "ghc-warn-spo2",
            },
            {
                "recorded_at": "2026-12-29T08:45:00Z",
                "heart_rate": 145,
                "source": "wearable_api",
                "external_reading_id": "wa-crit-hr-hi",
            },
            {
                "recorded_at": "2026-12-29T09:00:00Z",
                "heart_rate": 38,
                "source": "wearable_api",
                "external_reading_id": "wa-crit-hr-lo",
            },
            {
                "recorded_at": "2026-12-29T09:15:00Z",
                "systolic_bp": 185,
                "diastolic_bp": 122,
                "source": "manual",
                "external_reading_id": "man-crit-bp",
            },
            {
                "recorded_at": "2026-12-29T09:30:00Z",
                "blood_glucose": 48,
                "source": "wearable_api",
                "external_reading_id": "wa-crit-bg-lo",
            },
            {
                "recorded_at": "2026-12-29T09:45:00Z",
                "blood_glucose": 340,
                "source": "wearable_api",
                "external_reading_id": "wa-crit-bg-hi",
            },
        ],
        "apple_health_samples": [
            {
                "type": "HKQuantityTypeIdentifierOxygenSaturation",
                "value": 0.99,
                "startDate": "2026-12-29T10:00:00Z",
                "sourceName": "Apple Watch 9",
                "uuid": "hk-uuid-001",
            }
        ],
        "health_connect_samples": [
            {
                "recordType": "BloodPressureRecord",
                "systolic": 122,
                "diastolic": 78,
                "time": "2026-12-29T10:15:00Z",
                "deviceModel": "Pixel Watch 3",
                "metadataId": "hc-meta-001",
            }
        ],
    }

    r1 = client.post("/api/v1/records/vitals/sync", json=batch, headers=_headers(tok_pa))
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["inserted_count"] == 10
    assert b1["skipped_duplicates_count"] == 0
    assert len(b1["anomalies"]) == 7
    assert "112" in b1["urgent_guidance_banner"]
    assert "108" in b1["urgent_guidance_banner"]

    # Re-uploading exact same batch inserts ZERO duplicates and generates NO extra alerts.
    r2 = client.post("/api/v1/records/vitals/sync", json=batch, headers=_headers(tok_pa))
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["inserted_count"] == 0
    assert b2["skipped_duplicates_count"] == 10
    assert b2["anomalies"] == []
    assert b2["urgent_guidance_banner"] is None

    # Deduplication by exact (owner, source, recorded_at) even without external_reading_id
    r_ts_dup = client.post(
        "/api/v1/records/vitals/sync",
        json={"readings": [{"recorded_at": "2026-12-29T08:00:00Z", "spo2": 98, "source": "apple_health"}]},
        headers=_headers(tok_pa),
    )
    assert r_ts_dup.status_code == 200
    assert r_ts_dup.json()["skipped_duplicates_count"] == 1
    assert r_ts_dup.json()["inserted_count"] == 0

    # Patient A and assigned doctor see wearable + anomaly fields
    pa_vitals = client.get("/api/v1/records/vitals", headers=_headers(tok_pa))
    assert pa_vitals.status_code == 200
    assert len(pa_vitals.json()) == 10
    assert sum(1 for v in pa_vitals.json() if v["anomaly_flagged"]) == 7

    doc_vitals = client.get(f"/api/v1/records/vitals?patient_user_id={env['patient_a_id']}", headers=_headers(tok_doc))
    assert doc_vitals.status_code == 200
    assert len(doc_vitals.json()) == 10

    # Cross-patient isolation (Patient B cannot read Patient A's vitals)
    assert client.get(
        f"/api/v1/records/vitals?patient_user_id={env['patient_a_id']}",
        headers=_headers(tok_pb),
    ).status_code in (403, 404)

    # Assigned doctor workspace shows flagged wearable vitals count!
    ws = client.get("/api/v1/records/doctor/workspace", headers=_headers(tok_doc))
    assert ws.status_code == 200
    p_row = next(p for p in ws.json()["assigned_patients"] if p["patient_user_id"] == env["patient_a_id"])
    assert p_row["flagged_vitals_count"] >= 1

    # Confirm non-PHI escalation handoff works with source=wearable_vitals
    esc = client.post(
        "/api/v1/escalations",
        json={
            "appointment_id": env["appt_1_id"],
            "source": "wearable_vitals",
            "reason": "vitals_anomaly",
            "urgency": "urgent",
            "summary": "Wearable SpO2 dropped below threshold; requesting clinic review.",
        },
        headers=_headers(tok_pa),
    )
    assert esc.status_code == 201, esc.text

    with env["sessions"]() as db:
        assert db.scalar(select(AuditLog).where(AuditLog.action == "records.vitals.sync")) is not None
        assert db.scalar(select(AuditLog).where(AuditLog.action == "records.vitals.anomaly_flagged")) is not None
        alerts = db.scalars(
            select(NotificationDelivery).where(
                NotificationDelivery.user_id == env["patient_a_id"],
                NotificationDelivery.event_type == "vitals_anomaly_alert",
            )
        ).all()
        assert len(alerts) >= 1  # single batch alert (email+sms), NOT spammed on duplicate replay


# ---------------------------------------------------------------------------
# PART 2: Automated Post-Visit Reminders, Lazy Due Eval, Scoping & Overdue
# ---------------------------------------------------------------------------

def test_care_reminders_automation_lazy_eval_ack_and_scoping(env):
    client = env["client"]
    tok_pa = env["tokens"]["patient_a"]
    tok_pb = env["tokens"]["patient_b"]
    tok_doc = env["tokens"]["doc_1"]
    tok_s1 = env["tokens"]["staff_h1"]
    tok_s2 = env["tokens"]["staff_h2"]

    # 1. Completing appointment auto-creates ONE +24h bilingual post_visit_checkin reminder
    comp_res = client.post(f"/api/v1/providers/appointments/{env['appt_1_id']}/complete", headers=_headers(tok_doc))
    assert comp_res.status_code == 200, comp_res.text
    assert comp_res.json()["status"] == "completed"

    # Re-completing stays idempotent (still 1 reminder)
    comp_res_2 = client.post(f"/api/v1/providers/appointments/{env['appt_1_id']}/complete", headers=_headers(tok_doc))
    assert comp_res_2.status_code == 200

    # 2. Doctor finalizing linked clinical note & prescription does NOT duplicate the reminder
    with env["sessions"]() as db:
        note = ClinicalNote(
            patient_user_id=env["patient_a_id"],
            doctor_id=env["d1_id"],
            appointment_id=env["appt_1_id"],
            chief_complaint="Follow up check",
            is_ai_draft=True,
            status="draft",
        )
        rx = Prescription(
            patient_user_id=env["patient_a_id"],
            doctor_id=env["d1_id"],
            appointment_id=env["appt_1_id"],
            diagnosis="Routine recovery",
            is_ai_draft=True,
            status="draft",
        )
        db.add_all([note, rx])
        db.flush()
        db.add(PrescriptionItem(prescription_id=rx.id, medication_name="Paracetamol", frequency="SOS", duration="3 days"))
        db.commit()
        note_id, rx_id = note.id, rx.id

    assert client.post(f"/api/v1/records/notes/{note_id}/finalize", headers=_headers(tok_doc)).status_code == 200
    assert client.post(f"/api/v1/records/prescriptions/{rx_id}/finalize", headers=_headers(tok_doc)).status_code == 200

    with env["sessions"]() as db:
        rems = db.scalars(select(CareReminder).where(CareReminder.appointment_id == env["appt_1_id"])).all()
        assert len(rems) == 1
        rem_id = rems[0].id
        assert rems[0].status == "pending"
        assert rems[0].message_en and rems[0].message_hi
        # Fast-forward scheduled_for to 50 hours ago so lazy eval transitions pending -> sent AND marks overdue!
        rems[0].scheduled_for = datetime.now(timezone.utc) - timedelta(hours=50)
        db.commit()

    # 3. Overdue list strictly scoped: Hospital 1 staff & Dr. Asha see 1; Hospital 2 staff sees 0!
    ov_h1 = client.get("/api/v1/providers/reminders/overdue", headers=_headers(tok_s1))
    assert ov_h1.status_code == 200
    assert ov_h1.json()["overdue_count"] == 1
    assert "patient_name" not in ov_h1.text and "pa@example.com" not in ov_h1.text  # zero PHI

    ov_doc = client.get("/api/v1/providers/reminders/overdue", headers=_headers(tok_doc))
    assert ov_doc.status_code == 200
    assert ov_doc.json()["overdue_count"] == 1

    ov_h2 = client.get("/api/v1/providers/reminders/overdue", headers=_headers(tok_s2))
    assert ov_h2.status_code == 200
    assert ov_h2.json()["overdue_count"] == 0

    # Patient forbidden from provider overdue endpoint
    assert client.get("/api/v1/providers/reminders/overdue", headers=_headers(tok_pa)).status_code == 403

    # 4. Lazy due evaluation on GET /api/v1/patient/reminders marks pending -> sent + logs notification_deliveries
    pa_rems = client.get("/api/v1/patient/reminders", headers=_headers(tok_pa))
    assert pa_rems.status_code == 200
    rows = pa_rems.json()
    assert len(rows) == 1
    assert rows[0]["status"] == "sent"
    assert rows[0]["is_due"] is True
    assert rows[0]["is_overdue"] is True

    with env["sessions"]() as db:
        assert db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.user_id == env["patient_a_id"],
                NotificationDelivery.event_type == "care_reminder_due",
            )
        ) is not None

    # 5. Cross-patient acknowledge returns 404; owner acknowledge transitions to acknowledged
    assert client.post(f"/api/v1/patient/reminders/{rem_id}/acknowledge", headers=_headers(tok_pb)).status_code == 404
    ack = client.post(f"/api/v1/patient/reminders/{rem_id}/acknowledge", headers=_headers(tok_pa))
    assert ack.status_code == 200
    assert ack.json()["status"] == "acknowledged"
    assert ack.json()["acknowledged_at"] is not None

    # Overdue count drops to 0 after acknowledgment
    assert client.get("/api/v1/providers/reminders/overdue", headers=_headers(tok_s1)).json()["overdue_count"] == 0

    # 6. Manual provider follow-up check-in: cross-hospital 403; authorized hospital 201
    assert client.post(
        f"/api/v1/providers/appointments/{env['appt_1_id']}/reminders",
        json={"reminder_type": "post_visit_checkin"},
        headers=_headers(tok_s2),
    ).status_code == 403

    man_rem = client.post(
        f"/api/v1/providers/appointments/{env['appt_1_id']}/reminders",
        json={"reminder_type": "post_visit_checkin", "channel": "in_app"},
        headers=_headers(tok_s1),
    )
    assert man_rem.status_code == 201, man_rem.text
    assert man_rem.json()["status"] == "sent"

    with env["sessions"]() as db:
        assert db.scalar(select(AuditLog).where(AuditLog.action == "reminders.acknowledged")) is not None
        assert db.scalar(select(AuditLog).where(AuditLog.action == "reminders.provider_sent")) is not None
