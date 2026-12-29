from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.main import app
from app.models.user import User
from app.auth.security import hash_password
from tests.auth_utils import make_session_token


def _make_test_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    return engine, sessionmaker(autocommit=False, autoflush=False, bind=engine)


def test_patient_health_profile_crud_bmi_completeness_and_isolation():
    engine, SessionLocal = _make_test_db()
    with SessionLocal() as db:
        patient_a = User(
            full_name="Asha Profile",
            email="asha-profile@example.test",
            password_hash=hash_password("StrongPass@2026!"),
            role="patient",
        )
        patient_b = User(
            full_name="Bala Profile",
            email="bala-profile@example.test",
            password_hash=hash_password("StrongPass@2026!"),
            role="patient",
        )
        doctor = User(
            full_name="Dr. Profile Test",
            email="doc-profile@example.test",
            password_hash=hash_password("StrongPass@2026!"),
            role="doctor",
        )
        db.add_all([patient_a, patient_b, doctor])
        db.commit()
        patient_b_id = patient_b.id
        token_a = make_session_token(db, patient_a)
        token_b = make_session_token(db, patient_b)
        token_doc = make_session_token(db, doctor)

    def override_get_db():
        with SessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            hdr_a = {"Authorization": f"Bearer {token_a}"}
            hdr_b = {"Authorization": f"Bearer {token_b}"}
            hdr_doc = {"Authorization": f"Bearer {token_doc}"}

            # Non-patient denied on /patients/me
            assert client.get("/api/v1/patients/me", headers=hdr_doc).status_code == 403
            assert client.put("/api/v1/patients/me", headers=hdr_doc, json={"age": 40}).status_code == 403

            # Before creation, GET /patients/me returns 404
            assert client.get("/api/v1/patients/me", headers=hdr_a).status_code == 404

            # Upsert via PUT /patients/me with full health profile data
            upserted = client.put(
                "/api/v1/patients/me",
                headers=hdr_a,
                json={
                    "full_name": "Asha Profile",
                    "age": 34,
                    "gender": "female",
                    "blood_group": "O+",
                    "height_cm": 160,
                    "weight_kg": 64,
                    "emergency_contact_name": "Rohan Sharma",
                    "emergency_contact_relation": "Spouse",
                    "emergency_contact_phone": "+919876543210",
                    "chronic_conditions": ["Asthma", "asthma", "  Hypertension "],
                    "current_medications": ["Vitamin D3 weekly"],
                    "preferred_language": "hi",
                    "preferred_consultation_mode": "online",
                    "abha_id": "91123456789012",
                },
            )
            assert upserted.status_code == 200, upserted.text
            body = upserted.json()
            assert body["blood_group"] == "O+"
            assert body["bmi"] == 25.0
            assert body["bmi_category"] == "overweight"
            assert body["chronic_conditions"] == ["Asthma", "Hypertension"]
            assert body["abha_id"] == "91-1234-5678-9012"
            assert body["preferred_language"] == "hi"
            assert body["preferred_consultation_mode"] == "online"
            assert body["profile_completeness_percent"] == 100
            assert body["missing_recommended_fields"] == []

            # Cross-tenant isolation: patient_b cannot see patient_a's profile
            assert client.get("/api/v1/patients/me", headers=hdr_b).status_code == 404
            assert client.get(f"/api/v1/patients/{body['id']}", headers=hdr_b).status_code == 404

            # Backward-compatible minimal POST /patients/ for patient_b
            minimal = client.post(
                "/api/v1/patients/",
                headers=hdr_b,
                json={"full_name": "Bala Minimal", "email": "bala-profile@example.test", "age": 29, "gender": "male"},
            )
            assert minimal.status_code == 201
            min_body = minimal.json()
            assert min_body["bmi"] is None
            assert min_body["profile_completeness_percent"] < 100
            assert "blood_group" in min_body["missing_recommended_fields"]

            # Explicit null clears optional health fields on PATCH
            cleared = client.patch(
                f"/api/v1/patients/{body['id']}",
                headers=hdr_a,
                json={"abha_id": None, "height_cm": None},
            )
            assert cleared.status_code == 200
            assert cleared.json()["abha_id"] is None
            assert cleared.json()["height_cm"] is None
            assert cleared.json()["bmi"] is None
            assert "height_cm" in cleared.json()["missing_recommended_fields"]

            # Strict validation checks
            for bad_payload in [
                {"blood_group": "Z+"},
                {"height_cm": 10},
                {"weight_kg": 900},
                {"emergency_contact_phone": "9876543210"},
                {"abha_id": "invalid-abha"},
                {"owner_user_id": patient_b_id},
            ]:
                resp = client.patch(f"/api/v1/patients/{body['id']}", headers=hdr_a, json=bad_payload)
                assert resp.status_code == 422, f"Expected 422 for {bad_payload}, got {resp.status_code}"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
