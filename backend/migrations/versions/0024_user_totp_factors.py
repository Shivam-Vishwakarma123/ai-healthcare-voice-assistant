"""add user_totp_factors table for TOTP 2FA and backup recovery codes

Revision ID: 0024_user_totp_factors
Revises: 0023_wearables_and_reminders
Create Date: 2026-12-29 22:45:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0024_user_totp_factors"
down_revision: Union[str, None] = "0023_wearables_and_reminders"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "user_totp_factors",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("secret_encrypted", sa.String(length=255), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("backup_codes_hashes", sa.JSON(), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_step", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_user_totp_factors_user_id", "user_totp_factors", ["user_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_user_totp_factors_user_id", table_name="user_totp_factors")
    op.drop_table("user_totp_factors")
