"""extend patients table with structured health profile fields

Revision ID: 0021_patient_health_profile
Revises: 0020_voice_saas_config
Create Date: 2026-12-27 12:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0021_patient_health_profile"
down_revision: Union[str, None] = "0020_voice_saas_config"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("patients", sa.Column("blood_group", sa.String(length=12), nullable=True))
    op.add_column("patients", sa.Column("height_cm", sa.Float(), nullable=True))
    op.add_column("patients", sa.Column("weight_kg", sa.Float(), nullable=True))
    op.add_column("patients", sa.Column("emergency_contact_name", sa.String(length=120), nullable=True))
    op.add_column("patients", sa.Column("emergency_contact_relation", sa.String(length=60), nullable=True))
    op.add_column("patients", sa.Column("emergency_contact_phone", sa.String(length=16), nullable=True))
    op.add_column(
        "patients",
        sa.Column("chronic_conditions", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "patients",
        sa.Column("current_medications", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )
    op.add_column(
        "patients",
        sa.Column("preferred_language", sa.String(length=8), nullable=False, server_default="en"),
    )
    op.add_column(
        "patients",
        sa.Column("preferred_consultation_mode", sa.String(length=20), nullable=False, server_default="any"),
    )
    op.add_column("patients", sa.Column("abha_id", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("patients", "abha_id")
    op.drop_column("patients", "preferred_consultation_mode")
    op.drop_column("patients", "preferred_language")
    op.drop_column("patients", "current_medications")
    op.drop_column("patients", "chronic_conditions")
    op.drop_column("patients", "emergency_contact_phone")
    op.drop_column("patients", "emergency_contact_relation")
    op.drop_column("patients", "emergency_contact_name")
    op.drop_column("patients", "weight_kg")
    op.drop_column("patients", "height_cm")
    op.drop_column("patients", "blood_group")
