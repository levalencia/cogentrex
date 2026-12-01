"""Give each runtime setting its own database-enforced range.

Revision ID: 20260930_28
Revises: 20260930_27

Revision 27 left one check constraint that only knows ``max_output_tokens`` (256..128000) and lets
every other key through unchecked. The second setting, ``max_response_chars``, needs its own range
(1,000..2,000,000) enforced by the database like the first, so a bad value cannot be stored by
anything that bypasses the repository.

The numbers are written out on purpose: a migration must describe the schema at its own point in
history, not follow a constant that may change later. A test pins them to the code constants.
Revisions 26 and 27 are already applied on real databases and are never edited.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20260930_28"
down_revision: str | None = "20260930_27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "ck_runtime_settings_output_tokens_range"
_NEW = (
    "(key <> 'max_output_tokens' OR (int_value >= 256 AND int_value <= 128000)) "
    "AND (key <> 'max_response_chars' OR (int_value >= 1000 AND int_value <= 2000000))"
)
_PREVIOUS = "key <> 'max_output_tokens' OR (int_value >= 256 AND int_value <= 128000)"


def upgrade() -> None:
    with op.batch_alter_table("runtime_settings") as batch:
        batch.drop_constraint(_CHECK, type_="check")
        batch.create_check_constraint(_CHECK, _NEW)


def downgrade() -> None:
    # Revision 27's constraint does not describe the response cap, and a row it does not describe
    # would be an unchecked value. Remove those rows rather than keep them unguarded.
    op.execute("DELETE FROM runtime_settings WHERE key = 'max_response_chars'")
    with op.batch_alter_table("runtime_settings") as batch:
        batch.drop_constraint(_CHECK, type_="check")
        batch.create_check_constraint(_CHECK, _PREVIOUS)
