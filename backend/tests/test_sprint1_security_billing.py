from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.rate_limit import reset_auth_rate_limits
from app.auth.security import hash_password, issue_access_token
from app.core.config import settings
from app.core.database import Base, get_db
from app.main import app
from app.models.billing import Invoice, Payment, Refund
from app.models.providers import Appointment, Doctor, Hospital
from app.models.security import AuditLog, AuthSession, NotificationDelivery, UserPasskey, WebAuthnChallenge
from app.models.user import User


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _fake_credential(challenge_b64: str, cred_id_raw: bytes, *, extra_response: dict | None = None) -> dict:
    client_data = json.dumps(
        {
            "type": "webauthn.create",
            "challenge": challenge_b64,
            "origin": "http://localhost:3000",
        },
        separators=(",", ":"),
    ).encode("utf-8")
    response = {
        "clientDataJSON": _b64url(client_data),
        "attestationObject": _b64url(b"fake-attestation"),
        "transports": ["internal"],
    }
    if extra_response:
        response.update(extra_response)
    return {
        "id": _b64url(cred_id_raw),
        "rawId": _b64url(cred_id_raw),
        "type": "public-key",
        "response": response,
    }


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
        h1 = Hospital(name="CareVoice Central", city="Raipur", state="CG", verified=True)
        h2 = Hospital(name="Other City Clinic", city="Indore", state="MP", verified=True)
        db.add_all([h1, h2])
        db.flush()

        doc = Doctor(hospital_id=h1.id, full_name="Dr. Meera Nair", specialty="General Medicine", fee_minor=65000, verified=True, is_active=True)
        db.add(doc)
        db.flush()

        patient_a = User(
            full_name="Patient Alpha",
            email="alpha@example.com",
            password_hash=hash_password("StrongPass!123"),
            role="patient",
        )
        patient_b = User(
            full_name="Patient Beta",
            email="beta@example.com",
            password_hash=hash_password("StrongPass!456"),
            role="patient",
        )
        doctor_user = User(
            full_name="Dr. Meera Nair",
            email="doctor.meera@example.com",
            password_hash=hash_password("StrongPass!789"),
            role="doctor",
            hospital_id=h1.id,
            doctor_id=doc.id,
        )
        staff_user = User(
            full_name="Desk Staff",
            email="staff.h1@example.com",
            password_hash=hash_password("StrongPass!111"),
            role="hospital_staff",
            hospital_id=h1.id,
        )
        h1_admin = User(
            full_name="Admin H1",
            email="admin.h1@example.com",
            password_hash=hash_password("StrongPass!222"),
            role="hospital_admin",
            hospital_id=h1.id,
        )
        h2_admin = User(
            full_name="Admin H2",
            email="admin.h2@example.com",
            password_hash=hash_password("StrongPass!333"),
            role="hospital_admin",
            hospital_id=h2.id,
        )
        platform_admin = User(
            full_name="Platform Admin",
            email="platform@example.com",
            password_hash=hash_password("StrongPass!999"),
            role="platform_admin",
        )
        db.add_all([patient_a, patient_b, doctor_user, staff_user, h1_admin, h2_admin, platform_admin])
        db.flush()

        appt = Appointment(
            patient_user_id=patient_a.id,
            doctor_id=doc.id,
            hospital_id=h1.id,
            scheduled_for=datetime.now(timezone.utc) + timedelta(days=2),
            status="cancelled",
        )
        db.add(appt)
        db.flush()

        invoice = Invoice(
            owner_user_id=patient_a.id,
            hospital_id=h1.id,
            appointment_id=appt.id,
            invoice_number="CV-20261229-SPRINT1",
            description="Consultation with Dr. Meera Nair",
            amount_minor=65000,
            currency="INR",
            status="paid",
            paid_at=datetime.now(timezone.utc),
        )
        db.add(invoice)
        db.flush()

        payment = Payment(
            invoice_id=invoice.id,
            provider_order_id="order_sprint1_test_001",
            provider_payment_id="pay_sprint1_test_001",
            status="paid",
        )
        db.add(payment)
        db.flush()

        refund = Refund(
            payment_id=payment.id,
            requested_by_user_id=h1_admin.id,
            idempotency_key="sprint1-refund-idem-key-0001",
            provider_refund_id="rfnd_sprint1_test_001",
            amount_minor=65000,
            currency="INR",
            status="pending",
            reason="Cancelled appointment refund",
        )
        db.add(refund)
        db.commit()

        data = {
            "sessions": sessions,
            "client": TestClient(app),
            "h1_id": h1.id,
            "h2_id": h2.id,
            "patient_a": patient_a,
            "patient_b": patient_b,
            "doctor_user": doctor_user,
            "staff_user": staff_user,
            "h1_admin": h1_admin,
            "h2_admin": h2_admin,
            "platform_admin": platform_admin,
            "invoice_id": invoice.id,
            "invoice_number": invoice.invoice_number,
            "payment_id": payment.id,
            "refund_id": refund.id,
        }

    try:
        yield data
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _login(client: TestClient, email: str, password: str, ua: str = "Mozilla/5.0 Chrome/130.0 Linux") -> str:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
        headers={"User-Agent": ua},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


