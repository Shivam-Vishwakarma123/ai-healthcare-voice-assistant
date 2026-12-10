"""add notification read tracking columns

Revision ID: 0018_notification_read_tracking
Revises: 0017_patient_vitals
Create Date: 2026-12-11 03:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0018_notification_read_tracking"
down_revision: Union[str, None] = "0017_patient_vitals"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "notification_deliveries",
        sa.Column("is_read", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "notification_deliveries",
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        op.f("ix_notification_deliveries_is_read"),
        "notification_deliveries",
        ["is_read"],
        unique=False,
    )
    op.create_index(
        "ix_notification_deliveries_user_read_created",
        "notification_deliveries",
        ["user_id", "is_read", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_notification_deliveries_user_read_created", table_name="notification_deliveries")
    op.drop_index(op.f("ix_notification_deliveries_is_read"), table_name="notification_deliveries")
    op.drop_column("notification_deliveries", "read_at")
    op.drop_column("notification_deliveries", "is_read")
