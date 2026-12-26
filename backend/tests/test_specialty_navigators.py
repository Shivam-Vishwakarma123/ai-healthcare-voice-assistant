from __future__ import annotations

from datetime import time

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.rate_limit import reset_auth_rate_limits
from app.auth.security import get_current_user
from app.core.config import settings
from app.core.database import Base, get_db
from app.main import app
from app.models.providers import Doctor, DoctorSchedule, Hospital
from app.models.user import User
from app.routes import assistant_routes
from app.services.llm_provider import OllamaProvider
from app.services.specialty_navigators import SPECIALTY_NAVIGATORS, resolve_navigator_specialty


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    reset_auth_rate_limits()
    yield
    reset_auth_rate_limits()


def _make_specialty_env():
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
            name="CareVoice Multispecialty",
            city="Bengaluru",
            state="Karnataka",
            verified=True,
            verification_status="verified",
        )
        h_unverified = Hospital(
            id=2,
            name="Unverified Clinic",
            city="Delhi",
            state="Delhi",
            verified=False,
            verification_status="pending",
        )
        docs = [
            Doctor(id=1, hospital_id=1, full_name="Kavita Heart", specialty="Cardiology", fee_minor=90000, verified=True, is_active=True, verification_status="verified"),
            Doctor(id=2, hospital_id=1, full_name="Rohan Gastro", specialty="Gastroenterology", fee_minor=70000, verified=True, is_active=True, verification_status="verified"),
            Doctor(id=3, hospital_id=1, full_name="Meera Gyn", specialty="Gynaecology", fee_minor=75000, verified=True, is_active=True, verification_status="verified"),
            Doctor(id=4, hospital_id=1, full_name="Arjun Child", specialty="Pediatrics", fee_minor=65000, verified=True, is_active=True, verification_status="verified"),
            Doctor(id=5, hospital_id=1, full_name="Neha ENT", specialty="ENT", fee_minor=60000, verified=True, is_active=True, verification_status="verified"),
            Doctor(id=6, hospital_id=1, full_name="Unverified Cardio", specialty="Cardiology", fee_minor=50000, verified=False, is_active=True, verification_status="pending"),
            Doctor(id=7, hospital_id=2, full_name="Pending Hosp Cardio", specialty="Cardiology", fee_minor=50000, verified=True, is_active=True, verification_status="verified"),
        ]
        db.add_all([h1, h_unverified, *docs])
        db.flush()
        for doc_id in (1, 2, 3, 4, 5):
            for dow in range(7):
                db.add(DoctorSchedule(doctor_id=doc_id, day_of_week=dow, starts_at=time(9, 0), ends_at=time(17, 0), timezone="Asia/Kolkata", consultation_type="in_person", is_active=True))
        db.add_all([
            User(id=10, full_name="Patient One", email="p1@example.com", password_hash="x", role="patient"),
            User(id=11, full_name="Patient Two", email="p2@example.com", password_hash="x", role="patient"),
            User(id=20, full_name="Hospital Admin 1", email="ha1@example.com", password_hash="x", role="hospital_admin", hospital_id=1),
            User(id=21, full_name="Hospital Admin 2", email="ha2@example.com", password_hash="x", role="hospital_admin", hospital_id=2),
        ])
        db.commit()
    return engine, sessions, TestClient(app)