# ---------------------------------------------------------------------------
# 1. Active Session Governance
# ---------------------------------------------------------------------------

def test_session_listing_revocation_revoke_others_and_isolation(env):
    client = env["client"]
    token_a1 = _login(client, "alpha@example.com", "StrongPass!123", ua="Mozilla/5.0 Chrome/130.0 Linux")
    token_a2 = _login(client, "alpha@example.com", "StrongPass!123", ua="Mozilla/5.0 Safari/17.0 Macintosh")
    token_a3 = _login(client, "alpha@example.com", "StrongPass!123", ua="Mozilla/5.0 Firefox/130.0 Windows")
    token_b1 = _login(client, "beta@example.com", "StrongPass!456", ua="Mozilla/5.0 Edge/130.0 Windows")

    # Listing returns 3 active sessions with is_current and safe user_agent_summary, never raw JWTs.
    res_list = client.get("/api/v1/auth/sessions", headers=_headers(token_a1))
    assert res_list.status_code == 200
    items = res_list.json()
    assert len(items) == 3
    current_items = [x for x in items if x["is_current"]]
    assert len(current_items) == 1
    assert "access_token" not in json.dumps(items)
    assert token_a1 not in json.dumps(items)
    assert any("Chrome on Linux" == (x.get("user_agent_summary") or "") for x in items)

    # Cross-user session deletion returns 404.
    b_sessions = client.get("/api/v1/auth/sessions", headers=_headers(token_b1)).json()
    assert len(b_sessions) == 1
    b_session_id = b_sessions[0]["id"]
    assert client.delete(f"/api/v1/auth/sessions/{b_session_id}", headers=_headers(token_a1)).status_code == 404

    # Individual owned session revocation works and invalidates that JWT immediately.
    other_ids = [x["id"] for x in items if not x["is_current"]]
    assert client.delete(f"/api/v1/auth/sessions/{other_ids[0]}", headers=_headers(token_a1)).status_code == 204
    assert client.get("/api/v1/auth/sessions", headers=_headers(token_a1)).status_code == 200

    # Revoke-others preserves current session (token_a1) and revokes remaining sibling session.
    revoke_res = client.post("/api/v1/auth/sessions/revoke-others", headers=_headers(token_a1))
    assert revoke_res.status_code == 200
    assert revoke_res.json()["revoked_count"] == 1
    assert client.get("/api/v1/auth/me", headers=_headers(token_a1)).status_code == 200
    assert client.get("/api/v1/auth/me", headers=_headers(token_a2)).status_code == 401
    assert client.get("/api/v1/auth/me", headers=_headers(token_a3)).status_code == 401
    # Beta's session untouched.
    assert client.get("/api/v1/auth/me", headers=_headers(token_b1)).status_code == 200

    with env["sessions"]() as db:
        assert db.scalar(select(AuditLog).where(AuditLog.action == "auth.session.revoked")) is not None
        assert db.scalar(select(AuditLog).where(AuditLog.action == "auth.sessions.revoked_others")) is not None
        assert db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.user_id == env["patient_a"].id,
                NotificationDelivery.event_type == "sessions_revoked_others",
            )
        ) is not None


