# ruff: noqa: E501  # fixtures and expectations are kept on one line so each case reads as one fact
"""The sources repository: the only place that reads and writes registered GitHub repositories.

Rules, written before the code:

* everything is owner-scoped; one owner never sees, syncs or deletes another owner's source;
* a source is registered once per owner, repository and ref; registering it again returns the SAME source
  (idempotent), it never duplicates and never resets what was synced;
* the repository name goes through the same validator as the fetcher, so a hostile name never reaches the database;
* ``record_sync_ok`` stores the commit that was actually read, the time and the counts; ``record_sync_failed`` stores
  a short error CODE only (never a message, never repository content), and keeps the last good commit;
* deleting a source clears the link on its entries FIRST (same transaction) and never deletes a skill: an installed
  skill's provenance is its own repo and commit;
* the list is paginated, stable and carries the number of entries and installed skills per source;
* every operation logs ids and counts, never repository content.

Deterministic: SQLite, no network, no model.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from structlog.testing import capture_logs

from app.services.db_store import DatabaseStore
from app.skills.catalog_repository import CatalogRepository
from app.skills.importer.normalize import ImportedSkill, normalise_skill
from app.skills.persistence import SkillRepository
from app.skills.sources_repository import SourceError, SourcesRepository

pytestmark = pytest.mark.unit

ALICE, BOB = "alice", "bob"
SHA = "a" * 40


@pytest.fixture
async def world(tmp_path: Path):
    store = DatabaseStore(f"sqlite+aiosqlite:///{tmp_path / 'sources.db'}")
    await store.initialize()
    skills = SkillRepository(store.session_factory)
    yield (
        SourcesRepository(store.session_factory),
        CatalogRepository(store.session_factory, skills),
        store,
    )
    await store.close()


def skill(name: str = "pdf-tools") -> ImportedSkill:
    raw = (
        f"---\nname: {name}\ndescription: Does {name}\nlicense: MIT\n---\n# {name}\nbody\n".encode()
    )
    result = normalise_skill(
        raw=raw, repo="o/r", commit=SHA, path=f"organized-skills/{name}/SKILL.md", references={}
    )
    assert isinstance(result, ImportedSkill)
    return result


# ---- add ----------------------------------------------------------------------------------------------------------


async def test_a_source_is_registered_and_starts_unsynced(world) -> None:
    sources, _, _ = world

    s = await sources.add(ALICE, repo="levalencia/agent-god-mode", ref="main", created_by="admin1")

    assert s.repo == "levalencia/agent-god-mode" and s.ref == "main" and s.host == "github.com"
    assert s.last_status == "never" and s.last_commit is None and s.last_synced_at is None
    assert (s.total_files, s.importable, s.skipped) == (0, 0, 0)
    assert s.created_by == "admin1"


async def test_registering_the_same_repository_and_ref_again_returns_the_same_source(world) -> None:
    sources, _, _ = world
    first = await sources.add(ALICE, repo="o/r", ref="main", created_by="admin1")
    await sources.record_sync_ok(ALICE, first.id, commit=SHA, total=10, importable=8, skipped=2)

    again = await sources.add(ALICE, repo="o/r", ref="main", created_by="admin2")

    assert again.id == first.id
    assert again.last_commit == SHA and again.importable == 8  # what was synced is NOT reset
    assert again.created_by == "admin1"  # and the original registrant is kept
    assert (await sources.list(ALICE)).total == 1


async def test_the_same_repository_on_another_ref_is_a_different_source(world) -> None:
    sources, _, _ = world

    a = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")
    b = await sources.add(ALICE, repo="o/r", ref="v1.0", created_by="x")

    assert a.id != b.id and (await sources.list(ALICE)).total == 2


@pytest.mark.parametrize(
    "repo", ["", "noslash", "a/b/c", "evil.com/x/y", "o/r?x=1", "o/..", "a.b/c", "o/r.git", "o/r\n"]
)
async def test_a_hostile_repository_name_never_reaches_the_database(world, repo: str) -> None:
    sources, _, _ = world

    with pytest.raises(SourceError, match="repository"):
        await sources.add(ALICE, repo=repo, ref="main", created_by="x")

    assert (await sources.list(ALICE)).total == 0


@pytest.mark.parametrize("ref", ["", "a b", "..", "-rf", "x" * 201, "a?b"])
async def test_a_hostile_ref_is_refused(world, ref: str) -> None:
    sources, _, _ = world

    with pytest.raises(SourceError, match="ref"):
        await sources.add(ALICE, repo="o/r", ref=ref, created_by="x")


async def test_who_registered_it_is_required(world) -> None:
    sources, _, _ = world

    with pytest.raises(SourceError, match="who"):
        await sources.add(ALICE, repo="o/r", ref="main", created_by="  ")


async def test_a_source_count_per_owner_is_capped(world) -> None:
    sources, _, _ = world
    for i in range(50):
        await sources.add(ALICE, repo=f"o/r{i:02}", ref="main", created_by="x")

    with pytest.raises(SourceError, match="at most 50"):
        await sources.add(ALICE, repo="o/one-too-many", ref="main", created_by="x")
    await sources.add(BOB, repo="o/r00", ref="main", created_by="x")  # another owner is unaffected


# ---- owner isolation ----------------------------------------------------------------------------------------------


async def test_another_owner_cannot_see_get_or_delete_a_source(world) -> None:
    sources, _, _ = world
    s = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")

    assert (await sources.list(BOB)).total == 0
    with pytest.raises(SourceError, match="not found"):
        await sources.get(BOB, s.id)
    with pytest.raises(SourceError, match="not found"):
        await sources.delete(BOB, s.id)
    assert (await sources.get(ALICE, s.id)).id == s.id


async def test_two_owners_can_register_the_same_repository_independently(world) -> None:
    sources, _, _ = world

    a = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")
    b = await sources.add(BOB, repo="o/r", ref="main", created_by="y")

    assert a.id != b.id


async def test_another_owner_cannot_record_a_sync_on_my_source(world) -> None:
    sources, _, _ = world
    s = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")

    with pytest.raises(SourceError, match="not found"):
        await sources.record_sync_ok(BOB, s.id, commit=SHA, total=1, importable=1, skipped=0)
    assert (await sources.get(ALICE, s.id)).last_status == "never"


# ---- recording a sync ---------------------------------------------------------------------------------------------


async def test_a_successful_sync_stores_the_commit_the_counts_and_the_time(world) -> None:
    sources, _, _ = world
    s = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")

    done = await sources.record_sync_ok(
        ALICE, s.id, commit=SHA, total=2642, importable=2586, skipped=56
    )

    assert done.last_status == "ok" and done.last_commit == SHA and done.last_error_code is None
    assert (done.total_files, done.importable, done.skipped) == (2642, 2586, 56)
    assert done.last_synced_at is not None


async def test_a_failed_sync_stores_only_a_code_and_keeps_the_last_good_commit(world) -> None:
    sources, _, _ = world
    s = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")
    await sources.record_sync_ok(ALICE, s.id, commit=SHA, total=10, importable=8, skipped=2)

    failed = await sources.record_sync_failed(ALICE, s.id, code="rate_limit")

    assert failed.last_status == "failed" and failed.last_error_code == "rate_limit"
    assert failed.last_commit == SHA and failed.importable == 8  # the last GOOD sync is not erased


async def test_a_later_success_clears_the_previous_error(world) -> None:
    sources, _, _ = world
    s = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")
    await sources.record_sync_failed(ALICE, s.id, code="network")

    ok = await sources.record_sync_ok(
        ALICE, s.id, commit="b" * 40, total=1, importable=1, skipped=0
    )

    assert ok.last_status == "ok" and ok.last_error_code is None


@pytest.mark.parametrize("code", ["", "with space", "x" * 33, "bad;code", "<script>"])
async def test_an_error_code_must_be_a_short_safe_token(world, code: str) -> None:
    sources, _, _ = world
    s = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")

    with pytest.raises(SourceError, match="code"):
        await sources.record_sync_failed(ALICE, s.id, code=code)


@pytest.mark.parametrize("commit", ["", "a" * 39, "a" * 41, "G" * 40])
async def test_a_synced_commit_must_be_forty_hex(world, commit: str) -> None:
    sources, _, _ = world
    s = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")

    with pytest.raises(SourceError, match="commit"):
        await sources.record_sync_ok(ALICE, s.id, commit=commit, total=1, importable=1, skipped=0)


@pytest.mark.parametrize("counts", [(-1, 0, 0), (1, -1, 0), (1, 0, -1), (1, 2, 0), (3, 2, 2)])
async def test_counts_must_be_sane(world, counts: tuple[int, int, int]) -> None:
    """importable + skipped can never exceed the files considered."""
    sources, _, _ = world
    s = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")
    total, importable, skipped = counts

    with pytest.raises(SourceError, match="counts"):
        await sources.record_sync_ok(
            ALICE, s.id, commit=SHA, total=total, importable=importable, skipped=skipped
        )


# ---- listing -------------------------------------------------------------------------------------------------------


async def test_the_list_is_paginated_stable_and_carries_entry_counts(world) -> None:
    sources, catalog, _ = world
    for name in ("zeta", "alpha", "mid"):
        await sources.add(ALICE, repo=f"o/{name}", ref="main", created_by="x")
    page = await sources.list(ALICE, limit=2, offset=0)

    assert page.total == 3 and len(page.items) == 2
    assert [i.repo for i in page.items] == ["o/alpha", "o/mid"]  # by repo, then ref
    assert [i.repo for i in (await sources.list(ALICE, limit=2, offset=2)).items] == ["o/zeta"]


@pytest.mark.parametrize("limit", [0, -1, 501])
async def test_an_invalid_page_size_is_refused(world, limit: int) -> None:
    sources, _, _ = world

    with pytest.raises(SourceError, match="limit"):
        await sources.list(ALICE, limit=limit)


async def test_entries_are_counted_per_source_by_status(world) -> None:
    sources, catalog, store = world
    s = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")
    for n in ("a", "b", "c"):
        await catalog.add(ALICE, skill(n), source_id=s.id)
    await catalog.add(ALICE, skill("loose"))  # no source

    listed = (await sources.list(ALICE)).items[0]

    assert listed.entries == 3 and listed.installed == 0


# ---- delete --------------------------------------------------------------------------------------------------------


async def test_deleting_a_source_removes_it_and_keeps_every_skill(world) -> None:
    sources, catalog, _ = world
    s = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")
    for n in ("a", "b"):
        await catalog.add(ALICE, skill(n), source_id=s.id)

    removed = await sources.delete(ALICE, s.id)

    assert removed.entries_detached == 2
    assert (await sources.list(ALICE)).total == 0
    assert (await catalog.list(ALICE)).total == 2  # the skills are untouched


async def test_deleting_an_unknown_source_is_a_clear_error(world) -> None:
    sources, _, _ = world

    with pytest.raises(SourceError, match="not found"):
        await sources.delete(ALICE, "nope")


async def test_deleting_a_source_does_not_touch_another_owners_entries(world) -> None:
    sources, catalog, _ = world
    mine = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")
    theirs = await sources.add(BOB, repo="o/r", ref="main", created_by="y")
    await catalog.add(ALICE, skill("a"), source_id=mine.id)
    bobs = await catalog.add(BOB, skill("a"), source_id=theirs.id)

    await sources.delete(ALICE, mine.id)

    assert (await catalog.get(BOB, bobs.catalog_id)).source_id == theirs.id


# ---- logging (Luis asked for logging in the tests) -----------------------------------------------------------------


async def test_add_logs_one_event_with_ids_and_no_content(world) -> None:
    sources, _, _ = world
    with capture_logs() as logs:
        await sources.add(ALICE, repo="o/r", ref="main", created_by="admin1")

    e = next(e for e in logs if e["event"] == "skill_source_added")
    assert e["owner"] == ALICE and e["repo"] == "o/r" and e["created"] is True


async def test_a_duplicate_registration_logs_that_nothing_was_created(world) -> None:
    sources, _, _ = world
    await sources.add(ALICE, repo="o/r", ref="main", created_by="x")
    with capture_logs() as logs:
        await sources.add(ALICE, repo="o/r", ref="main", created_by="x")

    assert next(e for e in logs if e["event"] == "skill_source_added")["created"] is False


async def test_a_sync_result_is_logged_with_counts_and_a_short_commit(world) -> None:
    sources, _, _ = world
    s = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")
    with capture_logs() as logs:
        await sources.record_sync_ok(ALICE, s.id, commit=SHA, total=10, importable=8, skipped=2)
        await sources.record_sync_failed(ALICE, s.id, code="network")

    ok = next(e for e in logs if e["event"] == "skill_source_synced")
    assert ok["commit"] == SHA[:12] and ok["importable"] == 8 and ok["log_level"] == "info"
    bad = next(e for e in logs if e["event"] == "skill_source_sync_failed")
    assert bad["code"] == "network" and bad["log_level"] == "warning"


async def test_a_delete_logs_how_many_entries_were_detached(world) -> None:
    sources, catalog, _ = world
    s = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")
    await catalog.add(ALICE, skill("a"), source_id=s.id)
    with capture_logs() as logs:
        await sources.delete(ALICE, s.id)

    e = next(e for e in logs if e["event"] == "skill_source_deleted")
    assert e["entries_detached"] == 1 and e["owner"] == ALICE


async def test_get_and_list_report_the_same_entry_counts(world) -> None:
    """Regression: get() once returned 0 entries while list() returned the real number."""
    sources, catalog, _ = world
    s = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")
    for n in ("a", "b"):
        await catalog.add(ALICE, skill(n), source_id=s.id)

    got = await sources.get(ALICE, s.id)
    listed = (await sources.list(ALICE)).items[0]

    assert (got.entries, got.installed) == (listed.entries, listed.installed) == (2, 0)


async def test_entry_counts_never_include_another_owners_entries(world) -> None:
    sources, catalog, _ = world
    mine = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")
    theirs = await sources.add(BOB, repo="o/r", ref="main", created_by="y")
    await catalog.add(ALICE, skill("a"), source_id=mine.id)
    for n in ("a", "b", "c"):
        await catalog.add(BOB, skill(n), source_id=theirs.id)

    assert (await sources.get(ALICE, mine.id)).entries == 1
    assert (await sources.get(BOB, theirs.id)).entries == 3


async def test_counts_ignore_entries_that_somehow_share_a_source_id_across_owners(world) -> None:
    """Defence in depth. The composite foreign key stops this in a real database; this proves that even if a row
    with the same source_id but another owner existed, the owner-scoped count would not include it."""
    from sqlalchemy import text

    sources, catalog, store = world
    mine = await sources.add(ALICE, repo="o/r", ref="main", created_by="x")
    await catalog.add(ALICE, skill("a"), source_id=mine.id)
    theirs = await catalog.add(BOB, skill("a"))

    async with store.session_factory() as session, session.begin():
        await session.execute(
            text("PRAGMA foreign_keys=OFF")
        )  # simulate a corrupted or hand-edited database
        await session.execute(
            text(
                "UPDATE skill_catalog SET source_id = :sid WHERE owner_id = 'bob' AND catalog_id = :cid"
            ),
            {"sid": mine.id, "cid": theirs.catalog_id},
        )

    assert (await sources.get(ALICE, mine.id)).entries == 1
    assert (await sources.list(ALICE)).items[0].entries == 1
