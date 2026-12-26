"""add voice agent studio config fields and privacy-safe ai session telemetry

Revision ID: 0020_voice_saas_config
Revises: 0019_ground_level_clinic_pilot
Create Date: 2026-12-26 00:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0020_voice_saas_config"
down_revision: Union[str, None] = "0019_ground_level_clinic_pilot"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_DEFAULT_WORKFLOWS = (
    '["symptom_intake_and_guidance","appointment_scheduling_assist",'
    '"clinic_faq_and_policy","medication_refill_request",'
    '"post_visit_followup","human_escalation"]'
)


def upgrade() -> None:
    op.add_column(
        "clinic_pilot_configs",
        sa.Column("agent_greeting_en", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "clinic_pilot_configs",
        sa.Column("agent_greeting_hi", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "clinic_pilot_configs",
        sa.Column("default_language", sa.String(length=8), nullable=False, server_default="en"),
    )
    op.add_column(
        "clinic_pilot_configs",
        sa.Column(
            "enabled_workflows_json",
            sa.JSON(),
            nullable=False,
            server_default=sa.text(f"'{_DEFAULT_WORKFLOWS}'"),
        ),
    )
    op.add_column(
        "clinic_pilot_configs",
        sa.Column("saas_plan_tier", sa.String(length=24), nullable=False, server_default="pilot_free"),
    )
    op.add_column(
        "clinic_pilot_configs",
        sa.Column("monthly_ai_session_quota", sa.Integer(), nullable=False, server_default="500"),
    )

    op.create_table(
        "ai_session_events",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("hospital_id", sa.Integer(), sa.ForeignKey("hospitals.id", ondelete="SET NULL"), nullable=True),
        sa.Column("user_role", sa.String(length=24), nullable=False, server_default="patient"),
        sa.Column("intent", sa.String(length=48), nullable=False, server_default="symptom_intake_and_guidance"),
        sa.Column("engine_mode", sa.String(length=24), nullable=False, server_default="live_llm"),
        sa.Column("urgency", sa.String(length=32), nullable=False, server_default="routine"),
        sa.Column("language", sa.String(length=8), nullable=False, server_default="en"),
        sa.Column("total_latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("triage_latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("llm_latency_ms", sa.Integer(), nullable=True),
        sa.Column("citations_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("escalated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_simulation", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(op.f("ix_ai_session_events_hospital_id"), "ai_session_events", ["hospital_id"], unique=False)
    op.create_index(op.f("ix_ai_session_events_created_at"), "ai_session_events", ["created_at"], unique=False)
    op.create_index(
        "ix_ai_session_events_hospital_created",
        "ai_session_events",
        ["hospital_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_ai_session_events_intent_mode",
        "ai_session_events",
        ["intent", "engine_mode"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_ai_session_events_intent_mode", table_name="ai_session_events")
    op.drop_index("ix_ai_session_events_hospital_created", table_name="ai_session_events")
    op.drop_index(op.f("ix_ai_session_events_created_at"), table_name="ai_session_events")
    op.drop_index(op.f("ix_ai_session_events_hospital_id"), table_name="ai_session_events")
    op.drop_table("ai_session_events")

    op.drop_column("clinic_pilot_configs", "monthly_ai_session_quota")
    op.drop_column("clinic_pilot_configs", "saas_plan_tier")
    op.drop_column("clinic_pilot_configs", "enabled_workflows_json")
    op.drop_column("clinic_pilot_configs", "default_language")
    op.drop_column("clinic_pilot_configs", "agent_greeting_hi")
    op.drop_column("clinic_pilot_configs", "agent_greeting_en")