# ---------------------------------------------------------------------------
# 2. WebAuthn Passkeys (Re-auth, Replay Rejection, Sign-Count Anti-Clone, Revoke)
# ---------------------------------------------------------------------------

def test_passkey_lifecycle_reauth_replay_anticlone_and_isolation(env):
    client = env["client"]
    token_a = _login(client, "alpha@example.com", "StrongPass!123")
    token_b = _login(client, "beta@example.com", "StrongPass!456")

    # 1. Missing or wrong current_password blocked (403/422).
    assert client.post(
        "/api/v1/auth/passkeys/register/options",
        json={"device_label": "Laptop"},
        headers=_headers(token_a),
    ).status_code == 422

    bad_pw = client.post(
        "/api/v1/auth/passkeys/register/options",
        json={"current_password": "WrongPassword!", "device_label": "Laptop"},
        headers=_headers(token_a),
    )
    assert bad_pw.status_code in (401, 403)

    # 2. Valid step-up password re-auth issues short-lived challenge.
    opt_res = client.post(
        "/api/v1/auth/passkeys/register/options",
        json={"current_password": "StrongPass!123", "device_label": "Pixel Phone"},
        headers=_headers(token_a),
    )
    assert opt_res.status_code == 200
    opt_body = opt_res.json()
    challenge_b64 = opt_body["challenge"]
    assert opt_body["rp_id"] == settings.webauthn_rp_id

    cred_id_raw = b"credential-alpha-001"
    pub_key_raw = b"cose-pubkey-alpha-001"
    reg_credential = _fake_credential(challenge_b64, cred_id_raw)

    with patch("app.services.webauthn_service.verify_registration") as mock_ver_reg:
        mock_ver_reg.return_value = SimpleNamespace(
            credential_id=cred_id_raw,
            credential_public_key=pub_key_raw,
            sign_count=1,
        )
        ver_res = client.post(
            "/api/v1/auth/passkeys/register/verify",
            json={
                "credential": reg_credential,
                "device_label": "Pixel Phone",
                "challenge": challenge_b64,
            },
            headers=_headers(token_a),
        )
    assert ver_res.status_code == 201, ver_res.text
    passkey_id = ver_res.json()["id"]
    assert ver_res.json()["status"] == "active"

    # 3. Challenge replay rejected immediately.
    replay_res = client.post(
        "/api/v1/auth/passkeys/register/verify",
        json={
            "credential": reg_credential,
            "device_label": "Pixel Phone",
            "challenge": challenge_b64,
        },
        headers=_headers(token_a),
    )
    assert replay_res.status_code in (400, 409)

    # 4. Login options + verify with strictly increasing sign_count (1 -> 2) succeeds.
    login_opt = client.post("/api/v1/auth/passkeys/login/options", json={"identifier": "alpha@example.com"})
    assert login_opt.status_code == 200
    login_challenge = login_opt.json()["options"]["challenge"]
    auth_cred = _fake_credential(
        login_challenge,
        cred_id_raw,
        extra_response={"authenticatorData": _b64url(b"authdata"), "signature": _b64url(b"sig")},
    )
    with patch("app.services.webauthn_service.verify_authentication") as mock_ver_auth:
        mock_ver_auth.return_value = SimpleNamespace(new_sign_count=2)
        login_res = client.post("/api/v1/auth/passkeys/login/verify", json={"credential": auth_cred})
    assert login_res.status_code == 200, login_res.text
    passkey_jwt = login_res.json()["access_token"]
    assert client.get("/api/v1/auth/me", headers=_headers(passkey_jwt)).status_code == 200

    # 5. Anti-clone sign_count regression / stagnation check (stored=2, returned=2) -> REJECTED + audit + notify.
    clone_opt = client.post("/api/v1/auth/passkeys/login/options", json={"identifier": "alpha@example.com"})
    clone_challenge = clone_opt.json()["options"]["challenge"]
    clone_cred = _fake_credential(
        clone_challenge,
        cred_id_raw,
        extra_response={"authenticatorData": _b64url(b"authdata"), "signature": _b64url(b"sig")},
    )
    with patch("app.services.webauthn_service.verify_authentication") as mock_ver_auth:
        mock_ver_auth.return_value = SimpleNamespace(new_sign_count=2)
        clone_res = client.post("/api/v1/auth/passkeys/login/verify", json={"credential": clone_cred})
    assert clone_res.status_code == 401

    # 6. Cross-user 404 on passkey revocation.
    assert client.delete(f"/api/v1/auth/passkeys/{passkey_id}", headers=_headers(token_b)).status_code == 404

    # 7. Owner 1-click revocation succeeds + audit & notification entries recorded.
    assert client.delete(f"/api/v1/auth/passkeys/{passkey_id}", headers=_headers(token_a)).status_code == 204
    listed = client.get("/api/v1/auth/passkeys", headers=_headers(token_a)).json()
    assert listed["passkeys"][0]["status"] == "revoked"
    assert len(listed["recent_events"]) >= 3

    with env["sessions"]() as db:
        assert db.scalar(select(AuditLog).where(AuditLog.action == "auth.passkey.registered")) is not None
        assert db.scalar(select(AuditLog).where(AuditLog.action == "auth.passkey.login")) is not None
        assert db.scalar(select(AuditLog).where(AuditLog.action == "auth.passkey.clone_suspected")) is not None
        assert db.scalar(select(AuditLog).where(AuditLog.action == "auth.passkey.revoked")) is not None
        # Confirm hashed IP stored (64 hex chars), never raw client host.
        pk_row = db.get(UserPasskey, passkey_id)
        assert pk_row.ip_hash is not None and re.fullmatch(r"[0-9a-f]{64}", pk_row.ip_hash)
        assert db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.user_id == env["patient_a"].id,
                NotificationDelivery.event_type == "passkey_registered",
            )
        ) is not None
        assert db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.user_id == env["patient_a"].id,
                NotificationDelivery.event_type == "passkey_revoked",
            )
        ) is not None