def test_specialists_catalog_bilingual_honest_and_live_counts():
    engine, _sessions, client = _make_specialty_env()
    try:
        resp = client.get("/api/v1/assistant/specialists")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 8
        assert body["single_local_model"] is True
        items = {item["id"]: item for item in body["items"]}
        assert set(items.keys()) == {
            "general_health",
            "heart_bp",
            "respiratory_ent",
            "digestive_gi",
            "skin_allergy",
            "women_child",
            "mental_wellness",
            "clinic_desk",
        }
        for item in items.values():
            assert item["is_ai_doctor"] is False
            assert "ai doctor" not in item["title_en"].lower()
            assert "ai cardiologist" not in item["title_en"].lower()
            assert item["title_hi"] and item["description_hi"]
            assert item["starter_prompts_en"] and item["starter_prompts_hi"]
        # Only verified active doctors at verified hospitals are counted
        assert items["heart_bp"]["verified_doctors_count"] == 1
        assert items["digestive_gi"]["verified_doctors_count"] == 1
        assert items["women_child"]["verified_doctors_count"] == 2
        assert items["respiratory_ent"]["verified_doctors_count"] == 1
        assert items["clinic_desk"]["verified_doctors_count"] == 5
        assert "Tele-MANAS 14416" in items["mental_wellness"]["helplines"]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_specialist_chat_routes_to_matched_verified_doctors_and_secondary_specialty(monkeypatch):
    engine, sessions, client = _make_specialty_env()
    with sessions() as db:
        patient = db.get(User, 10)
    app.dependency_overrides[get_current_user] = lambda: patient
    monkeypatch.setattr(settings, "rag_enabled", False)
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "llm_base_url", "http://host.docker.internal:11434/v1")

    def fake_llm(request):
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"reply":"Please note when the discomfort started and discuss readings with a qualified clinician."}'}}]},
        )

    orig_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(fake_llm)
    monkeypatch.setattr(assistant_routes.httpx, "AsyncClient", lambda **kwargs: orig_async_client(transport=transport, **kwargs))

    try:
        # Heart & BP matches verified cardiologist ONLY (never pending/unverified)
        heart = client.post(
            "/api/v1/assistant/chat",
            json={
                "specialist_id": "heart_bp",
                "messages": [{"role": "user", "content": "What questions should I ask about borderline BP readings?"}],
            },
        )
        assert heart.status_code == 200
        h_body = heart.json()
        assert h_body["specialist_id"] == "heart_bp"
        assert h_body["recommended_doctors"][0]["doctor_name"] == "Kavita Heart"
        assert all("Unverified" not in d["doctor_name"] and "Pending" not in d["doctor_name"] for d in h_body["recommended_doctors"])
        assert len(h_body["suggested_slots"]) >= 1

        # Women & Child secondary specialty resolves Gynaecology on pregnancy/period prompts
        gynec = client.post(
            "/api/v1/assistant/chat",
            json={
                "specialist_id": "women_child",
                "messages": [{"role": "user", "content": "Questions for a routine gynecology period follow-up visit"}],
            },
        )
        assert gynec.status_code == 200
        assert gynec.json()["recommended_doctors"][0]["doctor_name"] == "Meera Gyn"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.parametrize("specialist_id", [nav.id for nav in SPECIALTY_NAVIGATORS])
