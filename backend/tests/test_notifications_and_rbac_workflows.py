from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.security import hash_password, issue_access_token
from app.core.database import Base, get_db
from app.main import app
from app.models.providers import Appointment, Doctor, Hospital
from app.models.security import AuditLog, NotificationDelivery
from app.models.user import User


def _setup_test_env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    db = TestingSessionLocal()

    hosp_a = Hospital(
        name="Alpha Hospital",
        city="Bengaluru",
        state="Karnataka",
        verified=True,
        verification_status="verified",
    )
    hosp_b = Hospital(
        name="Beta Hospital",
        city="Pune",
        state="Maharashtra",
        verified=True,
        verification_status="verified",
    )
    db.add_all([hosp_a, hosp_b])
    db.flush()

    doc_a = Doctor(
        hospital_id=hosp_a.id,
        full_name="Dr. Alpha",
        specialty="General Medicine",
        verified=True,
        verification_status="verified",
        is_active=True,
        fee_minor=50000,
    )
    doc_b = Doctor(
        hospital_id=hosp_b.id,
        full_name="Dr. Beta",
        specialty="Cardiology",
        verified=True,
        verification_status="verified",
        is_active=True,
        fee_minor=80000,
    )
    db.add_all([doc_a, doc_b])
    db.flush()

    pw = hash_password("SecureTestPass123!")
    patient_a = User(
        full_name="Patient Alpha",
        email="patient.alpha@example.test",
        password_hash=pw,
        role="patient",
        is_active=True,
    )
    patient_b = User(
        full_name="Patient Beta",
        email="patient.beta@example.test",
        password_hash=pw,
        role="patient",
        is_active=True,
    )
    staff_a = User(
        full_name="Staff Alpha",
        email="staff.alpha@example.test",
        password_hash=pw,
        role="hospital_staff",
        hospital_id=hosp_a.id,
        is_active=True,
    )
    admin_a = User(
        full_name="Admin Alpha",
        email="admin.alpha@example.test",
        password_hash=pw,
        role="hospital_admin",
        hospital_id=hosp_a.id,
        is_active=True,
    )
    platform_admin = User(
        full_name="Platform Root",
        email="root@example.test",
        password_hash=pw,
        role="platform_admin",
        is_active=True,
    )
    db.add_all([patient_a, patient_b, staff_a, admin_a, platform_admin])
    db.flush()

    appt_b = Appointment(
        patient_user_id=patient_b.id,
        doctor_id=doc_b.id,
        hospital_id=hosp_b.id,
        scheduled_for=datetime.now(timezone.utc) + timedelta(days=2),
        consultation_type="in_person",
        status="scheduled",
    )
    db.add(appt_b)
    db.flush()

    notif_a1 = NotificationDelivery(
        user_id=patient_a.id,
        hospital_id=hosp_a.id,
        channel="email",
        event_type="appointment.confirmed",
        status="delivered",
    )
    notif_a2 = NotificationDelivery(
        user_id=patient_a.id,
        hospital_id=hosp_a.id,
        channel="email",
        event_type="billing.invoice.issued",
        status="delivered",
    )
    notif_b1 = NotificationDelivery(
        user_id=patient_b.id,
        hospital_id=hosp_b.id,
        channel="email",
        event_type="clinical.prescription.finalized",
        status="delivered",
    )
    db.add_all([notif_a1, notif_a2, notif_b1])

    now = datetime.now(timezone.utc)
    db.add_all([
        AuditLog(
            actor_user_id=admin_a.id,
            hospital_id=hosp_a.id,
            action="provider.doctor.create",
            resource_type="doctor",
            resource_id=str(doc_a.id),
            created_at=now - timedelta(hours=2),
        ),
        AuditLog(
            actor_user_id=platform_admin.id,
            hospital_id=hosp_b.id,
            action="billing.invoice.create",
            resource_type="invoice",
            resource_id="99",
            created_at=now - timedelta(days=3),
        ),
    ])
    tokens = {
        "patient.alpha@example.test": issue_access_token(db, patient_a),
        "patient.beta@example.test": issue_access_token(db, patient_b),
        "staff.alpha@example.test": issue_access_token(db, staff_a),
        "admin.alpha@example.test": issue_access_token(db, admin_a),
        "root@example.test": issue_access_token(db, platform_admin),
    }
    db.commit()

    return engine, TestingSessionLocal, {
        "hosp_a": hosp_a.id,
        "hosp_b": hosp_b.id,
        "doc_a": doc_a.id,
        "doc_b": doc_b.id,
        "patient_b": patient_b.id,
        "appt_b": appt_b.id,
        "notif_a1": notif_a1.id,
        "notif_a2": notif_a2.id,
        "notif_b1": notif_b1.id,
        "tokens": tokens,
    }


