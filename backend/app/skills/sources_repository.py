"""The sources repository: the only place that reads and writes registered GitHub repositories.

Tests: ``tests/unit/skills_mgmt/test_sources_repository.py``. A source says WHERE to look and is
never a statement of trust. Everything is owner-scoped; registering the same repository and ref
again returns the same source and never resets what was synced. The repository name goes through
the fetcher's validator, so a hostile name never reaches the database. A failed sync stores a
short code (never a message, never repository content) and keeps the last good commit. Deleting
a source clears the link on its entries first and never deletes a skill.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.db_store import SkillCatalogRow, SkillSourceRow
from app.skills._log import logger
from app.skills.github_fetch import FetchError, _check_ref, parse_repo

MAX_SOURCES = 50
MAX_PAGE = 500
_SHA = re.compile(r"^[0-9a-f]{40}$")
_CODE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


class SourceError(ValueError):
    """The request is invalid or the source is not in the caller's scope."""


@dataclass(frozen=True, slots=True)
class Source:
    id: str
    owner_id: str
    host: str
    repo: str
    ref: str
    created_by: str
    created_at: datetime
    last_commit: str | None
    last_synced_at: datetime | None
    last_status: str
    last_error_code: str | None
    total_files: int
    importable: int
    skipped: int
    entries: int = 0
    installed: int = 0


@dataclass(frozen=True, slots=True)
class SourcePage:
    items: tuple[Source, ...]
    total: int
    limit: int
    offset: int


@dataclass(frozen=True, slots=True)
class Deleted:
    id: str
    entries_detached: int


def _now() -> datetime:
    return datetime.now(tz=UTC)


def _source(row: SkillSourceRow, entries: int = 0, installed: int = 0) -> Source:
    return Source(
        id=row.id,
        owner_id=row.owner_id,
        host=row.host,
        repo=row.repo,
        ref=row.ref,
        created_by=row.created_by,
        created_at=row.created_at,
        last_commit=row.last_commit,
        last_synced_at=row.last_synced_at,
        last_status=row.last_status,
        last_error_code=row.last_error_code,
        total_files=row.total_files,
        importable=row.importable,
        skipped=row.skipped,
        entries=entries,
        installed=installed,
    )


class SourcesRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def add(self, owner_id: str, *, repo: str, ref: str, created_by: str) -> Source:
        try:
            parse_repo(repo)
        except FetchError:
            raise SourceError("repository must look like owner/name") from None
        try:
            _check_ref(ref)
        except FetchError:
            raise SourceError("ref must be a branch, tag or commit name") from None
        who = (created_by or "").strip()
        if not who:
            raise SourceError("who registered the source is required")
        async with self._sessions() as session, session.begin():
            existing = await self._find(session, owner_id, repo, ref)
            if existing is not None:
                logger.info(
                    "skill_source_added",
                    owner=owner_id,
                    repo=repo,
                    source_id=existing.id,
                    created=False,
                )
                return _source(existing)
            count = await session.scalar(
                select(func.count())
                .select_from(SkillSourceRow)
                .where(SkillSourceRow.owner_id == owner_id)
            )
            if int(count or 0) >= MAX_SOURCES:
                raise SourceError(f"an owner can register at most {MAX_SOURCES} sources")
            row = SkillSourceRow(
                id=str(uuid.uuid4()),
                owner_id=owner_id,
                host="github.com",
                repo=repo,
                ref=ref,
                created_by=who,
                created_at=_now(),
                last_status="never",
                total_files=0,
                importable=0,
                skipped=0,
            )
            session.add(row)
            try:
                await session.flush()
            except IntegrityError:
                raise SourceError("that repository and ref are already registered") from None
            logger.info(
                "skill_source_added", owner=owner_id, repo=repo, source_id=row.id, created=True
            )
            return _source(row)

    @staticmethod
    async def _find(
        session: AsyncSession, owner_id: str, repo: str, ref: str
    ) -> SkillSourceRow | None:
        return await session.scalar(
            select(SkillSourceRow).where(
                SkillSourceRow.owner_id == owner_id,
                SkillSourceRow.host == "github.com",
                SkillSourceRow.repo == repo,
                SkillSourceRow.ref == ref,
            )
        )

    @staticmethod
    async def _counts(
        session: AsyncSession, owner_id: str, source_ids: list[str]
    ) -> dict[str, tuple[int, int]]:
        """Entries and installed skills per source, for THIS owner only (shared by get and list)."""
        if not source_ids:
            return {}
        found = (
            await session.execute(
                select(
                    SkillCatalogRow.source_id,
                    func.count(),
                    func.sum(case((SkillCatalogRow.status == "installed", 1), else_=0)),
                )
                .where(
                    SkillCatalogRow.owner_id == owner_id,
                    SkillCatalogRow.source_id.in_(source_ids),
                )
                .group_by(SkillCatalogRow.source_id)
            )
        ).all()
        return {sid: (int(n), int(i or 0)) for sid, n, i in found}

    async def get(self, owner_id: str, source_id: str) -> Source:
        async with self._sessions() as session:
            row = await session.scalar(
                select(SkillSourceRow).where(
                    SkillSourceRow.owner_id == owner_id, SkillSourceRow.id == source_id
                )
            )
            if row is None:
                raise SourceError("source not found")
            counts = await self._counts(session, owner_id, [row.id])
            return _source(row, *counts.get(row.id, (0, 0)))

    async def list(self, owner_id: str, *, limit: int = 100, offset: int = 0) -> SourcePage:
        if not 1 <= limit <= MAX_PAGE:
            raise SourceError(f"limit must be between 1 and {MAX_PAGE}")
        if offset < 0:
            raise SourceError("offset must not be negative")
        async with self._sessions() as session:
            total = await session.scalar(
                select(func.count())
                .select_from(SkillSourceRow)
                .where(SkillSourceRow.owner_id == owner_id)
            )
            rows = list(
                await session.scalars(
                    select(SkillSourceRow)
                    .where(SkillSourceRow.owner_id == owner_id)
                    .order_by(SkillSourceRow.repo, SkillSourceRow.ref, SkillSourceRow.id)
                    .limit(limit)
                    .offset(offset)
                )
            )
            counts = await self._counts(session, owner_id, [r.id for r in rows])
        return SourcePage(
            tuple(_source(r, *counts.get(r.id, (0, 0))) for r in rows),
            int(total or 0),
            limit,
            offset,
        )

    async def record_sync_ok(
        self,
        owner_id: str,
        source_id: str,
        *,
        commit: str,
        total: int,
        importable: int,
        skipped: int,
    ) -> Source:
        if not _SHA.fullmatch(commit or ""):
            raise SourceError("commit must be a 40-character hex value")
        if min(total, importable, skipped) < 0 or importable + skipped > total:
            raise SourceError("counts are inconsistent")
        async with self._sessions() as session, session.begin():
            row = await self._owned(session, owner_id, source_id)
            row.last_status = "ok"
            row.last_commit = commit
            row.last_synced_at = _now()
            row.last_error_code = None
            row.total_files = total
            row.importable = importable
            row.skipped = skipped
            await session.flush()
            logger.info(
                "skill_source_synced",
                owner=owner_id,
                source_id=source_id,
                commit=commit[:12],
                total=total,
                importable=importable,
                skipped=skipped,
            )
            return _source(row)

    async def record_sync_failed(self, owner_id: str, source_id: str, *, code: str) -> Source:
        if not _CODE.fullmatch(code or ""):
            raise SourceError("error code must be a short lowercase token")
        async with self._sessions() as session, session.begin():
            row = await self._owned(session, owner_id, source_id)
            row.last_status = "failed"
            row.last_error_code = code
            row.last_synced_at = _now()
            await session.flush()
            logger.warning(
                "skill_source_sync_failed", owner=owner_id, source_id=source_id, code=code
            )
            return _source(row)

    async def delete(self, owner_id: str, source_id: str) -> Deleted:
        async with self._sessions() as session, session.begin():
            row = await self._owned(session, owner_id, source_id)
            detached = await session.execute(
                update(SkillCatalogRow)
                .where(SkillCatalogRow.owner_id == owner_id, SkillCatalogRow.source_id == source_id)
                .values(source_id=None)
            )
            await session.delete(row)
            await session.flush()
            count = int(detached.rowcount or 0)
            logger.info(
                "skill_source_deleted", owner=owner_id, source_id=source_id, entries_detached=count
            )
            return Deleted(source_id, count)

    @staticmethod
    async def _owned(session: AsyncSession, owner_id: str, source_id: str) -> SkillSourceRow:
        row = await session.scalar(
            select(SkillSourceRow).where(
                SkillSourceRow.owner_id == owner_id, SkillSourceRow.id == source_id
            )
        )
        if row is None:
            raise SourceError("source not found")
        return row
