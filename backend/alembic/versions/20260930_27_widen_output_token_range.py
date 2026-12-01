"""Widen the runtime_settings output-token range from 256..32000 to 256..128000.

Revision ID: 20260930_27
Revises: 20260929_26

Streaming removes the client-side reason for the 32000 ceiling, so the database fence moves with
the code constant (``MAX_OUTPUT_TOKENS``). Revision 26 is already applied on real databases and is
never edited; this revision replaces its constraint.

The numbers are written out here on purpose: a migration must describe the schema at its own point
in history, not follow a constant that may change later. A test pins them to the code constant.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20260930_27"
down_revision: str | None = "20260929_26"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "ck_runtime_settings_output_tokens_range"
_NEW = "key <> 'max_output_tokens' OR (int_value >= 256 AND int_value <= 128000)"
_OLD = "key <> 'max_output_tokens' OR (int_value >= 256 AND int_value <= 32000)"


def upgrade() -> None:
    with op.batch_alter_table("runtime_settings") as batch:
        batch.drop_constraint(_CHECK, type_="check")
        batch.create_check_constraint(_CHECK, _NEW)


def downgrade() -> None:
    # Rows above the old ceiling would violate the restored constraint, so clamp them first.
    # Silently keeping them is impossible; failing the downgrade would strand the database.
    op.execute("UPDATE runtime_settings SET int_value = 32000 WHERE int_value > 32000")
    with op.batch_alter_table("runtime_settings") as batch:
        batch.drop_constraint(_CHECK, type_="check")
        batch.create_check_constraint(_CHECK, _OLD)
