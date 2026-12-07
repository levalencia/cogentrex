"""Migration 20260930_30: ``skill_embeddings``, one vector per skill revision per embedding model.

Skills change rarely, so each revision is embedded once and the vector is stored; a search then
embeds only the query. The key includes the model so a change of embedding model never mixes
vectors of different lengths, and ``text_hash`` records exactly which text was embedded so a stale
vector is detected instead of trusted.
Revisions 26-29 are already applied on real databases and are never edited.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from alembic import command

PREVIOUS = "20260930_29"
NEW = "20260930_30"
TABLE = "skill_embeddings"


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


def _seed_revision(engine, suffix: str = "1", owner: str = "cogentrex") -> str:
    pkg, rev = f"pkg{suffix}", f"rev{suffix}"
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO skill_packages (id, owner_id, name, created_at) "
                f"VALUES ('{pkg}','{owner}','skill-{suffix}',CURRENT_TIMESTAMP)"
            )
        )
        c.execute(
            text(
                "INSERT INTO skill_revisions (id, package_id, owner_id, revision_number, "
                "declared_version, description, content, content_hash, manifest_hash, tags_json, "
                "references_json, source_url, source_revision, trust_state, review_state, "
                "created_at, triggers_json, negative_triggers_json, required_capability_ids_json, "
                "context_cost) VALUES "
                f"('{rev}','{pkg}','{owner}',1,'1','d','c{suffix}','h{suffix}',"
                f"'m{suffix}','[]','[]','managed','managed','verified','approved',"
                "CURRENT_TIMESTAMP,'[]','[]','[]',10)"
            )
        )
    return rev


def _insert(engine, rev: str, model: str = "ada-003", owner: str = "cogentrex") -> None:
    with engine.begin() as c:
        # The app enables SQLite foreign keys on its own connections; a bare engine must too.
        c.execute(text("PRAGMA foreign_keys=ON"))
        c.execute(
            text(
                "INSERT INTO skill_embeddings (revision_id, owner_id, model, dimensions, "
                "embedding_json, text_hash, created_at) VALUES "
                f"('{rev}','{owner}','{model}',3,'[0.1,0.2,0.3]','abc',CURRENT_TIMESTAMP)"
            )
        )


def test_the_chain_is_linear_with_the_new_head(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("COGENTREX_DATABASE_URL", raising=False)
    script = ScriptDirectory.from_config(_config(tmp_path / "x.db"))

    heads = script.get_heads()
    assert len(heads) == 1  # linear: exactly one head, whatever it is today
    assert script.get_revision(NEW).down_revision == PREVIOUS
    ancestry = {r.revision for r in script.walk_revisions(base="base", head=heads[0])}
    assert NEW in ancestry  # revision 30 is still part of the chain that ends at the head


def test_revision_29_has_no_embeddings_table(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "at29.db", PREVIOUS)

    assert TABLE not in inspect(engine).get_table_names()


def test_upgrade_creates_the_table_with_the_expected_columns(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "at30.db", NEW)

    columns = {c["name"]: c for c in inspect(engine).get_columns(TABLE)}

    assert set(columns) == {
        "revision_id",
        "owner_id",
        "model",
        "dimensions",
        "embedding_json",
        "text_hash",
        "created_at",
    }
    assert all(not c["nullable"] for c in columns.values())


def test_the_primary_key_is_revision_and_model(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "pk.db", NEW)

    pk = inspect(engine).get_pk_constraint(TABLE)["constrained_columns"]

    assert sorted(pk) == ["model", "revision_id"]


def test_one_revision_can_hold_vectors_for_two_models_but_not_two_for_one(
    tmp_path: Path, monkeypatch
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "models.db", NEW)
    rev = _seed_revision(engine)

    _insert(engine, rev, "ada-003")
    _insert(engine, rev, "local-bge")
    with pytest.raises(IntegrityError):
        _insert(engine, rev, "ada-003")


def test_a_vector_must_point_at_a_real_revision_of_the_same_owner(
    tmp_path: Path, monkeypatch
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "fk.db", NEW)
    rev = _seed_revision(engine, owner="cogentrex")

    with pytest.raises(IntegrityError):
        _insert(engine, "no-such-revision")
    with pytest.raises(IntegrityError):
        _insert(engine, rev, owner="someone-else")


def test_deleting_a_revision_removes_its_vectors(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "cascade.db", NEW)
    rev = _seed_revision(engine)
    _insert(engine, rev)

    with engine.begin() as c:
        c.execute(text("PRAGMA foreign_keys=ON"))
        c.execute(text(f"DELETE FROM skill_revisions WHERE id='{rev}'"))
        remaining = c.execute(text(f"SELECT count(*) FROM {TABLE}")).scalar_one()

    assert remaining == 0


def test_dimensions_must_be_positive(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "dims.db", NEW)
    rev = _seed_revision(engine)

    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO skill_embeddings (revision_id, owner_id, model, dimensions, "
                "embedding_json, text_hash, created_at) VALUES "
                f"('{rev}','cogentrex','m',0,'[]','h',CURRENT_TIMESTAMP)"
            )
        )


def test_upgrade_keeps_existing_skill_data(tmp_path: Path, monkeypatch) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, "keep.db", PREVIOUS)
    rev = _seed_revision(engine)
    engine.dispose()

    command.upgrade(config, NEW)

    engine = create_engine(f"sqlite:///{tmp_path / 'keep.db'}")
    with engine.begin() as c:
        assert (
            c.execute(text(f"SELECT id FROM skill_revisions WHERE id='{rev}'")).scalar_one() == rev
        )


def test_downgrade_drops_the_table_and_keeps_the_skills(tmp_path: Path, monkeypatch) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, "down.db", NEW)
    rev = _seed_revision(engine)
    _insert(engine, rev)
    engine.dispose()

    command.downgrade(config, PREVIOUS)

    engine = create_engine(f"sqlite:///{tmp_path / 'down.db'}")
    assert TABLE not in inspect(engine).get_table_names()
    with engine.begin() as c:
        assert c.execute(text("SELECT count(*) FROM skill_revisions")).scalar_one() == 1


def test_round_trip(tmp_path: Path, monkeypatch) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, "round.db", NEW)
    engine.dispose()

    command.downgrade(config, PREVIOUS)
    command.upgrade(config, NEW)

    engine = create_engine(f"sqlite:///{tmp_path / 'round.db'}")
    assert TABLE in inspect(engine).get_table_names()


def test_the_orm_model_matches_the_migration() -> None:
    from app.services.db_store import SkillEmbeddingRow

    table = SkillEmbeddingRow.__table__
    assert table.name == TABLE
    assert sorted(c.name for c in table.primary_key.columns) == ["model", "revision_id"]
