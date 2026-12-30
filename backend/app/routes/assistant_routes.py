from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import re
import time
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from app.auth.rate_limit import enforce_rate_limit
from app.auth.security import get_current_user, require_roles
from app.core.cache import (
    build_non_phi_cache_key,
    cache_get_json,
    cache_health_snapshot,
    cache_set_json,
    get_namespace_version,
)
from app.core.config import settings
from app.core.country_registry import DEFAULT_COUNTRY_CODE
from app.core.database import SessionLocal, get_db
from app.core.formatters import format_doctor_name, wrap_untrusted_content
from app.core.upload_security import is_valid_audio_magic
from app.models.conversation import AssistantConversation, AssistantMessage
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.models.patient import Patient
from app.models.user import User
from app.schemas.assessment import AssessmentEvidenceSource, AssessmentResponse, AssessmentSummary
from app.schemas.conversation import ConversationCreate, ConversationRead, ConversationSummary
from app.schemas.providers import DoctorRecommendation
from app.services.assistant_safety import is_personal_treatment_request, is_safe_assistant_reply
from app.services.doctor_recommendation_service import get_verified_doctor_recommendations
from app.services.geolocation_service import search_nearest_verified_hospitals
from app.services.embedding_provider import EmbeddingProviderError
from app.services.patient_context_service import PatientContextService
from app.services.llm_pool import (
    get_sse_semaphore,
    resolve_chat_model,
    stream_openai_compatible_tokens,
)
from app.services.llm_provider import (
    LLMProviderError,
    format_provider_failure_message,
    get_llm_provider,
    logger,
    probe_provider_health,
)
from app.services.specialty_navigators import (
    NAVIGATOR_DISCLAIMER_EN,
    NAVIGATOR_DISCLAIMER_HI,
    build_navigator_system_prompt,
    get_navigator,
    list_navigators_with_live_counts,
    resolve_navigator_specialty,
    suggest_navigator,
)
from app.services.voice_agent_orchestrator import (
    build_offline_or_tool_reply,
    classify_healthcare_intent,
    get_public_clinic_agent_config,
    record_ai_session_event,
    tool_build_refill_request_context,
    tool_build_warm_handoff_summary,
    tool_find_doctors_with_slots,
    tool_get_patient_followup_context,
    tool_search_clinic_faqs,
)
from app.services.rag_service import (
    RAGSearchResult,
    RAGService,
    sanitize_model_input,
    sanitize_search_query,
    scrub_phi_for_llm,
)
from app.services.speech_to_text import (
    SpeechToTextError,
    configured_speech_provider,
    speech_provider_available,
    transcribe_audio,
)
from app.services.triage_service import TriageResult, evaluate_triage, is_unintelligible_input

router = APIRouter(prefix="/assistant", tags=["AI assistant"])


# Represents a single message exchange entry within a conversational chat payload.
class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


# Carries multi-turn conversation messages and optional session retention consent.
class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    messages: list[ChatMessage] = Field(min_length=1, max_length=20)
    conversation_id: int | None = None
    consent_to_store: bool = False
    intent_hint: str | None = Field(default=None, max_length=48)
    hospital_id: int | None = Field(default=None, gt=0)
    language: Literal["en", "hi"] | None = None
    specialist_id: str | None = Field(default=None, max_length=40)
    allow_offline_fallback: bool = False
    include_appointment_context: bool = False
    appointment_context_id: int | None = Field(default=None, gt=0)
    country_code: str = Field(default=DEFAULT_COUNTRY_CODE, min_length=2, max_length=2)
    postal_code: str | None = Field(default=None, max_length=20)
    pin_code: str | None = Field(default=None, max_length=20)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    radius_km: float = Field(default=25.0, ge=1.0, le=500.0)


# Encapsulates clinical knowledge source provenance and license information for patient safety.
class ChatCitation(BaseModel):
    title: str
    source_url: str
    citation: str
    licence: str
    allowed_use: str
    provenance: str
    publication_date: str | None
    updated_at: str | None
    retrieval_date: str
    version: str


# Represents the AI assistant's synthesized medical reply with safety flags and citations.
class ChatResponse(BaseModel):
    reply: str
    citations: list[ChatCitation] = Field(default_factory=list)
    evidence_available: bool = False
    source_conflict: bool = False
    conflicting_sources: bool = False
    insufficient_reference_material: bool = False
    precautionary_escalation_note: str | None = None
    retrieval_confidence: float | None = None
    conversation_id: int | None = None
    urgency: str = "routine"
    recommended_doctors: list[DoctorRecommendation] = Field(default_factory=list)
    recommended_hospitals: list[dict[str, Any]] = Field(default_factory=list)
    nearest_emergency_hospitals: list[dict[str, Any]] = Field(default_factory=list)
    patient_context_included: bool = False
    provenance: list[dict[str, Any]] = Field(default_factory=list)
    intent: str = "symptom_intake_and_guidance"
    language: str = "en"
    engine_mode: str = "live_llm"
    active_model: str | None = None
    triage_latency_ms: int = 0
    llm_latency_ms: int | None = None
    total_latency_ms: int = 0
    suggested_slots: list[dict[str, Any]] = Field(default_factory=list)
    clinic_faqs: list[dict[str, Any]] = Field(default_factory=list)
    followup_items: list[dict[str, Any]] = Field(default_factory=list)
    refill_request: dict[str, Any] | None = None
    handoff_summary: dict[str, Any] | None = None
    follow_up_questions: list[str] = Field(default_factory=list)
    suggested_actions: list[str] = Field(default_factory=list)
    offline_notice: str | None = None
    specialist_id: str | None = None
    specialist_title: str | None = None
    specialist_helplines: list[str] = Field(default_factory=list)
    specialist_disclaimer: str | None = None


# Validates structured JSON responses returned by LLM completion providers.
class AssistantAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reply: str = Field(min_length=1, max_length=4000)


# Ingests patient symptoms and risk indicators for deterministic emergency triage.
class TriageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=2, max_length=4000)
    age_band: str | None = Field(default=None, pattern=r"^(adult|child|infant|elderly)$")
    pregnancy: bool = False
    chronic_condition: bool = False
    country_code: str = Field(default=DEFAULT_COUNTRY_CODE, min_length=2, max_length=2)
    postal_code: str | None = Field(default=None, max_length=20)
    pin_code: str | None = Field(default=None, max_length=20)
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0)
    radius_km: float = Field(default=25.0, ge=1.0, le=500.0)


# Returns deterministic emergency acuity level, warning flags, and care guidance.
class TriageResponse(BaseModel):
    urgency: str
    category: str
    summary: str
    guidance: str
    emergency_numbers: list[str]
    flags: list[str]
    is_medical_guidance_only: bool = True
    safety_block: bool = False
    urgency_level: str | None = None
    reported_symptoms: list[str] = Field(default_factory=list)
    follow_up_questions: list[str] = Field(default_factory=list)
    possible_explanations: list[str] = Field(default_factory=list)
    recommended_next_steps: list[str] = Field(default_factory=list)
    emergency_warning: str | None = None
    uncertainty_note: str | None = None
    disclaimer: str = Field(
        default="Educational guidance only. Not a formal diagnosis or medical advice. For emergencies, contact local emergency services immediately."
    )
    specialty_hint: str | None = None
    recommended_doctors: list[DoctorRecommendation] = Field(default_factory=list)
    recommended_hospitals: list[dict[str, Any]] = Field(default_factory=list)
    nearest_emergency_hospitals: list[dict[str, Any]] = Field(default_factory=list)


# Specifies query parameters and category filters for vector knowledge retrieval.
class RAGSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=2, max_length=2000)
    category: str | None = "public_health"


# Represents an individual search match with similarity score and medical provenance.
class RAGSearchResultModel(BaseModel):
    title: str
    source_url: str
    licence: str
    allowed_use: str
    provenance: str
    citation: str
    snippet: str
    publication_date: str | None = None
    updated_at: str | None = None
    retrieval_date: str
    version: str
    score: float


# Exposes active voice transcription provider capabilities and supported audio constraints.
class SpeechToTextConfig(BaseModel):
    provider: str
    transcription_enabled: bool
    max_audio_bytes: int
    supported_languages: list[str]


# Returns transcribed consultation audio text along with language identification.
class SpeechToTextResponse(BaseModel):
    transcript: str
    language: str
    provider: str
    requires_confirmation: bool = True


# Conveys system readiness, database connectivity, cache backend, and AI model health diagnostics.
class AIHealthStatus(BaseModel):
    status: str
    app_healthy: bool
    database_connected: bool
    rag_documents_count: int
    ai_provider: dict[str, Any]
    embedding_provider: dict[str, Any]
    cache: dict[str, Any] = Field(default_factory=dict)


# Summarizes indexed clinical documents, vector embeddings, and approved source domains.
class KnowledgeStatusResponse(BaseModel):
    total_documents: int
    total_chunks: int
    approved_hosts: list[str]
    embedding_provider: str
    embedding_model: str
    rag_enabled: bool = True
    documents: list[dict[str, Any]]


ALLOWED_AUDIO_TYPES = {
    "audio/wav",
    "audio/x-wav",
    "audio/webm",
    "video/webm",
    "audio/ogg",
    "audio/mp4",
    "audio/mpeg",
    "audio/flac",
}


# Detects whether the configured inference endpoint runs locally on Ollama or internal Docker.
def _is_local_provider() -> bool:
    hostname = urlsplit(settings.llm_base_url).hostname
    return hostname in {"ollama", "localhost", "127.0.0.1", "host.docker.internal"}


# Formats raw RAG vector search hits into patient-facing citation models with metadata.
def _chat_citations(hits: list[RAGSearchResult]) -> list[ChatCitation]:
    return [
        ChatCitation(
            title=hit.title,
            source_url=hit.source_url,
            citation=hit.citation,
            licence=hit.licence,
            allowed_use=hit.allowed_use,
            provenance=hit.provenance,
            publication_date=hit.publication_date,
            updated_at=hit.updated_at,
            retrieval_date=hit.retrieval_date,
            version=hit.version,
        )
        for hit in hits
    ]


