"""Add the skills catalog: imported skills, their tags, scans and bench evidence.

Revision ID: 20260930_31
Revises: 20260930_30

The rules are enforced by the database so a bug in the application cannot break them:

* ``skill_catalog``: one row per imported skill and owner, with a known status, a known provenance
  quality and a 40-hex commit. ``installed`` requires a revision link, owner-scoped like every other
  skill foreign key. The row holds the already-translated SKILL.md and its references, so a
  skill can be scanned, tried and promoted without touching ``skill_revisions`` first.
* ``skill_catalog_tags``: tags with their origin (declared, collection, derived), indexed by tag so
  the catalog can be filtered and counted.
* ``skill_scans``: one row per scan. A ``dangerous`` scan can never carry an acceptance (CHECK), and
  an acceptance needs a person, a reason and a time.
* ``skill_bench_runs``: bench evidence; ``mock`` is mandatory so a mock run never passes for a live
  one.

Revisions 26-30 are already applied on real databases and are never edited.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260930_31"
down_revision: str | None = "20260930_30"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "skill_catalog",
        sa.Column("owner_id", sa.String(255), nullable=False),
        sa.Column("catalog_id", sa.String(64), nullable=False),
        sa.Column("display_name", sa.String(128), nullable=False),
        sa.Column("description", sa.String(2000), nullable=False),
        sa.Column("repo", sa.String(255), nullable=False),
        sa.Column("commit_sha", sa.String(40), nullable=False),
        sa.Column("path", sa.String(1024), nullable=False),
        sa.Column("file_sha256", sa.String(64), nullable=False),
        sa.Column("source_url", sa.String(2000), nullable=False),
        sa.Column("declared_author", sa.String(500), nullable=True),
        sa.Column("declared_license", sa.String(500), nullable=True),
        sa.Column("license_warning", sa.Boolean(), nullable=False),
        sa.Column("provenance_quality", sa.String(16), nullable=False),
        sa.Column("upstream_repo", sa.String(255), nullable=True),
        sa.Column("skill_md", sa.Text(), nullable=False),
        sa.Column("references_json", sa.Text(), nullable=False),
        sa.Column("extra_fields_json", sa.Text(), nullable=False),
        sa.Column("needs_json", sa.Text(), nullable=False),
        sa.Column("attachments_json", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("installed_revision_id", sa.String(36), nullable=True),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("owner_id", "catalog_id", name="pk_skill_catalog"),
        sa.ForeignKeyConstraint(
            ["installed_revision_id", "owner_id"],
            ["skill_revisions.id", "skill_revisions.owner_id"],
            name="fk_skill_catalog_revision_owner",
        ),
        sa.CheckConstraint(
            "status IN ('imported','needs_review','blocked','verified','installed')",
            name="ck_skill_catalog_status",
        ),
        sa.CheckConstraint(
            "provenance_quality IN ('credited','declared','unknown')",
            name="ck_skill_catalog_provenance_quality",
        ),
        sa.CheckConstraint("length(commit_sha) = 40", name="ck_skill_catalog_commit"),
        sa.CheckConstraint(
            "status <> 'installed' OR installed_revision_id IS NOT NULL",
            name="ck_skill_catalog_installed_has_revision",
        ),
    )
    op.create_index("ix_skill_catalog_owner_status", "skill_catalog", ["owner_id", "status"])
    op.create_index("ix_skill_catalog_owner_name", "skill_catalog", ["owner_id", "display_name"])
    op.create_index(
        "uq_skill_catalog_source",
        "skill_catalog",
        ["owner_id", "repo", "path", "file_sha256"],
        unique=True,
    )

    op.create_table(
        "skill_catalog_tags",
        sa.Column("owner_id", sa.String(255), nullable=False),
        sa.Column("catalog_id", sa.String(64), nullable=False),
        sa.Column("tag", sa.String(64), nullable=False),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.PrimaryKeyConstraint(
            "owner_id", "catalog_id", "tag", "origin", name="pk_skill_catalog_tags"
        ),
        sa.ForeignKeyConstraint(
            ["owner_id", "catalog_id"],
            ["skill_catalog.owner_id", "skill_catalog.catalog_id"],
            ondelete="CASCADE",
            name="fk_skill_catalog_tag_entry",
        ),
        sa.CheckConstraint(
            "origin IN ('declared','collection','derived')", name="ck_skill_catalog_tag_origin"
        ),
        sa.CheckConstraint("length(tag) >= 1", name="ck_skill_catalog_tag_not_empty"),
    )
    op.create_index("ix_skill_catalog_tags_tag", "skill_catalog_tags", ["owner_id", "tag"])

    op.create_table(
        "skill_scans",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("owner_id", sa.String(255), nullable=False),
        sa.Column("catalog_id", sa.String(64), nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("scanner_version", sa.String(32), nullable=False),
        sa.Column("verdict", sa.String(16), nullable=False),
        sa.Column("findings_json", sa.Text(), nullable=False),
        sa.Column("truncated", sa.Boolean(), nullable=False),
        sa.Column("accepted_by", sa.String(255), nullable=True),
        sa.Column("accepted_reason", sa.String(1000), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_skill_scans"),
        sa.ForeignKeyConstraint(
            ["owner_id", "catalog_id"],
            ["skill_catalog.owner_id", "skill_catalog.catalog_id"],
            ondelete="CASCADE",
            name="fk_skill_scan_entry",
        ),
        sa.CheckConstraint("verdict IN ('pass','warn','dangerous')", name="ck_skill_scan_verdict"),
        sa.CheckConstraint("length(content_hash) = 64", name="ck_skill_scan_hash"),
        # dangerous is final: no acceptance can ever be attached to it
        sa.CheckConstraint(
            "verdict <> 'dangerous' OR (accepted_by IS NULL AND accepted_reason IS NULL"
            " AND accepted_at IS NULL)",
            name="ck_skill_scan_dangerous_is_final",
        ),
        # an acceptance needs a person AND a reason AND a time, or none of them
        sa.CheckConstraint(
            "(accepted_by IS NULL AND accepted_reason IS NULL AND accepted_at IS NULL)"
            " OR (accepted_by IS NOT NULL AND accepted_reason IS NOT NULL"
            " AND accepted_at IS NOT NULL)",
            name="ck_skill_scan_acceptance_complete",
        ),
    )
    op.create_index("ix_skill_scans_entry", "skill_scans", ["owner_id", "catalog_id", "created_at"])

    op.create_table(
        "skill_bench_runs",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("owner_id", sa.String(255), nullable=False),
        sa.Column("catalog_id", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("suite_hash", sa.String(64), nullable=False),
        sa.Column("mock", sa.Boolean(), nullable=False),
        sa.Column("metrics_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_skill_bench_runs"),
        sa.ForeignKeyConstraint(
            ["owner_id", "catalog_id"],
            ["skill_catalog.owner_id", "skill_catalog.catalog_id"],
            ondelete="CASCADE",
            name="fk_skill_bench_entry",
        ),
        sa.CheckConstraint("kind IN ('output','trigger')", name="ck_skill_bench_kind"),
    )
    op.create_index(
        "ix_skill_bench_entry", "skill_bench_runs", ["owner_id", "catalog_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_skill_bench_entry", table_name="skill_bench_runs")
    op.drop_table("skill_bench_runs")
    op.drop_index("ix_skill_scans_entry", table_name="skill_scans")
    op.drop_table("skill_scans")
    op.drop_index("ix_skill_catalog_tags_tag", table_name="skill_catalog_tags")
    op.drop_table("skill_catalog_tags")
    op.drop_index("uq_skill_catalog_source", table_name="skill_catalog")
    op.drop_index("ix_skill_catalog_owner_name", table_name="skill_catalog")
    op.drop_index("ix_skill_catalog_owner_status", table_name="skill_catalog")
    op.drop_table("skill_catalog")
