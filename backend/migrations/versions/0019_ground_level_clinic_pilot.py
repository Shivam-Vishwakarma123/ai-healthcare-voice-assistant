"""add clinic pilot configs, hospital faqs, care escalations, and consent ledger

Revision ID: 0019_ground_level_clinic_pilot
Revises: 0018_notification_read_tracking
Create Date: 2026-12-23 00:45:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0019_ground_level_clinic_pilot"
down_revision: Union[str, None] = "0018_notification_read_tracking"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "clinic_pilot_configs",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("hospital_id", sa.Integer(), sa.ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("rollout_phase", sa.String(length=24), nullable=False, server_default="readiness"),
        sa.Column("ai_operation_mode", sa.String(length=24), nullable=False, server_default="shadow_review"),
        sa.Column("workflow_trigger_summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("allowed_actions_json", sa.JSON(), nullable=False),
        sa.Column("forbidden_actions_json", sa.JSON(), nullable=False),
        sa.Column("escalation_rules_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("refund_policy_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("opd_hours_summary", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "emergency_disclaimer_text",
            sa.Text(),
            nullable=False,
            server_default="CareVoice is for health education, intake, and clinic navigation only — not a medical diagnosis or emergency service. Call 112 or 108 in an emergency.",
        ),
        sa.Column("baseline_daily_calls", sa.Integer(), nullable=True),
        sa.Column("baseline_avg_wait_minutes", sa.Integer(), nullable=True),
        sa.Column("baseline_missed_bookings_per_day", sa.Integer(), nullable=True),
        sa.Column("baseline_daily_escalations", sa.Integer(), nullable=True),
        sa.Column("staff_champion_name", sa.String(length=120), nullable=True),
        sa.Column("onboarding_checklist_json", sa.JSON(), nullable=False),
        sa.Column("updated_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(op.f("ix_clinic_pilot_configs_hospital_id"), "clinic_pilot_configs", ["hospital_id"], unique=True)

    op.create_table(
        "hospital_faqs",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("hospital_id", sa.Integer(), sa.ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False, server_default="general"),
        sa.Column("question_en", sa.String(length=300), nullable=False),
        sa.Column("answer_en", sa.Text(), nullable=False),
        sa.Column("question_hi", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("answer_hi", sa.Text(), nullable=False, server_default=""),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("updated_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(op.f("ix_hospital_faqs_hospital_id"), "hospital_faqs", ["hospital_id"], unique=False)
    op.create_index(
        "ix_hospital_faqs_hospital_public_active",
        "hospital_faqs",
        ["hospital_id", "is_active", "is_public"],
        unique=False,
    )

    op.create_table(
        "care_escalations",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("hospital_id", sa.Integer(), sa.ForeignKey("hospitals.id", ondelete="SET NULL"), nullable=True),
        sa.Column("patient_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("appointment_id", sa.Integer(), sa.ForeignKey("appointments.id", ondelete="SET NULL"), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False, server_default="voice_assistant"),
        sa.Column("reason", sa.String(length=40), nullable=False, server_default="human_requested"),
        sa.Column("urgency", sa.String(length=32), nullable=False, server_default="routine"),
        sa.Column("summary", sa.String(length=1000), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="open"),
        sa.Column("assigned_to_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(op.f("ix_care_escalations_hospital_id"), "care_escalations", ["hospital_id"], unique=False)
    op.create_index(op.f("ix_care_escalations_patient_user_id"), "care_escalations", ["patient_user_id"], unique=False)
    op.create_index(op.f("ix_care_escalations_appointment_id"), "care_escalations", ["appointment_id"], unique=False)
    op.create_index(op.f("ix_care_escalations_status"), "care_escalations", ["status"], unique=False)
    op.create_index(op.f("ix_care_escalations_assigned_to_user_id"), "care_escalations", ["assigned_to_user_id"], unique=False)
    op.create_index("ix_care_escalations_hospital_status", "care_escalations", ["hospital_id", "status"], unique=False)
    op.create_index("ix_care_escalations_patient_created", "care_escalations", ["patient_user_id", "created_at"], unique=False)

    op.create_table(
        "consent_ledger",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("purpose", sa.String(length=40), nullable=False),
        sa.Column("policy_version", sa.String(length=32), nullable=False, server_default="2026-12-v1"),
        sa.Column("granted", sa.Boolean(), nullable=False),
        sa.Column("channel", sa.String(length=32), nullable=False, server_default="web_portal"),
        sa.Column("ip_hash", sa.String(length=64), nullable=True),
        sa.Column("notes", sa.String(length=400), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(op.f("ix_consent_ledger_user_id"), "consent_ledger", ["user_id"], unique=False)
    op.create_index(op.f("ix_consent_ledger_purpose"), "consent_ledger", ["purpose"], unique=False)
    op.create_index("ix_consent_ledger_user_purpose_created", "consent_ledger", ["user_id", "purpose", "created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_consent_ledger_user_purpose_created", table_name="consent_ledger")
    op.drop_index(op.f("ix_consent_ledger_purpose"), table_name="consent_ledger")
    op.drop_index(op.f("ix_consent_ledger_user_id"), table_name="consent_ledger")
    op.drop_table("consent_ledger")

    op.drop_index("ix_care_escalations_patient_created", table_name="care_escalations")
    op.drop_index("ix_care_escalations_hospital_status", table_name="care_escalations")
    op.drop_index(op.f("ix_care_escalations_assigned_to_user_id"), table_name="care_escalations")
    op.drop_index(op.f("ix_care_escalations_status"), table_name="care_escalations")
    op.drop_index(op.f("ix_care_escalations_appointment_id"), table_name="care_escalations")
    op.drop_index(op.f("ix_care_escalations_patient_user_id"), table_name="care_escalations")
    op.drop_index(op.f("ix_care_escalations_hospital_id"), table_name="care_escalations")
    op.drop_table("care_escalations")

    op.drop_index("ix_hospital_faqs_hospital_public_active", table_name="hospital_faqs")
    op.drop_index(op.f("ix_hospital_faqs_hospital_id"), table_name="hospital_faqs")
    op.drop_table("hospital_faqs")

    op.drop_index(op.f("ix_clinic_pilot_configs_hospital_id"), table_name="clinic_pilot_configs")
    op.drop_table("clinic_pilot_configs")
