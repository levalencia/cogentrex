"""Add skill sources (registered GitHub repositories) and link catalog entries to them.

Revision ID: 20260930_32
Revises: 20260930_31

A source is a repository plus a ref an administrator cares about. It only says WHERE to look and is
never trusted. The database itself enforces what must always hold:

* the host is exactly ``github.com`` and the repository is ``owner/name`` (CHECK);
* an owner registers a repository and ref once (UNIQUE);
* the sync outcome is a closed set, counts are not negative and a commit is 40 characters;
* a successful sync always records the commit and the time it was read at.

``skill_catalog.source_id`` is NULLABLE (entries imported from the command line have no source)
and is owner scoped by a composite foreign key, so the database refuses a link to another owner's
source. The key has NO ACTION on delete, on purpose: a composite ``SET NULL`` would also null
``owner_id`` (NOT NULL), and the column-list form ``SET NULL (source_id)`` exists only on
Postgres 15+. The repository therefore clears the link first, in the same transaction, so
deleting a source never deletes the skills installed from it: their provenance is their own
recorded repository and commit.

Revisions 26-31 are already applied on real databases and are never edited.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260930_32"
down_revision: str | None = "20260930_31"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "skill_sources",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("owner_id", sa.String(255), nullable=False),
        sa.Column("host", sa.String(64), nullable=False, server_default="github.com"),
        sa.Column("repo", sa.String(201), nullable=False),
        sa.Column("ref", sa.String(200), nullable=False),
        sa.Column("created_by", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_commit", sa.String(40), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(16), nullable=False, server_default="never"),
        sa.Column("last_error_code", sa.String(32), nullable=True),
        sa.Column("total_files", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("importable", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("id", name="pk_skill_sources"),
        sa.UniqueConstraint("owner_id", "id", name="uq_skill_sources_owner_id"),
        sa.UniqueConstraint("owner_id", "host", "repo", "ref", name="uq_skill_sources_repo_ref"),
        sa.CheckConstraint("host = 'github.com'", name="ck_skill_sources_host"),
        sa.CheckConstraint(
            "length(repo) BETWEEN 3 AND 201 AND repo LIKE '_%/_%' AND repo NOT LIKE '%/%/%'"
            " AND repo NOT LIKE '% %' AND repo NOT LIKE '%..%' AND instr(repo, char(10)) = 0",
            name="ck_skill_sources_repo",
        ),
        sa.CheckConstraint("length(ref) BETWEEN 1 AND 200", name="ck_skill_sources_ref"),
        sa.CheckConstraint(
            "last_status IN ('never','ok','failed')", name="ck_skill_sources_status"
        ),
        sa.CheckConstraint(
            "last_commit IS NULL OR length(last_commit) = 40", name="ck_skill_sources_commit"
        ),
        sa.CheckConstraint(
            "total_files >= 0 AND importable >= 0 AND skipped >= 0", name="ck_skill_sources_counts"
        ),
        # 'ok' is a claim; it must carry the commit that was read and the time it was read
        sa.CheckConstraint(
            "last_status <> 'ok' OR (last_commit IS NOT NULL AND last_synced_at IS NOT NULL)",
            name="ck_skill_sources_ok_has_evidence",
        ),
    )
    op.create_index("ix_skill_sources_owner", "skill_sources", ["owner_id", "repo"])

    with op.batch_alter_table("skill_catalog") as batch:
        batch.add_column(sa.Column("source_id", sa.String(36), nullable=True))
        batch.create_foreign_key(
            "fk_skill_catalog_source_owner",
            "skill_sources",
            ["owner_id", "source_id"],
            ["owner_id", "id"],
        )
        batch.create_index("ix_skill_catalog_owner_source", ["owner_id", "source_id"])


def downgrade() -> None:
    with op.batch_alter_table("skill_catalog") as batch:
        batch.drop_index("ix_skill_catalog_owner_source")
        batch.drop_constraint("fk_skill_catalog_source_owner", type_="foreignkey")
        batch.drop_column("source_id")
    op.drop_index("ix_skill_sources_owner", table_name="skill_sources")
    op.drop_table("skill_sources")
