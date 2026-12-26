from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth.rate_limit import enforce_rate_limit
from app.auth.security import _as_utc, get_current_user, require_roles
from app.core.config import settings
from app.core.database import get_db
from app.models.billing import Invoice, Payment, Refund
from app.models.clinic import (
    DEFAULT_ALLOWED_ACTIONS,
    DEFAULT_ENABLED_WORKFLOWS,
    DEFAULT_ONBOARDING_CHECKLIST,
    LOCKED_FORBIDDEN_ACTIONS,
    AISessionEvent,
    CareEscalation,
    ClinicPilotConfig,
    ConsentLedgerEntry,
    HospitalFAQ,
)
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.models.providers import Appointment, Doctor, Hospital
from app.models.user import User
from app.services.audit_service import record_audit
from app.services.notification_service import notify_user
from app.services.speech_to_text import configured_speech_provider
from app.services.voice_agent_orchestrator import VALID_INTENTS, run_voice_agent_simulation

admin_clinic_router = APIRouter(prefix="/admin", tags=["Clinic Pilot & Readiness"])
escalation_router = APIRouter(prefix="/escalations", tags=["Human Escalations"])
privacy_router = APIRouter(prefix="/privacy", tags=["DPDP Consent Ledger"])

CURRENT_POLICY_VERSION = "2026-12-v1"
ADMIN_ROLES = {"hospital_admin", "platform_admin"}
STAFF_ROLES = {"hospital_staff", "hospital_admin", "platform_admin"}
ALLOWED_ACTION_KEYS = {
    "faq_lookup",
    "slot_discovery",
    "appointment_booking",
    "reminder_dispatch",
    "callback_intake",
    "triage_routing",
    "refill_request_routing",
    "followup_check",
}
VALID_WORKFLOW_KEYS = set(VALID_INTENTS)
CHECKLIST_KEYS = set(DEFAULT_ONBOARDING_CHECKLIST.keys())


def _default_refund_policy_text() -> str:
    if settings.appointment_refund_policy == "no_refunds":
        return "No automatic refunds; contact clinic reception for cancellation review."
    return "Cancellations are reviewed manually by the clinic billing desk before any refund is issued."


def _resolve_admin_hospital_id(user: User, requested_hospital_id: int | None, db: Session) -> int:
    if user.role not in ADMIN_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administration access is required.")
    if user.role == "hospital_admin":
        if user.hospital_id is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account is not linked to a hospital.")
        if requested_hospital_id is not None and requested_hospital_id != user.hospital_id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot access another hospital's configuration.")
        return user.hospital_id
    # platform_admin
    if requested_hospital_id is None:
        first_hospital_id = db.scalar(select(Hospital.id).order_by(Hospital.id.asc()).limit(1))
        if first_hospital_id is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No hospitals are registered yet.")
        return int(first_hospital_id)
    hospital = db.get(Hospital, requested_hospital_id)
    if hospital is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Hospital not found.")
    return int(hospital.id)


def _visible_metric(value: int) -> dict[str, int | bool | None]:
    suppressed = 0 < value < 5
    return {"count": None if suppressed else value, "raw_visible": not suppressed, "suppressed": suppressed}


def _hash_ip(request: Request) -> str | None:
    host = request.client.host if request.client else ""
    if not host:
        return None
    salted = f"{settings.jwt_secret_key[:16]}:{host}"
    return hashlib.sha256(salted.encode("utf-8")).hexdigest()[:24]


