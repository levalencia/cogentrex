"""Add the durable runtime_settings table (admin-editable runtime limits).

Revision ID: 20260929_26
Revises: 20260918_25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260929_26"
down_revision: str | None = "20260918_25"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "runtime_settings",
        sa.Column("key", sa.String(length=64), primary_key=True),
        sa.Column("int_value", sa.Integer(), nullable=False),
        sa.Column("updated_by", sa.String(length=255), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "key <> 'max_output_tokens' OR (int_value >= 256 AND int_value <= 32000)",
            name="ck_runtime_settings_output_tokens_range",
        ),
    )


def downgrade() -> None:
    op.drop_table("runtime_settings")
