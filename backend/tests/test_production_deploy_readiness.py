"""Regression tests for split-cloud Render/Vercel deployment readiness, geo fallback, and 0027 backfill."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.security import hash_password
from app.core import cache as cache_mod
from app.core.config import Settings, settings
from app.core.database import Base, get_db
from app.core.security_headers import build_csp_header
from app.main import app
from app.models.providers import Doctor, Hospital
from app.models.user import User
from app.seed_demo import _get_or_create_hospitals
from app.services.geolocation_service import build_directions_urls


def _isolated_client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    SessionTesting = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def _override():
        with SessionTesting() as db:
            yield db

    app.dependency_overrides[get_db] = _override
    return engine, SessionTesting, TestClient(app)


def test_meta_countries_public_200_with_india_and_global():
    engine, _, client = _isolated_client()
    try:
        resp = client.get("/api/v1/meta/countries")
        assert resp.status_code == 200
        body = resp.json()
        assert body["default_country_code"] == "IN"
        codes = [c["country_code"] for c in body["countries"]]
        assert "IN" in codes
        in_profile = next(c for c in body["countries"] if c["country_code"] == "IN")
        assert in_profile["postal_label_en"] == "PIN Code"
        assert in_profile["currency_code"] == "INR"

        all_resp = client.get("/api/v1/meta/countries?include_disabled=true")
        assert all_resp.status_code == 200
        all_codes = {c["country_code"] for c in all_resp.json()["countries"]}
        assert {"IN", "US", "GB", "AE", "DE", "AU"}.issubset(all_codes)
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_directions_url_with_coords_null_fallback_and_independent_doctor():
    # Direct unit checks
    with_coords = build_directions_urls(
        dest_lat=23.2599,
        dest_lng=77.4126,
        dest_name="DEMO - Bluebird Community Clinic",
    )
    assert with_coords["directions_url"] == "https://www.google.com/maps/dir/?api=1&destination=23.259900,77.412600"
    assert with_coords["google_maps_directions_url"] == with_coords["directions_url"]

    null_coords = build_directions_urls(
        dest_lat=None,
        dest_lng=None,
        dest_name="City Clinic",
        dest_address="12 Main Road",
        dest_city="Pune",
        dest_state="Maharashtra",
        dest_postal_code="411001",
    )
    assert null_coords["directions_url"].startswith("https://www.google.com/maps/search/?api=1&query=")
    assert "City+Clinic" in null_coords["directions_url"]
    assert "411001" in null_coords["directions_url"]
    assert null_coords["google_maps_directions_url"] == null_coords["directions_url"]

    empty = build_directions_urls(dest_lat=None, dest_lng=None)
    assert empty == {
        "directions_url": None,
        "google_maps_directions_url": None,
        "osm_directions_url": None,
    }

    # End-to-end API checks on both /providers/hospitals and /providers/doctors
    engine, SessionTesting, client = _isolated_client()
    try:
        with SessionTesting() as db:
            h_coords = Hospital(
                name="Coords Hospital",
                city="Jaipur",
                state="Rajasthan",
                country_code="IN",
                postal_code="302001",
                postal_code_normalized="302001",
                address="101 Garden Road",
                latitude=26.9124,
                longitude=75.7873,
                verified=True,
                verification_status="verified",
                is_active=True,
            )
            h_null = Hospital(
                name="Null Coords Clinic",
                city="Bhopal",
                state="Madhya Pradesh",
                country_code="IN",
                postal_code="462001",
                postal_code_normalized="462001",
                address="202 Lake Ave",
                latitude=None,
                longitude=None,
                verified=True,
                verification_status="verified",
                is_active=True,
            )
            db.add_all([h_coords, h_null])
            db.flush()
            d_coords = Doctor(
                hospital_id=h_coords.id,
                full_name="Dr. Coords",
                specialty="General Medicine",
                fee_minor=50000,
                verified=True,
                verification_status="verified",
                is_active=True,
            )
            d_null = Doctor(
                hospital_id=h_null.id,
                full_name="Dr. NullCoords",
                specialty="Cardiology",
                fee_minor=70000,
                verified=True,
                verification_status="verified",
                is_active=True,
            )
            d_indep = Doctor(
                hospital_id=None,
                full_name="Dr. Independent",
                specialty="Dermatology",
                fee_minor=60000,
                verified=True,
                verification_status="verified",
                is_active=True,
            )
            db.add_all([d_coords, d_null, d_indep])
            db.commit()

        hosp_items = {h["name"]: h for h in client.get("/api/v1/providers/hospitals").json()["items"]}
        assert hosp_items["Coords Hospital"]["directions_url"] == "https://www.google.com/maps/dir/?api=1&destination=26.912400,75.787300"
        assert hosp_items["Coords Hospital"]["pin_code"] == "302001"
        assert hosp_items["Null Coords Clinic"]["directions_url"].startswith("https://www.google.com/maps/search/?api=1&query=")
        assert "Null+Coords+Clinic" in hosp_items["Null Coords Clinic"]["directions_url"]
        assert "462001" in hosp_items["Null Coords Clinic"]["directions_url"]

        doc_items = {d["full_name"]: d for d in client.get("/api/v1/providers/doctors").json()["items"]}
        assert doc_items["Dr. Coords"]["directions_url"] == "https://www.google.com/maps/dir/?api=1&destination=26.912400,75.787300"
        assert doc_items["Dr. Coords"]["city"] == "Jaipur"
        assert doc_items["Dr. Coords"]["state"] == "Rajasthan"
        assert doc_items["Dr. Coords"]["pin_code"] == "302001"
        assert doc_items["Dr. Coords"]["hospital"]["latitude"] == 26.9124
        assert doc_items["Dr. Coords"]["hospital"]["directions_url"] == doc_items["Dr. Coords"]["directions_url"]

        assert doc_items["Dr. NullCoords"]["directions_url"].startswith("https://www.google.com/maps/search/?api=1&query=")
        assert "Null+Coords+Clinic" in doc_items["Dr. NullCoords"]["directions_url"]
        assert doc_items["Dr. NullCoords"]["city"] == "Bhopal"
        assert doc_items["Dr. NullCoords"]["pin_code"] == "462001"
        assert doc_items["Dr. NullCoords"]["latitude"] is None
        assert doc_items["Dr. NullCoords"]["hospital"]["city"] == "Bhopal"

        assert doc_items["Dr. Independent"]["directions_url"] is None
        assert doc_items["Dr. Independent"]["google_maps_directions_url"] is None
        assert doc_items["Dr. Independent"]["hospital"] is None
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_valkey_and_redis_disabled_or_unreachable_fallback(monkeypatch):
    engine, _, client = _isolated_client()
    try:
        # Case 1: both unset
        monkeypatch.setattr(settings, "valkey_url", "")
        monkeypatch.setattr(settings, "redis_url", "")
        monkeypatch.setattr(cache_mod, "_sync_client", None)
        monkeypatch.setattr(cache_mod, "_client_failed_until", 0.0)
        assert cache_mod.cache_set_json("cv:test:mem", {"ok": True}, ttl_seconds=30) is True
        assert cache_mod.cache_get_json("cv:test:mem") == {"ok": True}
        assert cache_mod.cache_health_snapshot()["backend"] == "in_memory_fallback"
        assert client.get("/api/v1/health/ready").status_code == 200

        # Case 2: unreachable REDIS_URL fallback (Render free tier without sidecar)
        monkeypatch.setattr(settings, "valkey_url", "")
        monkeypatch.setattr(settings, "redis_url", "redis://127.0.0.1:1/0")
        monkeypatch.setattr(cache_mod, "_sync_client", None)
        monkeypatch.setattr(cache_mod, "_client_failed_until", 0.0)
        assert cache_mod.cache_set_json("cv:test:redis_down", {"fallback": 1}, ttl_seconds=30) is True
        assert cache_mod.cache_get_json("cv:test:redis_down") == {"fallback": 1}
        assert cache_mod.cache_health_snapshot()["backend"] == "in_memory_fallback"
        assert client.get("/api/v1/health/ready").status_code == 200
    finally:
        cache_mod._sync_client = None
        cache_mod._client_failed_until = 0.0
        app.dependency_overrides.clear()
        engine.dispose()


def test_bearer_cross_origin_not_blocked_by_csrf_and_csp_connect_src(monkeypatch):
    vercel_origin = "https://ai-healthcare-voice-assistant.vercel.app"
    render_api_url = "https://ai-healthcare-voice-assistant-57qj.onrender.com/api/v1"
    monkeypatch.setattr(settings, "backend_cors_origins", vercel_origin)
    monkeypatch.setenv("VITE_API_BASE_URL", render_api_url)
    csp = build_csp_header()
    assert vercel_origin in csp
    assert "https://ai-healthcare-voice-assistant-57qj.onrender.com" in csp
    assert "https://api.razorpay.com" in csp
    assert "https://checkout.razorpay.com" in csp

    engine, SessionTesting, client = _isolated_client()
    try:
        pw = "CrossOrigin!2026"
        with SessionTesting() as db:
            db.add(
                User(
                    full_name="Cross Origin Patient",
                    email="xo@example.test",
                    password_hash=hash_password(pw),
                    role="patient",
                    is_active=True,
                )
            )
            db.commit()

        login_resp = client.post("/api/v1/auth/login", json={"email": "xo@example.test", "password": pw})
        assert login_resp.status_code == 200
        token = login_resp.json()["access_token"]
        access_cookie = client.cookies.get("cv_access_token")
        csrf_cookie = client.cookies.get("cv_csrf")
        assert access_cookie and csrf_cookie

        # Bearer request from Vercel origin WITHOUT X-CSRF-Token must SUCCEED even if cookies are also attached
        bearer_client = TestClient(app)
        bearer_client.cookies.set("cv_access_token", access_cookie)
        bearer_client.cookies.set("cv_csrf", csrf_cookie)
        ok_resp = bearer_client.post(
            "/api/v1/patient/reminders",
            headers={
                "Authorization": f"Bearer {token}",
                "Origin": vercel_origin,
            },
            json={
                "reminder_type": "medication_adherence",
                "scheduled_for": "2027-01-01T10:00:00Z",
                "channel": "in_app",
                "message_en": "Hydrate",
            },
        )
        assert ok_resp.status_code == 201

        # Cookie-only mutation WITHOUT Bearer and WITHOUT X-CSRF-Token must return 403
        blocked_resp = bearer_client.post(
            "/api/v1/patient/reminders",
            headers={"Origin": vercel_origin},
            json={
                "reminder_type": "medication_adherence",
                "scheduled_for": "2027-01-01T10:00:00Z",
                "channel": "in_app",
                "message_en": "Should be blocked",
            },
        )
        assert blocked_resp.status_code == 403
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_migration_0027_and_seed_demo_backfill_null_geo():
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "versions"
        / "0027_backfill_demo_hospital_geo.py"
    )
    spec = importlib.util.spec_from_file_location("mig_0027", mig_path)
    mig = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mig)

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    SessionTesting = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    with SessionTesting() as db:
        # Simulate pre-geo Neon rows with NULL postal_code / latitude / longitude
        db.add_all(
            [
                Hospital(
                    name="DEMO - Bluebird Community Clinic",
                    city="Bhopal",
                    state="Madhya Pradesh",
                    country_code="",
                    postal_code=None,
                    postal_code_normalized=None,
                    latitude=None,
                    longitude=None,
                    description="DEMO-SEED-V1: fictional hospital 2; demo data only.",
                    verified=True,
                    verification_status="verified",
                ),
                Hospital(
                    name="DEMO - Cedar Valley Care Hospital",
                    city="Jaipur",
                    state="Rajasthan",
                    country_code="IN",
                    postal_code="302001",
                    postal_code_normalized="302001",
                    latitude=26.9124,
                    longitude=75.7873,
                    geocode_source="manual",
                    description="DEMO-SEED-V1: fictional hospital 1; demo data only.",
                    verified=True,
                    verification_status="verified",
                ),
                Hospital(
                    name="DEMO - Maple Grove Health Centre",
                    city="Kochi",
                    state="Kerala",
                    country_code="IN",
                    postal_code=None,
                    postal_code_normalized=None,
                    latitude=None,
                    longitude=None,
                    description="DEMO-SEED-V1: fictional hospital 3; demo data only.",
                    verified=True,
                    verification_status="verified",
                ),
            ]
        )
        db.commit()

    # Run migration upgrade against SQLite connection via minimal op.get_bind stub
    class _OpStub:
        def __init__(self, conn):
            self._conn = conn

        def get_bind(self):
            return self._conn

    orig_op = mig.op
    try:
        with engine.begin() as conn:
            mig.op = _OpStub(conn)
            mig.upgrade()
            # Idempotent second run
            mig.upgrade()

        with SessionTesting() as db:
            by_name = {h.name: h for h in db.scalars(select(Hospital)).all()}
            bb = by_name["DEMO - Bluebird Community Clinic"]
            assert (bb.country_code, bb.postal_code, bb.latitude, bb.longitude) == ("IN", "462001", 23.2599, 77.4126)
            assert bb.geocode_source == "migration_0027_backfill"

            cv = by_name["DEMO - Cedar Valley Care Hospital"]
            assert cv.geocode_source == "manual"  # untouched!

            mg = by_name["DEMO - Maple Grove Health Centre"]
            assert (mg.country_code, mg.postal_code, mg.latitude, mg.longitude) == ("IN", "682001", 9.9312, 76.2673)

        # Downgrade reverts ONLY migration-backfilled rows
        with engine.begin() as conn:
            mig.op = _OpStub(conn)
            mig.downgrade()

        with SessionTesting() as db:
            by_name = {h.name: h for h in db.scalars(select(Hospital)).all()}
            assert by_name["DEMO - Bluebird Community Clinic"].latitude is None
            assert by_name["DEMO - Maple Grove Health Centre"].postal_code is None
            assert by_name["DEMO - Cedar Valley Care Hospital"].latitude == 26.9124

            # seed_demo.py idempotent backfill re-fills missing/blank fields without duplicates
            _get_or_create_hospitals(db)
            db.commit()
            all_h = list(db.scalars(select(Hospital)).all())
            assert len(all_h) == 3
            re_map = {h.name: h for h in all_h}
            assert re_map["DEMO - Bluebird Community Clinic"].postal_code == "462001"
            assert re_map["DEMO - Maple Grove Health Centre"].latitude == 9.9312
    finally:
        mig.op = orig_op
        engine.dispose()
