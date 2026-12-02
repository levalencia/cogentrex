"""Migration 20260930_29: ``project_skill_pins.pinned``.

Until now a row in ``project_skill_pins`` meant two things at once: "this skill is enabled for the
project" and "always inject it". The new column separates them. Existing rows keep their old
behaviour (pinned), so nothing changes silently for anyone; a skill enabled after this is a
candidate ranked by relevance unless its pin is switched on.
Revisions 26-28 are already applied on real databases and are never edited.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

from alembic import command

PREVIOUS = "20260930_28"
NEW = "20260930_29"


def _config(database: Path) -> Config:
    backend = Path(__file__).parents[2]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{database}")
    return config


def _upgraded(tmp_path: Path, monkeypatch, name: str, target: str):
    monkeypatch.delenv("COGENTREX_DATABASE_URL", raising=False)
    database = tmp_path / name
    config = _config(database)
    command.upgrade(config, target)
    return config, create_engine(f"sqlite:///{database}")


def _columns(engine, table: str = "project_skill_pins") -> dict[str, dict]:
    return {c["name"]: c for c in inspect(engine).get_columns(table)}


def _seed_pin(engine, *, enabled: int, suffix: str = "1") -> str:
    """One project, one skill revision and one pin, with every NOT NULL column filled.

    Plain SQL on purpose: this runs against a revision-28 database, before the application's own
    ``pinned`` column exists, so the ORM cannot be used to write it.
    """
    pkg, rev = f"pkg{suffix}", f"rev{suffix}"
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT OR IGNORE INTO project_workspaces (owner_id, project_id, created_at, "
                "updated_at) VALUES ('alice','p',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
            )
        )
        c.execute(
            text(
                "INSERT INTO skill_packages (id, owner_id, name, created_at) "
                f"VALUES ('{pkg}','cogentrex','skill-{suffix}',CURRENT_TIMESTAMP)"
            )
        )
        c.execute(
            text(
                "INSERT INTO skill_revisions (id, package_id, owner_id, revision_number, "
                "declared_version, description, content, content_hash, manifest_hash, tags_json, "
                "references_json, source_url, source_revision, trust_state, review_state, "
                "created_at, triggers_json, negative_triggers_json, required_capability_ids_json, "
                f"context_cost) VALUES ('{rev}','{pkg}','cogentrex',1,'1.0.0','d','c{suffix}',"
                f"'h{suffix}','m{suffix}','[]','[]','https://example.test','{'a' * 40}',"
                "'verified','approved',CURRENT_TIMESTAMP,'[]','[]','[]',10)"
            )
        )
        c.execute(
            text(
                "INSERT INTO project_skill_pins (owner_id, project_id, revision_id, "
                "revision_owner_id, enabled, created_at, updated_at) VALUES "
                f"('alice','p','{rev}','cogentrex',{enabled},CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
            )
        )
    return rev


def test_the_chain_is_linear_with_the_new_head(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("COGENTREX_DATABASE_URL", raising=False)
    script = ScriptDirectory.from_config(_config(tmp_path / "x.db"))

    assert len(script.get_heads()) == 1
    assert script.get_revision(NEW).down_revision == PREVIOUS


def test_revision_28_has_no_pinned_column(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "at28.db", PREVIOUS)

    assert "pinned" not in _columns(engine)


def test_upgrade_adds_a_non_null_pinned_column(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "at29.db", NEW)

    column = _columns(engine)["pinned"]
    assert column["nullable"] is False


@pytest.mark.parametrize("enabled", [0, 1])
def test_existing_pins_stay_pinned_so_behaviour_does_not_change_silently(
    tmp_path: Path, monkeypatch, enabled: int
) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, f"keep{enabled}.db", PREVIOUS)
    _seed_pin(engine, enabled=enabled)
    engine.dispose()

    command.upgrade(config, NEW)

    engine = create_engine(f"sqlite:///{tmp_path / f'keep{enabled}.db'}")
    with engine.begin() as c:
        row = c.execute(text("SELECT enabled, pinned FROM project_skill_pins")).one()
    assert row == (enabled, 1), (
        "an existing pin must stay a pin, and its enabled flag must not move"
    )


def test_a_new_row_without_an_explicit_value_defaults_to_pinned(
    tmp_path: Path, monkeypatch
) -> None:
    """The database default is the conservative one; the application sets False explicitly."""
    _, engine = _upgraded(tmp_path, monkeypatch, "default.db", NEW)

    _seed_pin(engine, enabled=1, suffix="9")  # does not mention `pinned`

    with engine.begin() as c:
        assert c.execute(text("SELECT pinned FROM project_skill_pins")).scalar_one() == 1


def test_downgrade_removes_the_column_and_keeps_every_row(tmp_path: Path, monkeypatch) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, "down.db", PREVIOUS)
    _seed_pin(engine, enabled=1)
    engine.dispose()
    command.upgrade(config, NEW)
    engine = create_engine(f"sqlite:///{tmp_path / 'down.db'}")
    with engine.begin() as c:
        c.execute(text("UPDATE project_skill_pins SET pinned = 0"))
    engine.dispose()

    command.downgrade(config, PREVIOUS)

    engine = create_engine(f"sqlite:///{tmp_path / 'down.db'}")
    assert "pinned" not in _columns(engine)
    with engine.begin() as c:
        assert c.execute(text("SELECT count(*) FROM project_skill_pins")).scalar_one() == 1


def test_round_trip_upgrade_downgrade_upgrade(tmp_path: Path, monkeypatch) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, "round.db", NEW)
    engine.dispose()

    command.downgrade(config, PREVIOUS)
    command.upgrade(config, NEW)

    engine = create_engine(f"sqlite:///{tmp_path / 'round.db'}")
    assert "pinned" in _columns(engine)


def test_the_orm_model_declares_the_same_column(tmp_path: Path, monkeypatch) -> None:
    """create_all (tests, SQLite dev) must not drift from the migration."""
    from app.services.db_store import ProjectSkillPinRow

    column = ProjectSkillPinRow.__table__.c.pinned
    assert column.nullable is False


def test_the_same_flag_is_added_to_project_skill_bindings(tmp_path: Path, monkeypatch) -> None:
    """User-installed skills are enabled through bindings and had the same always-on behaviour."""
    _, engine = _upgraded(tmp_path, monkeypatch, "bindings28.db", PREVIOUS)
    assert "pinned" not in _columns(engine, "project_skill_bindings")
    engine.dispose()

    _, engine = _upgraded(tmp_path, monkeypatch, "bindings29.db", NEW)

    column = _columns(engine, "project_skill_bindings")["pinned"]
    assert column["nullable"] is False


def test_existing_bindings_stay_pinned(tmp_path: Path, monkeypatch) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, "bkeep.db", PREVIOUS)
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO project_workspaces (owner_id, project_id, created_at, updated_at) "
                "VALUES ('alice','p',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
            )
        )
        c.execute(
            text(
                "INSERT INTO skill_packages (id, owner_id, name, created_at) "
                "VALUES ('pkgb','alice','mine',CURRENT_TIMESTAMP)"
            )
        )
        c.execute(
            text(
                "INSERT INTO skill_revisions (id, package_id, owner_id, revision_number, "
                "declared_version, description, content, content_hash, manifest_hash, tags_json, "
                "references_json, source_url, source_revision, trust_state, review_state, "
                "created_at, triggers_json, negative_triggers_json, required_capability_ids_json, "
                "context_cost) VALUES "
                "('revb','pkgb','alice',1,'1.0.0','d','cb','hb','mb','[]','[]',"
                "'https://example.test','"
                + "a"
                * 40
                + "','allowlisted','approved',CURRENT_TIMESTAMP,"
                "'[]','[]','[]',10)"
            )
        )
        c.execute(
            text(
                "INSERT INTO project_skill_bindings (owner_id, project_id, package_id, "
                "revision_id, enabled, created_at, updated_at) VALUES "
                "('alice','p','pkgb','revb',1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
            )
        )
    engine.dispose()

    command.upgrade(config, NEW)

    engine = create_engine(f"sqlite:///{tmp_path / 'bkeep.db'}")
    with engine.begin() as c:
        row = c.execute(text("SELECT enabled, pinned FROM project_skill_bindings")).one()
    assert row == (1, 1)


def test_the_binding_model_declares_the_column_too() -> None:
    from app.services.db_store import ProjectSkillBindingRow

    assert ProjectSkillBindingRow.__table__.c.pinned.nullable is False
