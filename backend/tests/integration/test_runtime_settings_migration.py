"""Migrations for the durable runtime_settings table.

``20260929_26`` creates it with a 256..32000 output-token range. ``20260930_27`` widens the range to
256..128000, because streaming removes the client-side reason to cap it at 32000. Revision 26 is
already applied on real databases, so it is never edited; revision 27 changes the constraint.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from alembic import command
from app.runtime.output_limit import MAX_OUTPUT_TOKENS, MIN_OUTPUT_TOKENS

PREVIOUS_HEAD = "20260918_25"
CREATES_TABLE = "20260929_26"
NEW_REVISION = "20260930_27"
CHECK_NAME = "ck_runtime_settings_output_tokens_range"


def _config(database: Path) -> Config:
    backend = Path(__file__).parents[2]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{database}")
    return config


def _insert(engine, value: int) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO runtime_settings (key,int_value,updated_by,updated_at) "
                f"VALUES ('max_output_tokens',{value},'admin',CURRENT_TIMESTAMP)"
            )
        )


def _clear(engine) -> None:
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM runtime_settings"))


def test_chain_is_linear_through_revision_27(tmp_path: Path, monkeypatch) -> None:
    """27 is no longer the head (28 adds a second setting); it must still sit in a single line."""
    monkeypatch.delenv("COGENTREX_DATABASE_URL", raising=False)
    script = ScriptDirectory.from_config(_config(tmp_path / "x.db"))

    assert len(script.get_heads()) == 1
    assert script.get_revision(NEW_REVISION).down_revision == CREATES_TABLE
    assert script.get_revision(CREATES_TABLE).down_revision == PREVIOUS_HEAD


def test_revision_26_is_unchanged_and_still_caps_at_32000(tmp_path: Path, monkeypatch) -> None:
    """Deployed databases already ran 26. It must still produce the original 32000 ceiling."""
    monkeypatch.delenv("COGENTREX_DATABASE_URL", raising=False)
    database = tmp_path / "at26.db"
    command.upgrade(_config(database), CREATES_TABLE)
    engine = create_engine(f"sqlite:///{database}")

    _insert(engine, 32000)
    _clear(engine)
    with pytest.raises(IntegrityError):
        _insert(engine, 32001)


def test_upgrade_27_widens_the_range_to_the_code_constant(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("COGENTREX_DATABASE_URL", raising=False)
    database = tmp_path / "at27.db"
    config = _config(database)
    command.upgrade(config, CREATES_TABLE)
    engine = create_engine(f"sqlite:///{database}")
    _insert(engine, 8000)  # a value an admin saved before the upgrade
    engine.dispose()

    command.upgrade(config, NEW_REVISION)

    engine = create_engine(f"sqlite:///{database}")
    inspector = inspect(engine)
    assert any(c["name"] == CHECK_NAME for c in inspector.get_check_constraints("runtime_settings"))
    with engine.begin() as connection:
        kept = connection.execute(text("SELECT int_value FROM runtime_settings")).scalar_one()
    assert kept == 8000, "an existing saved value must survive the constraint change"

    _clear(engine)
    _insert(engine, MAX_OUTPUT_TOKENS)  # the new ceiling is accepted
    _clear(engine)
    _insert(engine, MIN_OUTPUT_TOKENS)
    _clear(engine)
    with pytest.raises(IntegrityError):
        _insert(engine, MAX_OUTPUT_TOKENS + 1)
    with pytest.raises(IntegrityError):
        _insert(engine, MIN_OUTPUT_TOKENS - 1)


def test_database_ceiling_equals_the_code_constant(tmp_path: Path, monkeypatch) -> None:
    """The migration hard-codes the number; this keeps it from drifting from output_limit.py."""
    monkeypatch.delenv("COGENTREX_DATABASE_URL", raising=False)
    database = tmp_path / "pin.db"
    command.upgrade(_config(database), NEW_REVISION)
    engine = create_engine(f"sqlite:///{database}")
    definition = next(
        c["sqltext"]
        for c in inspect(engine).get_check_constraints("runtime_settings")
        if c["name"] == CHECK_NAME
    )

    assert str(MAX_OUTPUT_TOKENS) in definition
    assert str(MIN_OUTPUT_TOKENS) in definition


def test_downgrade_27_restores_the_old_ceiling_and_clamps_larger_values(
    tmp_path: Path, monkeypatch
) -> None:
    """Going back must not fail on, or silently keep, a value the old constraint forbids."""
    monkeypatch.delenv("COGENTREX_DATABASE_URL", raising=False)
    database = tmp_path / "down.db"
    config = _config(database)
    command.upgrade(config, NEW_REVISION)
    engine = create_engine(f"sqlite:///{database}")
    _insert(engine, 100_000)
    engine.dispose()

    command.downgrade(config, CREATES_TABLE)

    engine = create_engine(f"sqlite:///{database}")
    with engine.begin() as connection:
        value = connection.execute(text("SELECT int_value FROM runtime_settings")).scalar_one()
    assert value == 32000
    _clear(engine)
    with pytest.raises(IntegrityError):
        _insert(engine, 32001)


def test_downgrade_to_before_26_removes_the_table(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("COGENTREX_DATABASE_URL", raising=False)
    database = tmp_path / "full-down.db"
    config = _config(database)
    command.upgrade(config, NEW_REVISION)

    command.downgrade(config, PREVIOUS_HEAD)

    engine = create_engine(f"sqlite:///{database}")
    assert "runtime_settings" not in inspect(engine).get_table_names()


def test_upgrade_preserves_existing_rows_in_other_tables(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("COGENTREX_DATABASE_URL", raising=False)
    database = tmp_path / "preserve.db"
    config = _config(database)
    command.upgrade(config, PREVIOUS_HEAD)
    engine = create_engine(f"sqlite:///{database}")
    with engine.begin() as connection:
        before = connection.execute(text("SELECT count(*) FROM users")).scalar_one()
    engine.dispose()

    command.upgrade(config, NEW_REVISION)

    engine = create_engine(f"sqlite:///{database}")
    with engine.begin() as connection:
        after = connection.execute(text("SELECT count(*) FROM users")).scalar_one()
    assert before == after