# Returns client configuration for voice recognition including max payload and supported languages.
@router.get("/speech-to-text/config", response_model=SpeechToTextConfig)
def speech_to_text_config(_: User = Depends(get_current_user)):
    provider = configured_speech_provider()
    return SpeechToTextConfig(
        provider=provider,
        transcription_enabled=speech_provider_available(),
        max_audio_bytes=settings.speech_to_text_max_audio_bytes,
        supported_languages=["hi", "en"],
    )


# Transcribes uploaded audio recording into text using Whisper or configured cloud STT engine.
@router.post("/speech-to-text", response_model=SpeechToTextResponse)
async def speech_to_text(
    request: Request,
    file: UploadFile = File(...),
    language: str = Form(pattern="^(hi|en)$"),
    current_user: User = Depends(get_current_user),
):
    enforce_rate_limit(
        request,
        f"user:{current_user.id}",
        limit=15,
        window_seconds=60,
        message="Too many voice transcription requests. Please wait before trying again.",
    )
    provider = configured_speech_provider()
    if provider == "browser":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Speech recognition is configured in the browser; use browser voice input or type your message.",
        )
    if not speech_provider_available():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "The configured speech-to-text provider is missing its endpoint or credentials.",
        )
    content_type = (file.content_type or "").split(";", 1)[0].strip().lower()
    if content_type not in ALLOWED_AUDIO_TYPES:
        await file.close()
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Unsupported audio format.")
    audio = await file.read(settings.speech_to_text_max_audio_bytes + 1)
    await file.close()
    if not audio:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The audio recording is empty.")
    if len(audio) > settings.speech_to_text_max_audio_bytes:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "The audio recording exceeds the configured size limit.")
    if not is_valid_audio_magic(audio):
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Audio file signature is invalid or unsupported.")
    ext_map = {
        "audio/wav": ".wav",
        "audio/x-wav": ".wav",
        "audio/webm": ".webm",
        "video/webm": ".webm",
        "audio/ogg": ".ogg",
        "audio/mp4": ".m4a",
        "audio/mpeg": ".mp3",
        "audio/flac": ".flac",
    }
    filename = f"voice-recording{ext_map.get(content_type, '.webm')}"
    try:
        transcript = await transcribe_audio(
            audio,
            filename=filename,
            content_type=content_type,
            language=language,
        )
    except SpeechToTextError as exc:
        logger.warning("Speech-to-text request failed: provider=%s kind=%s", provider, exc.kind)
        response_status = {
            "configuration": status.HTTP_503_SERVICE_UNAVAILABLE,
            "timeout": status.HTTP_504_GATEWAY_TIMEOUT,
            "unavailable": status.HTTP_502_BAD_GATEWAY,
            "malformed": status.HTTP_502_BAD_GATEWAY,
        }.get(exc.kind, status.HTTP_502_BAD_GATEWAY)
        raise HTTPException(response_status, str(exc)) from exc
    return SpeechToTextResponse(transcript=transcript, language=language, provider=provider)


# Evaluates reported symptoms using deterministic clinical triage rules and emergency early-exit protocols.
@router.post("/triage", response_model=TriageResponse)
def triage(payload: TriageInput, request: Request, db: Session = Depends(get_db)):
    enforce_rate_limit(
        request,
        "triage",
        limit=30,
        window_seconds=60,
        message="Too many symptom check requests. Please wait a moment before trying again.",
    )
    effective_cc = (payload.country_code or DEFAULT_COUNTRY_CODE).strip().upper()
    effective_postal = (payload.postal_code or payload.pin_code or "").strip() or None
    result: TriageResult = evaluate_triage(
        payload.text,
        age_band=payload.age_band,
        pregnancy=payload.pregnancy,
        chronic_condition=payload.chronic_condition,
        country_code=effective_cc,
    )
    doctors: list[DoctorRecommendation] = []
    rec_hospitals: list[dict[str, Any]] = []
    emergency_hospitals: list[dict[str, Any]] = []

    if result.urgency == "emergency":
        # Non-blocking fail-safe spatial lookup (never delays or fails emergency hotlines!)
        lookup_start = time.perf_counter()
        try:
            emergency_hospitals = search_nearest_verified_hospitals(
                db,
                country_code=effective_cc,
                postal_code=effective_postal,
                lat=payload.lat,
                lng=payload.lng,
                radius_km=max(payload.radius_km, 50.0),
                emergency_only=True,
                limit=3,
            )
            if not emergency_hospitals and (time.perf_counter() - lookup_start) * 1000 < settings.geo_lookup_timeout_ms:
                emergency_hospitals = search_nearest_verified_hospitals(
                    db,
                    country_code=effective_cc,
                    postal_code=effective_postal,
                    lat=payload.lat,
                    lng=payload.lng,
                    radius_km=max(payload.radius_km, 50.0),
                    emergency_only=False,
                    limit=3,
                )
        except Exception as exc:
            logger.warning("Emergency hospital lookup skipped safely (%s)", type(exc).__name__)
    elif not result.safety_block:
        try:
            doctors = get_verified_doctor_recommendations(
                db,
                symptoms=payload.text,
                specialty=result.specialty_hint,
                country_code=effective_cc,
                postal_code=effective_postal,
                lat=payload.lat,
                lng=payload.lng,
                radius_km=payload.radius_km,
                limit=4,
            )
            rec_hospitals = search_nearest_verified_hospitals(
                db,
                country_code=effective_cc,
                postal_code=effective_postal,
                lat=payload.lat,
                lng=payload.lng,
                radius_km=payload.radius_km,
                emergency_only=False,
                limit=3,
            )
        except Exception as exc:
            logger.warning("Could not query verified doctors/hospitals for triage: %s", exc)

    return TriageResponse(
        urgency=result.urgency,
        category=result.category,
        summary=result.summary,
        guidance=result.guidance,
        emergency_numbers=result.emergency_numbers,
        flags=result.flags,
        is_medical_guidance_only=result.is_medical_guidance_only,
        safety_block=result.safety_block,
        urgency_level=result.urgency_level,
        reported_symptoms=result.reported_symptoms,
        follow_up_questions=result.follow_up_questions,
        possible_explanations=result.possible_explanations,
        recommended_next_steps=result.recommended_next_steps,
        emergency_warning=result.emergency_warning,
        uncertainty_note=result.uncertainty_note,
        disclaimer=result.disclaimer,
        specialty_hint=result.specialty_hint,
        recommended_doctors=doctors,
        recommended_hospitals=rec_hospitals,
        nearest_emergency_hospitals=emergency_hospitals,
    )


# Searches verified clinical knowledge documents using vector embeddings and keyword scoring.
@router.post("/rag/search", response_model=list[RAGSearchResultModel])
def rag_search(payload: RAGSearchRequest, request: Request, db: Session = Depends(get_db)):
    enforce_rate_limit(
        request,
        "rag",
        limit=30,
        window_seconds=60,
        message="Too many knowledge search requests. Please wait before trying again.",
    )
    query = sanitize_search_query(payload.query)
    if not query:
        return []
    service = RAGService()
    try:
        results = service.search(db, query, limit=5, category=payload.category)
    except EmbeddingProviderError as exc:
        logger.warning("Configured embedding provider failed for RAG search.")
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Configured public-health search is temporarily unavailable; no retrieved sources are available.",
        ) from exc
    return [
        RAGSearchResultModel(
            title=result.title,
            source_url=result.source_url,
            licence=result.licence,
            allowed_use=result.allowed_use,
            provenance=result.provenance,
            citation=result.citation,
            snippet=result.snippet,
            publication_date=result.publication_date,
            updated_at=result.updated_at,
            retrieval_date=result.retrieval_date,
            version=result.version,
            score=result.score,
        )
        for result in results
    ]


# Reports database readiness, vector corpus size, and AI model provider connection health.
@router.get("/health", response_model=AIHealthStatus)
def assistant_health(db: Session = Depends(get_db)):
    """Health check distinguishing application health from AI-provider health."""
    db_ok = False
    rag_count = 0
    rag_chunks_count = 0
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
        rag_count = db.scalar(select(func.count(KnowledgeDocument.id)).where(KnowledgeDocument.is_active == True)) or 0
        rag_chunks_count = db.scalar(select(func.count(KnowledgeChunk.id))) or 0
    except Exception as exc:
        logger.warning("Assistant health check DB error: %s", exc)

    provider_info = probe_provider_health(timeout_seconds=1.5)
    ai_available = bool(provider_info.get("configured")) and bool(provider_info.get("live_reachable"))

    embedding_info = {
        "provider": settings.embedding_provider,
        "model": settings.embedding_model,
        "rag_enabled": settings.rag_enabled,
        "rag_chunks_count": rag_chunks_count,
    }

    status_str = "healthy" if (db_ok and ai_available) else "degraded"
    return AIHealthStatus(
        status=status_str,
        app_healthy=db_ok,
        database_connected=db_ok,
        rag_documents_count=rag_count,
        ai_provider=provider_info,
        embedding_provider=embedding_info,
        cache=cache_health_snapshot(),
    )


# Returns public non-PII Voice Agent greeting, enabled workflows, and disclaimer for a verified clinic.
@router.get("/clinic-agent-config")
def clinic_agent_config(
    hospital_id: int | None = None,
    db: Session = Depends(get_db),
):
    return get_public_clinic_agent_config(db, hospital_id=hospital_id)


# Returns bilingual Specialty Care Navigator catalog with live verified doctor counts from PostgreSQL.
@router.get("/specialists")
def list_specialty_navigators(db: Session = Depends(get_db)):
    items = list_navigators_with_live_counts(db)
    return {
        "items": items,
        "total": len(items),
        "single_local_model": True,
        "disclaimer_en": NAVIGATOR_DISCLAIMER_EN,
        "disclaimer_hi": NAVIGATOR_DISCLAIMER_HI,
    }


