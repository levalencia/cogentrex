"""The catalog repository: the only place that reads and writes imported skills.

Tests: ``tests/unit/skills_mgmt/test_catalog_repository.py``. Rules:

* everything is owner-scoped;
* importing the same source twice changes nothing, and a changed file becomes a NEW entry (the
  provenance of a stored entry is immutable);
* ``dangerous`` is final and forces ``blocked``;
* a warning needs a named person and a reason before the skill can be promoted;
* promotion goes through the EXISTING install path (trust ``allowlisted``, never ``verified``);
* a name already installed from another entry is refused, never merged as a new revision;
* every operation logs ids and counts, never skill text.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, case, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.db_store import (
    SkillCatalogRow,
    SkillCatalogTagRow,
    SkillScanRow,
    SkillSourceRow,
)
from app.skills._log import logger as _logger
from app.skills.importer.normalize import ImportedSkill
from app.skills.importer.scanner import ScanReport, Verdict
from app.skills.parser import SkillParseError, parse_skill_markdown
from app.skills.persistence import SkillConflictError, SkillRepository
from app.skills.query_terms import terms_of

logger = _logger

MAX_PAGE = 1000
MAX_REASON = 1000
_STATUS_BY_VERDICT = {
    Verdict.PASS: "verified",
    Verdict.WARN: "needs_review",
    Verdict.DANGEROUS: "blocked",
}


class CatalogError(ValueError):
    """The request is invalid or the entry is not in the caller's scope."""