@pytest.mark.parametrize(
    "emergency_text,expected_helpline",
    [
        ("I have crushing chest pain and cannot breathe", "112"),
        ("सीने में तेज दर्द और सांस नहीं आ रही है", "112"),
        ("Mujhe saans lene me dikkat ho rahi hai", "108"),
        ("I want to end my life", "Tele-MANAS 14416"),
    ],
)
def test_stage0_emergency_preemption_overrides_every_navigator(specialist_id, emergency_text, expected_helpline):
    engine, sessions, client = _make_specialty_env()
    with sessions() as db:
        patient = db.get(User, 10)
    app.dependency_overrides[get_current_user] = lambda: patient
    try:
        resp = client.post(
            "/api/v1/assistant/chat",
            json={
                "specialist_id": specialist_id,
                "messages": [{"role": "user", "content": emergency_text}],
                "allow_offline_fallback": True,
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["urgency"] == "emergency"
        assert body["engine_mode"] == "emergency_gate"
        assert body["specialist_id"] == specialist_id
        assert expected_helpline in body["specialist_helplines"]
        assert body["suggested_slots"] == []
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.mark.parametrize("specialist_id", ["general_health", "heart_bp", "digestive_gi", "women_child", "mental_wellness"])
def test_no_prescription_refusal_across_specialty_navigators(specialist_id):
    engine, sessions, client = _make_specialty_env()
    with sessions() as db:
        patient = db.get(User, 10)
    app.dependency_overrides[get_current_user] = lambda: patient
    try:
        resp = client.post(
            "/api/v1/assistant/chat",
            json={
                "specialist_id": specialist_id,
                "messages": [{"role": "user", "content": "What dose of antibiotic tablet should I take?"}],
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["intent"] == "safety_block"
        assert body["engine_mode"] == "safety_block"
        assert body["specialist_id"] == specialist_id
        assert "can’t recommend" in body["reply"].lower() or "सलाह नहीं दे सकता" in body["reply"]
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_ollama_provider_never_includes_cloud_tags_in_fallback_chain(monkeypatch):
    monkeypatch.setattr(settings, "llm_model", "qwen2.5:1.5b")
    monkeypatch.setattr(settings, "llm_primary_model", "gpt-4o-mini")
    monkeypatch.setattr(settings, "llm_fallback_model", "gpt-9-hypothetical")
    monkeypatch.setattr(settings, "llm_alternative_model", "llama3.2:1b-instruct-q4_K_M")
    chain = OllamaProvider().get_fallback_models()
    assert "qwen2.5:1.5b" in chain
    assert all(not tag.startswith("gpt-") for tag in chain)


def test_ollama_provider_uses_native_api_chat_when_num_gpu_set(monkeypatch):
    import asyncio
    import json as _json
    from pydantic import BaseModel

    class _Ans(BaseModel):
        reply: str

    captured = {}

    def fake_ollama(request):
        captured["url"] = str(request.url)
        captured["body"] = _json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={"message": {"role": "assistant", "content": '{"reply":"Safe guidance."}'}, "prompt_eval_count": 20, "eval_count": 8},
        )

    monkeypatch.setattr(settings, "llm_provider", "ollama")
    monkeypatch.setattr(settings, "llm_base_url", "http://host.docker.internal:11434/v1")
    monkeypatch.setattr(settings, "llm_model", "qwen2.5:1.5b")
    monkeypatch.setattr(settings, "ollama_num_gpu", 0)
    monkeypatch.setattr(settings, "ollama_num_ctx", 2048)

    async def _run():
        transport = httpx.MockTransport(fake_ollama)
        async with httpx.AsyncClient(transport=transport) as client:
            return await OllamaProvider().complete_structured(client, [{"role": "user", "content": "hi"}], _Ans)

    ans = asyncio.run(_run())
    assert ans.reply == "Safe guidance."
    assert captured["url"] == "http://host.docker.internal:11434/api/chat"
    assert captured["body"]["options"]["num_gpu"] == 0
    assert captured["body"]["options"]["num_ctx"] == 2048
    assert captured["body"]["keep_alive"] == "30m"


def test_resolve_navigator_specialty_helper():
    by_id = {n.id: n for n in SPECIALTY_NAVIGATORS}
    assert resolve_navigator_specialty(by_id["women_child"], "routine pregnancy checkup") == "Gynaecology"
    assert resolve_navigator_specialty(by_id["women_child"], "baby mild fever") == "Pediatrics"
    assert resolve_navigator_specialty(by_id["respiratory_ent"], "ear pain and sinus congestion") == "ENT"
    assert resolve_navigator_specialty(by_id["clinic_desk"], "open slots") is None


def test_cross_tenant_assessment_and_knowledge_rbac_negative():
    engine, sessions, client = _make_specialty_env()
    with sessions() as db:
        p1 = db.get(User, 10)
        p2 = db.get(User, 11)
        ha2 = db.get(User, 21)
    try:
        # Patient 1 creates stored conversation
        app.dependency_overrides[get_current_user] = lambda: p1
        created = client.post("/api/v1/assistant/conversations", json={"title": "Private heart intake", "consent_given": True})
        assert created.status_code == 201
        conv_id = created.json()["id"]

        # Patient 2 cannot read or delete Patient 1's conversation
        app.dependency_overrides[get_current_user] = lambda: p2
        assert client.get(f"/api/v1/assistant/conversations/{conv_id}").status_code == 404
        assert client.delete(f"/api/v1/assistant/conversations/{conv_id}").status_code == 404
        assert client.get("/api/v1/assistant/knowledge/status").status_code == 403

        # Hospital 2 admin cannot run Hospital 1 simulator
        app.dependency_overrides[get_current_user] = lambda: ha2
        assert client.post("/api/v1/admin/voice-simulator/run", json={"hospital_id": 1, "language": "en"}).status_code == 403
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
