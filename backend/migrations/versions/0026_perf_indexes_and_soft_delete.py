"""Add performance composite/partial indexes and soft-delete is_active flags

Revision ID: 0026_perf_soft_delete
Revises: 0025_geo_handoff_dpdp
Create Date: 2026-12-30 21:50:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0026_perf_soft_delete"
down_revision: Union[str, None] = "0025_geo_handoff_dpdp"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "hospitals",
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.add_column(
        "medical_documents",
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.add_column(
        "patient_vitals",
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )

    op.create_index(
        "idx_doctors_active_verified",
        "doctors",
        ["hospital_id", "specialty"],
        unique=False,
        postgresql_where=sa.text("is_active = true AND verification_status = 'verified'"),
        sqlite_where=sa.text("is_active = 1 AND verification_status = 'verified'"),
    )
    op.create_index(
        "idx_appts_hosp_status_sched",
        "appointments",
        ["hospital_id", "status", "scheduled_for"],
        unique=False,
    )
    op.create_index(
        "idx_notes_patient_finalized",
        "clinical_notes",
        ["patient_user_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('finalized', 'amended') AND is_ai_draft = false"),
        sqlite_where=sa.text("status IN ('finalized', 'amended') AND is_ai_draft = 0"),
    )
    op.create_index(
        "idx_rx_patient_finalized",
        "prescriptions",
        ["patient_user_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('finalized', 'amended') AND is_ai_draft = false"),
        sqlite_where=sa.text("status IN ('finalized', 'amended') AND is_ai_draft = 0"),
    )


def downgrade() -> None:
    op.drop_index("idx_rx_patient_finalized", table_name="prescriptions")
    op.drop_index("idx_notes_patient_finalized", table_name="clinical_notes")
    op.drop_index("idx_appts_hosp_status_sched", table_name="appointments")
    op.drop_index("idx_doctors_active_verified", table_name="doctors")
    op.drop_column("patient_vitals", "is_active")
    op.drop_column("medical_documents", "is_active")
    op.drop_column("hospitals", "is_active")
