"""add wearable vitals sync columns and care_reminders table

Revision ID: 0023_wearables_and_reminders
Revises: 0022_passkeys_and_sessions
Create Date: 2026-12-29 20:50:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0023_wearables_and_reminders"
down_revision: Union[str, None] = "0022_passkeys_and_sessions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "patient_vitals",
        "source",
        existing_type=sa.String(length=40),
        server_default="manual",
        existing_nullable=False,
    )
    op.add_column("patient_vitals", sa.Column("device_name", sa.String(length=120), nullable=True))
    op.add_column("patient_vitals", sa.Column("external_reading_id", sa.String(length=128), nullable=True))
    op.add_column(
        "patient_vitals",
        sa.Column("anomaly_flagged", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("patient_vitals", sa.Column("anomaly_reason", sa.String(length=255), nullable=True))
    op.create_index("ix_patient_vitals_anomaly_flagged", "patient_vitals", ["anomaly_flagged"], unique=False)
    op.create_index(
        "uq_patient_vitals_ext_reading",
        "patient_vitals",
        ["patient_user_id", "source", "external_reading_id"],
        unique=True,
        postgresql_where=sa.text("external_reading_id IS NOT NULL"),
        sqlite_where=sa.text("external_reading_id IS NOT NULL"),
    )

    op.create_table(
        "care_reminders",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("patient_user_id", sa.Integer(), nullable=False),
        sa.Column("appointment_id", sa.Integer(), nullable=True),
        sa.Column("hospital_id", sa.Integer(), nullable=True),
        sa.Column("reminder_type", sa.String(length=40), nullable=False),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=False),
        sa.Column("channel", sa.String(length=20), server_default="in_app", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("message_en", sa.Text(), nullable=False),
        sa.Column("message_hi", sa.Text(), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["patient_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["appointment_id"], ["appointments.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["hospital_id"], ["hospitals.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_care_reminders_patient_user_id", "care_reminders", ["patient_user_id"], unique=False)
    op.create_index("ix_care_reminders_appointment_id", "care_reminders", ["appointment_id"], unique=False)
    op.create_index("ix_care_reminders_hospital_id", "care_reminders", ["hospital_id"], unique=False)
    op.create_index("ix_care_reminders_scheduled_for", "care_reminders", ["scheduled_for"], unique=False)
    op.create_index("ix_care_reminders_status", "care_reminders", ["status"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_care_reminders_status", table_name="care_reminders")
    op.drop_index("ix_care_reminders_scheduled_for", table_name="care_reminders")
    op.drop_index("ix_care_reminders_hospital_id", table_name="care_reminders")
    op.drop_index("ix_care_reminders_appointment_id", table_name="care_reminders")
    op.drop_index("ix_care_reminders_patient_user_id", table_name="care_reminders")
    op.drop_table("care_reminders")

    op.drop_index("uq_patient_vitals_ext_reading", table_name="patient_vitals")
    op.drop_index("ix_patient_vitals_anomaly_flagged", table_name="patient_vitals")
    op.drop_column("patient_vitals", "anomaly_reason")
    op.drop_column("patient_vitals", "anomaly_flagged")
    op.drop_column("patient_vitals", "external_reading_id")
    op.drop_column("patient_vitals", "device_name")
    op.alter_column(
        "patient_vitals",
        "source",
        existing_type=sa.String(length=40),
        server_default=None,
        existing_nullable=False,
    )
