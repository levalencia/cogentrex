"""Separate "enabled" from "pinned" for project skills (pins and bindings).

Revision ID: 20260930_29
Revises: 20260930_28

A row in ``project_skill_pins`` used to mean two things at once: "this bundled skill is enabled for
the project" and "always inject it". Because a pin scores +10,000 in the selector, enabling a
bundled skill made it load on every request whatever the user asked, and the relevance ranking
(triggers, negative triggers, metadata overlap) could never decide anything.

``pinned`` is the new, explicit "always include" flag. Existing rows are backfilled to pinned so
nothing changes silently for anyone who already enabled a skill; the server default is also True,
the conservative value. The application writes False explicitly for a plain enable.
Revisions 26-28 are already applied on real databases and are never edited.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "20260930_29"
down_revision: str | None = "20260930_28"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Bundled (shared) skills are enabled through pins; skills the user installed are enabled
    # through bindings. Both had the same always-on behaviour, so both get the flag.
    for table in ("project_skill_pins", "project_skill_bindings"):
        with op.batch_alter_table(table) as batch:
            batch.add_column(
                sa.Column("pinned", sa.Boolean(), nullable=False, server_default=sa.true())
            )


def downgrade() -> None:
    for table in ("project_skill_bindings", "project_skill_pins"):
        with op.batch_alter_table(table) as batch:
            batch.drop_column("pinned")