# ----------------------------------------------------------------------------
# Schemas
# ----------------------------------------------------------------------------
class PilotConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hospital_id: int | None = Field(default=None, gt=0)
    rollout_phase: Literal["readiness", "pilot_narrow", "expand", "scale"] = "readiness"
    ai_operation_mode: Literal["shadow_review", "assisted", "autonomous_booking"] = "shadow_review"
    workflow_trigger_summary: str = Field(default="", max_length=2000)
    allowed_actions_json: list[str] = Field(default_factory=lambda: list(DEFAULT_ALLOWED_ACTIONS))
    escalation_rules_text: str = Field(default="", max_length=2000)
    refund_policy_text: str = Field(default="", max_length=1000)
    opd_hours_summary: str = Field(default="", max_length=1000)
    emergency_disclaimer_text: str = Field(
        default="CareVoice is for health education, intake, and clinic navigation only — not a medical diagnosis or emergency service. Call 112 or 108 in an emergency.",
        max_length=1000,
    )
    agent_greeting_en: str = Field(default="", max_length=1000)
    agent_greeting_hi: str = Field(default="", max_length=1000)
    default_language: Literal["en", "hi"] = "en"
    enabled_workflows_json: list[str] = Field(default_factory=lambda: list(DEFAULT_ENABLED_WORKFLOWS))
    saas_plan_tier: Literal["pilot_free", "clinic_starter", "clinic_growth", "enterprise_custom"] = "pilot_free"
    monthly_ai_session_quota: int = Field(default=500, ge=50, le=500_000)
    baseline_daily_calls: int | None = Field(default=None, ge=0, le=100_000)
    baseline_avg_wait_minutes: int | None = Field(default=None, ge=0, le=1440)
    baseline_missed_bookings_per_day: int | None = Field(default=None, ge=0, le=100_000)
    baseline_daily_escalations: int | None = Field(default=None, ge=0, le=100_000)
    staff_champion_name: str | None = Field(default=None, max_length=120)
    onboarding_checklist_json: dict[str, bool] = Field(default_factory=lambda: dict(DEFAULT_ONBOARDING_CHECKLIST))

    @field_validator("enabled_workflows_json")
    @classmethod
    def sanitize_workflows(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            key = str(item).strip().lower()
            if key in VALID_WORKFLOW_KEYS and key not in cleaned:
                cleaned.append(key)
        return cleaned or list(DEFAULT_ENABLED_WORKFLOWS)

    @field_validator("allowed_actions_json")
    @classmethod
    def sanitize_allowed_actions(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            key = str(item).strip().lower()
            if key in ALLOWED_ACTION_KEYS and key not in cleaned:
                cleaned.append(key)
        return cleaned

    @field_validator("onboarding_checklist_json")
    @classmethod
    def sanitize_checklist(cls, value: dict[str, bool]) -> dict[str, bool]:
        merged = dict(DEFAULT_ONBOARDING_CHECKLIST)
        for key, flag in value.items():
            if key in CHECKLIST_KEYS:
                merged[key] = bool(flag)
        return merged


class FAQCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hospital_id: int | None = Field(default=None, gt=0)
    category: Literal["timings", "fees", "insurance", "cancellation", "general"] = "general"
    question_en: str = Field(min_length=3, max_length=300)
    answer_en: str = Field(min_length=3, max_length=2000)
    question_hi: str = Field(default="", max_length=300)
    answer_hi: str = Field(default="", max_length=2000)
    is_active: bool = True
    is_public: bool = True

    @field_validator("question_en", "answer_en")
    @classmethod
    def strip_required(cls, value: str) -> str:
        stripped = value.strip()
        if len(stripped) < 3:
            raise ValueError("Field must contain at least 3 characters.")
        return stripped


class FAQUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal["timings", "fees", "insurance", "cancellation", "general"] | None = None
    question_en: str | None = Field(default=None, min_length=3, max_length=300)
    answer_en: str | None = Field(default=None, min_length=3, max_length=2000)
    question_hi: str | None = Field(default=None, max_length=300)
    answer_hi: str | None = Field(default=None, max_length=2000)
    is_active: bool | None = None
    is_public: bool | None = None


class FAQRead(BaseModel):
    id: int
    hospital_id: int
    category: str
    question_en: str
    answer_en: str
    question_hi: str
    answer_hi: str
    is_active: bool
    is_public: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class EscalationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hospital_id: int | None = Field(default=None, gt=0)
    appointment_id: int | None = Field(default=None, gt=0)
    source: Literal["voice_assistant", "triage", "booking", "billing", "shadow_review"] = "voice_assistant"
    reason: Literal[
        "low_confidence",
        "human_requested",
        "complex_query",
        "shadow_approval",
        "payment_help",
        "refill_request",
        "post_visit_followup",
    ] = "human_requested"
    urgency: Literal["routine", "urgent", "emergency_redirected"] = "routine"
    summary: str = Field(min_length=5, max_length=1000)

    @field_validator("summary")
    @classmethod
    def strip_summary(cls, value: str) -> str:
        stripped = value.strip()
        if len(stripped) < 5:
            raise ValueError("Please briefly describe how our clinic team can help (at least 5 characters).")
        return stripped


class EscalationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["open", "in_review", "resolved", "abandoned", "dismissed"] | None = None
    resolution_note: str | None = Field(default=None, max_length=2000)


class ConsentRecordIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: Literal[
        "account_notice",
        "ai_chat_storage",
        "voice_recording",
        "billing_comms",
        "clinic_handoff",
        "ai_document_explainer",
        "ambient_scribe",
    ]
    granted: bool
    policy_version: str = Field(default=CURRENT_POLICY_VERSION, min_length=2, max_length=32)
    channel: Literal["web_portal", "landing", "voice_assistant"] = "web_portal"
    notes: str | None = Field(default=None, max_length=400)


def _serialize_pilot_config(hospital: Hospital, config: ClinicPilotConfig | None) -> dict:
    if config is None:
        return {
            "id": None,
            "hospital_id": hospital.id,
            "hospital_name": hospital.name,
            "rollout_phase": "readiness",
            "ai_operation_mode": "shadow_review",
            "workflow_trigger_summary": "",
            "allowed_actions_json": list(DEFAULT_ALLOWED_ACTIONS),
            "forbidden_actions_json": list(LOCKED_FORBIDDEN_ACTIONS),
            "locked_forbidden_actions": list(LOCKED_FORBIDDEN_ACTIONS),
            "escalation_rules_text": "Route complex symptoms, low-confidence queries, billing disputes, or dissatisfied callers to reception staff.",
            "refund_policy_text": _default_refund_policy_text(),
            "opd_hours_summary": "",
            "emergency_disclaimer_text": "CareVoice is for health education, intake, and clinic navigation only — not a medical diagnosis or emergency service. Call 112 or 108 in an emergency.",
            "agent_greeting_en": "",
            "agent_greeting_hi": "",
            "default_language": "en",
            "enabled_workflows_json": list(DEFAULT_ENABLED_WORKFLOWS),
            "saas_plan_tier": "pilot_free",
            "monthly_ai_session_quota": 500,
            "baseline_daily_calls": None,
            "baseline_avg_wait_minutes": None,
            "baseline_missed_bookings_per_day": None,
            "baseline_daily_escalations": None,
            "staff_champion_name": None,
            "onboarding_checklist_json": dict(DEFAULT_ONBOARDING_CHECKLIST),
            "updated_at": None,
        }
    forbidden = list(dict.fromkeys([*(config.forbidden_actions_json or []), *LOCKED_FORBIDDEN_ACTIONS]))
    checklist = dict(DEFAULT_ONBOARDING_CHECKLIST)
    if isinstance(config.onboarding_checklist_json, dict):
        for key, flag in config.onboarding_checklist_json.items():
            if key in CHECKLIST_KEYS:
                checklist[key] = bool(flag)
    return {
        "id": config.id,
        "hospital_id": hospital.id,
        "hospital_name": hospital.name,
        "rollout_phase": config.rollout_phase,
        "ai_operation_mode": config.ai_operation_mode,
        "workflow_trigger_summary": config.workflow_trigger_summary,
        "allowed_actions_json": list(config.allowed_actions_json or []),
        "forbidden_actions_json": forbidden,
        "locked_forbidden_actions": list(LOCKED_FORBIDDEN_ACTIONS),
        "escalation_rules_text": config.escalation_rules_text,
        "refund_policy_text": config.refund_policy_text or _default_refund_policy_text(),
        "opd_hours_summary": config.opd_hours_summary,
        "emergency_disclaimer_text": config.emergency_disclaimer_text,
        "agent_greeting_en": getattr(config, "agent_greeting_en", "") or "",
        "agent_greeting_hi": getattr(config, "agent_greeting_hi", "") or "",
        "default_language": getattr(config, "default_language", "en") or "en",
        "enabled_workflows_json": list(getattr(config, "enabled_workflows_json", None) or DEFAULT_ENABLED_WORKFLOWS),
        "saas_plan_tier": getattr(config, "saas_plan_tier", "pilot_free") or "pilot_free",
        "monthly_ai_session_quota": int(getattr(config, "monthly_ai_session_quota", 500) or 500),
        "baseline_daily_calls": config.baseline_daily_calls,
        "baseline_avg_wait_minutes": config.baseline_avg_wait_minutes,
        "baseline_missed_bookings_per_day": config.baseline_missed_bookings_per_day,
        "baseline_daily_escalations": config.baseline_daily_escalations,
        "staff_champion_name": config.staff_champion_name,
        "onboarding_checklist_json": checklist,
        "updated_at": config.updated_at,
    }


def _serialize_escalation(db: Session, item: CareEscalation) -> dict:
    patient = db.get(User, item.patient_user_id)
    hospital = db.get(Hospital, item.hospital_id) if item.hospital_id else None
    assignee = db.get(User, item.assigned_to_user_id) if item.assigned_to_user_id else None
    return {
        "id": item.id,
        "hospital_id": item.hospital_id,
        "hospital_name": hospital.name if hospital else None,
        "patient_user_id": item.patient_user_id,
        "patient_name": patient.full_name if patient else "Patient",
        "appointment_id": item.appointment_id,
        "source": item.source,
        "reason": item.reason,
        "urgency": item.urgency,
        "summary": item.summary,
        "status": item.status,
        "assigned_to_user_id": item.assigned_to_user_id,
        "assigned_to_name": assignee.full_name if assignee else None,
        "resolution_note": item.resolution_note,
        "created_at": _as_utc(item.created_at),
        "resolved_at": _as_utc(item.resolved_at) if item.resolved_at else None,
    }


# ----------------------------------------------------------------------------
# Clinic Pilot Config Endpoints
# ----------------------------------------------------------------------------
@admin_clinic_router.get("/pilot-config")
def get_pilot_config(
    hospital_id: int | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    target_hospital_id = _resolve_admin_hospital_id(user, hospital_id, db)
    hospital = db.get(Hospital, target_hospital_id)
    if hospital is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Hospital not found.")
    config = db.scalar(select(ClinicPilotConfig).where(ClinicPilotConfig.hospital_id == target_hospital_id))
    return _serialize_pilot_config(hospital, config)


@admin_clinic_router.put("/pilot-config")
def upsert_pilot_config(
    payload: PilotConfigUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    target_hospital_id = _resolve_admin_hospital_id(user, payload.hospital_id, db)
    hospital = db.get(Hospital, target_hospital_id)
    if hospital is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Hospital not found.")

    config = db.scalar(select(ClinicPilotConfig).where(ClinicPilotConfig.hospital_id == target_hospital_id))
    if config is None:
        config = ClinicPilotConfig(
            hospital_id=target_hospital_id,
            forbidden_actions_json=list(LOCKED_FORBIDDEN_ACTIONS),
        )
        db.add(config)

    config.rollout_phase = payload.rollout_phase
    config.ai_operation_mode = payload.ai_operation_mode
    config.workflow_trigger_summary = payload.workflow_trigger_summary.strip()
    config.allowed_actions_json = list(payload.allowed_actions_json)
    # Never allow unlocking clinical safety prohibitions
    config.forbidden_actions_json = list(LOCKED_FORBIDDEN_ACTIONS)
    config.escalation_rules_text = payload.escalation_rules_text.strip()
    config.refund_policy_text = payload.refund_policy_text.strip() or _default_refund_policy_text()
    config.opd_hours_summary = payload.opd_hours_summary.strip()
    config.emergency_disclaimer_text = payload.emergency_disclaimer_text.strip()
    config.agent_greeting_en = payload.agent_greeting_en.strip()
    config.agent_greeting_hi = payload.agent_greeting_hi.strip()
    config.default_language = payload.default_language
    config.enabled_workflows_json = list(payload.enabled_workflows_json)
    config.saas_plan_tier = payload.saas_plan_tier
    config.monthly_ai_session_quota = payload.monthly_ai_session_quota
    config.baseline_daily_calls = payload.baseline_daily_calls
    config.baseline_avg_wait_minutes = payload.baseline_avg_wait_minutes
    config.baseline_missed_bookings_per_day = payload.baseline_missed_bookings_per_day
    config.baseline_daily_escalations = payload.baseline_daily_escalations
    config.staff_champion_name = payload.staff_champion_name.strip() if payload.staff_champion_name else None
    config.onboarding_checklist_json = dict(payload.onboarding_checklist_json)
    config.updated_by_user_id = user.id

    db.flush()
    record_audit(
        db,
        request,
        "clinic.pilot_config.update",
        actor=user,
        hospital_id=target_hospital_id,
        resource_type="clinic_pilot_config",
        resource_id=config.id,
        details={
            "rollout_phase": config.rollout_phase,
            "ai_operation_mode": config.ai_operation_mode,
        },
    )
    db.commit()
    db.refresh(config)
    return _serialize_pilot_config(hospital, config)


# ----------------------------------------------------------------------------
# Clinic FAQ Manager Endpoints (separated from medical RAG corpus)
# ----------------------------------------------------------------------------
@admin_clinic_router.get("/faqs", response_model=list[FAQRead])
def list_admin_faqs(
    hospital_id: int | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    target_hospital_id = _resolve_admin_hospital_id(user, hospital_id, db)
    rows = db.scalars(
        select(HospitalFAQ)
        .where(HospitalFAQ.hospital_id == target_hospital_id)
        .order_by(HospitalFAQ.category.asc(), HospitalFAQ.id.asc())
    ).all()
    return [FAQRead.model_validate(item) for item in rows]


@admin_clinic_router.post("/faqs", response_model=FAQRead, status_code=status.HTTP_201_CREATED)
def create_admin_faq(
    payload: FAQCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    target_hospital_id = _resolve_admin_hospital_id(user, payload.hospital_id, db)
    faq = HospitalFAQ(
        hospital_id=target_hospital_id,
        category=payload.category,
        question_en=payload.question_en.strip(),
        answer_en=payload.answer_en.strip(),
        question_hi=payload.question_hi.strip(),
        answer_hi=payload.answer_hi.strip(),
        is_active=payload.is_active,
        is_public=payload.is_public,
        updated_by_user_id=user.id,
    )
    db.add(faq)
    db.flush()
    record_audit(
        db,
        request,
        "clinic.faq.create",
        actor=user,
        hospital_id=target_hospital_id,
        resource_type="hospital_faq",
        resource_id=faq.id,
        details={"category": faq.category},
    )
    db.commit()
    db.refresh(faq)
    return FAQRead.model_validate(faq)


@admin_clinic_router.patch("/faqs/{faq_id}", response_model=FAQRead)
def update_admin_faq(
    faq_id: int,
    payload: FAQUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if user.role not in ADMIN_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administration access is required.")
    faq = db.get(HospitalFAQ, faq_id)
    if faq is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "FAQ entry not found.")
    if user.role == "hospital_admin" and faq.hospital_id != user.hospital_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot modify another hospital's FAQ.")

    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        if isinstance(value, str):
            value = value.strip()
        setattr(faq, field, value)
    faq.updated_by_user_id = user.id
    record_audit(
        db,
        request,
        "clinic.faq.update",
        actor=user,
        hospital_id=faq.hospital_id,
        resource_type="hospital_faq",
        resource_id=faq.id,
    )
    db.commit()
    db.refresh(faq)
    return FAQRead.model_validate(faq)


@admin_clinic_router.delete("/faqs/{faq_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_admin_faq(
    faq_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if user.role not in ADMIN_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administration access is required.")
    faq = db.get(HospitalFAQ, faq_id)
    if faq is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "FAQ entry not found.")
    if user.role == "hospital_admin" and faq.hospital_id != user.hospital_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot delete another hospital's FAQ.")

    hosp_id = faq.hospital_id
    db.delete(faq)
    record_audit(
        db,
        request,
        "clinic.faq.delete",
        actor=user,
        hospital_id=hosp_id,
        resource_type="hospital_faq",
        resource_id=faq_id,
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ----------------------------------------------------------------------------
# Pilot Metrics & Readiness Diagnostics
# ----------------------------------------------------------------------------
@admin_clinic_router.get("/pilot-metrics")
def get_pilot_metrics(
    hospital_id: int | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if user.role not in ADMIN_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administration access is required.")
    if user.role == "hospital_admin":
        if user.hospital_id is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account is not linked to a hospital.")
        if hospital_id is not None and hospital_id != user.hospital_id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You cannot access another hospital's metrics.")
        scope_hospital_id = user.hospital_id
    else:
        scope_hospital_id = hospital_id

    appt_query = select(Appointment.status, func.count()).group_by(Appointment.status)
    esc_query = select(CareEscalation.status, func.count()).group_by(CareEscalation.status)
    inv_query = select(Invoice.status, func.count()).group_by(Invoice.status)
    ref_query = (
        select(Refund.status, func.count())
        .join(Payment, Payment.id == Refund.payment_id)
        .join(Invoice, Invoice.id == Payment.invoice_id)
        .group_by(Refund.status)
    )
    resolved_esc_rows_q = select(CareEscalation.created_at, CareEscalation.resolved_at).where(
        CareEscalation.status == "resolved", CareEscalation.resolved_at.is_not(None)
    )

    if scope_hospital_id is not None:
        appt_query = appt_query.where(Appointment.hospital_id == scope_hospital_id)
        esc_query = esc_query.where(CareEscalation.hospital_id == scope_hospital_id)
        inv_query = inv_query.where(Invoice.hospital_id == scope_hospital_id)
        ref_query = ref_query.where(Invoice.hospital_id == scope_hospital_id)
        resolved_esc_rows_q = resolved_esc_rows_q.where(CareEscalation.hospital_id == scope_hospital_id)

    appt_counts = {str(k or "unknown"): int(v) for k, v in db.execute(appt_query).all()}
    esc_counts = {str(k or "unknown"): int(v) for k, v in db.execute(esc_query).all()}
    inv_counts = {str(k or "unknown"): int(v) for k, v in db.execute(inv_query).all()}
    ref_counts = {str(k or "unknown"): int(v) for k, v in db.execute(ref_query).all()}

    resolved_count = esc_counts.get("resolved", 0)
    abandoned_count = esc_counts.get("abandoned", 0)
    dismissed_count = esc_counts.get("dismissed", 0)
    open_count = esc_counts.get("open", 0)
    in_review_count = esc_counts.get("in_review", 0)
    total_escalations = sum(esc_counts.values())

    # CRITICAL HONESTY INVARIANT: Abandoned drop-offs are NEVER counted as resolved.
    # Resolution rate denominator = total escalations (including open, in_review, abandoned, dismissed).
    resolution_rate_pct = (
        round((resolved_count / total_escalations) * 100, 1) if total_escalations > 0 else None
    )

    durations_min: list[float] = []
    for created_at, resolved_at in db.execute(resolved_esc_rows_q).all():
        if created_at and resolved_at:
            delta = (_as_utc(resolved_at) - _as_utc(created_at)).total_seconds() / 60.0
            if delta >= 0:
                durations_min.append(delta)
    avg_resolution_minutes = round(sum(durations_min) / len(durations_min), 1) if durations_min else None

    config = (
        db.scalar(select(ClinicPilotConfig).where(ClinicPilotConfig.hospital_id == scope_hospital_id))
        if scope_hospital_id is not None
        else None
    )
    rag_docs_count = int(db.scalar(select(func.count(KnowledgeDocument.id)).where(KnowledgeDocument.is_active.is_(True))) or 0)
    rag_chunks_count = int(db.scalar(select(func.count(KnowledgeChunk.id))) or 0)

    # Privacy-safe AI Voice Agent session telemetry (non-PHI aggregates only)
    now_utc = datetime.now(timezone.utc)
    month_start = now_utc.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    ai_q = select(AISessionEvent).where(AISessionEvent.created_at >= month_start)
    if scope_hospital_id is not None:
        ai_q = ai_q.where(AISessionEvent.hospital_id == scope_hospital_id)
    ai_rows = list(db.scalars(ai_q).all())
    live_ai_rows = [row for row in ai_rows if not row.is_simulation]
    sim_ai_rows = [row for row in ai_rows if row.is_simulation]
    by_intent: dict[str, int] = {}
    by_engine_mode: dict[str, int] = {}
    total_latencies: list[int] = []
    triage_latencies: list[int] = []
    llm_latencies: list[int] = []
    emergency_triggers = 0
    for row in live_ai_rows:
        by_intent[row.intent] = by_intent.get(row.intent, 0) + 1
        by_engine_mode[row.engine_mode] = by_engine_mode.get(row.engine_mode, 0) + 1
        total_latencies.append(int(row.total_latency_ms or 0))
        triage_latencies.append(int(row.triage_latency_ms or 0))
        if row.llm_latency_ms is not None:
            llm_latencies.append(int(row.llm_latency_ms))
        if row.engine_mode == "emergency_gate":
            emergency_triggers += 1
    monthly_quota = int(getattr(config, "monthly_ai_session_quota", 500) or 500)
    sessions_this_month = len(live_ai_rows)
    quota_used_pct = round((sessions_this_month / monthly_quota) * 100, 1) if monthly_quota > 0 else 0.0

    # Latest consent opt-in count per purpose (suppressed for <5 privacy rule)
    consent_opt_ins: dict[str, dict[str, int | bool | None]] = {}
    if user.role == "platform_admin" and scope_hospital_id is None:
        all_consents = db.scalars(select(ConsentLedgerEntry).order_by(ConsentLedgerEntry.created_at.asc(), ConsentLedgerEntry.id.asc())).all()
        latest_by_user_purpose: dict[tuple[int, str], bool] = {}
        for row in all_consents:
            latest_by_user_purpose[(row.user_id, row.purpose)] = bool(row.granted)
        purpose_totals: dict[str, int] = {}
        for (_, purpose), granted in latest_by_user_purpose.items():
            if granted:
                purpose_totals[purpose] = purpose_totals.get(purpose, 0) + 1
        consent_opt_ins = {purpose: _visible_metric(count) for purpose, count in sorted(purpose_totals.items())}

    checklist = dict(DEFAULT_ONBOARDING_CHECKLIST)
    if config and isinstance(config.onboarding_checklist_json, dict):
        for key, val in config.onboarding_checklist_json.items():
            if key in CHECKLIST_KEYS:
                checklist[key] = bool(val)
    checklist_done = sum(1 for v in checklist.values() if v)

    return {
        "data_source": "database",
        "synthetic_data_notice": "Pilot metrics reflect live database rows. Use synthetic data only until compliance sign-off is complete.",
        "hospital_id": scope_hospital_id,
        "rollout_phase": config.rollout_phase if config else "readiness",
        "ai_operation_mode": config.ai_operation_mode if config else "shadow_review",
        "onboarding_progress": {
            "completed": checklist_done,
            "total": len(checklist),
            "percent": round((checklist_done / len(checklist)) * 100) if checklist else 0,
        },
        "baseline": {
            "daily_calls": config.baseline_daily_calls if config else None,
            "avg_wait_minutes": config.baseline_avg_wait_minutes if config else None,
            "missed_bookings_per_day": config.baseline_missed_bookings_per_day if config else None,
            "daily_escalations": config.baseline_daily_escalations if config else None,
        },
        "appointments": {
            "total": sum(appt_counts.values()),
            "scheduled": appt_counts.get("scheduled", 0),
            "confirmed": appt_counts.get("confirmed", 0),
            "completed": appt_counts.get("completed", 0),
            "cancelled": appt_counts.get("cancelled", 0),
        },
        "escalations": {
            "total": total_escalations,
            "open": open_count,
            "in_review": in_review_count,
            "resolved": resolved_count,
            "abandoned": abandoned_count,
            "dismissed": dismissed_count,
            "resolution_rate_percent": resolution_rate_pct,
            "resolution_rate_note": "Excludes abandoned and dismissed drop-offs from resolved count.",
            "avg_resolution_minutes": avg_resolution_minutes,
        },
        "billing": {
            "invoices_total": sum(inv_counts.values()),
            "invoices_unpaid": inv_counts.get("unpaid", 0),
            "invoices_paid": inv_counts.get("paid", 0),
            "invoices_cancelled": inv_counts.get("cancelled", 0),
            "refunds_pending": ref_counts.get("requested", 0) + ref_counts.get("pending", 0),
            "refunds_processed": ref_counts.get("processed", 0),
        },
        "knowledge_base": {
            "active_documents": rag_docs_count,
            "total_chunks": rag_chunks_count,
        },
        "ai_usage": {
            "saas_plan_tier": getattr(config, "saas_plan_tier", "pilot_free") if config else "pilot_free",
            "sessions_this_month": sessions_this_month,
            "simulation_runs_this_month": len(sim_ai_rows),
            "monthly_quota": monthly_quota,
            "quota_used_percent": quota_used_pct,
            "avg_total_latency_ms": round(sum(total_latencies) / len(total_latencies)) if total_latencies else None,
            "avg_triage_latency_ms": round(sum(triage_latencies) / len(triage_latencies)) if triage_latencies else None,
            "avg_llm_latency_ms": round(sum(llm_latencies) / len(llm_latencies)) if llm_latencies else None,
            "emergency_gate_triggers": emergency_triggers,
            "by_intent": by_intent,
            "by_engine_mode": by_engine_mode,
            "telemetry_note": "Strictly zero-PHI operational aggregates (no patient text or identifiers stored).",
        },
        "consent_opt_ins": consent_opt_ins,
    }


@admin_clinic_router.get("/readiness-status")
def get_readiness_status(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if user.role not in ADMIN_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administration access is required.")

    docs_count = int(db.scalar(select(func.count(KnowledgeDocument.id)).where(KnowledgeDocument.is_active.is_(True))) or 0)
    verified_hospitals = int(db.scalar(select(func.count(Hospital.id)).where(Hospital.verification_status == "verified")) or 0)
    verified_doctors = int(
        db.scalar(
            select(func.count(Doctor.id)).where(
                Doctor.verification_status == "verified",
                Doctor.is_active.is_(True),
            )
        )
        or 0
    )
    cors_origins = settings.cors_origins
    https_cors_strict = all(origin.startswith("https://") for origin in cors_origins) if cors_origins else False
    approved_hosts = [h.strip() for h in settings.rag_approved_source_hosts.split(",") if h.strip()]

    # STRICT SECURITY INVARIANT: Booleans and non-secret mode names ONLY.
    # NEVER expose keys, tokens, key prefixes, passwords, or database URLs.
    return {
        "app_env": settings.app_env,
        "payment_mode": settings.payment_mode,
        "razorpay_keys_configured": bool(settings.razorpay_key_id and settings.razorpay_key_secret),
        "webhook_secret_configured": bool(settings.razorpay_webhook_secret),
        "refund_policy_configured": settings.appointment_refund_policy in {"manual_review", "no_refunds"},
        "appointment_refund_policy": settings.appointment_refund_policy,
        "rag_enabled": bool(settings.rag_enabled),
        "knowledge_docs_count": docs_count,
        "approved_hosts": approved_hosts,
        "ai_provider": settings.ai_provider or settings.llm_provider,
        "ai_model": settings.ai_model or settings.llm_model,
        "ai_enabled": bool(settings.ai_enabled),
        "embedding_provider": settings.embedding_provider,
        "speech_provider": configured_speech_provider(),
        "smtp_configured": bool(settings.smtp_host and settings.smtp_from_email),
        "sms_configured": bool(settings.sms_api_url and settings.sms_api_token),
        "https_cors_strict": https_cors_strict,
        "verified_hospitals_count": verified_hospitals,
        "verified_doctors_count": verified_doctors,
        "sip_telephony_phase": "not_connected_phase_3",
        "compliance_framing": "Readiness controls only — synthetic data pilot until legal/DPDP review and clinical validation are completed.",
    }


class SimulatorRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hospital_id: int | None = Field(default=None, gt=0)
    language: Literal["en", "hi"] = "en"


@admin_clinic_router.post("/voice-simulator/run")
def run_clinic_voice_simulator(
    payload: SimulatorRunRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    target_hospital_id = _resolve_admin_hospital_id(user, payload.hospital_id, db)
    result = run_voice_agent_simulation(
        db,
        hospital_id=target_hospital_id,
        language=payload.language,
        actor_role=user.role,
    )
    record_audit(
        db,
        request,
        "clinic.voice_simulator.run",
        actor=user,
        hospital_id=target_hospital_id,
        resource_type="clinic_pilot_config",
        resource_id=target_hospital_id,
        details={"passed": result["passed"], "total": result["total"], "language": payload.language},
    )
    db.commit()
    return result


# ----------------------------------------------------------------------------
# Human-in-the-Loop Escalation & Shadow-Mode Queue
# ----------------------------------------------------------------------------
@escalation_router.post("", status_code=status.HTTP_201_CREATED)
def create_escalation(
    payload: EscalationCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("patient")),
):
    enforce_rate_limit(request, f"user:{user.id}", limit=15, window_seconds=60, message="Too many callback requests. Please wait before trying again.")
    hospital_id = payload.hospital_id
    if payload.appointment_id is not None:
        appointment = db.get(Appointment, payload.appointment_id)
        if appointment is None or appointment.patient_user_id != user.id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Appointment not found.")
        if hospital_id is None:
            hospital_id = appointment.hospital_id
        elif appointment.hospital_id is not None and appointment.hospital_id != hospital_id:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Hospital does not match the linked appointment.")

    if hospital_id is not None:
        hospital = db.scalar(
            select(Hospital).where(Hospital.id == hospital_id, Hospital.verification_status == "verified")
        )
        if hospital is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Verified hospital not found.")

    escalation = CareEscalation(
        hospital_id=hospital_id,
        patient_user_id=user.id,
        appointment_id=payload.appointment_id,
        source=payload.source,
        reason=payload.reason,
        urgency=payload.urgency,
        summary=payload.summary.strip(),
        status="open",
    )
    db.add(escalation)
    db.flush()
    record_audit(
        db,
        request,
        "escalation.create",
        actor=user,
        hospital_id=hospital_id,
        resource_type="care_escalation",
        resource_id=escalation.id,
        details={"source": escalation.source, "reason": escalation.reason, "urgency": escalation.urgency},
    )
    db.commit()
    db.refresh(escalation)

    # Notify clinic staff & admins (or platform admins if no specific hospital selected)
    staff_query = select(User).where(User.is_active.is_(True))
    if hospital_id is not None:
        staff_query = staff_query.where(
            User.hospital_id == hospital_id,
            User.role.in_(("hospital_staff", "hospital_admin")),
        )
    else:
        staff_query = staff_query.where(User.role == "platform_admin")
    event_key = "escalation.refill_requested" if escalation.reason == "refill_request" else "escalation.created"
    for staff_user in db.scalars(staff_query).all():
        notify_user(db, staff_user, event_key, hospital_id=hospital_id)

    return _serialize_escalation(db, escalation)


@escalation_router.post("/{escalation_id}/send-followup-reminder")
def send_escalation_followup_reminder(
    escalation_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if user.role not in STAFF_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Staff or administrative access is required.")
    escalation = db.get(CareEscalation, escalation_id)
    if escalation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Escalation request not found.")
    if user.role in {"hospital_staff", "hospital_admin"} and escalation.hospital_id != user.hospital_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account cannot access this hospital's escalation.")
    patient_user = db.get(User, escalation.patient_user_id)
    if patient_user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Patient account not found.")

    notify_user(db, patient_user, "followup.reminder", hospital_id=escalation.hospital_id)
    record_audit(
        db,
        request,
        "escalation.followup_reminder.sent",
        actor=user,
        hospital_id=escalation.hospital_id,
        resource_type="care_escalation",
        resource_id=escalation.id,
        details={"reason": escalation.reason},
    )
    db.commit()
    return {"sent": True, "escalation_id": escalation.id, "event_type": "followup.reminder"}


@escalation_router.get("/me")
def list_my_escalations(
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(require_roles("patient")),
):
    base_q = select(CareEscalation).where(CareEscalation.patient_user_id == user.id)
    total = int(db.scalar(select(func.count()).select_from(base_q.subquery())) or 0)
    rows = db.scalars(
        base_q.order_by(CareEscalation.created_at.desc(), CareEscalation.id.desc()).offset(offset).limit(limit)
    ).all()
    return {
        "items": [_serialize_escalation(db, row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@escalation_router.get("")
def list_clinic_escalations(
    escalation_status: str | None = Query(default=None, alias="status", max_length=24),
    source: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if user.role not in STAFF_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Staff or administrative access is required.")
    base_q = select(CareEscalation)
    if user.role in {"hospital_staff", "hospital_admin"}:
        if user.hospital_id is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account is not linked to a hospital.")
        base_q = base_q.where(CareEscalation.hospital_id == user.hospital_id)
    if escalation_status and escalation_status.strip().lower() not in {"", "all"}:
        base_q = base_q.where(CareEscalation.status == escalation_status.strip().lower())
    if source and source.strip().lower() not in {"", "all"}:
        base_q = base_q.where(CareEscalation.source == source.strip().lower())

    total = int(db.scalar(select(func.count()).select_from(base_q.subquery())) or 0)
    rows = db.scalars(
        base_q.order_by(CareEscalation.created_at.desc(), CareEscalation.id.desc()).offset(offset).limit(limit)
    ).all()
    return {
        "items": [_serialize_escalation(db, row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@escalation_router.patch("/{escalation_id}")
def update_clinic_escalation(
    escalation_id: int,
    payload: EscalationUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if user.role not in STAFF_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Staff or administrative access is required.")
    escalation = db.get(CareEscalation, escalation_id)
    if escalation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Escalation request not found.")
    if user.role in {"hospital_staff", "hospital_admin"} and escalation.hospital_id != user.hospital_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account cannot access this hospital's escalation.")

    prev_status = escalation.status
    if payload.status is not None:
        escalation.status = payload.status
        if payload.status in {"in_review", "resolved", "abandoned", "dismissed"} and escalation.assigned_to_user_id is None:
            escalation.assigned_to_user_id = user.id
        if payload.status in {"resolved", "abandoned", "dismissed"}:
            escalation.resolved_at = datetime.now(timezone.utc)
        elif payload.status in {"open", "in_review"}:
            escalation.resolved_at = None
    if payload.resolution_note is not None:
        escalation.resolution_note = payload.resolution_note.strip() or None

    record_audit(
        db,
        request,
        "escalation.update",
        actor=user,
        hospital_id=escalation.hospital_id,
        resource_type="care_escalation",
        resource_id=escalation.id,
        details={"from_status": prev_status, "to_status": escalation.status},
    )
    db.commit()
    db.refresh(escalation)

    if payload.status is not None and payload.status != prev_status:
        patient_user = db.get(User, escalation.patient_user_id)
        if patient_user is not None:
            event_map = {
                "in_review": "escalation.in_review",
                "resolved": "escalation.resolved",
                "abandoned": "escalation.abandoned",
                "dismissed": "escalation.dismissed",
            }
            event_type = event_map.get(escalation.status)
            if event_type:
                notify_user(db, patient_user, event_type, hospital_id=escalation.hospital_id)

    return _serialize_escalation(db, escalation)


@escalation_router.post("/{escalation_id}/send-followup-reminder")
def send_escalation_followup_reminder(
    escalation_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if user.role not in STAFF_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Staff or administrative access is required.")
    escalation = db.get(CareEscalation, escalation_id)
    if escalation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Escalation request not found.")
    if user.role in {"hospital_staff", "hospital_admin"} and escalation.hospital_id != user.hospital_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account cannot access this hospital's escalation.")
    patient_user = db.get(User, escalation.patient_user_id)
    if patient_user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Patient account not found.")

    notify_user(db, patient_user, "followup.reminder", hospital_id=escalation.hospital_id)
    record_audit(
        db,
        request,
        "escalation.followup_reminder.sent",
        actor=user,
        hospital_id=escalation.hospital_id,
        resource_type="care_escalation",
        resource_id=escalation.id,
        details={"reason": escalation.reason},
    )
    db.commit()
    return {"sent": True, "escalation_id": escalation.id, "event_type": "followup.reminder"}


@escalation_router.post("/{escalation_id}/ai-assist")
def ai_assist_escalation(
    escalation_id: int,
    request: Request,
    language: Literal["en", "hi"] = "en",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.services.ai_safety_spine import audit_ai_event
    from app.services.full_site_ai_service import assist_staff_escalation

    if user.role not in STAFF_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Staff or administrative access is required.")
    enforce_rate_limit(request, f"esc_ai:{user.id}", limit=25, window_seconds=60)
    escalation = db.get(CareEscalation, escalation_id)
    if escalation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Escalation request not found.")
    if user.role in {"hospital_staff", "hospital_admin"} and escalation.hospital_id != user.hospital_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account cannot access this hospital's escalation.")
    res = assist_staff_escalation(db, escalation=escalation, language=language)
    audit_ai_event(db, request, "escalation.ai_assist.draft", actor=user, resource_type="care_escalation", resource_id=escalation.id, extra_non_phi={"auto_sent": False})
    db.commit()
    return res


@admin_clinic_router.get("/ai-insights")
def admin_ai_insights(
    request: Request,
    hospital_id: int | None = None,
    language: Literal["en", "hi"] = "en",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.services.ai_safety_spine import audit_ai_event
    from app.services.full_site_ai_service import build_admin_ai_insights

    if user.role not in ADMIN_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Administration access is required.")
    enforce_rate_limit(request, f"admin_ai:{user.id}", limit=25, window_seconds=60)
    scoped_hospital_id: int | None
    if user.role == "hospital_admin":
        scoped_hospital_id = _resolve_admin_hospital_id(user, hospital_id, db)
    else:
        scoped_hospital_id = hospital_id if hospital_id is not None else None
    res = build_admin_ai_insights(db, hospital_id=scoped_hospital_id, language=language)
    audit_ai_event(db, request, "admin.ai_insights.view", actor=user, resource_type="hospital" if scoped_hospital_id else "platform", resource_id=scoped_hospital_id or "global")
    db.commit()
    return res


@admin_clinic_router.post("/ai-faq-suggestions")
def admin_ai_faq_suggestions(
    request: Request,
    hospital_id: int | None = None,
    language: Literal["en", "hi"] = "en",
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    from app.services.ai_safety_spine import audit_ai_event
    from app.services.full_site_ai_service import suggest_admin_faqs

    target_hospital_id = _resolve_admin_hospital_id(user, hospital_id, db)
    enforce_rate_limit(request, f"admin_faq_ai:{user.id}", limit=20, window_seconds=60)
    suggestions = suggest_admin_faqs(db, hospital_id=target_hospital_id, language=language)
    audit_ai_event(db, request, "admin.ai_faq_suggestions.generate", actor=user, resource_type="hospital", resource_id=target_hospital_id, extra_non_phi={"count": len(suggestions)})
    db.commit()
    return {"hospital_id": target_hospital_id, "suggestions": suggestions, "requires_human_publish": True}


# ----------------------------------------------------------------------------
# DPDP Digital Consent Ledger (immutable append-only history)
# ----------------------------------------------------------------------------
@privacy_router.get("/consents/me")
def get_my_consents(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    rows = db.scalars(
        select(ConsentLedgerEntry)
        .where(ConsentLedgerEntry.user_id == user.id)
        .order_by(ConsentLedgerEntry.created_at.desc(), ConsentLedgerEntry.id.desc())
        .limit(100)
    ).all()
    latest: dict[str, dict] = {}
    for row in rows:
        if row.purpose not in latest:
            latest[row.purpose] = {
                "purpose": row.purpose,
                "granted": bool(row.granted),
                "policy_version": row.policy_version,
                "channel": row.channel,
                "updated_at": _as_utc(row.created_at),
                "revoked_at": _as_utc(row.revoked_at) if row.revoked_at else None,
            }
    return {
        "policy_version": CURRENT_POLICY_VERSION,
        "latest": latest,
        "history": [
            {
                "id": row.id,
                "purpose": row.purpose,
                "granted": bool(row.granted),
                "policy_version": row.policy_version,
                "channel": row.channel,
                "notes": row.notes,
                "created_at": _as_utc(row.created_at),
                "revoked_at": _as_utc(row.revoked_at) if row.revoked_at else None,
            }
            for row in rows
        ],
    }


@privacy_router.post("/consents", status_code=status.HTTP_201_CREATED)
def record_my_consent(
    payload: ConsentRecordIn,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    now = datetime.now(timezone.utc)
    entry = ConsentLedgerEntry(
        user_id=user.id,
        purpose=payload.purpose,
        policy_version=payload.policy_version.strip(),
        granted=bool(payload.granted),
        channel=payload.channel,
        ip_hash=_hash_ip(request),
        notes=payload.notes.strip() if payload.notes else None,
        revoked_at=None if payload.granted else now,
    )
    db.add(entry)
    db.flush()
    record_audit(
        db,
        request,
        "privacy.consent.recorded",
        actor=user,
        resource_type="consent_ledger",
        resource_id=entry.id,
        details={"purpose": entry.purpose, "granted": entry.granted, "policy_version": entry.policy_version},
    )
    db.commit()
    db.refresh(entry)
    return {
        "id": entry.id,
        "purpose": entry.purpose,
        "granted": bool(entry.granted),
        "policy_version": entry.policy_version,
        "channel": entry.channel,
        "notes": entry.notes,
        "created_at": _as_utc(entry.created_at),
        "revoked_at": _as_utc(entry.revoked_at) if entry.revoked_at else None,
    }