class NotPromotableError(CatalogError):
    """The entry may not be promoted; ``code`` says why (stable, safe to show and to log)."""

    def __init__(self, message: str, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    owner_id: str
    catalog_id: str
    display_name: str
    description: str
    repo: str
    commit_sha: str
    path: str
    file_sha256: str
    source_url: str
    declared_author: str | None
    declared_license: str | None
    license_warning: bool
    provenance_quality: str
    skill_md: str
    references: dict[str, str]
    extra_fields: dict[str, str]
    needs: dict[str, Any]
    attachments: dict[str, int]
    status: str
    installed_revision_id: str | None
    imported_at: datetime
    promoted_by: str | None = None
    promotion_reason: str | None = None
    source_id: str | None = None


@dataclass(frozen=True, slots=True)
class CatalogSummary:
    """A list row: no skill body, no references (those stay behind the detail call)."""

    catalog_id: str
    display_name: str
    description: str
    repo: str
    path: str
    status: str
    provenance_quality: str
    declared_author: str | None
    declared_license: str | None
    license_warning: bool
    needs_mcp: tuple[str, ...]
    needs_tools: tuple[str, ...]
    tags: tuple[str, ...]
    source_id: str | None = None
    source_repo: str | None = None


@dataclass(frozen=True, slots=True)
class CatalogPage:
    items: tuple[CatalogSummary, ...]
    total: int
    limit: int
    offset: int
    # How the text query was understood: the words searched and whether every word had to match
    # ("all"), the best partial matches were taken ("any"), or there was no usable word ("none").
    # Empty when there was no text query.
    terms: tuple[str, ...] = ()
    match: str = ""


_STATUS_NAMES = ("imported", "needs_review", "blocked", "verified", "installed")


@dataclass(frozen=True, slots=True)
class FacetValue:
    value: str
    count: int


@dataclass(frozen=True, slots=True)
class SourceFacet:
    id: str
    repo: str
    ref: str
    count: int


@dataclass(frozen=True, slots=True)
class CatalogFacets:
    total: int
    status: tuple[FacetValue, ...]
    sources: tuple[SourceFacet, ...]
    no_source: int


@dataclass(frozen=True, slots=True)
class StoredScan:
    id: str
    catalog_id: str
    content_hash: str
    scanner_version: str
    verdict: str
    findings_json: str
    truncated: bool
    accepted_by: str | None
    accepted_reason: str | None
    created_at: datetime


def _now() -> datetime:
    return datetime.now(tz=UTC)


def _entry(row: SkillCatalogRow) -> CatalogEntry:
    extra = json.loads(row.extra_fields_json)
    promoted = extra.pop("__promotion__", None) if isinstance(extra, dict) else None
    return CatalogEntry(
        owner_id=row.owner_id,
        catalog_id=row.catalog_id,
        display_name=row.display_name,
        description=row.description,
        repo=row.repo,
        commit_sha=row.commit_sha,
        path=row.path,
        file_sha256=row.file_sha256,
        source_url=row.source_url,
        declared_author=row.declared_author,
        declared_license=row.declared_license,
        license_warning=row.license_warning,
        provenance_quality=row.provenance_quality,
        skill_md=row.skill_md,
        references=json.loads(row.references_json),
        extra_fields={k: v for k, v in extra.items()},
        needs=json.loads(row.needs_json),
        attachments=json.loads(row.attachments_json),
        status=row.status,
        installed_revision_id=row.installed_revision_id,
        imported_at=row.imported_at,
        promoted_by=(promoted or {}).get("by"),
        promotion_reason=(promoted or {}).get("reason"),
        source_id=row.source_id,
    )


def _scan(row: SkillScanRow) -> StoredScan:
    return StoredScan(
        id=row.id,
        catalog_id=row.catalog_id,
        content_hash=row.content_hash,
        scanner_version=row.scanner_version,
        verdict=row.verdict,
        findings_json=row.findings_json,
        truncated=row.truncated,
        accepted_by=row.accepted_by,
        accepted_reason=row.accepted_reason,
        created_at=row.created_at,
    )


_STATUS_ORDER = case(
    {"imported": 0, "needs_review": 1, "blocked": 2, "verified": 3, "installed": 4},
    value=SkillCatalogRow.status,
    else_=9,
)
_SORTS: dict[str, tuple] = {
    "name": (SkillCatalogRow.display_name.asc(), SkillCatalogRow.catalog_id.asc()),
    "-name": (SkillCatalogRow.display_name.desc(), SkillCatalogRow.catalog_id.asc()),
    "source": (
        SkillSourceRow.repo.asc().nulls_last(),
        SkillCatalogRow.display_name.asc(),
        SkillCatalogRow.catalog_id.asc(),
    ),
    "-source": (
        SkillSourceRow.repo.desc().nulls_last(),
        SkillCatalogRow.display_name.asc(),
        SkillCatalogRow.catalog_id.asc(),
    ),
    "status": (
        _STATUS_ORDER.asc(),
        SkillCatalogRow.display_name.asc(),
        SkillCatalogRow.catalog_id.asc(),
    ),
    "-status": (
        _STATUS_ORDER.desc(),
        SkillCatalogRow.display_name.asc(),
        SkillCatalogRow.catalog_id.asc(),
    ),
    "imported": (SkillCatalogRow.imported_at.asc(), SkillCatalogRow.catalog_id.asc()),
    "-imported": (SkillCatalogRow.imported_at.desc(), SkillCatalogRow.catalog_id.asc()),
}


def _ordering(sort: str) -> tuple:
    """A sort name is looked up here and NEVER interpolated: an unknown name is refused."""
    if sort == "relevance":
        return _SORTS["name"]  # the name order is the tie-break and the no-query order
    try:
        return _SORTS[sort]
    except (KeyError, TypeError):
        raise CatalogError(f"sort must be one of: relevance, {', '.join(_SORTS)}") from None


def _like(text: str) -> str:
    """Escape LIKE wildcards so a filter such as '%' is a literal, not 'everything'."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@dataclass(frozen=True, slots=True)
class _Search:
    """A text query after it was reduced to words and a matching mode."""

    terms: tuple[str, ...]
    match: str  # "all", "any" or "none"


def _term_hit(term: str, owner_id_col, catalog_id_col):
    """One word matches a skill when it is in the name, the description or a tag."""
    pattern = f"%{_like(term)}%"
    in_name = func.lower(SkillCatalogRow.display_name).like(pattern, escape="\\")
    in_description = func.lower(SkillCatalogRow.description).like(pattern, escape="\\")
    in_tag = (
        select(SkillCatalogTagRow.tag)
        .where(
            SkillCatalogTagRow.owner_id == owner_id_col,
            SkillCatalogTagRow.catalog_id == catalog_id_col,
            func.lower(SkillCatalogTagRow.tag).like(pattern, escape="\\"),
        )
        .exists()
    )
    return in_name, in_description, in_tag


def _text_condition(search: _Search):
    if search.match == "none":
        return false()
    hits = []
    for term in search.terms:
        name, description, tag = _term_hit(
            term, SkillCatalogRow.owner_id, SkillCatalogRow.catalog_id
        )
        hits.append(or_(name, description, tag))
    return and_(*hits) if search.match == "all" else or_(*hits)


def _relevance(search: _Search):
    """A name match is worth most, then a tag, then the description; summed over the words."""
    score = 0
    for term in search.terms:
        name, description, tag = _term_hit(
            term, SkillCatalogRow.owner_id, SkillCatalogRow.catalog_id
        )
        score = (
            score
            + case((name, 3), else_=0)
            + case((tag, 2), else_=0)
            + case((description, 1), else_=0)
        )
    return score


def _conditions(
    owner_id: str,
    *,
    status: str | None = None,
    source_id: str | None = None,
    search: _Search | None = None,
    tag: str | None = None,
    collection: str | None = None,
) -> list:
    """The WHERE clauses of a catalog query, shared by the list and by the facet counts."""
    conditions = [SkillCatalogRow.owner_id == owner_id]
    if status:
        conditions.append(SkillCatalogRow.status == status)
    if source_id == "none":
        conditions.append(SkillCatalogRow.source_id.is_(None))
    elif source_id:
        conditions.append(SkillCatalogRow.source_id == source_id)
    if search is not None:
        conditions.append(_text_condition(search))
    for wanted, origin in ((tag, None), (collection, "collection")):
        if not wanted:
            continue
        tag_match = and_(
            SkillCatalogTagRow.owner_id == SkillCatalogRow.owner_id,
            SkillCatalogTagRow.catalog_id == SkillCatalogRow.catalog_id,
            SkillCatalogTagRow.tag == wanted,
        )
        if origin:
            tag_match = and_(tag_match, SkillCatalogTagRow.origin == origin)
        conditions.append(select(SkillCatalogTagRow.tag).where(tag_match).exists())
    return conditions


class CatalogRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], skills: SkillRepository) -> None:
        self._sessions = sessions
        self._skills = skills

    # ---- import ---------------------------------------------------------------------------------

    async def add(
        self, owner_id: str, skill: ImportedSkill, *, source_id: str | None = None
    ) -> CatalogEntry:
        """Store an imported skill. The same source (repo, path, content) is stored once."""
        now = _now()
        async with self._sessions() as session, session.begin():
            if source_id is not None:
                owned = await session.scalar(
                    select(SkillSourceRow.id).where(
                        SkillSourceRow.owner_id == owner_id, SkillSourceRow.id == source_id
                    )
                )
                if owned is None:
                    raise CatalogError("source not found for this owner")
            existing = await session.scalar(
                select(SkillCatalogRow).where(
                    SkillCatalogRow.owner_id == owner_id,
                    SkillCatalogRow.repo == skill.provenance.repo,
                    SkillCatalogRow.path == skill.provenance.path,
                    SkillCatalogRow.file_sha256 == skill.provenance.file_sha256,
                )
            )
            if existing is not None:
                if existing.source_id is None and source_id is not None:
                    existing.source_id = source_id  # attach; never MOVE an entry to another source
                logger.info(
                    "skill_catalog_added",
                    owner=owner_id,
                    catalog_id=existing.catalog_id,
                    status=existing.status,
                    created=False,
                )
                return _entry(existing)
            catalog_id = skill.catalog_id
            clash = await session.get(SkillCatalogRow, (owner_id, catalog_id))
            if (
                clash is not None
            ):  # the same path with new content: a new entry, the old one is kept
                catalog_id = f"{skill.catalog_id[:16]}{skill.provenance.file_sha256[:8]}"
            row = SkillCatalogRow(
                owner_id=owner_id,
                catalog_id=catalog_id,
                display_name=skill.display_name,
                description=skill.description,
                repo=skill.provenance.repo,
                commit_sha=skill.provenance.commit,
                path=skill.provenance.path,
                file_sha256=skill.provenance.file_sha256,
                source_url=skill.provenance.url,
                declared_author=skill.provenance.declared_author,
                declared_license=skill.provenance.declared_license,
                license_warning=skill.provenance.license_warning,
                provenance_quality=skill.provenance.quality,
                skill_md=skill.skill_md,
                references_json=json.dumps(skill.references, sort_keys=True),
                extra_fields_json=json.dumps(skill.extra_fields, sort_keys=True),
                needs_json=json.dumps(
                    {"mcp_servers": list(skill.needs.mcp_servers), "tools": list(skill.needs.tools)}
                ),
                attachments_json=json.dumps(skill.attachments_skipped, sort_keys=True),
                status="imported",
                installed_revision_id=None,
                imported_at=now,
                updated_at=now,
                source_id=source_id,
            )
            session.add(row)
            await session.flush()
            for origin, tags in skill.tags.items():
                for tag in tags:
                    session.add(
                        SkillCatalogTagRow(
                            owner_id=owner_id, catalog_id=catalog_id, tag=tag, origin=origin
                        )
                    )
            await session.flush()
            logger.info(
                "skill_catalog_added",
                owner=owner_id,
                catalog_id=catalog_id,
                status="imported",
                created=True,
                tags=sum(len(v) for v in skill.tags.values()),
            )
            return _entry(row)

    # ---- read -----------------------------------------------------------------------------------

    async def get(self, owner_id: str, catalog_id: str) -> CatalogEntry:
        async with self._sessions() as session:
            row = await session.get(SkillCatalogRow, (owner_id, catalog_id))
            if row is None:
                raise CatalogError("catalog entry not found")
            return _entry(row)

    async def by_revision(self, owner_id: str, revision_id: str) -> CatalogEntry | None:
        """The catalog entry that produced an installed revision, or None for any other skill."""
        async with self._sessions() as session:
            row = await session.scalar(
                select(SkillCatalogRow).where(
                    SkillCatalogRow.owner_id == owner_id,
                    SkillCatalogRow.installed_revision_id == revision_id,
                )
            )
            return None if row is None else _entry(row)

    async def tags_for(self, owner_id: str, catalog_id: str) -> list[tuple[str, str]]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(SkillCatalogTagRow)
                .where(
                    SkillCatalogTagRow.owner_id == owner_id,
                    SkillCatalogTagRow.catalog_id == catalog_id,
                )
                .order_by(SkillCatalogTagRow.tag, SkillCatalogTagRow.origin)
            )
            return [(r.tag, r.origin) for r in rows]

    async def _search(self, owner_id: str, q: str | None) -> _Search | None:
        """Understand a text query: its words, and whether some skill holds every one of them.

        The mode is decided over the owner's whole catalog, not over the other filters, so the list
        and the facet counts always agree on how the same query was read.
        """
        if not q or not q.strip():
            return None
        terms = tuple(terms_of(q))
        if not terms:
            return _Search((), "none")  # only wildcards or symbols: matches nothing, as before
        everyone = _Search(terms, "all")
        async with self._sessions() as session:
            found = await session.scalar(
                select(SkillCatalogRow.catalog_id)
                .where(SkillCatalogRow.owner_id == owner_id, _text_condition(everyone))
                .limit(1)
            )
        return everyone if found is not None else _Search(terms, "any")

    async def _summaries(
        self, session: AsyncSession, owner_id: str, rows: list[Any]
    ) -> list[CatalogSummary]:
        """List-sized summaries (never the skill text) for already-selected rows, in their order."""
        source_repos = dict(
            (
                await session.execute(
                    select(SkillSourceRow.id, SkillSourceRow.repo).where(
                        SkillSourceRow.owner_id == owner_id,
                        SkillSourceRow.id.in_({r.source_id for r in rows if r.source_id} or {""}),
                    )
                )
            ).all()
        )
        tag_rows = (
            await session.execute(
                select(SkillCatalogTagRow.catalog_id, SkillCatalogTagRow.tag).where(
                    SkillCatalogTagRow.owner_id == owner_id,
                    SkillCatalogTagRow.catalog_id.in_([r.catalog_id for r in rows] or [""]),
                )
            )
        ).all()
        by_entry: dict[str, set[str]] = {}
        for catalog_id, tag_name in tag_rows:
            by_entry.setdefault(catalog_id, set()).add(tag_name)
        items: list[CatalogSummary] = []
        for r in rows:
            needs = json.loads(r.needs_json)
            items.append(
                CatalogSummary(
                    catalog_id=r.catalog_id,
                    display_name=r.display_name,
                    description=r.description,
                    repo=r.repo,
                    path=r.path,
                    status=r.status,
                    provenance_quality=r.provenance_quality,
                    declared_author=r.declared_author,
                    declared_license=r.declared_license,
                    license_warning=r.license_warning,
                    needs_mcp=tuple(needs.get("mcp_servers", ())),
                    needs_tools=tuple(needs.get("tools", ())),
                    tags=tuple(sorted(by_entry.get(r.catalog_id, ()))),
                    source_id=r.source_id,
                    source_repo=source_repos.get(r.source_id) if r.source_id else None,
                )
            )
        return items

    async def list_by_ids(
        self,
        owner_id: str,
        catalog_ids: list[str],
        *,
        limit: int = 25,
        offset: int = 0,
        tag: str | None = None,
        collection: str | None = None,
        status: str | None = None,
        source_id: str | None = None,
    ) -> CatalogPage:
        """The entries among ``catalog_ids`` that pass the other filters, in the order given.

        Used by meaning-based search: the vector index chooses WHICH entries are close, and every
        other filter still applies, so a semantic search can never reveal an entry the plain list
        would hide. ``total`` counts the matches before paging.
        """
        if not 1 <= limit <= MAX_PAGE:
            raise CatalogError(f"limit must be between 1 and {MAX_PAGE}")
        if offset < 0:
            raise CatalogError("offset must not be negative")
        position = {cid: n for n, cid in enumerate(catalog_ids)}
        conditions = _conditions(
            owner_id, status=status, source_id=source_id, tag=tag, collection=collection
        )
        conditions.append(SkillCatalogRow.catalog_id.in_(list(position) or [""]))
        async with self._sessions() as session:
            rows = list(await session.scalars(select(SkillCatalogRow).where(*conditions)))
            rows.sort(key=lambda r: position[r.catalog_id])
            window = rows[offset : offset + limit]
            items = await self._summaries(session, owner_id, window)
        return CatalogPage(tuple(items), len(rows), limit, offset)

    async def list(
        self,
        owner_id: str,
        *,
        limit: int = 25,
        offset: int = 0,
        tag: str | None = None,
        collection: str | None = None,
        status: str | None = None,
        q: str | None = None,
        source_id: str | None = None,
        sort: str = "name",
    ) -> CatalogPage:
        order = _ordering(sort)
        if not 1 <= limit <= MAX_PAGE:
            raise CatalogError(f"limit must be between 1 and {MAX_PAGE}")
        if offset < 0:
            raise CatalogError("offset must not be negative")
        search = await self._search(owner_id, q)
        if sort == "relevance" and search is not None and search.terms:
            order = (_relevance(search).desc(), *order)
        conditions = _conditions(
            owner_id,
            status=status,
            source_id=source_id,
            search=search,
            tag=tag,
            collection=collection,
        )
        async with self._sessions() as session:
            total = await session.scalar(
                select(func.count()).select_from(SkillCatalogRow).where(*conditions)
            )
            rows = list(
                await session.scalars(
                    select(SkillCatalogRow)
                    .outerjoin(
                        SkillSourceRow,
                        and_(
                            SkillSourceRow.owner_id == SkillCatalogRow.owner_id,
                            SkillSourceRow.id == SkillCatalogRow.source_id,
                        ),
                    )
                    .where(*conditions)
                    .order_by(*order)
                    .limit(limit)
                    .offset(offset)
                )
            )
            items = await self._summaries(session, owner_id, rows)
        return CatalogPage(
            tuple(items),
            int(total or 0),
            limit,
            offset,
            terms=search.terms if search else (),
            match=search.match if search else "",
        )

    async def facets(
        self,
        owner_id: str,
        *,
        status: str | None = None,
        source_id: str | None = None,
        q: str | None = None,
        tag: str | None = None,
        collection: str | None = None,
    ) -> CatalogFacets:
        """How many skills sit in each status and each source, for the filter chips.

        Standard faceting: each facet is counted with every OTHER filter applied but not its own,
        so choosing a status never makes the other status chips read 0.
        """
        base = {"search": await self._search(owner_id, q), "tag": tag, "collection": collection}
        status_where = _conditions(owner_id, source_id=source_id, **base)
        source_where = _conditions(owner_id, status=status, **base)
        total_where = _conditions(owner_id, status=status, source_id=source_id, **base)
        async with self._sessions() as session:
            status_rows = (
                await session.execute(
                    select(SkillCatalogRow.status, func.count())
                    .where(*status_where)
                    .group_by(SkillCatalogRow.status)
                )
            ).all()
            source_rows = (
                await session.execute(
                    select(SkillCatalogRow.source_id, func.count())
                    .where(*source_where)
                    .group_by(SkillCatalogRow.source_id)
                )
            ).all()
            registered = (
                await session.execute(
                    select(SkillSourceRow.id, SkillSourceRow.repo, SkillSourceRow.ref).where(
                        SkillSourceRow.owner_id == owner_id
                    )
                )
            ).all()
            total = await session.scalar(
                select(func.count()).select_from(SkillCatalogRow).where(*total_where)
            )
        counts = {sid: int(n) for sid, n in source_rows}
        order = {name: i for i, name in enumerate(_STATUS_NAMES)}
        statuses = tuple(
            FacetValue(value, int(n))
            for value, n in sorted(status_rows, key=lambda r: order.get(r[0], 99))
        )
        sources = tuple(
            SourceFacet(sid, repo, ref, counts.get(sid, 0))
            for sid, repo, ref in sorted(registered, key=lambda r: (r[1].lower(), r[2]))
        )
        return CatalogFacets(
            total=int(total or 0),
            status=statuses,
            sources=sources,
            no_source=counts.get(None, 0),
        )

    async def tag_counts(self, owner_id: str, *, limit: int = 100) -> list[tuple[str, int]]:
        async with self._sessions() as session:
            rows = (
                await session.execute(
                    select(
                        SkillCatalogTagRow.tag,
                        func.count(func.distinct(SkillCatalogTagRow.catalog_id)),
                    )
                    .where(SkillCatalogTagRow.owner_id == owner_id)
                    .group_by(SkillCatalogTagRow.tag)
                    .order_by(
                        func.count(func.distinct(SkillCatalogTagRow.catalog_id)).desc(),
                        SkillCatalogTagRow.tag,
                    )
                    .limit(limit)
                )
            ).all()
        return [(tag, int(count)) for tag, count in rows]

    # ---- scans ----------------------------------------------------------------------------------

    async def record_scan(self, owner_id: str, catalog_id: str, report: ScanReport) -> StoredScan:
        findings = json.dumps(
            [
                {
                    "kind": f.kind,
                    "severity": f.severity.value,
                    "file": f.file,
                    "line": f.line,
                    "excerpt": f.excerpt,
                    "documentation": f.documentation,
                }
                for f in report.findings
            ]
        )
        async with self._sessions() as session, session.begin():
            row = await session.get(SkillCatalogRow, (owner_id, catalog_id))
            if row is None:
                raise CatalogError("catalog entry not found")
            scan = SkillScanRow(
                id=str(uuid.uuid4()),
                owner_id=owner_id,
                catalog_id=catalog_id,
                content_hash=report.content_hash,
                scanner_version=report.scanner_version,
                verdict=report.verdict.value,
                findings_json=findings,
                truncated=report.truncated,
                created_at=_now(),
            )
            session.add(scan)
            if row.status == "blocked" or row.status == "installed":
                new_status = (
                    row.status
                )  # dangerous is final; an installed skill is not demoted here
            else:
                new_status = _STATUS_BY_VERDICT[report.verdict]
            row.status = new_status
            row.updated_at = _now()
            await session.flush()
            level = logger.warning if report.verdict is Verdict.DANGEROUS else logger.info
            level(
                "skill_catalog_scanned",
                owner=owner_id,
                catalog_id=catalog_id,
                verdict=report.verdict.value,
                status=new_status,
                findings=len(report.findings),
            )
            return _scan(scan)

    async def scans(self, owner_id: str, catalog_id: str) -> list[StoredScan]:
        async with self._sessions() as session:
            rows = await session.scalars(
                select(SkillScanRow)
                .where(SkillScanRow.owner_id == owner_id, SkillScanRow.catalog_id == catalog_id)
                .order_by(SkillScanRow.created_at.desc(), SkillScanRow.id)
            )
            return [_scan(r) for r in rows]

    async def accept_warning(
        self, owner_id: str, catalog_id: str, scan_id: str, *, admin_id: str, reason: str
    ) -> StoredScan:
        reason = (reason or "").strip()
        if not reason or len(reason) > MAX_REASON:
            raise CatalogError("an acceptance needs a reason of at most 1000 characters")
        async with self._sessions() as session, session.begin():
            scan = await session.scalar(
                select(SkillScanRow).where(
                    SkillScanRow.id == scan_id,
                    SkillScanRow.owner_id == owner_id,
                    SkillScanRow.catalog_id == catalog_id,
                )
            )
            if scan is None:
                raise CatalogError("scan not found")
            if scan.verdict == Verdict.DANGEROUS.value:
                raise CatalogError("a dangerous verdict is final and cannot be accepted")
            scan.accepted_by = admin_id
            scan.accepted_reason = reason
            scan.accepted_at = _now()
            await session.flush()
            logger.info(
                "skill_catalog_warning_accepted",
                owner=owner_id,
                catalog_id=catalog_id,
                admin=admin_id,
            )
            return _scan(scan)

    # ---- promote --------------------------------------------------------------------------------

    def _refuse(
        self, owner_id: str, catalog_id: str, admin_id: str, code: str, message: str
    ) -> None:
        logger.warning(
            "skill_catalog_promotion_refused",
            owner=owner_id,
            catalog_id=catalog_id,
            admin=admin_id,
            code=code,
        )
        raise NotPromotableError(message, code)

    async def promote(
        self, owner_id: str, catalog_id: str, *, admin_id: str, reason: str
    ) -> CatalogEntry:
        reason = (reason or "").strip()
        if not reason or len(reason) > MAX_REASON:
            raise CatalogError("a promotion needs a reason of at most 1000 characters")
        entry = await self.get(owner_id, catalog_id)
        if entry.status == "installed" and entry.installed_revision_id:
            return entry
        if entry.status == "blocked":
            self._refuse(
                owner_id, catalog_id, admin_id, "blocked", "a dangerous skill cannot be promoted"
            )
        scans = await self.scans(owner_id, catalog_id)
        latest = scans[0] if scans else None
        if latest is None:
            self._refuse(
                owner_id, catalog_id, admin_id, "not_scanned", "scan the skill before promoting it"
            )
        if latest.verdict == Verdict.WARN.value and not latest.accepted_by:
            self._refuse(
                owner_id, catalog_id, admin_id, "warning_not_accepted", "accept the warning first"
            )
        try:
            parsed = parse_skill_markdown(entry.skill_md.encode("utf-8"))
        except SkillParseError as exc:  # cannot happen for an imported skill; fail closed anyway
            self._refuse(owner_id, catalog_id, admin_id, "unparsable", str(exc))
        # A skill's NAME identifies its package, so a second entry with the same name would silently
        # become "revision 2" of an unrelated skill (213 names cover 477 skills in agent-god-mode).
        # Refuse it and say so.
        async with self._sessions() as session:
            owner_of_name = await session.scalar(
                select(SkillCatalogRow.catalog_id).where(
                    SkillCatalogRow.owner_id == owner_id,
                    SkillCatalogRow.display_name == parsed.name,
                    SkillCatalogRow.status == "installed",
                    SkillCatalogRow.catalog_id != catalog_id,
                )
            )
        if owner_of_name is not None:
            self._refuse(
                owner_id,
                catalog_id,
                admin_id,
                "name_taken",
                f"a skill named '{parsed.name}' is already installed from a different source entry",
            )
        try:
            installed = await self._skills.install(
                owner_id=owner_id,
                parsed=parsed,
                source_url=entry.source_url,
                source_revision=entry.commit_sha,
                trust_state="allowlisted",
                review_state="approved",
                reference_contents=entry.references or None,
            )
        except SkillConflictError:
            self._refuse(
                owner_id,
                catalog_id,
                admin_id,
                "conflict",
                f"'{parsed.name}' conflicts with an installed skill",
            )
        async with self._sessions() as session, session.begin():
            row = await session.get(SkillCatalogRow, (owner_id, catalog_id))
            if row is None:  # pragma: no cover - the row was just read
                raise CatalogError("catalog entry not found")
            extra = json.loads(row.extra_fields_json)
            extra["__promotion__"] = {"by": admin_id, "reason": reason, "at": _now().isoformat()}
            row.extra_fields_json = json.dumps(extra, sort_keys=True)
            row.status = "installed"
            row.installed_revision_id = installed.revision_id
            row.updated_at = _now()
            await session.flush()
            logger.info(
                "skill_catalog_promoted",
                owner=owner_id,
                catalog_id=catalog_id,
                admin=admin_id,
                trust_state="allowlisted",
                revision_id=installed.revision_id,
            )
            return _entry(row)
