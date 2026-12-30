"""India-first globally extensible geolocation, durable outbox, SLA, intake packets, and DPDP 2025 logs

Revision ID: 0025_geo_handoff_dpdp
Revises: 0024_user_totp_factors
Create Date: 2026-12-30 16:32:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0025_geo_handoff_dpdp"
down_revision: Union[str, None] = "0024_user_totp_factors"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Extend hospitals with global postal, digital address, coordinate, TZ, currency, and emergency metadata
    op.add_column("hospitals", sa.Column("country_code", sa.String(length=2), server_default="IN", nullable=False))
    op.add_column("hospitals", sa.Column("postal_code", sa.String(length=20), nullable=True))
    op.add_column("hospitals", sa.Column("postal_code_normalized", sa.String(length=20), nullable=True))
    op.add_column("hospitals", sa.Column("digital_address_code", sa.String(length=32), nullable=True))
    op.add_column("hospitals", sa.Column("admin_area_1", sa.String(length=100), nullable=True))
    op.add_column("hospitals", sa.Column("admin_area_2", sa.String(length=100), nullable=True))
    op.add_column("hospitals", sa.Column("locality", sa.String(length=100), nullable=True))
    op.add_column("hospitals", sa.Column("latitude", sa.Float(), nullable=True))
    op.add_column("hospitals", sa.Column("longitude", sa.Float(), nullable=True))
    op.add_column("hospitals", sa.Column("geocode_source", sa.String(length=40), nullable=True))
    op.add_column("hospitals", sa.Column("geocode_precision", sa.String(length=24), nullable=True))
    op.add_column("hospitals", sa.Column("timezone", sa.String(length=64), server_default="Asia/Kolkata", nullable=False))
    op.add_column("hospitals", sa.Column("currency_code", sa.String(length=3), server_default="INR", nullable=False))
    op.add_column("hospitals", sa.Column("is_emergency_capable", sa.Boolean(), server_default=sa.text("false"), nullable=False))

    op.create_index("ix_hospitals_country_code", "hospitals", ["country_code"])
    op.create_index("ix_hospitals_postal_code", "hospitals", ["postal_code"])
    op.create_index("ix_hospitals_postal_code_normalized", "hospitals", ["postal_code_normalized"])
    op.create_index("ix_hospitals_is_emergency_capable", "hospitals", ["is_emergency_capable"])
    op.create_index("idx_hospitals_geo_lookup", "hospitals", ["country_code", "verification_status", "latitude", "longitude"])
    op.create_index("idx_hospitals_country_postal", "hospitals", ["country_code", "postal_code_normalized"])

    # Sync existing city/state values into locality/admin_area_1 without losing data
    op.execute("UPDATE hospitals SET locality = city, admin_area_1 = state WHERE locality IS NULL")

    # 2. Extend appointments for paid-booking acceptance SLA & pre-visit intake linking
    op.add_column("appointments", sa.Column("acceptance_status", sa.String(length=32), server_default="not_required", nullable=False))
    op.add_column("appointments", sa.Column("acceptance_sla_deadline_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("appointments", sa.Column("doctor_decided_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("appointments", sa.Column("doctor_decision_reason", sa.String(length=500), nullable=True))
    op.add_column("appointments", sa.Column("pre_visit_conversation_id", sa.Integer(), nullable=True))
    op.add_column("appointments", sa.Column("pre_visit_report_id", sa.Integer(), nullable=True))

    op.create_index("ix_appointments_acceptance_status", "appointments", ["acceptance_status"])
    op.create_index("ix_appointments_acceptance_sla_deadline_at", "appointments", ["acceptance_sla_deadline_at"])
    op.create_foreign_key(
        "fk_appointments_pre_visit_conv",
        "appointments",
        "assistant_conversations",
        ["pre_visit_conversation_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_appointments_pre_visit_report",
        "appointments",
        "medical_reports",
        ["pre_visit_report_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # 3. Extend clinic_pilot_configs with SLA windows
    op.add_column("clinic_pilot_configs", sa.Column("doctor_acceptance_sla_minutes", sa.Integer(), server_default="60", nullable=False))
    op.add_column("clinic_pilot_configs", sa.Column("urgent_acceptance_sla_minutes", sa.Integer(), server_default="30", nullable=False))
    op.add_column("clinic_pilot_configs", sa.Column("auto_refund_grace_minutes", sa.Integer(), server_default="60", nullable=False))

    # 4. Extend consent_ledger for ABDM HIE-CM v3 + DPDP Rules 2025 standalone purposes
    op.alter_column("consent_ledger", "purpose", existing_type=sa.String(length=40), type_=sa.String(length=64), existing_nullable=False)
    op.add_column("consent_ledger", sa.Column("hi_types_json", sa.JSON(), nullable=True))
    op.add_column("consent_ledger", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))

    # 5. Create postal_centroids reference table (GeoNames CC BY 4.0 / GODL-India)
    op.create_table(
        "postal_centroids",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("country_code", sa.String(length=2), nullable=False),
        sa.Column("postal_code", sa.String(length=20), nullable=False),
        sa.Column("postal_code_normalized", sa.String(length=20), nullable=False),
        sa.Column("place_name", sa.String(length=180), server_default="", nullable=False),
        sa.Column("admin_name1", sa.String(length=100), server_default="", nullable=False),
        sa.Column("admin_name2", sa.String(length=100), server_default="", nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("accuracy", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=40), server_default="geonames_cc_by_4", nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("country_code", "postal_code_normalized", "place_name", name="uq_postal_centroid_key"),
    )
    op.create_index("ix_postal_centroids_country_code", "postal_centroids", ["country_code"])
    op.create_index("ix_postal_centroids_country_norm", "postal_centroids", ["country_code", "postal_code_normalized"])

    # 6. Create notification_outbox table (Render-safe transactional outbox)
    op.create_table(
        "notification_outbox",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("hospital_id", sa.Integer(), nullable=True),
        sa.Column("appointment_id", sa.Integer(), nullable=True),
        sa.Column("country_code", sa.String(length=2), server_default="IN", nullable=False),
        sa.Column("channel", sa.String(length=24), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("recipient_masked", sa.String(length=120), server_default="", nullable=False),
        sa.Column("recipient_target", sa.String(length=255), server_default="", nullable=False),
        sa.Column("template_key", sa.String(length=64), nullable=False),
        sa.Column("template_vars_json", sa.JSON(), nullable=False),
        sa.Column("rendered_subject", sa.String(length=180), nullable=True),
        sa.Column("rendered_body", sa.Text(), server_default="", nullable=False),
        sa.Column("dlt_template_id", sa.String(length=64), nullable=True),
        sa.Column("dlt_entity_id", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=24), server_default="pending", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="4", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("provider_name", sa.String(length=40), nullable=True),
        sa.Column("provider_message_id", sa.String(length=128), nullable=True),
        sa.Column("last_error_code", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["appointment_id"], ["appointments.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["hospital_id"], ["hospitals.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_notification_outbox_idempotency_key", "notification_outbox", ["idempotency_key"], unique=True)
    op.create_index("ix_notification_outbox_user_id", "notification_outbox", ["user_id"])
    op.create_index("ix_notification_outbox_hospital_id", "notification_outbox", ["hospital_id"])
    op.create_index("ix_notification_outbox_appointment_id", "notification_outbox", ["appointment_id"])
    op.create_index("ix_notification_outbox_status", "notification_outbox", ["status"])
    op.create_index("ix_notification_outbox_next_attempt_at", "notification_outbox", ["next_attempt_at"])
    op.create_index("ix_notification_outbox_status_next_attempt", "notification_outbox", ["status", "next_attempt_at"])

    # 7. Create pre_visit_intake_packets table
    op.create_table(
        "pre_visit_intake_packets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("appointment_id", sa.Integer(), nullable=False),
        sa.Column("patient_user_id", sa.Integer(), nullable=False),
        sa.Column("hospital_id", sa.Integer(), nullable=True),
        sa.Column("conversation_id", sa.Integer(), nullable=True),
        sa.Column("assessment_report_id", sa.Integer(), nullable=True),
        sa.Column("triage_urgency", sa.String(length=32), nullable=True),
        sa.Column("specialty_hint", sa.String(length=100), nullable=True),
        sa.Column("ai_brief_cache_json", sa.JSON(), nullable=True),
        sa.Column("ai_brief_generated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["appointment_id"], ["appointments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["assessment_report_id"], ["medical_reports.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["conversation_id"], ["assistant_conversations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["hospital_id"], ["hospitals.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["patient_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_pre_visit_intake_packets_appointment_id", "pre_visit_intake_packets", ["appointment_id"], unique=True)
    op.create_index("ix_pre_visit_intake_packets_patient_user_id", "pre_visit_intake_packets", ["patient_user_id"])
    op.create_index("ix_pre_visit_intake_packets_hospital_id", "pre_visit_intake_packets", ["hospital_id"])

    # 8. Create clinical_access_logs table (DPDP Rules 2025 >=1-year immutable access trail)
    op.create_table(
        "clinical_access_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("actor_role", sa.String(length=32), nullable=False),
        sa.Column("patient_user_id", sa.Integer(), nullable=True),
        sa.Column("appointment_id", sa.Integer(), nullable=True),
        sa.Column("hospital_id", sa.Integer(), nullable=True),
        sa.Column("country_code", sa.String(length=2), server_default="IN", nullable=False),
        sa.Column("accessed_sections_json", sa.JSON(), nullable=False),
        sa.Column("consent_ledger_ids_json", sa.JSON(), nullable=False),
        sa.Column("ip_hash", sa.String(length=64), server_default="", nullable=False),
        sa.Column("user_agent_hash", sa.String(length=64), server_default="", nullable=False),
        sa.Column("accessed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("retention_until", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["appointment_id"], ["appointments.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["hospital_id"], ["hospitals.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["patient_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_clinical_access_logs_actor_user_id", "clinical_access_logs", ["actor_user_id"])
    op.create_index("ix_clinical_access_logs_patient_user_id", "clinical_access_logs", ["patient_user_id"])
    op.create_index("ix_clinical_access_logs_accessed_at", "clinical_access_logs", ["accessed_at"])
    op.create_index("ix_clinical_access_logs_retention_until", "clinical_access_logs", ["retention_until"])
    op.create_index("ix_clinical_access_logs_patient_accessed", "clinical_access_logs", ["patient_user_id", "accessed_at"])


def downgrade() -> None:
    op.drop_index("ix_clinical_access_logs_patient_accessed", table_name="clinical_access_logs")
    op.drop_index("ix_clinical_access_logs_retention_until", table_name="clinical_access_logs")
    op.drop_index("ix_clinical_access_logs_accessed_at", table_name="clinical_access_logs")
    op.drop_index("ix_clinical_access_logs_patient_user_id", table_name="clinical_access_logs")
    op.drop_index("ix_clinical_access_logs_actor_user_id", table_name="clinical_access_logs")
    op.drop_table("clinical_access_logs")

    op.drop_index("ix_pre_visit_intake_packets_hospital_id", table_name="pre_visit_intake_packets")
    op.drop_index("ix_pre_visit_intake_packets_patient_user_id", table_name="pre_visit_intake_packets")
    op.drop_index("ix_pre_visit_intake_packets_appointment_id", table_name="pre_visit_intake_packets")
    op.drop_table("pre_visit_intake_packets")

    op.drop_index("ix_notification_outbox_status_next_attempt", table_name="notification_outbox")
    op.drop_index("ix_notification_outbox_next_attempt_at", table_name="notification_outbox")
    op.drop_index("ix_notification_outbox_status", table_name="notification_outbox")
    op.drop_index("ix_notification_outbox_appointment_id", table_name="notification_outbox")
    op.drop_index("ix_notification_outbox_hospital_id", table_name="notification_outbox")
    op.drop_index("ix_notification_outbox_user_id", table_name="notification_outbox")
    op.drop_index("ix_notification_outbox_idempotency_key", table_name="notification_outbox")
    op.drop_table("notification_outbox")

    op.drop_index("ix_postal_centroids_country_norm", table_name="postal_centroids")
    op.drop_index("ix_postal_centroids_country_code", table_name="postal_centroids")
    op.drop_table("postal_centroids")

    op.drop_column("consent_ledger", "expires_at")
    op.drop_column("consent_ledger", "hi_types_json")
    op.alter_column("consent_ledger", "purpose", existing_type=sa.String(length=64), type_=sa.String(length=40), existing_nullable=False)

    op.drop_column("clinic_pilot_configs", "auto_refund_grace_minutes")
    op.drop_column("clinic_pilot_configs", "urgent_acceptance_sla_minutes")
    op.drop_column("clinic_pilot_configs", "doctor_acceptance_sla_minutes")

    op.drop_constraint("fk_appointments_pre_visit_report", "appointments", type_="foreignkey")
    op.drop_constraint("fk_appointments_pre_visit_conv", "appointments", type_="foreignkey")
    op.drop_index("ix_appointments_acceptance_sla_deadline_at", table_name="appointments")
    op.drop_index("ix_appointments_acceptance_status", table_name="appointments")
    op.drop_column("appointments", "pre_visit_report_id")
    op.drop_column("appointments", "pre_visit_conversation_id")
    op.drop_column("appointments", "doctor_decision_reason")
    op.drop_column("appointments", "doctor_decided_at")
    op.drop_column("appointments", "acceptance_sla_deadline_at")
    op.drop_column("appointments", "acceptance_status")

    op.drop_index("idx_hospitals_country_postal", table_name="hospitals")
    op.drop_index("idx_hospitals_geo_lookup", table_name="hospitals")
    op.drop_index("ix_hospitals_is_emergency_capable", table_name="hospitals")
    op.drop_index("ix_hospitals_postal_code_normalized", table_name="hospitals")
    op.drop_index("ix_hospitals_postal_code", table_name="hospitals")
    op.drop_index("ix_hospitals_country_code", table_name="hospitals")
    op.drop_column("hospitals", "is_emergency_capable")
    op.drop_column("hospitals", "currency_code")
    op.drop_column("hospitals", "timezone")
    op.drop_column("hospitals", "geocode_precision")
    op.drop_column("hospitals", "geocode_source")
    op.drop_column("hospitals", "longitude")
    op.drop_column("hospitals", "latitude")
    op.drop_column("hospitals", "locality")
    op.drop_column("hospitals", "admin_area_2")
    op.drop_column("hospitals", "admin_area_1")
    op.drop_column("hospitals", "digital_address_code")
    op.drop_column("hospitals", "postal_code_normalized")
    op.drop_column("hospitals", "postal_code")
    op.drop_column("hospitals", "country_code")
