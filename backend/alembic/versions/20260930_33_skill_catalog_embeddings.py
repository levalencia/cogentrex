"""Add skill_catalog_embeddings: one vector per imported catalog entry per embedding model.

Revision ID: 20260930_33
Revises: 20260930_32

The catalog holds imported skills that were never installed, so ``skill_embeddings`` (one vector per
installed revision) cannot serve a search over thousands of imports. This table stores one vector
per catalog entry per embedding model. The primary key includes ``model`` so a change of model never
mixes vectors of different lengths, ``text_hash`` records the exact text embedded so a stale
vector is detected rather than trusted, and rows are deleted with their catalog entry.

It is purely additive: no existing table or row changes. Revisions 26-32 are already applied on real
databases and are never edited.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260930_33"
down_revision: str | None = "20260930_32"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "skill_catalog_embeddings",
        sa.Column("owner_id", sa.String(255), nullable=False),
        sa.Column("catalog_id", sa.String(64), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("embedding_json", sa.Text(), nullable=False),
        sa.Column("text_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint(
            "owner_id", "catalog_id", "model", name="pk_skill_catalog_embeddings"
        ),
        sa.ForeignKeyConstraint(
            ["owner_id", "catalog_id"],
            ["skill_catalog.owner_id", "skill_catalog.catalog_id"],
            ondelete="CASCADE",
            name="fk_skill_catalog_embedding_entry",
        ),
        sa.CheckConstraint("dimensions >= 1", name="ck_skill_catalog_embedding_dimensions"),
    )
    op.create_index(
        "ix_skill_catalog_embeddings_owner_model",
        "skill_catalog_embeddings",
        ["owner_id", "model"],
    )


def downgrade() -> None:
    op.drop_index("ix_skill_catalog_embeddings_owner_model", table_name="skill_catalog_embeddings")
    op.drop_table("skill_catalog_embeddings")
