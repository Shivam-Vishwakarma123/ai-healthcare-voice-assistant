"""Models for geospatial postal centroids, durable notification outbox, pre-visit intake packets, and DPDP access logs."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class PostalCentroid(Base):
    """Reference centroids loaded from GeoNames (CC BY 4.0) or GODL-India exports."""

    __tablename__ = "postal_centroids"
    __table_args__ = (
        UniqueConstraint("country_code", "postal_code_normalized", "place_name", name="uq_postal_centroid_key"),
        Index("ix_postal_centroids_country_norm", "country_code", "postal_code_normalized"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False, index=True)
    postal_code: Mapped[str] = mapped_column(String(20), nullable=False)
    postal_code_normalized: Mapped[str] = mapped_column(String(20), nullable=False)
    place_name: Mapped[str] = mapped_column(String(180), nullable=False, default="")
    admin_name1: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    admin_name2: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    accuracy: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="geonames_cc_by_4")


class NotificationOutbox(Base):
    """Durable Render-safe PostgreSQL transactional outbox drained with FOR UPDATE SKIP LOCKED."""

    __tablename__ = "notification_outbox"
    __table_args__ = (
        Index("ix_notification_outbox_status_next_attempt", "status", "next_attempt_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    hospital_id: Mapped[int | None] = mapped_column(ForeignKey("hospitals.id", ondelete="SET NULL"), nullable=True, index=True)
    appointment_id: Mapped[int | None] = mapped_column(ForeignKey("appointments.id", ondelete="SET NULL"), nullable=True, index=True)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False, default="IN")
    channel: Mapped[str] = mapped_column(String(24), nullable=False)  # in_app | email | sms
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    recipient_masked: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    recipient_target: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    template_key: Mapped[str] = mapped_column(String(64), nullable=False)
    template_vars_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    rendered_subject: Mapped[str | None] = mapped_column(String(180), nullable=True)
    rendered_body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    dlt_template_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dlt_entity_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending", index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    provider_name: Mapped[str | None] = mapped_column(String(40), nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PreVisitIntakePacket(Base):
    """Auto-linked intake summary connecting an appointment to AI triage context and cached pre-visit brief."""

    __tablename__ = "pre_visit_intake_packets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    appointment_id: Mapped[int] = mapped_column(
        ForeignKey("appointments.id", ondelete="CASCADE"), unique=True, nullable=False, index=True
    )
    patient_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    hospital_id: Mapped[int | None] = mapped_column(ForeignKey("hospitals.id", ondelete="SET NULL"), nullable=True, index=True)
    conversation_id: Mapped[int | None] = mapped_column(
        ForeignKey("assistant_conversations.id", ondelete="SET NULL"), nullable=True
    )
    assessment_report_id: Mapped[int | None] = mapped_column(
        ForeignKey("medical_reports.id", ondelete="SET NULL"), nullable=True
    )
    triage_urgency: Mapped[str | None] = mapped_column(String(32), nullable=True)
    specialty_hint: Mapped[str | None] = mapped_column(String(100), nullable=True)
    ai_brief_cache_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    ai_brief_generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ClinicalAccessLog(Base):
    """DPDP Rules 2025 Rule 6(1)(e) immutable >=1-year access log (configurable per CountryProfile)."""

    __tablename__ = "clinical_access_logs"
    __table_args__ = (
        Index("ix_clinical_access_logs_patient_accessed", "patient_user_id", "accessed_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False)
    patient_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    appointment_id: Mapped[int | None] = mapped_column(ForeignKey("appointments.id", ondelete="SET NULL"), nullable=True)
    hospital_id: Mapped[int | None] = mapped_column(ForeignKey("hospitals.id", ondelete="SET NULL"), nullable=True)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False, default="IN")
    accessed_sections_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    consent_ledger_ids_json: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    ip_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    user_agent_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    accessed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    retention_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
