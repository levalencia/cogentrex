"""Sync a registered source: resolve the ref, fetch THAT commit, plan, add, record the outcome.

Tests: ``tests/unit/skills_mgmt/test_sync_service.py``. It never scans, installs or promotes (a
person decides that on the intake page). The commit that is recorded is the commit that was read.
A failure at any step records a short code, keeps the last good sync and never leaks upstream
text. Two syncs of the same source cannot run at once.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.skills._log import logger
from app.skills.catalog_repository import CatalogRepository
from app.skills.github_fetch import FetchError
from app.skills.importer.plan import plan_from_files
from app.skills.sources_repository import SourcesRepository


class SyncBusyError(RuntimeError):
    """A sync of this source is already running."""


class Fetcher(Protocol):
    async def resolve(self, repo: str, ref: str) -> str: ...
    async def download(self, repo: str, commit: str) -> bytes: ...
    def extract(self, data: bytes, *, commit: str) -> dict[str, bytes | None]: ...


@dataclass(frozen=True, slots=True)
class SyncResult:
    source_id: str
    ok: bool
    commit: str | None = None
    total: int = 0
    created: int = 0
    already_present: int = 0
    skipped: int = 0
    failed: int = 0
    skip_reasons: dict[str, int] = field(default_factory=dict)
    duplicate_names: int = 0
    error_code: str | None = None


class SyncService:
    def __init__(
        self, sources: SourcesRepository, catalog: CatalogRepository, fetcher: Fetcher
    ) -> None:
        self._sources = sources
        self._catalog = catalog
        self._fetcher = fetcher
        self._running: set[tuple[str, str]] = set()

    @property
    def fetcher(self) -> Fetcher:
        return self._fetcher

    def fetcher_override(self, fetcher: Fetcher) -> None:
        """Swap the fetcher. Used by tests so no real network is ever touched."""
        self._fetcher = fetcher

    async def sync(self, owner_id: str, source_id: str) -> SyncResult:
        source = await self._sources.get(
            owner_id, source_id
        )  # raises "not found" for another owner
        key = (owner_id, source_id)
        if key in self._running:
            logger.warning("skill_sync_refused_busy", owner=owner_id, source_id=source_id)
            raise SyncBusyError("a sync of this source is already running")
        self._running.add(key)
        try:
            logger.info(
                "skill_sync_started",
                owner=owner_id,
                source_id=source_id,
                repo=source.repo,
                ref=source.ref[:60],
            )
            return await self._run(owner_id, source)
        finally:
            self._running.discard(key)

    async def _run(self, owner_id: str, source: Any) -> SyncResult:
        code = "internal"
        try:
            commit = await self._fetcher.resolve(source.repo, source.ref)
            data = await self._fetcher.download(source.repo, commit)
            files = self._fetcher.extract(data, commit=commit)
            plan = plan_from_files(files, repo_name=source.repo, commit=commit)
        except FetchError as exc:
            code = exc.code if exc.code and exc.code.replace("_", "").isalnum() else "error"
            return await self._failed(owner_id, source, code)
        except (
            Exception
        ) as exc:  # never let an unexpected error reach the caller with internal detail
            logger.warning(
                "skill_sync_unexpected", source_id=source.id, error_type=type(exc).__name__
            )
            return await self._failed(owner_id, source, code)

        created = already = failed = 0
        for skill in plan.importable:
            try:
                before = (await self._catalog.list(owner_id, limit=1)).total
                await self._catalog.add(owner_id, skill, source_id=source.id)
                after = (await self._catalog.list(owner_id, limit=1)).total
            except Exception as exc:
                failed += 1
                logger.warning(
                    "skill_sync_entry_failed",
                    source_id=source.id,
                    path=skill.provenance.path,
                    error_type=type(exc).__name__,
                )
                continue
            if after > before:
                created += 1
            else:
                already += 1
        skip_reasons = dict(Counter(s.reason.value for s in plan.skipped))
        if failed:
            await self._sources.record_sync_failed(owner_id, source.id, code="partial")
            logger.warning(
                "skill_sync_finished",
                source_id=source.id,
                ok=False,
                code="partial",
                commit=commit[:12],
                created=created,
                failed=failed,
            )
            return SyncResult(
                source.id,
                False,
                commit,
                plan.total,
                created,
                already,
                len(plan.skipped),
                failed,
                skip_reasons,
                len(plan.duplicate_names),
                "partial",
            )
        await self._sources.record_sync_ok(
            owner_id,
            source.id,
            commit=commit,
            total=plan.total,
            importable=len(plan.importable),
            skipped=len(plan.skipped),
        )
        logger.info(
            "skill_sync_finished",
            source_id=source.id,
            ok=True,
            commit=commit[:12],
            created=created,
            already_present=already,
            skipped=len(plan.skipped),
        )
        return SyncResult(
            source.id,
            True,
            commit,
            plan.total,
            created,
            already,
            len(plan.skipped),
            0,
            skip_reasons,
            len(plan.duplicate_names),
        )

    async def _failed(self, owner_id: str, source: Any, code: str) -> SyncResult:
        await self._sources.record_sync_failed(owner_id, source.id, code=code)
        logger.warning("skill_sync_finished", source_id=source.id, ok=False, code=code)
        return SyncResult(source.id, False, error_code=code)
