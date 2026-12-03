# ruff: noqa: E501, SIM117  # SQL is kept on one line; the nested with is needed: the first block seeds, the second must raise
"""Migration 20260930_31: the skills catalog (imported skills, tags, scans, bench evidence).

The rules live in the DATABASE, so a bug in the application cannot break them:

* a catalog row has a known status and a known provenance quality, and a 40-hex commit;
* ``installed`` requires a linked revision, and that link is owner-scoped like every other FK;
* a DANGEROUS scan can never carry an acceptance (a CHECK constraint), because dangerous is final;
* an acceptance needs both who and why;
* tags and scans disappear with their catalog row; they never leak across owners;
* bench evidence records whether the run was MOCK, so a mock result can never pass for a live one.

Revisions 26-30 are already applied on real databases and are never edited.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from alembic import command

PREVIOUS = "20260930_30"
NEW = "20260930_31"
TABLES = ("skill_catalog", "skill_catalog_tags", "skill_scans", "skill_bench_runs")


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


def _catalog(engine, owner="alice", cid="c1", status="imported", **over) -> None:
    cols = {
        "owner_id": owner,
        "catalog_id": cid,
        "display_name": "demo",
        "description": "d",
        "repo": "o/r",
        "commit_sha": "a" * 40,
        "path": "x/SKILL.md",
        "file_sha256": "b" * 64,
        "source_url": "https://github.com/o/r/blob/x/SKILL.md",
        "license_warning": 1,
        "provenance_quality": "unknown",
        "skill_md": "---\nname: demo\n---\nbody\n",
        "references_json": "{}",
        "extra_fields_json": "{}",
        "needs_json": "{}",
        "attachments_json": "{}",
        "status": status,
        "imported_at": "2026-12-03 10:00:00",
        "updated_at": "2026-12-03 10:00:00",
        **over,
    }
    keys = ", ".join(cols)
    marks = ", ".join(f":{k}" for k in cols)
    with engine.begin() as c:
        c.execute(text(f"INSERT INTO skill_catalog ({keys}) VALUES ({marks})"), cols)


def _scan(engine, verdict="pass", owner="alice", cid="c1", **over) -> None:
    cols = {
        "id": over.pop("id", "s1"),
        "owner_id": owner,
        "catalog_id": cid,
        "content_hash": "b" * 64,
        "scanner_version": "1.0.0",
        "verdict": verdict,
        "findings_json": "[]",
        "truncated": 0,
        "created_at": "2026-12-03 10:00:00",
        **over,
    }
    keys = ", ".join(cols)
    marks = ", ".join(f":{k}" for k in cols)
    with engine.begin() as c:
        c.execute(text(f"INSERT INTO skill_scans ({keys}) VALUES ({marks})"), cols)


def test_the_new_revision_follows_the_previous_head(tmp_path: Path, monkeypatch) -> None:
    config, _ = _upgraded(tmp_path, monkeypatch, "chain.db", PREVIOUS)

    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(config)
    assert script.get_revision(NEW).down_revision == PREVIOUS
    heads = script.get_heads()
    assert len(heads) == 1  # linear: exactly one head, whatever it is today
    ancestry = {r.revision for r in script.walk_revisions(base="base", head=heads[0])}
    assert NEW in ancestry  # revision 31 is still part of the chain that ends at the head


def test_upgrade_creates_the_four_tables_and_downgrade_removes_them(
    tmp_path: Path, monkeypatch
) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, "updown.db", NEW)
    assert set(TABLES) <= set(inspect(engine).get_table_names())

    command.downgrade(config, PREVIOUS)

    after = set(inspect(create_engine(str(engine.url))).get_table_names())
    assert not set(TABLES) & after
    assert "skill_embeddings" in after  # the previous revision's table is still there


def test_downgrade_then_upgrade_again_is_clean(tmp_path: Path, monkeypatch) -> None:
    config, engine = _upgraded(tmp_path, monkeypatch, "round.db", NEW)
    command.downgrade(config, PREVIOUS)
    command.upgrade(config, NEW)

    assert set(TABLES) <= set(inspect(create_engine(str(engine.url))).get_table_names())


def test_older_tables_are_untouched_by_the_upgrade(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "older.db", NEW)

    names = set(inspect(engine).get_table_names())
    assert {"skill_packages", "skill_revisions", "skill_embeddings", "project_skill_pins"} <= names


# ---- skill_catalog ----------------------------------------------------------------------------------


def test_a_catalog_row_is_inserted_and_read_back(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "cat.db", NEW)

    _catalog(engine)

    with engine.connect() as c:
        row = c.execute(text("SELECT status, license_warning FROM skill_catalog")).one()
    assert tuple(row) == ("imported", 1)


def test_the_same_catalog_id_cannot_exist_twice_for_one_owner(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "dup.db", NEW)
    _catalog(engine)

    with pytest.raises(IntegrityError):
        _catalog(engine)


def test_two_owners_can_hold_the_same_catalog_id(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "owners.db", NEW)

    _catalog(engine, owner="alice")
    _catalog(engine, owner="bob")


@pytest.mark.parametrize("status", ["imported", "needs_review", "blocked", "verified", "installed"])
def test_every_known_status_is_accepted(tmp_path: Path, monkeypatch, status: str) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, f"st_{status}.db", NEW)
    extra = {}
    if status == "installed":
        with engine.begin() as c:
            c.execute(
                text(
                    "INSERT INTO skill_packages (id, owner_id, name, created_at) VALUES ('p','alice','n',CURRENT_TIMESTAMP)"
                )
            )
            c.execute(
                text(
                    "INSERT INTO skill_revisions (id, package_id, owner_id, revision_number, declared_version, description, content, content_hash, manifest_hash, tags_json, references_json, source_url, source_revision, trust_state, review_state, created_at, triggers_json, negative_triggers_json, required_capability_ids_json, context_cost) VALUES ('r','p','alice',1,'1','d','c','h','m','[]','[]','u','v','allowlisted','approved',CURRENT_TIMESTAMP,'[]','[]','[]',1)"
                )
            )
        extra = {"installed_revision_id": "r"}

    _catalog(engine, status=status, **extra)


@pytest.mark.parametrize("bad", ["", "trial", "quarantined", "INSTALLED", "deleted"])
def test_an_unknown_status_is_refused(tmp_path: Path, monkeypatch, bad: str) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, f"badst_{bad or 'empty'}.db", NEW)

    with pytest.raises(IntegrityError):
        _catalog(engine, status=bad)


def test_installed_requires_a_linked_revision(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "inst.db", NEW)

    with pytest.raises(IntegrityError):
        _catalog(engine, status="installed")


@pytest.mark.parametrize("bad", ["", "a" * 39, "a" * 41])
def test_a_commit_must_be_exactly_40_characters(tmp_path: Path, monkeypatch, bad: str) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, f"commit_{len(bad)}.db", NEW)

    with pytest.raises(IntegrityError):
        _catalog(engine, commit_sha=bad)


@pytest.mark.parametrize("bad", ["", "invented", "CREDITED"])
def test_provenance_quality_is_credited_declared_or_unknown(
    tmp_path: Path, monkeypatch, bad: str
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, f"pq_{bad or 'e'}.db", NEW)

    with pytest.raises(IntegrityError):
        _catalog(engine, provenance_quality=bad)


@pytest.mark.parametrize("quality", ["credited", "declared", "unknown"])
def test_the_three_provenance_qualities_are_accepted(
    tmp_path: Path, monkeypatch, quality: str
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, f"pqok_{quality}.db", NEW)

    _catalog(engine, provenance_quality=quality)


def test_an_unknown_author_is_stored_as_null_not_a_made_up_value(
    tmp_path: Path, monkeypatch
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "author.db", NEW)
    _catalog(engine)

    with engine.connect() as c:
        assert c.execute(
            text("SELECT declared_author, declared_license FROM skill_catalog")
        ).one() == (None, None)


def test_a_catalog_row_cannot_point_at_another_owners_revision(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "xowner.db", NEW)
    with engine.begin() as c:
        c.execute(text("PRAGMA foreign_keys=ON"))
        c.execute(
            text(
                "INSERT INTO skill_packages (id, owner_id, name, created_at) VALUES ('p','bob','n',CURRENT_TIMESTAMP)"
            )
        )
        c.execute(
            text(
                "INSERT INTO skill_revisions (id, package_id, owner_id, revision_number, declared_version, description, content, content_hash, manifest_hash, tags_json, references_json, source_url, source_revision, trust_state, review_state, created_at, triggers_json, negative_triggers_json, required_capability_ids_json, context_cost) VALUES ('r','p','bob',1,'1','d','c','h','m','[]','[]','u','v','allowlisted','approved',CURRENT_TIMESTAMP,'[]','[]','[]',1)"
            )
        )

    with pytest.raises(IntegrityError):
        with engine.begin() as c:
            c.execute(text("PRAGMA foreign_keys=ON"))
            c.execute(
                text(
                    "INSERT INTO skill_catalog (owner_id, catalog_id, display_name, description, repo, commit_sha, path, file_sha256, source_url, license_warning, provenance_quality, skill_md, references_json, extra_fields_json, needs_json, attachments_json, status, installed_revision_id, imported_at, updated_at) VALUES ('alice','c','d','d','o/r','"
                    + "a" * 40
                    + "','p','"
                    + "b" * 64
                    + "','u',1,'unknown','m','{}','{}','{}','{}','installed','r','2026-12-03','2026-12-03')"
                )
            )


# ---- skill_catalog_tags -----------------------------------------------------------------------------


def _tag(engine, tag="seo", origin="declared", owner="alice", cid="c1") -> None:
    with engine.begin() as c:
        c.execute(text("PRAGMA foreign_keys=ON"))
        c.execute(
            text(
                "INSERT INTO skill_catalog_tags (owner_id, catalog_id, tag, origin) VALUES (:o,:c,:t,:g)"
            ),
            {"o": owner, "c": cid, "t": tag, "g": origin},
        )


def test_tags_can_be_added_to_a_catalog_row(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "tag.db", NEW)
    _catalog(engine)

    _tag(engine, "seo")
    _tag(engine, "marketing-skill", "collection")
    _tag(engine, "automation", "derived")

    with engine.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM skill_catalog_tags")).scalar() == 3


def test_the_same_tag_with_the_same_origin_cannot_repeat(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "tagdup.db", NEW)
    _catalog(engine)
    _tag(engine, "seo")

    with pytest.raises(IntegrityError):
        _tag(engine, "seo")


def test_the_same_tag_may_come_from_two_origins(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "tagorigin.db", NEW)
    _catalog(engine)

    _tag(engine, "review", "declared")
    _tag(engine, "review", "collection")


@pytest.mark.parametrize("bad", ["", "llm", "guessed"])
def test_a_tag_origin_must_be_declared_collection_or_derived(
    tmp_path: Path, monkeypatch, bad: str
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, f"tago_{bad or 'e'}.db", NEW)
    _catalog(engine)

    with pytest.raises(IntegrityError):
        _tag(engine, "x", bad)


def test_a_tag_needs_an_existing_catalog_row(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "tagorphan.db", NEW)

    with pytest.raises(IntegrityError):
        _tag(engine, "x", cid="nope")


def test_deleting_a_catalog_row_deletes_its_tags(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "tagcascade.db", NEW)
    _catalog(engine)
    _tag(engine, "seo")

    with engine.begin() as c:
        c.execute(text("PRAGMA foreign_keys=ON"))
        c.execute(text("DELETE FROM skill_catalog WHERE catalog_id='c1'"))

    with engine.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM skill_catalog_tags")).scalar() == 0


def test_tags_are_indexed_for_filtering(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "tagidx.db", NEW)

    names = {i["name"] for i in inspect(engine).get_indexes("skill_catalog_tags")}
    assert "ix_skill_catalog_tags_tag" in names


# ---- skill_scans: dangerous is final, enforced by the database ------------------------------------------


def test_a_scan_is_stored_for_a_catalog_row(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "scan.db", NEW)
    _catalog(engine)

    _scan(engine, "warn")

    with engine.connect() as c:
        assert c.execute(text("SELECT verdict FROM skill_scans")).scalar() == "warn"


@pytest.mark.parametrize("bad", ["", "fail", "PASS", "unsafe"])
def test_a_verdict_must_be_pass_warn_or_dangerous(tmp_path: Path, monkeypatch, bad: str) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, f"verd_{bad or 'e'}.db", NEW)
    _catalog(engine)

    with pytest.raises(IntegrityError):
        _scan(engine, bad)


def test_a_warning_can_be_accepted_with_who_and_why(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "accept.db", NEW)
    _catalog(engine)

    _scan(
        engine,
        "warn",
        accepted_by="admin1",
        accepted_reason="installer snippet is fine",
        accepted_at="2026-12-03 11:00:00",
    )


def test_a_dangerous_scan_can_never_carry_an_acceptance(tmp_path: Path, monkeypatch) -> None:
    """The headline rule. Not application logic: the database refuses it."""
    _, engine = _upgraded(tmp_path, monkeypatch, "danger.db", NEW)
    _catalog(engine)

    with pytest.raises(IntegrityError):
        _scan(
            engine,
            "dangerous",
            accepted_by="admin1",
            accepted_reason="trust me",
            accepted_at="2026-12-03 11:00:00",
        )


def test_a_dangerous_scan_without_an_acceptance_is_fine(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "danger_ok.db", NEW)
    _catalog(engine)

    _scan(engine, "dangerous")


def test_an_existing_dangerous_scan_cannot_be_updated_into_an_acceptance(
    tmp_path: Path, monkeypatch
) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "danger_upd.db", NEW)
    _catalog(engine)
    _scan(engine, "dangerous")

    with pytest.raises(IntegrityError):
        with engine.begin() as c:
            c.execute(
                text(
                    "UPDATE skill_scans SET accepted_by='admin1', accepted_reason='x', accepted_at='2026-12-03'"
                )
            )


def test_an_acceptance_needs_both_a_person_and_a_reason(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "who_why.db", NEW)
    _catalog(engine)

    with pytest.raises(IntegrityError):
        _scan(engine, "warn", accepted_by="admin1")
    with pytest.raises(IntegrityError):
        _scan(engine, "warn", id="s2", accepted_reason="because")


def test_a_scan_needs_an_existing_catalog_row(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "scanorphan.db", NEW)

    with pytest.raises(IntegrityError):
        with engine.begin() as c:
            c.execute(text("PRAGMA foreign_keys=ON"))
            c.execute(
                text(
                    "INSERT INTO skill_scans (id, owner_id, catalog_id, content_hash, scanner_version, verdict, findings_json, truncated, created_at) VALUES ('s','alice','nope','h','1','pass','[]',0,'2026-12-03')"
                )
            )


def test_deleting_a_catalog_row_deletes_its_scans(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "scancascade.db", NEW)
    _catalog(engine)
    _scan(engine, "pass")

    with engine.begin() as c:
        c.execute(text("PRAGMA foreign_keys=ON"))
        c.execute(text("DELETE FROM skill_catalog"))

    with engine.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM skill_scans")).scalar() == 0


def test_a_content_hash_is_64_hex_characters(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "hash.db", NEW)
    _catalog(engine)

    with pytest.raises(IntegrityError):
        _scan(engine, "pass", content_hash="short")


# ---- skill_bench_runs: a mock run can never pass for a live one -----------------------------------------


def _bench(engine, kind="output", mock=1, **over) -> None:
    cols = {
        "id": over.pop("id", "b1"),
        "owner_id": "alice",
        "catalog_id": "c1",
        "kind": kind,
        "suite_hash": "c" * 64,
        "mock": mock,
        "metrics_json": "{}",
        "created_at": "2026-12-03 10:00:00",
        **over,
    }
    keys = ", ".join(cols)
    marks = ", ".join(f":{k}" for k in cols)
    with engine.begin() as c:
        c.execute(text(f"INSERT INTO skill_bench_runs ({keys}) VALUES ({marks})"), cols)


def test_a_bench_run_is_stored_for_a_catalog_row(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "bench.db", NEW)
    _catalog(engine)

    _bench(engine, "output")
    _bench(engine, "trigger", id="b2")


@pytest.mark.parametrize("bad", ["", "load", "OUTPUT"])
def test_a_bench_kind_is_output_or_trigger(tmp_path: Path, monkeypatch, bad: str) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, f"bk_{bad or 'e'}.db", NEW)
    _catalog(engine)

    with pytest.raises(IntegrityError):
        _bench(engine, bad)


def test_the_mock_flag_is_mandatory(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "mockreq.db", NEW)
    _catalog(engine)

    with pytest.raises(IntegrityError):
        with engine.begin() as c:
            c.execute(
                text(
                    "INSERT INTO skill_bench_runs (id, owner_id, catalog_id, kind, suite_hash, metrics_json, created_at) VALUES ('b','alice','c1','output','h','{}','2026-12-03')"
                )
            )


def test_deleting_a_catalog_row_deletes_its_bench_runs(tmp_path: Path, monkeypatch) -> None:
    _, engine = _upgraded(tmp_path, monkeypatch, "benchcascade.db", NEW)
    _catalog(engine)
    _bench(engine)

    with engine.begin() as c:
        c.execute(text("PRAGMA foreign_keys=ON"))
        c.execute(text("DELETE FROM skill_catalog"))

    with engine.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM skill_bench_runs")).scalar() == 0