def _token_headers(ids: dict, email: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {ids['tokens'][email]}"}


def test_notification_me_read_tracking_and_patient_isolation():
    engine, _, ids = _setup_test_env()
    try:
        client = TestClient(app)
        headers_a = _token_headers(ids, "patient.alpha@example.test")
        headers_b = _token_headers(ids, "patient.beta@example.test")

        # Patient A sees only their 2 notifications, both unread initially
        res_a = client.get("/api/v1/notifications/me", headers=headers_a)
        assert res_a.status_code == 200
        body_a = res_a.json()
        assert body_a["total"] == 2
        assert body_a["unread_count"] == 2
        assert {item["id"] for item in body_a["items"]} == {ids["notif_a1"], ids["notif_a2"]}

        # Category filter scopes accurately
        res_billing = client.get("/api/v1/notifications/me?category=billing", headers=headers_a)
        assert res_billing.status_code == 200
        assert res_billing.json()["total"] == 1
        assert res_billing.json()["items"][0]["id"] == ids["notif_a2"]

        # Patient B CANNOT mark Patient A's notification as read
        cross_patch = client.patch(f"/api/v1/notifications/{ids['notif_a1']}/read", headers=headers_b)
        assert cross_patch.status_code == 404

        # Patient A marks one notification read -> unread_count drops to 1
        mark_one = client.patch(f"/api/v1/notifications/{ids['notif_a1']}/read", headers=headers_a)
        assert mark_one.status_code == 200
        assert mark_one.json()["is_read"] is True
        assert mark_one.json()["read_at"] is not None

        res_unread = client.get("/api/v1/notifications/me?unread_only=true", headers=headers_a)
        assert res_unread.status_code == 200
        assert res_unread.json()["unread_count"] == 1
        assert [item["id"] for item in res_unread.json()["items"]] == [ids["notif_a2"]]

        # Mark all read for Patient A does NOT touch Patient B's unread notification
        mark_all = client.post("/api/v1/notifications/read-all", headers=headers_a)
        assert mark_all.status_code == 200
        assert mark_all.json()["unread_count"] == 0

        res_b = client.get("/api/v1/notifications/me", headers=headers_b)
        assert res_b.status_code == 200
        assert res_b.json()["unread_count"] == 1
        assert [item["id"] for item in res_b.json()["items"]] == [ids["notif_b1"]]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_cross_hospital_isolation_and_admin_filters():
    engine, _, ids = _setup_test_env()
    try:
        client = TestClient(app)
        staff_a_headers = _token_headers(ids, "staff.alpha@example.test")
        admin_a_headers = _token_headers(ids, "admin.alpha@example.test")
        root_headers = _token_headers(ids, "root@example.test")

        # Hospital A staff cannot confirm, reschedule, cancel, or invoice Hospital B appointment
        r_confirm = client.post(
            f"/api/v1/providers/appointments/{ids['appt_b']}/confirm",
            headers=staff_a_headers,
        )
        assert r_confirm.status_code in (403, 404)

        future_slot = (datetime.now(timezone.utc) + timedelta(days=5)).replace(hour=10, minute=0, second=0, microsecond=0)
        r_reschedule = client.patch(
            f"/api/v1/providers/appointments/{ids['appt_b']}/reschedule",
            json={
                "scheduled_for": future_slot.isoformat(),
                "consultation_type": "in_person",
                "reason": "Cross-tenant test",
            },
            headers={**staff_a_headers, "Idempotency-Key": "reschedule-cross-tenant-key-0001"},
        )
        assert r_reschedule.status_code in (403, 404)

        r_cancel = client.patch(
            f"/api/v1/providers/appointments/{ids['appt_b']}/cancel",
            json={"reason": "Cross-tenant test"},
            headers=staff_a_headers,
        )
        assert r_cancel.status_code in (403, 404)

        r_invoice = client.post(
            "/api/v1/billing/invoices",
            json={
                "patient_user_id": ids["patient_b"],
                "appointment_id": ids["appt_b"],
                "description": "Cross-tenant invoice attempt",
                "amount_minor": 80000,
            },
            headers=staff_a_headers,
        )
        assert r_invoice.status_code in (403, 404)

        # Hospital A admin cannot replace Hospital B doctor schedules
        r_sched = client.put(
            f"/api/v1/providers/doctors/{ids['doc_b']}/schedules",
            json=[],
            headers=admin_a_headers,
        )
        assert r_sched.status_code in (403, 404)

        # Hospital A admin audit logs and notification logs strictly scoped to Hospital A
        audit_a = client.get("/api/v1/admin/audit-logs", headers=admin_a_headers)
        assert audit_a.status_code == 200
        actions_a = [item["action"] for item in audit_a.json()["items"]]
        assert "provider.doctor.create" in actions_a
        assert "billing.invoice.create" not in actions_a

        notif_a = client.get("/api/v1/admin/notifications", headers=admin_a_headers)
        assert notif_a.status_code == 200
        assert notif_a.json()["total"] == 2
        assert all(item["hospital_id"] == ids["hosp_a"] for item in notif_a.json()["items"])

        # Platform admin filters by action, event_type, and since window
        since_iso = (datetime.now(timezone.utc) - timedelta(hours=6)).isoformat()
        audit_root = client.get(
            "/api/v1/admin/audit-logs",
            params={"action": "provider.doctor.create", "since": since_iso, "limit": 10, "offset": 0},
            headers=root_headers,
        )
        assert audit_root.status_code == 200
        assert audit_root.json()["total"] == 1

        notif_root = client.get(
            "/api/v1/admin/notifications",
            params={"event_type": "clinical.prescription.finalized", "status": "delivered"},
            headers=root_headers,
        )
        assert notif_root.status_code == 200
        assert notif_root.json()["total"] == 1
        assert notif_root.json()["items"][0]["hospital_id"] == ids["hosp_b"]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
