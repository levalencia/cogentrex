"""Migration 20260930_33: ``skill_catalog_embeddings`` (one vector per catalog entry per model).

Rules: it is the single head and follows 32; it is purely additive (existing rows survive);
the database itself refuses a vector for an entry that does not exist, a second vector for the
same entry and model, and a dimension below 1; deleting an entry deletes its vectors;
it round-trips.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from alembic import command

from .test_skill_sources_migration import _entry, _upgraded

pytestmark = pytest.mark.integration

PREVIOUS = "20260930_32"
NEW = "20260930_33"


def _vector(engine, cid="c1", owner="alice", model="m", dims=3) -> None:
    with engine.begin() as c:
        c.execute(text("PRAGMA foreign_keys=ON"))
        c.execute(
            text(
                "INSERT INTO skill_catalog_embeddings (owner_id, catalog_id, model, dimensions, "
                "embedding_json, text_hash, created_at) VALUES (:o, :c, :m, :d, '[1,0,0]', :h, "
                "'2026-12-05 10:00:00')"
            ),
            {"o": owner, "c": cid, "m": model, "d": dims, "h": "h" * 64},
        )


def test_it_is_the_single_head_and_follows_32(tmp_path: Path, monkeypatch) -> None:
    config, _ = _upgraded(tmp_path, monkeypatch, "chain.db", PREVIOUS)

    script = ScriptDirectory.from_config(config)

    assert script.get_revision(NEW).down_revision == PREVIOUS
    assert script.get_heads() == [NEW]


def test_upgrade_creates_the_table_and_downgrade_removes_it(tmp_path: Path, monkeypatch) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, "updown.db", NEW)
    assert "skill_catalog_embeddings" in inspect(engine).get_table_names()

    command.downgrade(config, PREVIOUS)

    assert (
        "skill_catalog_embeddings" not in inspect(create_engine(str(engine.url))).get_table_names()
    )


def test_it_round_trips(tmp_path: Path, monkeypatch) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, "round.db", NEW)
    command.downgrade(config, PREVIOUS)
    command.upgrade(config, NEW)

    assert "skill_catalog_embeddings" in inspect(create_engine(str(engine.url))).get_table_names()


def test_existing_catalog_rows_survive_the_upgrade(tmp_path: Path, monkeypatch) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, "keep.db", PREVIOUS)
    _entry(engine)

    command.upgrade(config, NEW)

    with create_engine(str(engine.url)).connect() as c:
        assert c.execute(text("SELECT count(*) FROM skill_catalog")).scalar() == 1


def test_a_vector_needs_an_existing_entry(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "fk.db", NEW)

    with pytest.raises(IntegrityError):
        _vector(engine, cid="missing")


def test_one_vector_per_entry_and_model_but_another_model_is_fine(
    tmp_path: Path, monkeypatch
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "pk.db", NEW)
    _entry(engine)
    _vector(engine, model="a")

    with pytest.raises(IntegrityError):
        _vector(engine, model="a")
    _vector(engine, model="b")


def test_a_dimension_below_one_is_refused(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "dim.db", NEW)
    _entry(engine)

    with pytest.raises(IntegrityError):
        _vector(engine, dims=0)


def test_deleting_an_entry_deletes_its_vectors(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "cascade.db", NEW)
    _entry(engine)
    _vector(engine)

    with engine.begin() as c:
        c.execute(text("PRAGMA foreign_keys=ON"))
        c.execute(text("DELETE FROM skill_catalog WHERE catalog_id='c1'"))

    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM skill_catalog_embeddings")).scalar() == 0