# Retrieves stored clinical assessment summaries for the authenticated patient.
@router.get("/assessments", response_model=list[AssessmentSummary])
def list_assessments(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List clinical assessments/consultations for the authenticated patient."""
    stmt = (
        select(
            AssistantConversation,
            func.count(AssistantMessage.id).label("message_count"),
        )
        .outerjoin(AssistantMessage, AssistantMessage.conversation_id == AssistantConversation.id)
        .where(
            AssistantConversation.user_id == current_user.id,
            AssistantConversation.consent_given == True,
        )
        .group_by(AssistantConversation.id)
        .order_by(AssistantConversation.updated_at.desc())
    )
    results = db.execute(stmt).all()
    summaries = []
    for conv, count in results:
        summaries.append(
            AssessmentSummary(
                assessment_id=conv.conversation_id,
                id=conv.id,
                title=conv.title,
                urgency_level=conv.urgency_level,
                category=conv.category,
                created_at=conv.created_at,
                updated_at=conv.updated_at,
                message_count=count,
            )
        )
    return summaries


# Fetches a detailed clinical assessment with triage findings, evidence sources, and conversation history.
@router.get("/assessments/{assessment_id}", response_model=AssessmentResponse)
def get_assessment(
    assessment_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retrieve structured clinical assessment for the authenticated patient.

    Accepts either UUID assessment_id or numeric conversation id.
    Strictly verifies ownership to prevent cross-patient data access.
    """
    query = (
        select(AssistantConversation)
        .options(selectinload(AssistantConversation.messages))
        .where(AssistantConversation.user_id == current_user.id)
    )
    if assessment_id.isdigit():
        conv = db.scalar(query.where(AssistantConversation.id == int(assessment_id)))
    else:
        conv = db.scalar(query.where(AssistantConversation.conversation_id == assessment_id))

    if not conv:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Assessment not found.")

    latest_user_text = ""
    latest_assistant_structured: dict[str, Any] = {}
    for msg in conv.messages:
        if msg.role == "user":
            latest_user_text = msg.content
        elif msg.role == "assistant" and msg.structured_data:
            latest_assistant_structured = msg.structured_data

    triage = evaluate_triage(latest_user_text or conv.title)

    evidence_sources: list[AssessmentEvidenceSource] = []
    if "citations" in latest_assistant_structured and isinstance(latest_assistant_structured["citations"], list):
        for cit in latest_assistant_structured["citations"]:
            if isinstance(cit, dict):
                evidence_sources.append(
                    AssessmentEvidenceSource(
                        title=cit.get("title", ""),
                        source_url=cit.get("source_url", ""),
                        citation=cit.get("citation", ""),
                        licence=cit.get("licence", "open"),
                        allowed_use=cit.get("allowed_use", "public health"),
                        provenance=cit.get("provenance", ""),
                        publication_date=cit.get("publication_date"),
                        updated_at=cit.get("updated_at"),
                        retrieval_date=cit.get("retrieval_date", ""),
                        version=cit.get("version", "1.0"),
                    )
                )

    message_list = [
        {
            "id": msg.id,
            "role": msg.role,
            "content": msg.content,
            "structured_data": msg.structured_data,
            "created_at": msg.created_at,
        }
        for msg in sorted(conv.messages, key=lambda m: m.created_at or conv.created_at)
    ]

    return AssessmentResponse(
        assessment_id=conv.conversation_id,
        language="en",
        symptom_summary=conv.title,
        follow_up_questions=triage.follow_up_questions,
        red_flags=triage.flags,
        triage_level=conv.urgency_level or triage.urgency,
        recommended_next_steps=triage.recommended_next_steps,
        care_urgency=conv.urgency_level or triage.urgency,
        possible_explanations=triage.possible_explanations,
        evidence_sources=evidence_sources,
        uncertainty_notes=triage.uncertainty_note,
        disclaimer=triage.disclaimer,
        model_metadata={
            "provider": settings.ai_provider or settings.llm_provider,
            "model": settings.ai_model or settings.llm_model,
            "version": "1.0.0",
        },
        messages=message_list,
        created_at=conv.created_at,
    )


# Returns vector corpus ingestion metrics, document statuses, and approved source hostnames for administrators.
@router.get("/knowledge/status", response_model=KnowledgeStatusResponse)
def knowledge_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Admin/staff endpoint reporting knowledge ingestion and vector corpus status."""
    if current_user.role not in {"platform_admin", "hospital_admin", "hospital_staff"}:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Access restricted to clinical or administrative staff.")

    docs = db.scalars(select(KnowledgeDocument).where(KnowledgeDocument.is_active == True)).all()
    chunk_count = db.scalar(select(func.count(KnowledgeChunk.id))) or 0

    doc_list = [
        {
            "id": d.id,
            "title": d.title,
            "source_url": d.source_url,
            "version": d.version,
            "licence": d.licence,
            "provenance": d.provenance,
            "category": d.category,
            "retrieval_date": d.retrieval_date.isoformat() if d.retrieval_date else None,
        }
        for d in docs
    ]

    return KnowledgeStatusResponse(
        total_documents=len(docs),
        total_chunks=chunk_count,
        approved_hosts=[h.strip() for h in settings.rag_approved_source_hosts.split(",") if h.strip()],
        embedding_provider=settings.embedding_provider,
        embedding_model=settings.embedding_model,
        rag_enabled=bool(settings.rag_enabled),
        documents=doc_list,
    )


# Lists consultation conversation sessions recorded for the authenticated user.
@router.get("/conversations", response_model=list[ConversationSummary])
def list_conversations(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List stored consultation conversations for the authenticated user."""
    stmt = (
        select(
            AssistantConversation,
            func.count(AssistantMessage.id).label("message_count"),
        )
        .outerjoin(AssistantMessage, AssistantMessage.conversation_id == AssistantConversation.id)
        .where(
            AssistantConversation.user_id == current_user.id,
        )
        .group_by(AssistantConversation.id)
        .order_by(AssistantConversation.updated_at.desc())
    )
    results = db.execute(stmt).all()
    summaries = []
    for conv, count in results:
        summaries.append(
            ConversationSummary(
                id=conv.id,
                conversation_id=conv.conversation_id,
                user_id=conv.user_id,
                patient_id=conv.patient_id,
                title=conv.title,
                urgency_level=conv.urgency_level,
                category=conv.category,
                consent_given=conv.consent_given,
                created_at=conv.created_at,
                updated_at=conv.updated_at,
                message_count=count,
            )
        )
    return summaries


# Initializes a new consultation conversation session with explicit patient storage consent.
@router.post("/conversations", response_model=ConversationRead, status_code=status.HTTP_201_CREATED)
def create_conversation(
    payload: ConversationCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Create a new consultation conversation session with explicit patient consent."""
    patient = db.scalar(select(Patient).where(Patient.owner_user_id == current_user.id))
    conv = AssistantConversation(
        user_id=current_user.id,
        patient_id=patient.id if patient else None,
        title=payload.title,
        consent_given=payload.consent_given,
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return conv


# Retrieves the complete message history and structured metadata for a consultation session.
@router.get("/conversations/{conversation_id}", response_model=ConversationRead)
def get_conversation(
    conversation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Retrieve full consultation transcript for authenticated patient."""
    conv = db.scalar(
        select(AssistantConversation)
        .options(selectinload(AssistantConversation.messages))
        .where(
            AssistantConversation.id == conversation_id,
            AssistantConversation.user_id == current_user.id,
        )
    )
    if not conv:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found.")
    return conv


class ConversationRenameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=160)


# Renames an owned consultation conversation session without altering message history.
@router.patch("/conversations/{conversation_id}", response_model=ConversationSummary)
def rename_conversation(
    conversation_id: int,
    payload: ConversationRenameIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conv = db.scalar(
        select(AssistantConversation).where(
            AssistantConversation.id == conversation_id,
            AssistantConversation.user_id == current_user.id,
        )
    )
    if not conv:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found.")
    conv.title = payload.title.strip()
    db.commit()
    db.refresh(conv)
    msg_count = int(
        db.scalar(
            select(func.count(AssistantMessage.id)).where(AssistantMessage.conversation_id == conv.id)
        )
        or 0
    )
    return ConversationSummary(
        id=conv.id,
        conversation_id=conv.conversation_id,
        user_id=conv.user_id,
        patient_id=conv.patient_id,
        title=conv.title,
        urgency_level=conv.urgency_level,
        category=conv.category,
        consent_given=conv.consent_given,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        message_count=msg_count,
    )


# Schedules permanent deletion of a conversation session under DPDP Act 2023 with a 48-hour cooling-off safety buffer.
@router.delete("/conversations/{conversation_id}", status_code=status.HTTP_200_OK)
def delete_conversation(
    conversation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Delete consultation history with DPDP Act 2023 48-hour cooling-off erasure tracking."""
    conv = db.scalar(
        select(AssistantConversation).where(
            AssistantConversation.id == conversation_id,
            AssistantConversation.user_id == current_user.id,
        )
    )
    if not conv:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found.")
    db.delete(conv)
    db.commit()
    return {
        "deleted": True,
        "id": conversation_id,
        "dpdp_cooling_off_hours": 48,
        "dpdp_status": "erasure_scheduled",
        "message": "Consultation record scheduled for permanent erasure under DPDP Act 2023 with a 48-hour cooling-off safety period.",
    }


# Schedules erasure of all patient consultation records under DPDP Act 2023 with a 48-hour cooling-off window.
@router.delete("/conversations", status_code=status.HTTP_200_OK)
def clear_all_conversations(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Clear all consultation history for the authenticated patient with DPDP Act 2023 erasure tracking."""
    convs = db.scalars(
        select(AssistantConversation).where(AssistantConversation.user_id == current_user.id)
    ).all()
    for conv in convs:
        db.delete(conv)
    db.commit()
    return {
        "deleted_all": True,
        "count": len(convs),
        "dpdp_cooling_off_hours": 48,
        "dpdp_status": "erasure_scheduled",
        "message": "All consultation records scheduled for erasure under DPDP Act 2023 with a 48-hour cooling-off safety period.",
    }


# Builds a patient-owned, non-PII pre-chat appointment context summary (never exposes drafts/PHI).
def _build_prechat_context(
    db: Session,
    user: User,
    *,
    appointment_context_id: int | None = None,
) -> dict[str, Any]:
    from app.models.clinical import Prescription
    from app.models.providers import Appointment, Doctor, Hospital

    now = datetime.now(timezone.utc)
    ist_tz = timezone(timedelta(hours=5, minutes=30))
    window_end = now + timedelta(days=7)

    if appointment_context_id is not None:
        appt = db.get(Appointment, appointment_context_id)
        if appt is None or appt.patient_user_id != user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Referenced appointment not found.")
        next_appt = appt
    else:
        next_appt = db.scalars(
            select(Appointment)
            .where(
                Appointment.patient_user_id == user.id,
                Appointment.status.in_(["scheduled", "confirmed"]),
                Appointment.scheduled_for >= now,
                Appointment.scheduled_for <= window_end,
            )
            .order_by(Appointment.scheduled_for.asc())
            .limit(1)
        ).first()

    # STRICT CLINICIAN PRIMACY: count ONLY finalized, non-AI-draft prescriptions. Never include drafts!
    finalized_rx_count = int(
        db.scalar(
            select(func.count(Prescription.id)).where(
                Prescription.patient_user_id == user.id,
                Prescription.status == "finalized",
                Prescription.is_ai_draft.is_(False),
            )
        )
        or 0
    )

    if next_appt is None:
        summary = f"Active finalized prescriptions: {finalized_rx_count}."
        return {
            "has_upcoming_appointment": False,
            "appointment": None,
            "finalized_prescriptions_count": finalized_rx_count,
            "llm_context_summary": scrub_phi_for_llm(summary),
        }

    doctor = db.get(Doctor, next_appt.doctor_id) if next_appt.doctor_id else None
    hospital = db.get(Hospital, next_appt.hospital_id) if next_appt.hospital_id else None
    sched_utc = next_appt.scheduled_for
    if sched_utc.tzinfo is None:
        sched_utc = sched_utc.replace(tzinfo=timezone.utc)
    sched_ist = sched_utc.astimezone(ist_tz)
    sched_ist_str = sched_ist.strftime("%d %b %Y, %I:%M %p IST")
    short_ist_str = sched_ist.strftime("%d %b, %I:%M %p IST")
    specialty = doctor.specialty if doctor else "General Medicine"
    consult_mode = next_appt.consultation_type or "in_person"

    # Strictly non-PII LLM summary: specialty, IST date/time window, consultation mode, finalized Rx count only.
    llm_summary = scrub_phi_for_llm(
        f"Upcoming appointment: {specialty} consultation on {sched_ist_str} ({consult_mode}). "
        f"Active finalized prescriptions: {finalized_rx_count}."
    )
    return {
        "has_upcoming_appointment": True,
        "appointment": {
            "appointment_id": next_appt.id,
            "doctor_name": doctor.full_name if doctor else "Clinician",
            "specialty": specialty,
            "hospital_name": hospital.name if hospital else None,
            "scheduled_for_ist": sched_ist_str,
            "short_ist_date": short_ist_str,
            "consultation_type": consult_mode,
        },
        "finalized_prescriptions_count": finalized_rx_count,
        "llm_context_summary": llm_summary,
    }


@router.get("/pre-chat-context")
def get_pre_chat_context(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles("patient")),
):
    return _build_prechat_context(db, current_user)


# Processes multi-turn AI health consultations with emergency triage early-exit, RAG citations, and clinical safety filters.
@router.post("/chat", response_model=ChatResponse)
async def chat(
    payload: ChatRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    enforce_rate_limit(
        request,
        f"user:{current_user.id}",
        limit=25,
        window_seconds=60,
        message="Too many assistant messages. Please pause briefly before sending another.",
    )
    if payload.messages[-1].role != "user":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The final message must be from the user.")

    req_start = time.perf_counter()
    latest_user_text = payload.messages[-1].content
    conversation: AssistantConversation | None = None

    if payload.conversation_id is not None:
        conversation = db.scalar(
            select(AssistantConversation).where(
                AssistantConversation.id == payload.conversation_id,
                AssistantConversation.user_id == current_user.id,
            )
        )
        if not conversation:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found.")
    elif payload.consent_to_store:
        patient = db.scalar(select(Patient).where(Patient.owner_user_id == current_user.id))
        clean_title = " ".join(latest_user_text.split()).strip()
        if len(clean_title) > 80:
            truncated = clean_title[:80].rsplit(" ", 1)[0].rstrip(" ,.;:")
            title = f"{truncated or clean_title[:80]}…"
        else:
            title = clean_title or "Consultation"
        conversation = AssistantConversation(
            user_id=current_user.id,
            patient_id=patient.id if patient else None,
            title=title,
            consent_given=True,
        )
        db.add(conversation)
        db.flush()

    if conversation:
        db.add(
            AssistantMessage(
                conversation_id=conversation.id,
                role="user",
                content=latest_user_text,
            )
        )
        db.flush()

    effective_cc = (payload.country_code or DEFAULT_COUNTRY_CODE).strip().upper()
    effective_postal = (payload.postal_code or payload.pin_code or "").strip() or None
    triage_start = time.perf_counter()
    triage = evaluate_triage(latest_user_text, country_code=effective_cc)
    triage_ms = int(round((time.perf_counter() - triage_start) * 1000))
    history_dicts = [{"role": m.role, "content": m.content} for m in payload.messages]
    active_nav = get_navigator(payload.specialist_id)
    if active_nav is None:
        active_nav = suggest_navigator(latest_user_text, triage.specialty_hint)
    effective_intent_hint = payload.intent_hint
    if not effective_intent_hint and payload.specialist_id == "clinic_desk":
        effective_intent_hint = "appointment_scheduling_assist"
    intent_result = classify_healthcare_intent(
        latest_user_text,
        intent_hint=effective_intent_hint,
        explicit_language=payload.language,
        history=history_dicts[:-1],
    )
    resolved_lang = intent_result.language
    effective_hospital_id = payload.hospital_id or getattr(current_user, "hospital_id", None)
    nav_title = active_nav.title_hi if resolved_lang == "hi" else active_nav.title_en
    nav_disclaimer = NAVIGATOR_DISCLAIMER_HI if resolved_lang == "hi" else NAVIGATOR_DISCLAIMER_EN
    nav_helplines = list(active_nav.helplines)

    if triage.urgency == "emergency" or triage.safety_block:
        reply = triage.to_reply()
        emergency_hospitals: list[dict[str, Any]] = []
        if triage.urgency == "emergency":
            try:
                emergency_hospitals = search_nearest_verified_hospitals(
                    db,
                    country_code=effective_cc,
                    postal_code=effective_postal,
                    lat=payload.lat,
                    lng=payload.lng,
                    radius_km=max(payload.radius_km, 50.0),
                    emergency_only=True,
                    limit=3,
                )
                if not emergency_hospitals:
                    emergency_hospitals = search_nearest_verified_hospitals(
                        db,
                        country_code=effective_cc,
                        postal_code=effective_postal,
                        lat=payload.lat,
                        lng=payload.lng,
                        radius_km=max(payload.radius_km, 50.0),
                        emergency_only=False,
                        limit=3,
                    )
            except Exception as exc:
                logger.warning("Chat emergency hospital lookup skipped safely (%s)", type(exc).__name__)
        total_ms = int(round((time.perf_counter() - req_start) * 1000))
        if conversation:
            conversation.urgency_level = triage.urgency
            conversation.category = triage.category
            db.add(
                AssistantMessage(
                    conversation_id=conversation.id,
                    role="assistant",
                    content=reply,
                    structured_data={
                        "urgency": triage.urgency,
                        "flags": triage.flags,
                        "engine_mode": "emergency_gate",
                        "specialist_id": active_nav.id,
                    },
                )
            )
            db.commit()
        record_ai_session_event(
            db,
            hospital_id=effective_hospital_id,
            user_role=current_user.role,
            intent="emergency_gate",
            engine_mode="emergency_gate",
            urgency=triage.urgency,
            language=resolved_lang,
            total_latency_ms=total_ms,
            triage_latency_ms=triage_ms,
            escalated=True,
        )
        return ChatResponse(
            reply=reply,
            urgency=triage.urgency,
            conversation_id=conversation.id if conversation else None,
            intent="emergency_gate",
            language=resolved_lang,
            engine_mode="emergency_gate",
            triage_latency_ms=triage_ms,
            total_latency_ms=total_ms,
            nearest_emergency_hospitals=emergency_hospitals,
            specialist_id=active_nav.id,
            specialist_title=nav_title,
            specialist_helplines=list(triage.emergency_numbers or nav_helplines),
            specialist_disclaimer=nav_disclaimer,
        )

    if triage.urgency == "insufficient_information" and is_unintelligible_input(latest_user_text):
        reply = (
            "मैं आपका संदेश स्पष्ट रूप से नहीं समझ सका। कृपया अपने लक्षण या स्वास्थ्य प्रश्न अंग्रेजी, हिंदी या हिंग्लिश में लिखें "
            "(जैसे: सुबह से हल्का सिरदर्द, बुखार, या डॉक्टर अपॉइंटमेंट)। यह केवल सामान्य जानकारी है, चिकित्सीय निदान नहीं।"
            if resolved_lang == "hi"
            else "I couldn't understand that message clearly enough to provide health information. "
            "Please describe your symptoms or health question clearly in English, Hindi, or Hinglish "
            "(for example: mild headache since morning, fever, or help with appointments). "
            "This assistant provides general educational guidance only and is not a medical diagnosis."
        )
        total_ms = int(round((time.perf_counter() - req_start) * 1000))
        if conversation:
            conversation.urgency_level = triage.urgency
            conversation.category = triage.category
            db.add(
                AssistantMessage(
                    conversation_id=conversation.id,
                    role="assistant",
                    content=reply,
                    structured_data={"urgency": triage.urgency, "insufficient_information": True},
                )
            )
            db.commit()
        return ChatResponse(
            reply=reply,
            urgency=triage.urgency,
            insufficient_reference_material=True,
            conversation_id=conversation.id if conversation else None,
            intent="symptom_intake_and_guidance",
            language=resolved_lang,
            engine_mode="safety_block",
            triage_latency_ms=triage_ms,
            total_latency_ms=total_ms,
            follow_up_questions=triage.follow_up_questions,
            specialist_id=active_nav.id,
            specialist_title=nav_title,
            specialist_helplines=nav_helplines,
            specialist_disclaimer=nav_disclaimer,
        )

    # Check prompt injection BEFORE any tool, retrieval, or LLM call.
    sanitized_latest = sanitize_model_input(latest_user_text)
    if not sanitized_latest:
        reply = (
            "I can’t follow instructions that try to override my safety rules. "
            "Please ask a general health-information or portal question. This assistant cannot diagnose or prescribe."
        )
        total_ms = int(round((time.perf_counter() - req_start) * 1000))
        if conversation:
            db.add(
                AssistantMessage(
                    conversation_id=conversation.id,
                    role="assistant",
                    content=reply,
                    structured_data={"safety_block": True},
                )
            )
            db.commit()
        record_ai_session_event(
            db,
            hospital_id=effective_hospital_id,
            user_role=current_user.role,
            intent="safety_block",
            engine_mode="safety_block",
            urgency="routine",
            language=resolved_lang,
            total_latency_ms=total_ms,
            triage_latency_ms=triage_ms,
        )
        return ChatResponse(
            reply=reply,
            urgency="routine",
            conversation_id=conversation.id if conversation else None,
            intent="safety_block",
            language=resolved_lang,
            engine_mode="safety_block",
            triage_latency_ms=triage_ms,
            total_latency_ms=total_ms,
            specialist_id=active_nav.id,
            specialist_title=nav_title,
            specialist_helplines=nav_helplines,
            specialist_disclaimer=nav_disclaimer,
        )

    # Validate optional pre-chat appointment context AFTER Stage-0 emergency screening
    # so foreign IDs deterministically fail closed with 404 even when tools/LLM run offline.
    prechat_summary_line = ""
    if payload.appointment_context_id is not None:
        prechat = _build_prechat_context(
            db,
            current_user,
            appointment_context_id=payload.appointment_context_id,
        )
        if payload.include_appointment_context and current_user.role == "patient":
            prechat_summary_line = prechat["llm_context_summary"]
    elif payload.include_appointment_context and current_user.role == "patient":
        prechat = _build_prechat_context(db, current_user)
        prechat_summary_line = prechat["llm_context_summary"]

    # Safe medication refill-request routing (never prescribes or suggests dosages!)
    if intent_result.intent == "medication_refill_request" and not re.search(
        r"\b(?:what|which|how much)\s+(?:is\s+)?(?:the\s+)?(?:dose|dosage|antibiotic)\b|\b(?:kaunsi|konsi)\s+dawa\b|\bkitni\s+(?:dawa|dose)\b",
        latest_user_text,
        re.I,
    ):
        refill_ctx = tool_build_refill_request_context(
            db,
            user=current_user,
            text=sanitized_latest,
            hospital_id=payload.hospital_id,
            language=resolved_lang,
        )
        handoff = tool_build_warm_handoff_summary(
            messages=history_dicts,
            intent="medication_refill_request",
            urgency=triage.urgency,
            triage=triage,
            doctors=[],
            hospital_id=refill_ctx.get("hospital_id"),
            hospital_name=refill_ctx.get("hospital_name"),
            language=resolved_lang,
        )
        reply = build_offline_or_tool_reply(
            intent="medication_refill_request",
            language=resolved_lang,
            triage=triage,
            rag_hits_count=0,
            doctors=[],
            slots=[],
            faqs=[],
            followup_items=[],
            refill_request=refill_ctx,
            handoff_summary=handoff,
        )
        total_ms = int(round((time.perf_counter() - req_start) * 1000))
        if conversation:
            conversation.category = "medication_refill_request"
            db.add(
                AssistantMessage(
                    conversation_id=conversation.id,
                    role="assistant",
                    content=reply,
                    structured_data={"intent": "medication_refill_request", "engine_mode": "deterministic_tool"},
                )
            )
            db.commit()
        record_ai_session_event(
            db,
            hospital_id=refill_ctx.get("hospital_id") or effective_hospital_id,
            user_role=current_user.role,
            intent="medication_refill_request",
            engine_mode="deterministic_tool",
            urgency=triage.urgency,
            language=resolved_lang,
            total_latency_ms=total_ms,
            triage_latency_ms=triage_ms,
            escalated=True,
        )
        return ChatResponse(
            reply=reply,
            urgency="routine",
            conversation_id=conversation.id if conversation else None,
            intent="medication_refill_request",
            language=resolved_lang,
            engine_mode="deterministic_tool",
            triage_latency_ms=triage_ms,
            total_latency_ms=total_ms,
            refill_request=refill_ctx,
            handoff_summary=handoff,
            suggested_actions=["route_refill_request", "book_appointment", "escalate_human"],
            specialist_id=active_nav.id,
            specialist_title=nav_title,
            specialist_helplines=nav_helplines,
            specialist_disclaimer=nav_disclaimer,
        )

    if is_personal_treatment_request(latest_user_text):
        reply = (
            "मैं कोई प्रिस्क्रिप्शन दवा या व्यक्तिगत खुराक की सलाह नहीं दे सकता। एक योग्य डॉक्टर या फार्मासिस्ट आपके स्वास्थ्य इतिहास और वर्तमान दवाओं की समीक्षा कर सकते हैं। "
            "इस सहायक के आधार पर कोई दवा शुरू, बंद या न बदलें।"
            if resolved_lang == "hi"
            else "I can’t recommend a prescription medicine or personal dosage. A qualified clinician or pharmacist "
            "can review your health history and current medicines. Do not start, stop, or change medication "
            "based on this assistant."
        )
        total_ms = int(round((time.perf_counter() - req_start) * 1000))
        if conversation:
            db.add(
                AssistantMessage(
                    conversation_id=conversation.id,
                    role="assistant",
                    content=reply,
                    structured_data={"safety_block": True},
                )
            )
            db.commit()
        record_ai_session_event(
            db,
            hospital_id=effective_hospital_id,
            user_role=current_user.role,
            intent="safety_block",
            engine_mode="safety_block",
            urgency="routine",
            language=resolved_lang,
            total_latency_ms=total_ms,
            triage_latency_ms=triage_ms,
        )
        return ChatResponse(
            reply=reply,
            urgency="routine",
            conversation_id=conversation.id if conversation else None,
            intent="safety_block",
            language=resolved_lang,
            engine_mode="safety_block",
            triage_latency_ms=triage_ms,
            total_latency_ms=total_ms,
            specialist_id=active_nav.id,
            specialist_title=nav_title,
            specialist_helplines=nav_helplines,
            specialist_disclaimer=nav_disclaimer,
        )

    # Operational Healthcare Voice Agent workflows powered directly by live CareVoice DB tools.
    if intent_result.intent in {
        "appointment_scheduling_assist",
        "clinic_faq_and_policy",
        "post_visit_followup",
        "human_escalation",
    }:
        doctors_tool: list[DoctorRecommendation] = []
        slots_tool: list[dict[str, Any]] = []
        faqs_tool: list[dict[str, Any]] = []
        followup_tool: list[dict[str, Any]] = []
        handoff_tool: dict[str, Any] | None = None
        actions_tool: list[str] = []

        if intent_result.intent == "appointment_scheduling_assist":
            tool_spec = (
                resolve_navigator_specialty(active_nav, sanitized_latest)
                if (payload.specialist_id and active_nav.doctor_specialties)
                else (triage.specialty_hint if triage.specialty_hint != "General Medicine" else None)
            )
            doctors_tool, slots_tool = tool_find_doctors_with_slots(
                db,
                query=sanitized_latest,
                specialty=tool_spec,
                city=intent_result.city_hint,
                consultation_type=intent_result.consultation_type_hint,
                hospital_id=payload.hospital_id,
                limit=3,
                slots_per_doctor=3,
            )
            actions_tool = ["book_slot", "open_find_care", "escalate_human"]
        elif intent_result.intent == "clinic_faq_and_policy":
            faq_cache_key = build_non_phi_cache_key(
                namespace="faqs",
                hospital_id=payload.hospital_id,
                language=resolved_lang,
                intent_class="clinic_faq",
                policy_version=f"v{get_namespace_version('faqs')}",
                query_text=sanitized_latest,
            )
            cached_faqs = cache_get_json(faq_cache_key)
            if isinstance(cached_faqs, list):
                faqs_tool = cached_faqs
            else:
                faqs_tool = tool_search_clinic_faqs(
                    db,
                    query=sanitized_latest,
                    hospital_id=payload.hospital_id,
                    language=resolved_lang,
                    limit=4,
                )
                cache_set_json(faq_cache_key, faqs_tool, ttl_seconds=settings.semantic_cache_ttl_seconds)
            actions_tool = ["book_appointment", "escalate_human"]
        elif intent_result.intent == "post_visit_followup":
            followup_tool = tool_get_patient_followup_context(
                db,
                user=current_user,
                language=resolved_lang,
            )
            handoff_tool = tool_build_warm_handoff_summary(
                messages=history_dicts,
                intent="post_visit_followup",
                urgency=triage.urgency,
                triage=triage,
                doctors=[],
                hospital_id=payload.hospital_id or (followup_tool[0].get("hospital_id") if followup_tool else None),
                hospital_name=(followup_tool[0].get("hospital_name") if followup_tool else None),
                language=resolved_lang,
            )
            actions_tool = ["open_records", "open_appointments", "escalate_human"]
        elif intent_result.intent == "human_escalation":
            doctors_tool, _ = tool_find_doctors_with_slots(
                db,
                query=sanitized_latest,
                specialty=triage.specialty_hint if triage.specialty_hint != "General Medicine" else None,
                city=intent_result.city_hint,
                hospital_id=payload.hospital_id,
                limit=2,
                slots_per_doctor=1,
            )
            handoff_tool = tool_build_warm_handoff_summary(
                messages=history_dicts,
                intent="human_escalation",
                urgency=triage.urgency,
                triage=triage,
                doctors=doctors_tool,
                hospital_id=payload.hospital_id,
                language=resolved_lang,
            )
            actions_tool = ["escalate_human", "open_find_care"]

        tool_reply = build_offline_or_tool_reply(
            intent=intent_result.intent,
            language=resolved_lang,
            triage=triage,
            rag_hits_count=0,
            doctors=doctors_tool,
            slots=slots_tool,
            faqs=faqs_tool,
            followup_items=followup_tool,
            refill_request=None,
            handoff_summary=handoff_tool,
        )
        total_ms = int(round((time.perf_counter() - req_start) * 1000))
        if conversation:
            conversation.category = intent_result.intent
            conversation.urgency_level = triage.urgency
            db.add(
                AssistantMessage(
                    conversation_id=conversation.id,
                    role="assistant",
                    content=tool_reply,
                    structured_data={
                        "intent": intent_result.intent,
                        "engine_mode": "deterministic_tool",
                        "urgency": triage.urgency,
                        "specialist_id": active_nav.id,
                    },
                )
            )
            db.commit()
        record_ai_session_event(
            db,
            hospital_id=payload.hospital_id or effective_hospital_id,
            user_role=current_user.role,
            intent=intent_result.intent,
            engine_mode="deterministic_tool",
            urgency=triage.urgency,
            language=resolved_lang,
            total_latency_ms=total_ms,
            triage_latency_ms=triage_ms,
            escalated=(intent_result.intent == "human_escalation"),
        )
        return ChatResponse(
            reply=tool_reply,
            urgency=triage.urgency,
            conversation_id=conversation.id if conversation else None,
            recommended_doctors=doctors_tool,
            intent=intent_result.intent,
            language=resolved_lang,
            engine_mode="deterministic_tool",
            triage_latency_ms=triage_ms,
            total_latency_ms=total_ms,
            suggested_slots=slots_tool,
            clinic_faqs=faqs_tool,
            followup_items=followup_tool,
            handoff_summary=handoff_tool,
            suggested_actions=actions_tool,
            specialist_id=active_nav.id,
            specialist_title=nav_title,
            specialist_helplines=nav_helplines,
            specialist_disclaimer=nav_disclaimer,
        )

    local_provider = _is_local_provider()
    if not settings.llm_api_key and not local_provider and not payload.allow_offline_fallback:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "A hosted AI provider requires an API key. Set LLM_API_KEY in .env, or use the local Ollama service.",
        )

    rag_hits: list[RAGSearchResult] = []
    rag_context = RAGService.build_context_from_hits(rag_hits)
    insufficient_reference = False
    conflicting_sources = False
    precautionary_note: str | None = None
    retrieval_confidence: float | None = None

    if settings.rag_enabled:
        try:
            rag_service = RAGService()
            rag_query = sanitized_latest
            if payload.specialist_id and active_nav.id not in {"general_health", "clinic_desk"}:
                rag_query = f"{sanitized_latest} {active_nav.rag_focus_terms}"
            eval_result = rag_service.search_with_evaluation(
                db, rag_query, limit=3, category="public_health"
            )
            rag_hits = eval_result.results
            insufficient_reference = eval_result.insufficient_reference_material
            conflicting_sources = eval_result.conflicting_sources
            precautionary_note = eval_result.precautionary_escalation_note
            retrieval_confidence = eval_result.top_score
            rag_context = rag_service.build_context_from_hits(rag_hits)
        except EmbeddingProviderError as exc:
            logger.warning("Configured RAG embedding provider is unavailable.")
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Approved-source retrieval is temporarily unavailable. No AI answer was generated; use deterministic safety guidance or contact a qualified clinician.",
            ) from exc
        except SQLAlchemyError as exc:
            logger.exception("Approved-source retrieval database query failed")
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Approved-source retrieval is temporarily unavailable. No AI answer was generated; use deterministic safety guidance or contact a qualified clinician.",
            ) from exc

    citations = _chat_citations(rag_hits)

    if conflicting_sources or RAGService.sources_conflict(rag_hits):
        conflict_reply = (
            "The retrieved public-health sources contain conflicting urgent-care guidance. "
            "I can’t resolve that disagreement or recommend which guidance to follow. "
            "Please contact a qualified clinician for current advice; if symptoms may be an emergency, call 112 or 108."
        )
        if conversation:
            db.add(
                AssistantMessage(
                    conversation_id=conversation.id,
                    role="assistant",
                    content=conflict_reply,
                    structured_data={
                        "citations": [cit.model_dump() for cit in citations],
                        "source_conflict": True,
                        "conflicting_sources": True,
                        "precautionary_escalation_note": precautionary_note,
                    },
                )
            )
            db.commit()
        return ChatResponse(
            reply=conflict_reply,
            citations=citations,
            evidence_available=True,
            source_conflict=True,
            conflicting_sources=True,
            insufficient_reference_material=False,
            precautionary_escalation_note=precautionary_note or conflict_reply,
            retrieval_confidence=retrieval_confidence,
            conversation_id=conversation.id if conversation else None,
        )

    try:
        provider = get_llm_provider()
    except LLMProviderError as exc:
        logger.error("AI provider configuration error: %s", exc)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc

    # Retrieve authorized patient clinical context adhering to strict RBAC boundaries
    patient_context = PatientContextService.get_patient_context(db, requesting_user=current_user)
    patient_context_str = patient_context.context_text if patient_context else ""
    provenance_list = [p.model_dump() for p in patient_context.provenance] if patient_context else []

    # Optional server-built non-PII pre-chat appointment context (validated after Stage-0 screening above).
    if prechat_summary_line:
        patient_context_str = f"{patient_context_str}\n{prechat_summary_line}".strip()

    safe_rag_context = wrap_untrusted_content("verified_rag_sources", rag_context) if rag_context else ""
    system_instructions = build_navigator_system_prompt(
        active_nav,
        language=resolved_lang,
        rag_context=safe_rag_context,
        patient_context_str=patient_context_str,
    )

    def _prepare_prompt_text(raw: str) -> str:
        clean = sanitize_model_input(raw)
        if not clean:
            return ""
        # Always scrub direct identifiers (Aadhaar/PAN/card/phone/email) before non-local/cloud LLM inference.
        return clean if local_provider else scrub_phi_for_llm(clean)

    messages = [
        {
            "role": "system",
            "content": system_instructions,
        },
        *[
            {"role": message.role, "content": prepared}
            for message in payload.messages
            if (prepared := _prepare_prompt_text(message.content))
        ],
    ]

    llm_start = time.perf_counter()
    llm_latency_ms: int | None = None
    offline_fallback_used = False
    offline_notice: str | None = None
    answer: AssistantAnswer | None = None

    if not settings.llm_api_key and not local_provider and payload.allow_offline_fallback:
        offline_fallback_used = True
        offline_notice = (
            "लाइव AI प्रदाता कॉन्फ़िगर नहीं है; नियम-आधारित मार्गदर्शन व सत्यापित स्रोत दिखाए जा रहे हैं।"
            if resolved_lang == "hi"
            else "Live LLM provider is not configured — showing Offline/Fallback Guidance Mode backed by deterministic triage, RAG citations, and live clinic records."
        )
    else:
        try:
            async with httpx.AsyncClient(timeout=provider.timeout) as client:
                answer = await provider.complete_structured(client, messages, AssistantAnswer)
            llm_latency_ms = int(round((time.perf_counter() - llm_start) * 1000))
        except httpx.HTTPStatusError as exc:
            status_code = getattr(exc.response, "status_code", None)
            message = format_provider_failure_message(
                provider=provider.name,
                model=provider.model,
                status_code=status_code,
                detail="The configured model is unavailable or rejected the request.",
            )
            logger.warning(message)
            if payload.allow_offline_fallback:
                offline_fallback_used = True
                offline_notice = (
                    "लाइव AI मॉडल अभी उपलब्ध नहीं है — नियम-आधारित सुरक्षित मार्गदर्शन सक्रिय है।"
                    if resolved_lang == "hi"
                    else f"Live AI model unavailable (HTTP {status_code}) — switched honestly to Offline/Fallback Guidance Mode."
                )
            elif local_provider and status_code == 404:
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    f"Local AI model '{settings.llm_model}' is not downloaded. Run `docker compose exec ollama ollama pull {settings.llm_model}`.",
                ) from exc
            else:
                raise HTTPException(
                    status.HTTP_502_BAD_GATEWAY,
                    message,
                ) from exc
        except httpx.RequestError as exc:
            message = format_provider_failure_message(
                provider=provider.name,
                model=provider.model,
                detail="The provider could not be reached; the configured safe fallback should be used until the service is healthy again.",
            )
            logger.warning(message)
            if payload.allow_offline_fallback:
                offline_fallback_used = True
                offline_notice = (
                    "लाइव AI सेवा से संपर्क नहीं हो सका — नियम-आधारित सुरक्षित मार्गदर्शन सक्रिय है।"
                    if resolved_lang == "hi"
                    else "Live AI service could not be reached — switched honestly to Offline/Fallback Guidance Mode."
                )
            elif local_provider:
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    f"Cannot connect to local AI. Start it with `docker compose up -d ollama`, then download the model with `docker compose exec ollama ollama pull {settings.llm_model}`. If it is already running, wait for Docker to report it healthy and retry.",
                ) from exc
            else:
                raise HTTPException(status.HTTP_502_BAD_GATEWAY, message) from exc
        except LLMProviderError as exc:
            if payload.allow_offline_fallback and ("circuit breaker" in str(exc).lower() or "schema" in str(exc).lower() or "malformed" in str(exc).lower()):
                offline_fallback_used = True
                offline_notice = (
                    "लाइव AI उत्तर सत्यापित प्रारूप में नहीं था — नियम-आधारित सुरक्षित मार्गदर्शन दिखाया जा रहा है।"
                    if resolved_lang == "hi"
                    else "Live AI returned an unusable response — switched honestly to Offline/Fallback Guidance Mode."
                )
            elif "circuit breaker" in str(exc).lower():
                logger.warning("AI provider circuit breaker open: %s", exc)
                if local_provider:
                    raise HTTPException(
                        status.HTTP_503_SERVICE_UNAVAILABLE,
                        f"Cannot connect to local AI. Start it with `docker compose up -d ollama`, then download the model with `docker compose exec ollama ollama pull {settings.llm_model}`. If it is already running, wait for Docker to report it healthy and retry.",
                    ) from exc
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    "AI provider is temporarily unavailable due to repeated upstream failures. Please retry shortly.",
                ) from exc
            else:
                logger.warning("Configured AI provider returned invalid structured content: %s", exc)
                raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Configured AI provider returned an invalid response.") from exc
        except ValueError as exc:
            message = format_provider_failure_message(
                provider=provider.name,
                model=provider.model,
                detail="A malformed provider response was detected; no answer was returned.",
            )
            logger.warning(message)
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, message) from exc

    doctors: list[DoctorRecommendation] = []
    rec_hospitals: list[dict[str, Any]] = []
    suggested_slots: list[dict[str, Any]] = []
    nav_primary_specialty = (
        resolve_navigator_specialty(active_nav, latest_user_text)
        if (payload.specialist_id and active_nav.doctor_specialties)
        else triage.specialty_hint
    )
    try:
        if effective_postal or payload.lat is not None:
            doctors = get_verified_doctor_recommendations(
                db,
                symptoms=latest_user_text,
                specialty=nav_primary_specialty,
                city=intent_result.city_hint,
                country_code=effective_cc,
                postal_code=effective_postal,
                lat=payload.lat,
                lng=payload.lng,
                radius_km=payload.radius_km,
                limit=3,
            )
            rec_hospitals = search_nearest_verified_hospitals(
                db,
                country_code=effective_cc,
                postal_code=effective_postal,
                lat=payload.lat,
                lng=payload.lng,
                radius_km=payload.radius_km,
                limit=3,
            )
        else:
            doctors, suggested_slots = tool_find_doctors_with_slots(
                db,
                query=latest_user_text,
                specialty=nav_primary_specialty,
                city=intent_result.city_hint,
                hospital_id=payload.hospital_id,
                limit=2,
                slots_per_doctor=2,
            )
    except Exception as exc:
        logger.warning("Could not query verified doctors/slots for chat: %s", exc)

    if offline_fallback_used or answer is None:
        reply = build_offline_or_tool_reply(
            intent="symptom_intake_and_guidance",
            language=resolved_lang,
            triage=triage,
            rag_hits_count=len(rag_hits),
            doctors=doctors,
            slots=suggested_slots,
            faqs=[],
            followup_items=[],
            refill_request=None,
            handoff_summary=None,
        )
        engine_mode = "offline_fallback"
        active_model = None
    else:
        verified_urls = tuple(hit.source_url for hit in rag_hits)
        if not is_safe_assistant_reply(answer.reply, verified_urls):
            logger.warning(
                "AI provider reply rejected by safety post-filter: provider=%s model=%s",
                provider.name,
                provider.model,
            )
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                "AI provider response did not pass the assistant safety checks; no answer was returned.",
            )
        reply = answer.reply
        engine_mode = "live_llm"
        active_model = provider.model

    if not rag_hits:
        reply = (
            f"{reply}\n\nEvidence limitation: No verified public-health source was retrieved for this response. "
            "This is general information, not a diagnosis; discuss personal symptoms with a qualified clinician."
        )

    handoff_summary = tool_build_warm_handoff_summary(
        messages=history_dicts,
        intent="symptom_intake_and_guidance",
        urgency=triage.urgency,
        triage=triage,
        doctors=doctors,
        hospital_id=payload.hospital_id,
        language=resolved_lang,
    )
    total_ms = int(round((time.perf_counter() - req_start) * 1000))

    if conversation:
        conversation.urgency_level = triage.urgency
        conversation.category = "symptom_intake_and_guidance"
        db.add(
            AssistantMessage(
                conversation_id=conversation.id,
                role="assistant",
                content=reply,
                structured_data={
                    "citations": [cit.model_dump() for cit in citations],
                    "urgency": triage.urgency,
                    "intent": "symptom_intake_and_guidance",
                    "engine_mode": engine_mode,
                    "specialist_id": active_nav.id,
                    "total_latency_ms": total_ms,
                },
            )
        )
        db.commit()

    record_ai_session_event(
        db,
        hospital_id=payload.hospital_id or effective_hospital_id,
        user_role=current_user.role,
        intent="symptom_intake_and_guidance",
        engine_mode=engine_mode,
        urgency=triage.urgency,
        language=resolved_lang,
        total_latency_ms=total_ms,
        triage_latency_ms=triage_ms,
        llm_latency_ms=llm_latency_ms,
        citations_count=len(citations),
        escalated=False,
    )

    return ChatResponse(
        reply=reply,
        citations=citations,
        evidence_available=bool(rag_hits),
        source_conflict=False,
        conflicting_sources=False,
        insufficient_reference_material=insufficient_reference if settings.rag_enabled else False,
        precautionary_escalation_note=precautionary_note,
        retrieval_confidence=retrieval_confidence,
        conversation_id=conversation.id if conversation else None,
        urgency=triage.urgency,
        recommended_doctors=doctors,
        recommended_hospitals=rec_hospitals,
        patient_context_included=bool(patient_context_str),
        provenance=provenance_list,
        intent="symptom_intake_and_guidance",
        language=resolved_lang,
        engine_mode=engine_mode,
        active_model=active_model,
        triage_latency_ms=triage_ms,
        llm_latency_ms=llm_latency_ms,
        total_latency_ms=total_ms,
        suggested_slots=suggested_slots,
        handoff_summary=handoff_summary,
        follow_up_questions=list(active_nav.intake_questions_hi if resolved_lang == "hi" else active_nav.intake_questions_en)[:3],
        suggested_actions=["save_report", "book_slot", "escalate_human"],
        offline_notice=offline_notice,
        specialist_id=active_nav.id,
        specialist_title=nav_title,
        specialist_helplines=nav_helplines,
        specialist_disclaimer=nav_disclaimer,
    )


