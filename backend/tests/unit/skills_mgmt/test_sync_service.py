# ruff: noqa: E501  # fixtures and expectations are kept on one line so each case reads as one fact
"""The sync service: one click that turns a registered source into catalog entries.

``sync(source)`` = resolve the ref to a commit, download THAT commit, plan, add the entries, record the outcome.

Rules, written before the code:

* the commit that is recorded is the commit that was read (the ref is resolved once, then the archive is fetched by sha);
* syncing is IDEMPOTENT: the same commit twice adds nothing; a newer commit adds only the files that changed, and
  every earlier entry (and anything installed from it) is left exactly as it was;
* it never scans, never installs, never promotes: a person decides that on the intake page;
* a failure at ANY step (network, rate limit, limits, a malformed archive) records a short CODE, keeps the last good
  sync, and raises nothing the caller cannot show to a person; no repository content ever appears in the error;
* one bad skill in a repository never stops the others (the planner already skips it with a reason);
* two syncs of the same source cannot run at once: the second is refused immediately, not queued silently;
* a sync reports exactly what happened: how many entries were new, how many already existed, how many were skipped and why;
* every step logs ids, short commits and counts; never repository content.

Deterministic: a fake fetcher that returns in-memory files, and SQLite. No network.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from app.services.db_store import DatabaseStore
from app.skills.catalog_repository import CatalogRepository
from app.skills.github_fetch import FetchError
from app.skills.persistence import SkillRepository
from app.skills.sources_repository import SourcesRepository
from app.skills.sync import SyncBusyError, SyncService

pytestmark = pytest.mark.unit

ALICE, BOB = "alice", "bob"
SHA1, SHA2 = "a" * 40, "b" * 40
GOOD = "---\nname: {name}\ndescription: Does {name}\nlicense: MIT\n---\n# {name}\n{body}\n"


def skill_files(*names: str, body: str = "body") -> dict[str, bytes | None]:
    return {f"skills/{n}/SKILL.md": GOOD.format(name=n, body=body).encode() for n in names}


class FakeFetcher:
    """Stands in for GitHubFetcher: no network. Records what it was asked."""

    def __init__(
        self,
        commit: str = SHA1,
        files: dict | None = None,
        *,
        fail_at: str | None = None,
        error: FetchError | None = None,
    ) -> None:
        self.commit = commit
        self.files = files if files is not None else skill_files("a", "b")
        self.fail_at = fail_at
        self.error = error or FetchError("boom", "network")
        self.calls: list[tuple[str, ...]] = []
        self.gate: asyncio.Event | None = None

    async def resolve(self, repo: str, ref: str) -> str:
        self.calls.append(("resolve", repo, ref))
        if self.fail_at == "resolve":
            raise self.error
        return self.commit

    async def download(self, repo: str, commit: str) -> bytes:
        self.calls.append(("download", repo, commit))
        if self.gate is not None:
            await self.gate.wait()
        if self.fail_at == "download":
            raise self.error
        return b"ARCHIVE"

    def extract(self, data: bytes, *, commit: str) -> dict[str, bytes | None]:
        self.calls.append(("extract", commit))
        if self.fail_at == "extract":
            raise self.error
        return self.files


@pytest.fixture
async def world(tmp_path: Path):
    store = DatabaseStore(f"sqlite+aiosqlite:///{tmp_path / 'sync.db'}")
    await store.initialize()
    skills = SkillRepository(store.session_factory)
    sources = SourcesRepository(store.session_factory)
    catalog = CatalogRepository(store.session_factory, skills)
    yield sources, catalog, store
    await store.close()


async def _service(world, fetcher: FakeFetcher) -> tuple[SyncService, str]:
    sources, catalog, _ = world
    s = await sources.add(ALICE, repo="o/r", ref="main", created_by="admin1")
    return SyncService(sources, catalog, fetcher), s.id


# ---- the happy path -------------------------------------------------------------------------------------------------


async def test_a_sync_adds_every_importable_skill_as_imported_and_records_the_commit(world) -> None:
    sources, catalog, _ = world
    fetcher = FakeFetcher(files={**skill_files("a", "b"), "skills/nofront/SKILL.md": b"# none"})
    service, sid = await _service(world, fetcher)

    result = await service.sync(ALICE, sid)

    assert (result.created, result.already_present, result.skipped, result.total) == (2, 0, 1, 3)
    assert result.commit == SHA1 and result.skip_reasons == {"no_frontmatter": 1}
    page = await catalog.list(ALICE)
    assert page.total == 2 and {i.status for i in page.items} == {"imported"}
    assert {i.source_id for i in page.items} == {sid}
    src = await sources.get(ALICE, sid)
    assert (src.last_status, src.last_commit, src.total_files, src.importable, src.skipped) == (
        "ok",
        SHA1,
        3,
        2,
        1,
    )


async def test_the_ref_is_resolved_once_and_the_archive_is_fetched_by_that_commit(world) -> None:
    fetcher = FakeFetcher(commit=SHA2)
    service, sid = await _service(world, fetcher)

    await service.sync(ALICE, sid)

    assert fetcher.calls == [
        ("resolve", "o/r", "main"),
        ("download", "o/r", SHA2),
        ("extract", SHA2),
    ]


async def test_the_entries_carry_the_repo_commit_and_a_blob_url_of_the_commit_that_was_read(
    world,
) -> None:
    _, catalog, _ = world
    service, sid = await _service(world, FakeFetcher(commit=SHA2))

    await service.sync(ALICE, sid)

    entry = await catalog.get(ALICE, (await catalog.list(ALICE)).items[0].catalog_id)
    assert entry.repo == "o/r" and entry.commit_sha == SHA2
    assert entry.source_url == f"https://github.com/o/r/blob/{SHA2}/{entry.path}"


async def test_it_never_scans_installs_or_promotes(world) -> None:
    _, catalog, _ = world
    service, sid = await _service(world, FakeFetcher())

    await service.sync(ALICE, sid)

    for item in (await catalog.list(ALICE)).items:
        assert item.status == "imported" and await catalog.scans(ALICE, item.catalog_id) == []


# ---- idempotence and updates -------------------------------------------------------------------------------------------


async def test_syncing_the_same_commit_twice_adds_nothing(world) -> None:
    _, catalog, _ = world
    service, sid = await _service(world, FakeFetcher())
    await service.sync(ALICE, sid)

    again = await service.sync(ALICE, sid)

    assert (again.created, again.already_present) == (0, 2)
    assert (await catalog.list(ALICE)).total == 2


async def test_a_newer_commit_adds_only_what_changed_and_leaves_earlier_entries_alone(
    world,
) -> None:
    _, catalog, _ = world
    fetcher = FakeFetcher(commit=SHA1, files=skill_files("a", "b"))
    service, sid = await _service(world, fetcher)
    await service.sync(ALICE, sid)
    a_before = next(i for i in (await catalog.list(ALICE)).items if i.display_name == "a")
    await catalog.record_scan(
        ALICE,
        a_before.catalog_id,
        __import__("app.skills.importer.scanner", fromlist=["scan_bundle"]).scan_bundle(
            skill_md=(await catalog.get(ALICE, a_before.catalog_id)).skill_md,
            references={},
            skill_name="a",
        ),
    )
    fetcher.commit, fetcher.files = (
        SHA2,
        {**skill_files("a"), **skill_files("b", body="CHANGED"), **skill_files("c")},
    )

    result = await service.sync(ALICE, sid)

    assert (result.created, result.already_present) == (2, 1)  # b changed, c is new; a is unchanged
    names = sorted(i.display_name for i in (await catalog.list(ALICE)).items)
    assert names == ["a", "b", "b", "c"]  # the OLD b is kept, the new b is a separate entry
    assert (
        await catalog.get(ALICE, a_before.catalog_id)
    ).status == "verified"  # a's scan survived the re-sync


async def test_an_installed_skill_survives_a_later_sync_untouched(world) -> None:
    sources, catalog, store = world
    fetcher = FakeFetcher(files=skill_files("a"))
    service, sid = await _service(world, fetcher)
    await service.sync(ALICE, sid)
    entry = (await catalog.list(ALICE)).items[0]
    from app.skills.importer.scanner import scan_bundle

    await catalog.record_scan(
        ALICE,
        entry.catalog_id,
        scan_bundle(
            skill_md=(await catalog.get(ALICE, entry.catalog_id)).skill_md,
            references={},
            skill_name="a",
        ),
    )
    await catalog.promote(ALICE, entry.catalog_id, admin_id="admin1", reason="ok")
    fetcher.commit, fetcher.files = SHA2, skill_files("a", body="upstream rewrote it")

    await service.sync(ALICE, sid)

    assert (await catalog.get(ALICE, entry.catalog_id)).status == "installed"
    assert (
        await catalog.get(ALICE, entry.catalog_id)
    ).commit_sha == SHA1  # still the commit it was installed from


# ---- failure handling --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("step", ["resolve", "download", "extract"])
async def test_a_failure_at_any_step_records_a_code_and_keeps_the_last_good_sync(
    world, step: str
) -> None:
    sources, catalog, _ = world
    fetcher = FakeFetcher()
    service, sid = await _service(world, fetcher)
    await service.sync(ALICE, sid)
    fetcher.commit, fetcher.fail_at, fetcher.error = (
        SHA2,
        step,
        FetchError("SECRET-UPSTREAM-TEXT", "rate_limit"),
    )

    result = await service.sync(ALICE, sid)

    assert result.ok is False and result.error_code == "rate_limit"
    src = await sources.get(ALICE, sid)
    assert src.last_status == "failed" and src.last_error_code == "rate_limit"
    assert src.last_commit == SHA1 and src.importable == 2  # the last GOOD sync is not erased
    assert (await catalog.list(ALICE)).total == 2  # and nothing was added or removed


async def test_the_failure_result_never_contains_the_upstream_message(world) -> None:
    fetcher = FakeFetcher(fail_at="resolve", error=FetchError("SECRET-UPSTREAM-TEXT", "http"))
    service, sid = await _service(world, fetcher)

    result = await service.sync(ALICE, sid)

    assert "SECRET-UPSTREAM-TEXT" not in repr(result) and result.error_code == "http"


async def test_an_unexpected_error_becomes_a_generic_code_not_a_stack_trace(world) -> None:
    fetcher = FakeFetcher()

    async def explode(*_a, **_k):
        raise RuntimeError("SECRET-INTERNAL-DETAIL")

    fetcher.resolve = explode  # type: ignore[method-assign]
    service, sid = await _service(world, fetcher)

    result = await service.sync(ALICE, sid)

    assert result.ok is False and result.error_code == "internal"
    assert "SECRET-INTERNAL-DETAIL" not in repr(result)


async def test_a_partial_failure_while_adding_is_counted_and_the_sync_is_not_reported_ok(
    world, monkeypatch
) -> None:
    sources, catalog, _ = world
    service, sid = await _service(world, FakeFetcher(files=skill_files("a", "b", "c")))
    real_add, calls = catalog.add, {"n": 0}

    async def flaky(owner, skill, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("boom")
        return await real_add(owner, skill, **kw)

    monkeypatch.setattr(catalog, "add", flaky)

    result = await service.sync(ALICE, sid)

    assert result.created == 2 and result.failed == 1 and result.ok is False
    assert (await sources.get(ALICE, sid)).last_status == "failed"
    assert (await catalog.list(ALICE)).total == 2  # the good ones are kept


async def test_an_unknown_source_is_a_clear_error(world) -> None:
    sources, catalog, _ = world
    service = SyncService(sources, catalog, FakeFetcher())

    from app.skills.sources_repository import SourceError

    with pytest.raises(SourceError, match="not found"):
        await service.sync(ALICE, "nope")


async def test_another_owner_cannot_sync_my_source(world) -> None:
    fetcher = FakeFetcher()
    service, sid = await _service(world, fetcher)

    from app.skills.sources_repository import SourceError

    with pytest.raises(SourceError, match="not found"):
        await service.sync(BOB, sid)
    assert fetcher.calls == []  # and nothing was fetched on their behalf


# ---- concurrency ---------------------------------------------------------------------------------------------------------


async def test_a_second_sync_of_the_same_source_is_refused_while_one_is_running(world) -> None:
    fetcher = FakeFetcher()
    fetcher.gate = asyncio.Event()
    service, sid = await _service(world, fetcher)
    first = asyncio.create_task(service.sync(ALICE, sid))
    await asyncio.sleep(0.05)

    with pytest.raises(SyncBusyError):
        await service.sync(ALICE, sid)

    fetcher.gate.set()
    assert (await first).ok is True


async def test_the_lock_is_released_after_a_failure(world) -> None:
    fetcher = FakeFetcher(fail_at="resolve")
    service, sid = await _service(world, fetcher)
    await service.sync(ALICE, sid)
    fetcher.fail_at = None

    assert (await service.sync(ALICE, sid)).ok is True


async def test_different_sources_can_sync_at_the_same_time(world) -> None:
    sources, catalog, _ = world
    fetcher = FakeFetcher()
    fetcher.gate = asyncio.Event()
    service = SyncService(sources, catalog, fetcher)
    a = await sources.add(ALICE, repo="o/one", ref="main", created_by="x")
    b = await sources.add(ALICE, repo="o/two", ref="main", created_by="x")
    t1 = asyncio.create_task(service.sync(ALICE, a.id))
    t2 = asyncio.create_task(service.sync(ALICE, b.id))
    await asyncio.sleep(0.05)

    fetcher.gate.set()

    assert (await t1).ok and (await t2).ok


# ---- logging (Luis asked for logging in the tests) -------------------------------------------------------------------------


async def test_a_sync_logs_start_and_finish_with_counts_and_no_content(world) -> None:
    fetcher = FakeFetcher(files=skill_files("a", body="SECRET-BODY-TEXT"))
    service, sid = await _service(world, fetcher)
    with capture_logs() as logs:
        await service.sync(ALICE, sid)

    start = next(e for e in logs if e["event"] == "skill_sync_started")
    done = next(e for e in logs if e["event"] == "skill_sync_finished")
    assert (
        start["repo"] == "o/r"
        and done["created"] == 1
        and done["ok"] is True
        and done["commit"] == SHA1[:12]
    )
    assert "SECRET-BODY-TEXT" not in repr(logs)


async def test_a_failed_sync_logs_a_warning_with_the_code(world) -> None:
    service, sid = await _service(
        world, FakeFetcher(fail_at="download", error=FetchError("x", "too_large"))
    )
    with capture_logs() as logs:
        await service.sync(ALICE, sid)

    e = next(e for e in logs if e["event"] == "skill_sync_finished")
    assert e["ok"] is False and e["code"] == "too_large" and e["log_level"] == "warning"


async def test_a_refused_concurrent_sync_is_logged(world) -> None:
    fetcher = FakeFetcher()
    fetcher.gate = asyncio.Event()
    service, sid = await _service(world, fetcher)
    first = asyncio.create_task(service.sync(ALICE, sid))
    await asyncio.sleep(0.05)
    with capture_logs() as logs, pytest.raises(SyncBusyError):
        await service.sync(ALICE, sid)

    assert any(
        e["event"] == "skill_sync_refused_busy" and e["log_level"] == "warning" for e in logs
    )
    fetcher.gate.set()
    await first
