"""Add the skill_embeddings table: one vector per skill revision per embedding model.

Revision ID: 20260930_30
Revises: 20260930_29

Skills change rarely, so each revision is embedded once and stored; a search embeds only the
query. The primary key includes ``model`` so a change of embedding model never mixes vectors of
different lengths, and ``text_hash`` records the exact text that was embedded so a stale vector is
detected rather than trusted. Rows are deleted with their revision.
Revisions 26-29 are already applied on real databases and are never edited.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260930_30"
down_revision: str | None = "20260930_29"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "skill_embeddings",
        sa.Column("revision_id", sa.String(36), nullable=False),
        sa.Column("owner_id", sa.String(255), nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("dimensions", sa.Integer(), nullable=False),
        sa.Column("embedding_json", sa.Text(), nullable=False),
        sa.Column("text_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("revision_id", "model", name="pk_skill_embeddings"),
        sa.ForeignKeyConstraint(
            ["revision_id", "owner_id"],
            ["skill_revisions.id", "skill_revisions.owner_id"],
            ondelete="CASCADE",
            name="fk_skill_embedding_revision_owner",
        ),
        sa.CheckConstraint("dimensions >= 1", name="ck_skill_embedding_dimensions"),
    )
    op.create_index("ix_skill_embeddings_owner_model", "skill_embeddings", ["owner_id", "model"])


def downgrade() -> None:
    op.drop_index("ix_skill_embeddings_owner_model", table_name="skill_embeddings")
    op.drop_table("skill_embeddings")
