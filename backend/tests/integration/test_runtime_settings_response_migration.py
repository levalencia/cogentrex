"""Migration 20260930_28: a per-key range for the ``max_response_chars`` setting.

Revision 27 left one check constraint that only knows ``max_output_tokens`` (256..128000) and lets
any other key through unchecked. A second setting needs its own range, enforced by the database
like the first, so a bad value cannot be stored by anything that bypasses the repository.
Revisions 26 and 27 are already applied on real databases and are never edited.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from alembic import command
from app.runtime.output_limit import (
    MAX_OUTPUT_TOKENS,
    MAX_RESPONSE_CHARS,
    MIN_OUTPUT_TOKENS,
    MIN_RESPONSE_CHARS,
)

PREVIOUS_HEAD = "20260918_25"
WIDENS_TOKENS = "20260930_27"
NEW_REVISION = "20260930_28"
CHECK_NAME = "ck_runtime_settings_output_tokens_range"


def _config(database: Path) -> Config:
    backend = Path(__file__).parents[2]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{database}")
    return config


def _insert(engine, key: str, value: int) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO runtime_settings (key,int_value,updated_by,updated_at) "
                f"VALUES ('{key}',{value},'admin',CURRENT_TIMESTAMP)"
            )
        )


def _clear(engine) -> None:
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM runtime_settings"))


def _upgraded(tmp_path: Path, monkeypatch, name: str, target: str = NEW_REVISION):
    monkeypatch.delenv("COGENTREX_DATABASE_URL", raising=False)
    database = tmp_path / name
    config = _config(database)
    command.upgrade(config, target)
    return config, create_engine(f"sqlite:///{database}")


def test_chain_is_linear_with_the_new_head(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("COGENTREX_DATABASE_URL", raising=False)
    script = ScriptDirectory.from_config(_config(tmp_path / "x.db"))

    assert script.get_heads() == [NEW_REVISION]
    assert script.get_revision(NEW_REVISION).down_revision == WIDENS_TOKENS


def test_revision_27_alone_does_not_check_the_new_key(tmp_path: Path, monkeypatch) -> None:
    """Documents the gap this revision closes."""
    _, engine = _upgraded(tmp_path, monkeypatch, "at27.db", WIDENS_TOKENS)

    _insert(engine, "max_response_chars", 5)  # silently accepted before 28


def test_each_key_gets_its_own_range(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "ranges.db")

    for key, lo, hi in (
        ("max_output_tokens", MIN_OUTPUT_TOKENS, MAX_OUTPUT_TOKENS),
        ("max_response_chars", MIN_RESPONSE_CHARS, MAX_RESPONSE_CHARS),
    ):
        for good in (lo, hi):
            _clear(engine)
            _insert(engine, key, good)
        for bad in (lo - 1, hi + 1):
            _clear(engine)
            with pytest.raises(IntegrityError):
                _insert(engine, key, bad)


def test_ranges_do_not_leak_between_keys(tmp_path: Path, monkeypatch) -> None:
    """A value legal as characters is far above the token ceiling and must stay illegal there."""
    _, engine = _upgraded(tmp_path, monkeypatch, "leak.db")
    assert MAX_RESPONSE_CHARS > MAX_OUTPUT_TOKENS

    _insert(engine, "max_response_chars", MAX_RESPONSE_CHARS)
    _clear(engine)
    with pytest.raises(IntegrityError):
        _insert(engine, "max_output_tokens", MAX_RESPONSE_CHARS)


def test_the_constraint_keeps_its_name_and_text_pins_both_ranges(
    tmp_path: Path, monkeypatch
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "pin.db")
    definition = next(
        c["sqltext"]
        for c in inspect(engine).get_check_constraints("runtime_settings")
        if c["name"] == CHECK_NAME
    )

    for number in (MIN_OUTPUT_TOKENS, MAX_OUTPUT_TOKENS, MIN_RESPONSE_CHARS, MAX_RESPONSE_CHARS):
        assert str(number) in definition


def test_upgrade_preserves_a_saved_token_cap(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("COGENTREX_DATABASE_URL", raising=False)
    database = tmp_path / "keep.db"
    config = _config(database)
    command.upgrade(config, WIDENS_TOKENS)
    engine = create_engine(f"sqlite:///{database}")
    _insert(engine, "max_output_tokens", 32_000)
    engine.dispose()

    command.upgrade(config, NEW_REVISION)

    engine = create_engine(f"sqlite:///{database}")
    with engine.begin() as connection:
        rows = connection.execute(text("SELECT key,int_value FROM runtime_settings")).all()
    assert rows == [("max_output_tokens", 32_000)]


def test_downgrade_removes_response_rows_and_restores_the_27_constraint(
    tmp_path: Path, monkeypatch
) -> None:
    """Going back must not fail on, or keep, a row revision 27's constraint no longer describes."""
    config, engine = _upgraded(tmp_path, monkeypatch, "down.db")
    _insert(engine, "max_output_tokens", 9000)
    _insert(engine, "max_response_chars", 80_000)
    engine.dispose()

    command.downgrade(config, WIDENS_TOKENS)

    engine = create_engine(f"sqlite:///{tmp_path / 'down.db'}")
    with engine.begin() as connection:
        rows = connection.execute(text("SELECT key,int_value FROM runtime_settings")).all()
    assert rows == [("max_output_tokens", 9000)], "the response cap is gone, the token cap kept"
    _clear(engine)
    _insert(engine, "max_output_tokens", MAX_OUTPUT_TOKENS)
    with pytest.raises(IntegrityError):
        _clear(engine)
        _insert(engine, "max_output_tokens", MAX_OUTPUT_TOKENS + 1)


def test_full_downgrade_and_reupgrade_round_trip(tmp_path: Path, monkeypatch) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, "round.db")
    engine.dispose()

    command.downgrade(config, PREVIOUS_HEAD)
    engine = create_engine(f"sqlite:///{tmp_path / 'round.db'}")
    assert "runtime_settings" not in inspect(engine).get_table_names()
    engine.dispose()
    command.upgrade(config, NEW_REVISION)

    engine = create_engine(f"sqlite:///{tmp_path / 'round.db'}")
    assert "runtime_settings" in inspect(engine).get_table_names()


def test_upgrade_preserves_other_tables(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("COGENTREX_DATABASE_URL", raising=False)
    database = tmp_path / "preserve.db"
    config = _config(database)
    command.upgrade(config, WIDENS_TOKENS)
    engine = create_engine(f"sqlite:///{database}")
    with engine.begin() as connection:
        before = connection.execute(text("SELECT count(*) FROM users")).scalar_one()
    engine.dispose()

    command.upgrade(config, NEW_REVISION)

    engine = create_engine(f"sqlite:///{database}")
    with engine.begin() as connection:
        assert connection.execute(text("SELECT count(*) FROM users")).scalar_one() == before
