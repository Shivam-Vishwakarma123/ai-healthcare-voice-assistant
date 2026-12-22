from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

LOCKED_FORBIDDEN_ACTIONS: list[str] = [
    "medical_diagnosis",
    "prescription_changes",
    "emergency_dismissal",
]

DEFAULT_ALLOWED_ACTIONS: list[str] = [
    "faq_lookup",
    "slot_discovery",
    "appointment_booking",
    "reminder_dispatch",
]

DEFAULT_ONBOARDING_CHECKLIST: dict[str, bool] = {
    "workflow_map": False,
    "baseline_captured": False,
    "data_cleanup": False,
    "staff_training": False,
    "champion_assigned": False,
    "shadow_mode_tested": False,
    "consent_notice_reviewed": False,
    "rbac_verified": False,
}


class ClinicPilotConfig(Base):
    __tablename__ = "clinic_pilot_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int] = mapped_column(
        ForeignKey("hospitals.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    rollout_phase: Mapped[str] = mapped_column(String(24), nullable=False, default="readiness")
    ai_operation_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="shadow_review")
    workflow_trigger_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    allowed_actions_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=lambda: list(DEFAULT_ALLOWED_ACTIONS)
    )
    forbidden_actions_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=lambda: list(LOCKED_FORBIDDEN_ACTIONS)
    )
    escalation_rules_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    refund_policy_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    opd_hours_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    emergency_disclaimer_text: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="CareVoice is for health education, intake, and clinic navigation only — not a medical diagnosis or emergency service. Call 112 or 108 in an emergency.",
    )
    baseline_daily_calls: Mapped[int | None] = mapped_column(Integer, nullable=True)
    baseline_avg_wait_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    baseline_missed_bookings_per_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    baseline_daily_escalations: Mapped[int | None] = mapped_column(Integer, nullable=True)
    staff_champion_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    onboarding_checklist_json: Mapped[dict[str, bool]] = mapped_column(
        JSON, nullable=False, default=lambda: dict(DEFAULT_ONBOARDING_CHECKLIST)
    )
    updated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class HospitalFAQ(Base):
    __tablename__ = "hospital_faqs"
    __table_args__ = (
        Index("ix_hospital_faqs_hospital_public_active", "hospital_id", "is_active", "is_public"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int] = mapped_column(
        ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="general")
    question_en: Mapped[str] = mapped_column(String(300), nullable=False)
    answer_en: Mapped[str] = mapped_column(Text, nullable=False)
    question_hi: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    answer_hi: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class CareEscalation(Base):
    __tablename__ = "care_escalations"
    __table_args__ = (
        Index("ix_care_escalations_hospital_status", "hospital_id", "status"),
        Index("ix_care_escalations_patient_created", "patient_user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    hospital_id: Mapped[int | None] = mapped_column(
        ForeignKey("hospitals.id", ondelete="SET NULL"), nullable=True, index=True
    )
    patient_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    appointment_id: Mapped[int | None] = mapped_column(
        ForeignKey("appointments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="voice_assistant")
    reason: Mapped[str] = mapped_column(String(40), nullable=False, default="human_requested")
    urgency: Mapped[str] = mapped_column(String(32), nullable=False, default="routine")
    summary: Mapped[str] = mapped_column(String(1000), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="open", index=True)
    assigned_to_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ConsentLedgerEntry(Base):
    __tablename__ = "consent_ledger"
    __table_args__ = (
        Index("ix_consent_ledger_user_purpose_created", "user_id", "purpose", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    purpose: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    policy_version: Mapped[str] = mapped_column(String(32), nullable=False, default="2026-12-v1")
    granted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    channel: Mapped[str] = mapped_column(String(32), nullable=False, default="web_portal")
    ip_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes: Mapped[str | None] = mapped_column(String(400), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