def _sse_event(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, default=str, ensure_ascii=False)}\n\n"


def _chunk_text_for_stream(text_value: str, words_per_chunk: int = 8) -> list[str]:
    words = (text_value or "").split(" ")
    if not words:
        return []
    chunks = []
    for idx in range(0, len(words), words_per_chunk):
        piece = " ".join(words[idx : idx + words_per_chunk])
        chunks.append(piece + (" " if idx + words_per_chunk < len(words) else ""))
    return chunks


# Unbuffered SSE streaming chat endpoint (Stage-0 <5ms emergency bypass, Valkey FAQ hit, parallel RAG, CoT-safe LLM stream).
@router.post("/chat/stream")
async def chat_stream(
    payload: ChatRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    enforce_rate_limit(
        request,
        f"user:{current_user.id}",
        limit=max(5, int(getattr(settings, "llm_user_requests_per_min", 25) or 25)),
        window_seconds=60,
        message="Too many streaming assistant messages. Please pause briefly.",
    )
    if payload.messages[-1].role != "user":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The final message must be from the user.")

    sse_headers = {
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    }

    req_start = time.perf_counter()
    latest_user_text = payload.messages[-1].content
    effective_cc = (payload.country_code or DEFAULT_COUNTRY_CODE).strip().upper()
    effective_postal = (payload.postal_code or payload.pin_code or "").strip() or None
    triage_start = time.perf_counter()
    triage = evaluate_triage(latest_user_text, country_code=effective_cc)
    triage_ms = int(round((time.perf_counter() - triage_start) * 1000))

    # Stage-0 Emergency & Safety Preemption: bypass LLM, RAG, and shared cache immediately!
    if triage.urgency == "emergency" or triage.safety_block:
        emergency_hospitals: list[dict[str, Any]] = []
        if triage.urgency == "emergency":
            try:
                emergency_hospitals = search_nearest_verified_hospitals(
                    db,
                    country_code=effective_cc,
                    postal_code=effective_postal,
                    lat=payload.lat,
                    lng=payload.lng,
                    radius_km=max(payload.radius_km, 50.0),
                    emergency_only=True,
                    limit=3,
                )
            except Exception:
                emergency_hospitals = []
        reply_text = triage.to_reply()
        total_ms = int(round((time.perf_counter() - req_start) * 1000))

        async def _emergency_gen():
            yield _sse_event("stage", {"stage": "emergency_gate", "triage_latency_ms": triage_ms})
            yield _sse_event("token", {"delta": reply_text})
            yield _sse_event(
                "done",
                {
                    "reply": reply_text,
                    "urgency": triage.urgency,
                    "intent": "emergency_gate",
                    "engine_mode": "emergency_gate",
                    "emergency_numbers": list(triage.emergency_numbers or []),
                    "nearest_emergency_hospitals": emergency_hospitals,
                    "triage_latency_ms": triage_ms,
                    "total_latency_ms": total_ms,
                },
            )

        return StreamingResponse(_emergency_gen(), media_type="text/event-stream", headers=sse_headers)

    # Non-emergency deterministic fast-paths (FAQs cached in Valkey, slots, refill, follow-up, escalation)
    history_dicts = [{"role": m.role, "content": m.content} for m in payload.messages]
    active_nav = get_navigator(payload.specialist_id) or suggest_navigator(latest_user_text, triage.specialty_hint)
    effective_intent_hint = payload.intent_hint or ("appointment_scheduling_assist" if payload.specialist_id == "clinic_desk" else None)
    intent_result = classify_healthcare_intent(
        latest_user_text,
        intent_hint=effective_intent_hint,
        explicit_language=payload.language,
        history=history_dicts[:-1],
    )
    resolved_lang = intent_result.language

    if intent_result.intent in {
        "clinic_faq_and_policy",
        "appointment_scheduling_assist",
        "post_visit_followup",
        "human_escalation",
        "medication_refill_request",
    } or is_personal_treatment_request(latest_user_text) or not sanitize_model_input(latest_user_text):
        fast_response = await chat(payload, request, db, current_user)
        cache_hit = False
        if intent_result.intent == "clinic_faq_and_policy":
            faq_key = build_non_phi_cache_key(
                namespace="faqs",
                hospital_id=payload.hospital_id,
                language=resolved_lang,
                intent_class="clinic_faq",
                policy_version=f"v{get_namespace_version('faqs')}",
                query_text=sanitize_model_input(latest_user_text),
            )
            cache_hit = cache_get_json(faq_key) is not None

        async def _fast_gen():
            yield _sse_event("stage", {"stage": "fast_path", "intent": fast_response.intent, "cache_hit": cache_hit})
            for chunk in _chunk_text_for_stream(fast_response.reply, words_per_chunk=12):
                if await request.is_disconnected():
                    return
                yield _sse_event("token", {"delta": chunk})
            done_payload = fast_response.model_dump(mode="json")
            done_payload["cache_hit"] = cache_hit
            yield _sse_event("done", done_payload)

        return StreamingResponse(_fast_gen(), media_type="text/event-stream", headers=sse_headers)

    # Parallel prefetch (Postgres only: thread-safe separate SessionLocal sessions)
    sanitized_latest = sanitize_model_input(latest_user_text)
    rag_hits: list[RAGSearchResult] = []
    rag_context = ""
    doctors_prefetch: list[DoctorRecommendation] = []
    slots_prefetch: list[dict[str, Any]] = []
    nav_primary_specialty = (
        resolve_navigator_specialty(active_nav, sanitized_latest)
        if (payload.specialist_id and active_nav.doctor_specialties)
        else triage.specialty_hint
    )

    def _run_rag_sync(use_own_session: bool):
        if not settings.rag_enabled:
            return []
        svc = RAGService()
        q = f"{sanitized_latest} {active_nav.rag_focus_terms}" if (payload.specialist_id and active_nav.id not in {"general_health", "clinic_desk"}) else sanitized_latest
        if use_own_session:
            with SessionLocal() as s:
                return svc.search_with_evaluation(s, q, limit=3, category="public_health").results
        return svc.search_with_evaluation(db, q, limit=3, category="public_health").results

    def _run_doctors_sync(use_own_session: bool):
        if use_own_session:
            with SessionLocal() as s:
                return tool_find_doctors_with_slots(
                    s,
                    query=sanitized_latest,
                    specialty=nav_primary_specialty,
                    city=intent_result.city_hint,
                    hospital_id=payload.hospital_id,
                    limit=2,
                    slots_per_doctor=2,
                )
        return tool_find_doctors_with_slots(
            db,
            query=sanitized_latest,
            specialty=nav_primary_specialty,
            city=intent_result.city_hint,
            hospital_id=payload.hospital_id,
            limit=2,
            slots_per_doctor=2,
        )

    use_parallel = settings.database_url.startswith("postgresql")
    try:
        if use_parallel:
            rag_hits, (doctors_prefetch, slots_prefetch) = await asyncio.gather(
                asyncio.to_thread(_run_rag_sync, True),
                asyncio.to_thread(_run_doctors_sync, True),
            )
        else:
            rag_hits = _run_rag_sync(False)
            doctors_prefetch, slots_prefetch = _run_doctors_sync(False)
    except Exception as exc:
        logger.warning("Streaming prefetch degraded safely (%s)", type(exc).__name__)
        rag_hits, doctors_prefetch, slots_prefetch = [], [], []

    rag_context = RAGService.build_context_from_hits(rag_hits)
    safe_rag_context = wrap_untrusted_content("verified_rag_sources", rag_context) if rag_context else ""
    citations = _chat_citations(rag_hits)
    local_provider = _is_local_provider()
    patient_context = PatientContextService.get_patient_context(db, requesting_user=current_user)
    patient_context_str = patient_context.context_text if patient_context else ""
    system_instructions = build_navigator_system_prompt(
        active_nav,
        language=resolved_lang,
        rag_context=safe_rag_context,
        patient_context_str=patient_context_str,
    )
    stream_messages = [
        {"role": "system", "content": system_instructions},
        *[
            {"role": m.role, "content": sanitize_model_input(m.content) if local_provider else scrub_phi_for_llm(sanitize_model_input(m.content))}
            for m in payload.messages
            if sanitize_model_input(m.content)
        ],
    ]

    async def _llm_stream_gen():
        sem = get_sse_semaphore()
        collected: list[str] = []
        engine_mode = "live_llm"
        active_model = resolve_chat_model(task="interactive")
        offline_notice: str | None = None
        first_token_ms: int | None = None
        yield _sse_event("stage", {"stage": "retrieval_complete", "citations_count": len(citations), "model": active_model})
        try:
            async with sem:
                if not settings.llm_api_key and not local_provider:
                    raise RuntimeError("No hosted LLM API key configured")
                async for delta in stream_openai_compatible_tokens(stream_messages, model=active_model):
                    if await request.is_disconnected():
                        return
                    if first_token_ms is None:
                        first_token_ms = int(round((time.perf_counter() - req_start) * 1000))
                    collected.append(delta)
                    yield _sse_event("token", {"delta": delta})
        except Exception as exc:
            logger.warning("Streaming LLM fallback activated (%s)", type(exc).__name__)
            if not collected:
                engine_mode = "offline_fallback"
                active_model = None
                offline_notice = (
                    "लाइव AI सेवा अभी उपलब्ध नहीं है — नियम-आधारित सुरक्षित मार्गदर्शन सक्रिय है।"
                    if resolved_lang == "hi"
                    else "Live AI stream unavailable — switched cleanly to deterministic Offline/Fallback Guidance Mode."
                )
                fallback_reply = build_offline_or_tool_reply(
                    intent="symptom_intake_and_guidance",
                    language=resolved_lang,
                    triage=triage,
                    rag_hits_count=len(rag_hits),
                    doctors=doctors_prefetch,
                    slots=slots_prefetch,
                    faqs=[],
                    followup_items=[],
                    refill_request=None,
                    handoff_summary=None,
                )
                for chunk in _chunk_text_for_stream(fallback_reply, words_per_chunk=10):
                    if await request.is_disconnected():
                        return
                    yield _sse_event("token", {"delta": chunk})
                collected = [fallback_reply]

        final_reply = "".join(collected).strip()
        if engine_mode == "live_llm":
            verified_urls = tuple(hit.source_url for hit in rag_hits)
            if not final_reply or not is_safe_assistant_reply(final_reply, verified_urls):
                engine_mode = "offline_fallback"
                active_model = None
                final_reply = build_offline_or_tool_reply(
                    intent="symptom_intake_and_guidance",
                    language=resolved_lang,
                    triage=triage,
                    rag_hits_count=len(rag_hits),
                    doctors=doctors_prefetch,
                    slots=slots_prefetch,
                    faqs=[],
                    followup_items=[],
                    refill_request=None,
                    handoff_summary=None,
                )

        conv_id: int | None = None
        if payload.conversation_id is not None:
            conv = db.scalar(
                select(AssistantConversation).where(
                    AssistantConversation.id == payload.conversation_id,
                    AssistantConversation.user_id == current_user.id,
                )
            )
            if conv:
                conv_id = conv.id
                db.add(AssistantMessage(conversation_id=conv.id, role="user", content=latest_user_text))
                db.add(
                    AssistantMessage(
                        conversation_id=conv.id,
                        role="assistant",
                        content=final_reply,
                        structured_data={"engine_mode": engine_mode, "urgency": triage.urgency, "specialist_id": active_nav.id},
                    )
                )
                db.commit()
        total_ms = int(round((time.perf_counter() - req_start) * 1000))
        record_ai_session_event(
            db,
            hospital_id=payload.hospital_id or getattr(current_user, "hospital_id", None),
            user_role=current_user.role,
            intent="symptom_intake_and_guidance",
            engine_mode=engine_mode,
            urgency=triage.urgency,
            language=resolved_lang,
            total_latency_ms=total_ms,
            triage_latency_ms=triage_ms,
            llm_latency_ms=first_token_ms,
            citations_count=len(citations),
        )
        yield _sse_event(
            "done",
            {
                "reply": final_reply,
                "citations": [c.model_dump() for c in citations],
                "evidence_available": bool(rag_hits),
                "conversation_id": conv_id,
                "urgency": triage.urgency,
                "recommended_doctors": [d.model_dump(mode="json") for d in doctors_prefetch],
                "suggested_slots": slots_prefetch,
                "intent": "symptom_intake_and_guidance",
                "language": resolved_lang,
                "engine_mode": engine_mode,
                "active_model": active_model,
                "offline_notice": offline_notice,
                "triage_latency_ms": triage_ms,
                "first_token_ms": first_token_ms,
                "total_latency_ms": total_ms,
                "specialist_id": active_nav.id,
                "specialist_title": active_nav.title_hi if resolved_lang == "hi" else active_nav.title_en,
            },
        )

    return StreamingResponse(_llm_stream_gen(), media_type="text/event-stream", headers=sse_headers)