# ---------------------------------------------------------------------------
# 3. Refund Reconciliation & Dynamic ReportLab PDF Receipts
# ---------------------------------------------------------------------------

def test_refund_sync_rbac_idempotency_and_dynamic_pdf_receipt(env, monkeypatch):
    client = env["client"]
    with env["sessions"]() as db:
        token_patient_a = issue_access_token(db, env["patient_a"])
        token_patient_b = issue_access_token(db, env["patient_b"])
        token_doctor = issue_access_token(db, env["doctor_user"])
        token_staff = issue_access_token(db, env["staff_user"])
        token_h1_admin = issue_access_token(db, env["h1_admin"])
        token_h2_admin = issue_access_token(db, env["h2_admin"])
        db.commit()

    refund_id = env["refund_id"]
    invoice_id = env["invoice_id"]
    invoice_number = env["invoice_number"]

    # Unauthorized roles blocked from sync (patient, doctor, hospital_staff -> 403).
    for tok in (token_patient_a, token_doctor, token_staff):
        assert client.post(f"/api/v1/billing/refunds/{refund_id}/sync", headers=_headers(tok)).status_code == 403

    # Cross-hospital admin blocked (403).
    assert client.post(f"/api/v1/billing/refunds/{refund_id}/sync", headers=_headers(token_h2_admin)).status_code == 403

    # Missing refund returns 404.
    assert client.post("/api/v1/billing/refunds/999999/sync", headers=_headers(token_h1_admin)).status_code == 404

    # Sync in Razorpay Test Mode reconciles pending refund -> processed & marks invoice refunded idempotently.
    monkeypatch.setattr(settings, "payment_mode", "test")
    mock_fetch = AsyncMock(
        return_value={
            "id": "rfnd_sprint1_test_001",
            "payment_id": "pay_sprint1_test_001",
            "amount": 65000,
            "status": "processed",
        }
    )
    with patch("app.services.payment_service.RazorpayPaymentService.fetch_refund", mock_fetch):
        sync_1 = client.post(f"/api/v1/billing/refunds/{refund_id}/sync", headers=_headers(token_h1_admin))
        assert sync_1.status_code == 200, sync_1.text
        assert sync_1.json()["status"] == "processed"
        # Second call is completely idempotent and does not re-call Razorpay.
        sync_2 = client.post(f"/api/v1/billing/refunds/{refund_id}/sync", headers=_headers(token_h1_admin))
        assert sync_2.status_code == 200
        assert sync_2.json()["status"] == "processed"
        assert mock_fetch.await_count == 1

    with env["sessions"]() as db:
        inv = db.get(Invoice, invoice_id)
        pay = db.get(Payment, env["payment_id"])
        assert inv.status == "refunded"
        assert pay.status == "refunded"
        assert db.scalar(select(AuditLog).where(AuditLog.action == "billing.refund_synced")) is not None
        assert db.scalar(
            select(NotificationDelivery).where(
                NotificationDelivery.user_id == env["patient_a"].id,
                NotificationDelivery.event_type == "billing.refund.processed",
            )
        ) is not None

    # Dynamic PDF receipt: foreign patient blocked (403), doctor blocked (403), owner allowed (200).
    assert client.get(f"/api/v1/billing/invoices/{invoice_id}/receipt/pdf", headers=_headers(token_patient_b)).status_code in (403, 404)
    assert client.get(f"/api/v1/billing/invoices/{invoice_id}/receipt/pdf", headers=_headers(token_doctor)).status_code == 403

    pdf_res = client.get(f"/api/v1/billing/invoices/{invoice_id}/receipt/pdf", headers=_headers(token_patient_a))
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"].startswith("application/pdf")
    pdf_bytes = pdf_res.content
    assert pdf_bytes.startswith(b"%PDF-")
    # Non-anonymous metadata: /Title contains invoice number and /Author is CareVoice Health.
    expected_title = f"CareVoice Payment Receipt - {invoice_number}".encode("latin-1")
    assert expected_title in pdf_bytes
    assert b"CareVoice Health" in pdf_bytes
    assert b"(anonymous)" not in pdf_bytes.lower()
    # Dynamic content reflects live refunded state and TEST / DEMO watermark (ReportLab uses ASCII85 + FlateDecode).
    import zlib
    chunks = [pdf_bytes]
    for match in re.finditer(rb"stream\r?\n(.*?)endstream", pdf_bytes, re.DOTALL):
        raw_stream = match.group(1).strip()
        try:
            chunks.append(zlib.decompress(raw_stream))
            continue
        except zlib.error:
            pass
        try:
            decoded = base64.a85decode(raw_stream.replace(b"\r", b"").replace(b"\n", b""), adobe=True)
            chunks.append(zlib.decompress(decoded))
        except Exception:
            try:
                chunks.append(base64.a85decode(raw_stream.replace(b"\r", b"").replace(b"\n", b""), adobe=False))
            except Exception:
                pass
    combined_pdf = b"\n".join(chunks)
    assert b"REFUNDED" in combined_pdf
    assert b"TEST / DEMO MODE" in combined_pdf
    assert b"rfnd_sprint1_test_001" in combined_pdf


def test_refund_sync_demo_mode_idempotent(env, monkeypatch):
    client = env["client"]
    with env["sessions"]() as db:
        token_platform = issue_access_token(db, env["platform_admin"])
        db.commit()
    monkeypatch.setattr(settings, "payment_mode", "demo")
    r1 = client.post(f"/api/v1/billing/refunds/{env['refund_id']}/sync", headers=_headers(token_platform))
    assert r1.status_code == 200
    assert r1.json()["status"] == "processed"
    r2 = client.post(f"/api/v1/billing/refunds/{env['refund_id']}/sync", headers=_headers(token_platform))
    assert r2.status_code == 200
    assert r2.json()["status"] == "processed"
