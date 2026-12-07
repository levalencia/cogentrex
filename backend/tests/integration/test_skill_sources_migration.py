# ruff: noqa: E501, SIM117  # SQL is kept on one line; nested with blocks are needed: the first seeds, the second must raise
"""Migration 20260930_32: ``skill_sources`` (a GitHub repository an administrator registered) and the link from a
catalog entry back to its source.

Design decisions, stated so they can be challenged:

* a SOURCE is a repository plus a ref the admin cares about (``main``). It is never trusted: it only says where to look;
* it records the last commit that was actually synced and the outcome, so the page can say "synced 2 hours ago at
  fa638b9: 2,586 importable, 56 skipped" without re-reading GitHub;
* ``skill_catalog.source_id`` is NULLABLE: entries that came from the CLI have no source and must keep working, and
  deleting a source must NOT delete the skills already installed from it. The owner-scoped composite key has no
  ON DELETE action (a composite SET NULL would also null owner_id, and the column-list form is Postgres 15+ only),
  so the DATABASE refuses to delete a source that entries still point at, and the repository clears the link first;
* a repo is registered once per owner and ref (UNIQUE), and its host is fixed to github.com by a CHECK, so the database
  itself refuses a row that says "gitlab" or "evil.example";
* sync outcome is a closed set; counts cannot be negative; a commit, when present, is exactly 40 characters;
* only the migration for the new column is allowed to touch ``skill_catalog``: older rows keep every value.

Revisions 26-31 are already applied on real databases and are never edited.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from alembic import command

PREVIOUS = "20260930_31"
NEW = "20260930_32"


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


def _source(engine, owner="alice", sid="s1", repo="o/r", ref="main", **over) -> None:
    cols = {
        "id": sid,
        "owner_id": owner,
        "host": "github.com",
        "repo": repo,
        "ref": ref,
        "created_by": "admin1",
        "created_at": "2026-12-03 10:00:00",
        **over,
    }
    keys = ", ".join(cols)
    marks = ", ".join(f":{k}" for k in cols)
    with engine.begin() as c:
        c.execute(text("PRAGMA foreign_keys=ON"))
        c.execute(text(f"INSERT INTO skill_sources ({keys}) VALUES ({marks})"), cols)


def _entry(engine, cid="c1", owner="alice", source_id=None) -> None:
    cols = {
        "owner_id": owner,
        "catalog_id": cid,
        "display_name": "demo",
        "description": "d",
        "repo": "o/r",
        "commit_sha": "a" * 40,
        "path": f"x/{cid}/SKILL.md",
        "file_sha256": "b" * 64,
        "source_url": "https://x",
        "license_warning": 1,
        "provenance_quality": "unknown",
        "skill_md": "m",
        "references_json": "{}",
        "extra_fields_json": "{}",
        "needs_json": "{}",
        "attachments_json": "{}",
        "status": "imported",
        "imported_at": "2026-12-03 10:00:00",
        "updated_at": "2026-12-03 10:00:00",
        "source_id": source_id,
    }
    keys = ", ".join(cols)
    marks = ", ".join(f":{k}" for k in cols)
    with engine.begin() as c:
        c.execute(text("PRAGMA foreign_keys=ON"))
        c.execute(text(f"INSERT INTO skill_catalog ({keys}) VALUES ({marks})"), cols)


def test_the_new_revision_follows_the_previous_head(tmp_path: Path, monkeypatch) -> None:
    config, _ = _upgraded(tmp_path, monkeypatch, "chain.db", PREVIOUS)

    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(config)
    assert script.get_revision(NEW).down_revision == PREVIOUS
    assert NEW in {r.revision for r in script.walk_revisions()}  # later revisions build on it


def test_upgrade_creates_the_table_and_the_column_and_downgrade_removes_them(
    tmp_path: Path, monkeypatch
) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, "updown.db", NEW)
    assert "skill_sources" in inspect(engine).get_table_names()
    assert "source_id" in {c["name"] for c in inspect(engine).get_columns("skill_catalog")}

    command.downgrade(config, PREVIOUS)

    after = create_engine(str(engine.url))
    assert "skill_sources" not in inspect(after).get_table_names()
    assert "source_id" not in {c["name"] for c in inspect(after).get_columns("skill_catalog")}
    assert (
        "skill_catalog" in inspect(after).get_table_names()
    )  # the previous revision's table is still there


def test_downgrade_then_upgrade_again_is_clean(tmp_path: Path, monkeypatch) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, "round.db", NEW)
    command.downgrade(config, PREVIOUS)
    command.upgrade(config, NEW)

    assert "skill_sources" in inspect(create_engine(str(engine.url))).get_table_names()


def test_existing_catalog_rows_survive_the_upgrade_with_a_null_source(
    tmp_path: Path, monkeypatch
) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, "keep.db", PREVIOUS)
    with engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO skill_catalog (owner_id, catalog_id, display_name, description, repo, commit_sha, path, file_sha256, source_url, license_warning, provenance_quality, skill_md, references_json, extra_fields_json, needs_json, attachments_json, status, imported_at, updated_at) VALUES ('alice','old','n','d','o/r','"
                + "a" * 40
                + "','p','"
                + "b" * 64
                + "','u',1,'unknown','m','{}','{}','{}','{}','imported','2026-12-01','2026-12-01')"
            )
        )

    command.upgrade(config, NEW)

    with engine.connect() as c:
        row = c.execute(
            text("SELECT display_name, status, source_id FROM skill_catalog WHERE catalog_id='old'")
        ).one()
    assert tuple(row) == ("n", "imported", None)


def test_older_tables_are_untouched(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "older.db", NEW)

    assert {
        "skill_catalog",
        "skill_catalog_tags",
        "skill_scans",
        "skill_bench_runs",
        "skill_embeddings",
    } <= set(inspect(engine).get_table_names())


# ---- skill_sources -------------------------------------------------------------------------------------------------


def test_a_source_is_stored_and_read_back(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "src.db", NEW)

    _source(engine)

    with engine.connect() as c:
        row = c.execute(
            text("SELECT host, repo, ref, last_commit, last_status FROM skill_sources")
        ).one()
    assert tuple(row) == ("github.com", "o/r", "main", None, "never")


def test_a_new_source_has_never_been_synced(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "never.db", NEW)
    _source(engine)

    with engine.connect() as c:
        row = c.execute(
            text(
                "SELECT last_status, last_synced_at, total_files, importable, skipped FROM skill_sources"
            )
        ).one()
    assert tuple(row) == ("never", None, 0, 0, 0)


def test_the_same_repository_and_ref_cannot_be_registered_twice_by_one_owner(
    tmp_path: Path, monkeypatch
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "dup.db", NEW)
    _source(engine)

    with pytest.raises(IntegrityError):
        _source(engine, sid="s2")


def test_the_same_repository_on_another_ref_or_for_another_owner_is_fine(
    tmp_path: Path, monkeypatch
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "ok.db", NEW)
    _source(engine)

    _source(engine, sid="s2", ref="v1.0")
    _source(engine, sid="s3", owner="bob")


@pytest.mark.parametrize(
    "host", ["gitlab.com", "evil.example", "GITHUB.COM", "", "github.com.evil.example"]
)
def test_the_database_itself_refuses_any_host_but_github(
    tmp_path: Path, monkeypatch, host: str
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, f"host_{abs(hash(host))}.db", NEW)

    with pytest.raises(IntegrityError):
        _source(engine, host=host)


@pytest.mark.parametrize("repo", ["", "noslash", "a/b/c", "o/r ", "../x", "a\n/b"])
def test_the_database_refuses_a_repo_that_is_not_owner_slash_name(
    tmp_path: Path, monkeypatch, repo: str
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, f"repo_{abs(hash(repo))}.db", NEW)

    with pytest.raises(IntegrityError):
        _source(engine, repo=repo)


@pytest.mark.parametrize("status", ["never", "ok", "failed"])
def test_every_known_sync_status_is_accepted(tmp_path: Path, monkeypatch, status: str) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, f"st_{status}.db", NEW)
    evidence = (
        {"last_commit": "a" * 40, "last_synced_at": "2026-12-03 11:00:00"} if status == "ok" else {}
    )

    _source(engine, last_status=status, **evidence)


@pytest.mark.parametrize("bad", ["", "running", "OK", "partial"])
def test_an_unknown_sync_status_is_refused(tmp_path: Path, monkeypatch, bad: str) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, f"badst_{bad or 'e'}.db", NEW)

    with pytest.raises(IntegrityError):
        _source(engine, last_status=bad)


@pytest.mark.parametrize("bad", ["", "a" * 39, "a" * 41])
def test_a_synced_commit_must_be_exactly_forty_characters(
    tmp_path: Path, monkeypatch, bad: str
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, f"commit_{len(bad)}.db", NEW)

    with pytest.raises(IntegrityError):
        _source(engine, last_commit=bad)


def test_a_forty_character_commit_is_accepted(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "commit_ok.db", NEW)

    _source(engine, last_commit="a" * 40, last_status="ok", last_synced_at="2026-12-03 11:00:00")


@pytest.mark.parametrize("column", ["total_files", "importable", "skipped"])
def test_counts_cannot_be_negative(tmp_path: Path, monkeypatch, column: str) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, f"neg_{column}.db", NEW)

    with pytest.raises(IntegrityError):
        _source(engine, **{column: -1})


def test_a_successful_sync_must_record_a_commit_and_a_time(tmp_path: Path, monkeypatch) -> None:
    """'ok' without a commit would be a claim with nothing behind it."""
    _, engine = _upgraded(tmp_path, monkeypatch, "okneeds.db", NEW)

    with pytest.raises(IntegrityError):
        _source(engine, last_status="ok")
    with pytest.raises(IntegrityError):
        _source(engine, sid="s2", last_status="ok", last_commit="a" * 40)


def test_a_failed_sync_records_why_but_never_requires_a_commit(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "failed.db", NEW)

    _source(
        engine,
        last_status="failed",
        last_error_code="rate_limit",
        last_synced_at="2026-12-03 11:00:00",
    )


@pytest.mark.parametrize("ref", ["", "a" * 201])
def test_a_ref_must_be_between_one_and_two_hundred_characters(
    tmp_path: Path, monkeypatch, ref: str
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, f"ref_{len(ref)}.db", NEW)

    with pytest.raises(IntegrityError):
        _source(engine, ref=ref)


def test_who_registered_a_source_is_mandatory(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "who.db", NEW)

    with pytest.raises(IntegrityError):
        _source(engine, created_by=None)


# ---- the link from an entry to its source -------------------------------------------------------------------------


def test_an_entry_can_point_at_its_source(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "link.db", NEW)
    _source(engine)

    _entry(engine, source_id="s1")

    with engine.connect() as c:
        assert (
            c.execute(text("SELECT source_id FROM skill_catalog WHERE catalog_id='c1'")).scalar()
            == "s1"
        )


def test_an_entry_cannot_point_at_a_source_that_does_not_exist(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "orphan.db", NEW)

    with pytest.raises(IntegrityError):
        _entry(engine, source_id="nope")


def test_an_entry_cannot_point_at_another_owners_source(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "xowner.db", NEW)
    _source(engine, owner="bob", sid="bobs")

    with pytest.raises(IntegrityError):
        _entry(engine, owner="alice", source_id="bobs")


def test_the_database_refuses_to_delete_a_source_that_entries_still_point_at(
    tmp_path: Path, monkeypatch
) -> None:
    """Silent loss is impossible: the link must be cleared first (the repository does that, tested there)."""
    _, engine = _upgraded(tmp_path, monkeypatch, "refuse_delete.db", NEW)
    _source(engine)
    _entry(engine, source_id="s1")

    with pytest.raises(IntegrityError):
        with engine.begin() as c:
            c.execute(text("PRAGMA foreign_keys=ON"))
            c.execute(text("DELETE FROM skill_sources WHERE id='s1'"))

    with engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM skill_catalog")).scalar() == 1


def test_clearing_the_link_first_lets_the_source_go_and_the_entry_stays(
    tmp_path: Path, monkeypatch
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "clear_then_delete.db", NEW)
    _source(engine)
    _entry(engine, source_id="s1")

    with engine.begin() as c:
        c.execute(text("PRAGMA foreign_keys=ON"))
        c.execute(text("UPDATE skill_catalog SET source_id = NULL WHERE source_id = 's1'"))
        c.execute(text("DELETE FROM skill_sources WHERE id='s1'"))

    with engine.connect() as c:
        row = c.execute(
            text("SELECT status, source_id FROM skill_catalog WHERE catalog_id='c1'")
        ).one()
    assert tuple(row) == ("imported", None)


def test_sources_are_indexed_for_the_owner_listing(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "idx.db", NEW)

    names = {i["name"] for i in inspect(engine).get_indexes("skill_sources")}
    assert any("owner" in n for n in names)
    assert "ix_skill_catalog_owner_source" in {
        i["name"] for i in inspect(engine).get_indexes("skill_catalog")
    }
