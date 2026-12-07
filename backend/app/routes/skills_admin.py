# ruff: noqa: B008
"""Skills management API: catalog, detail, requirements, scan, accept and promote (admins only).

Tests: ``tests/unit/skills_mgmt/test_catalog_api.py``. Skill text becomes prompt text, so who may
decide what gets installed is a security decision: every route requires an administrator and
everything is scoped to the caller's own catalog. The list never carries a skill body; every state
change is audited without skill text; ``dangerous`` is final and a warning needs a named person and
a reason.
"""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.security.auth import get_current_user, require_admin
from app.security.dependencies import enforce_rate_limit
from app.skills._log import logger as _logger
from app.skills.catalog_repository import (
    CatalogError,
    CatalogRepository,
    NotPromotableError,
)
from app.skills.catalog_vectors import MAX_BATCH, CatalogVectorIndex
from app.skills.default_sources import DEFAULT_SOURCES, find_suggestion
from app.skills.facts import DEFAULT_NATIVE_TOOLS, build_project_facts
from app.skills.importer.scanner import scan_bundle
from app.skills.parser import parse_skill_markdown
from app.skills.readiness import evaluate_requirements
from app.skills.sources_repository import SourceError, SourcesRepository
from app.skills.sync import SyncBusyError, SyncService
from app.skills.trial import MAX_PROMPT_CHARS, SCOPE, TrialModelError, run_trial

logger = _logger
router = APIRouter(
    prefix="/api/skills-admin",
    tags=["skills-admin"],
    dependencies=[Depends(require_admin)],
)

ProjectId = Annotated[
    str, Field(min_length=1, max_length=255, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,254}$")
]
Status = Literal["imported", "needs_review", "blocked", "verified", "installed"]
SortName = Literal[
    "name", "-name", "source", "-source", "status", "-status", "imported", "-imported", "relevance"
]


class Reason(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    reason: str = Field(min_length=1, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a reason must not be blank")
        return value.strip()


def _catalog(request: Request) -> CatalogRepository:
    return cast(CatalogRepository, request.app.state.skill_catalog)


def _vectors(request: Request) -> CatalogVectorIndex:
    return cast(CatalogVectorIndex, request.app.state.catalog_vectors)


async def _limit(request: Request, user: dict[str, Any], action: str) -> None:
    await enforce_rate_limit(request, user, f"skills_{action}")


async def _audit(
    request: Request, user: dict[str, Any], action: str, catalog_id: str, result: str
) -> None:
    """Who did what to which entry. Never skill text, never a reason."""
    await request.app.state.audit_logger.log(
        agent_id=str(user.get("username") or user["user_id"]),
        action=action,
        resource=catalog_id,
        parameters={},
        result=result,
        security_level="info" if result == "success" else "warning",
    )


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Catalog entry not found")


def _summary(item: Any) -> dict[str, Any]:
    return {
        "catalog_id": item.catalog_id,
        "display_name": item.display_name,
        "description": item.description,
        "repo": item.repo,
        "path": item.path,
        "status": item.status,
        "provenance_quality": item.provenance_quality,
        "declared_author": item.declared_author,
        "declared_license": item.declared_license,
        "license_warning": item.license_warning,
        "needs_mcp": list(item.needs_mcp),
        "needs_tools": list(item.needs_tools),
        "tags": list(item.tags),
        "source_id": item.source_id,
        "source_repo": item.source_repo,
    }


def _scan_view(scan: Any) -> dict[str, Any]:
    return {
        "id": scan.id,
        "verdict": scan.verdict,
        "scanner_version": scan.scanner_version,
        "content_hash": scan.content_hash,
        "truncated": scan.truncated,
        "findings": json.loads(scan.findings_json),
        "accepted_by": scan.accepted_by,
        "accepted_reason": scan.accepted_reason,
        "created_at": scan.created_at.isoformat(),
    }


@router.get("/catalog")
async def list_catalog(
    request: Request,
    limit: int = Query(default=25, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    tag: str | None = Query(default=None, min_length=1, max_length=64),
    collection: str | None = Query(default=None, min_length=1, max_length=64),
    status: Status | None = None,
    q: str | None = Query(default=None, max_length=500),
    source_id: str | None = Query(default=None, min_length=1, max_length=64),
    sort: SortName = "name",
    mode: Literal["words", "semantic"] = "words",
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    await _limit(request, user, "read")
    owner = user["user_id"]
    semantic = mode == "semantic" and bool(q and q.strip())
    fallback: str | None = None
    similarity: dict[str, float] = {}
    if semantic:
        index = _vectors(request)
        if not index.usable:
            fallback = "no_real_provider"
        else:
            ranked = await index.rank(owner, q or "")
            if ranked:
                similarity = {m.catalog_id: m.similarity for m in ranked}
            else:
                fallback = (
                    "not_indexed" if await index.indexed_count(owner) == 0 else "no_close_match"
                )
    if similarity:
        # Meaning decides the order; the other filters still apply. The ranked ids are fetched
        # in one query and the page is cut from that order.
        page = await _catalog(request).list_by_ids(
            owner,
            list(similarity),
            limit=limit,
            offset=offset,
            tag=tag,
            collection=collection,
            status=status,
            source_id=source_id,
        )
        items = sorted(page.items, key=lambda i: -similarity.get(i.catalog_id, 0.0))
        mode_used = "semantic"
    else:
        page = await _catalog(request).list(
            owner,
            limit=limit,
            offset=offset,
            tag=tag,
            collection=collection,
            status=status,
            q=q,
            source_id=source_id,
            sort=sort,
        )
        items = list(page.items)
        mode_used = "words"
    logger.info(
        "skill_catalog_listed",
        owner=owner,
        total=page.total,
        returned=len(items),
        mode=mode_used,
        fallback=fallback,
    )
    rows = []
    for i in items:
        row = _summary(i)
        if mode_used == "semantic":
            row["similarity"] = round(similarity.get(i.catalog_id, 0.0), 4)
        rows.append(row)
    return {
        "items": rows,
        "total": page.total,
        "limit": page.limit,
        "offset": page.offset,
        "terms": list(page.terms),
        "match": page.match,
        "mode": mode_used,
        "fallback_reason": fallback,
    }


class IndexBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    limit: int = Field(default=100, ge=1, le=MAX_BATCH)


@router.get("/catalog/index")
async def catalog_index_status(
    request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    """What indexing the catalog for meaning-based search would cost. Calls no provider."""
    await _limit(request, user, "read")
    estimate = await _vectors(request).estimate(user["user_id"])
    return {
        "total": estimate.total,
        "indexed": estimate.indexed,
        "pending": estimate.pending,
        "characters": estimate.characters,
        "approx_tokens": estimate.approx_tokens,
        "model": estimate.model,
        "usable": estimate.usable,
    }


@router.post("/catalog/index")
async def catalog_index_batch(
    body: IndexBatch, request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, int]:
    """Embed at most ``limit`` entries that need a vector. Spends provider budget."""
    await _limit(request, user, "write")
    index = _vectors(request)
    if not index.usable:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "no_real_provider",
                "message": (
                    "Meaning-based search needs a real embedding provider; this stack uses a mock."
                ),
            },
        )
    report = await index.index_batch(user["user_id"], limit=body.limit)
    await _audit(request, user, "skill_catalog_index", f"{report.embedded}_entries", "success")
    return {"embedded": report.embedded, "failed": report.failed, "remaining": report.remaining}


@router.get("/facets")
async def catalog_facets(
    request: Request,
    tag: str | None = Query(default=None, min_length=1, max_length=64),
    collection: str | None = Query(default=None, min_length=1, max_length=64),
    status: Status | None = None,
    q: str | None = Query(default=None, max_length=500),
    source_id: str | None = Query(default=None, min_length=1, max_length=64),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Counts per status and per source for the filter chips. Never carries skill text."""
    await _limit(request, user, "read")
    try:
        facets = await _catalog(request).facets(
            user["user_id"],
            status=status,
            source_id=source_id,
            q=q,
            tag=tag,
            collection=collection,
        )
    except CatalogError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {
        "total": facets.total,
        "status": [{"value": f.value, "count": f.count} for f in facets.status],
        "sources": [
            {"id": f.id, "repo": f.repo, "ref": f.ref, "count": f.count} for f in facets.sources
        ],
        "no_source": facets.no_source,
    }


@router.get("/tags")
async def list_tags(
    request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    await _limit(request, user, "read")
    counts = await _catalog(request).tag_counts(user["user_id"])
    return {"items": [{"tag": tag, "count": count} for tag, count in counts]}


@router.get("/catalog/{catalog_id}")
async def get_entry(
    catalog_id: str, request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    await _limit(request, user, "read")
    repo = _catalog(request)
    try:
        entry = await repo.get(user["user_id"], catalog_id)
    except CatalogError:
        raise _not_found() from None
    scans = await repo.scans(user["user_id"], catalog_id)
    tags = await repo.tags_for(user["user_id"], catalog_id)
    return {
        "catalog_id": entry.catalog_id,
        "display_name": entry.display_name,
        "description": entry.description,
        "status": entry.status,
        "skill_md": entry.skill_md,
        "references": entry.references,
        "extra_fields": entry.extra_fields,
        "needs": entry.needs,
        "attachments_skipped": entry.attachments,
        "tags": [{"tag": tag, "origin": origin} for tag, origin in tags],
        "provenance": {
            "repo": entry.repo,
            "commit": entry.commit_sha,
            "path": entry.path,
            "file_sha256": entry.file_sha256,
            "url": entry.source_url,
            "declared_author": entry.declared_author,
            "declared_license": entry.declared_license,
            "license_warning": entry.license_warning,
            "quality": entry.provenance_quality,
        },
        "installed_revision_id": entry.installed_revision_id,
        "promoted_by": entry.promoted_by,
        "promotion_reason": entry.promotion_reason,
        "scans": [_scan_view(s) for s in scans],
    }


@router.post("/catalog/{catalog_id}/scan")
async def scan_entry(
    catalog_id: str, request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    await _limit(request, user, "write")
    repo = _catalog(request)
    try:
        entry = await repo.get(user["user_id"], catalog_id)
    except CatalogError:
        raise _not_found() from None
    report = scan_bundle(
        skill_md=entry.skill_md, references=entry.references, skill_name=entry.display_name
    )
    stored = await repo.record_scan(user["user_id"], catalog_id, report)
    current = await repo.get(user["user_id"], catalog_id)
    await _audit(request, user, "skill_catalog_scan", catalog_id, "success")
    view = _scan_view(stored)
    return {**view, "status": current.status}


@router.post("/catalog/{catalog_id}/accept-warning")
async def accept_warning(
    catalog_id: str,
    body: Reason,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    await _limit(request, user, "write")
    repo = _catalog(request)
    try:
        await repo.get(user["user_id"], catalog_id)
    except CatalogError:
        raise _not_found() from None
    scans = await repo.scans(user["user_id"], catalog_id)
    if not scans:
        raise HTTPException(
            status_code=409, detail={"code": "not_scanned", "message": "scan first"}
        )
    try:
        accepted = await repo.accept_warning(
            user["user_id"],
            catalog_id,
            scans[0].id,
            admin_id=str(user.get("username") or user["user_id"]),
            reason=body.reason,
        )
    except CatalogError as exc:
        await _audit(request, user, "skill_catalog_accept_warning", catalog_id, "refused")
        raise HTTPException(
            status_code=409, detail={"code": "not_acceptable", "message": str(exc)}
        ) from None
    await _audit(request, user, "skill_catalog_accept_warning", catalog_id, "success")
    return _scan_view(accepted)


@router.post("/catalog/{catalog_id}/promote")
async def promote_entry(
    catalog_id: str,
    body: Reason,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    await _limit(request, user, "write")
    repo = _catalog(request)
    try:
        entry = await repo.promote(
            user["user_id"],
            catalog_id,
            admin_id=str(user.get("username") or user["user_id"]),
            reason=body.reason,
        )
    except NotPromotableError as exc:
        await _audit(request, user, "skill_catalog_promote", catalog_id, "refused")
        raise HTTPException(
            status_code=409, detail={"code": exc.code, "message": str(exc)}
        ) from None
    except CatalogError:
        raise _not_found() from None
    await _audit(request, user, "skill_catalog_promote", catalog_id, "success")
    return {
        "catalog_id": entry.catalog_id,
        "status": entry.status,
        "installed_revision_id": entry.installed_revision_id,
        "promoted_by": entry.promoted_by,
        "promotion_reason": entry.promotion_reason,
    }


# ---- skill playground: try a skill before enabling it --------------------------------------------


class TrialBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    prompt: str = Field(min_length=1, max_length=MAX_PROMPT_CHARS)

    @field_validator("prompt")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a prompt must not be blank")
        return value


def _trial_refusal(status: str, latest: Any) -> tuple[str, str] | None:
    """Why this entry may not be tried, or None. Mirrors the promotion rules."""
    if status == "blocked":
        return "blocked", "a dangerous skill cannot be tried"
    if latest is None:
        return "not_scanned", "scan the skill before trying it"
    if latest.verdict == "warn" and not latest.accepted_by:
        return "warning_not_accepted", "accept the warning first"
    return None


@router.post("/catalog/{catalog_id}/trial")
async def trial_entry(
    catalog_id: str,
    body: TrialBody,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Run one prompt twice (with the skill, without it) on the same model. Persists nothing."""
    await _limit(request, user, "write")
    repo = _catalog(request)
    try:
        entry = await repo.get(user["user_id"], catalog_id)
    except CatalogError:
        raise _not_found() from None
    scans = await repo.scans(user["user_id"], catalog_id)
    refusal = _trial_refusal(entry.status, scans[0] if scans else None)
    if refusal is not None:
        await _audit(request, user, "skill_trial", catalog_id, "refused")
        raise HTTPException(status_code=409, detail={"code": refusal[0], "message": refusal[1]})
    parsed = parse_skill_markdown(entry.skill_md.encode("utf-8"))
    try:
        result = await run_trial(
            request.app.state.model_provider,
            prompt=body.prompt,
            instructions=parsed.instructions,
        )
    except TrialModelError:
        await _audit(request, user, "skill_trial", catalog_id, "failure")
        raise HTTPException(
            status_code=502,
            detail={"code": "model_unavailable", "message": "the model did not answer"},
        ) from None
    await _audit(request, user, "skill_trial", catalog_id, "success")
    logger.info(
        "skill_trial",
        owner=user["user_id"],
        catalog_id=catalog_id,
        content_hash=parsed.content_hash,
        prompt_chars=len(body.prompt),
    )

    def side(item: Any) -> dict[str, Any]:
        return {
            "output": item.output,
            "input_tokens": item.input_tokens,
            "output_tokens": item.output_tokens,
            "elapsed_ms": item.elapsed_ms,
        }

    return {
        "skill": {
            "catalog_id": entry.catalog_id,
            "name": parsed.name,
            "status": entry.status,
            "content_hash": parsed.content_hash,
            "instruction_bytes": len(parsed.instructions.encode("utf-8")),
        },
        "with_skill": side(result.with_skill),
        "without_skill": side(result.without_skill),
        "scope": SCOPE,
        "persisted": False,
    }


# ---- registered GitHub sources -------------------------------------------------------------------


class SourceCreate(BaseModel):
    """A repository and a ref, nothing else: the host is never a parameter."""

    model_config = ConfigDict(extra="forbid", strict=True)
    repo: str = Field(min_length=1, max_length=201)
    ref: str = Field(default="main", min_length=1, max_length=200)


class NoBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def _sources(request: Request) -> SourcesRepository:
    return cast(SourcesRepository, request.app.state.skill_sources)


def _sync(request: Request) -> SyncService:
    return cast(SyncService, request.app.state.skill_sync)


def _source_view(s: Any) -> dict[str, Any]:
    return {
        "id": s.id,
        "host": s.host,
        "repo": s.repo,
        "ref": s.ref,
        "url": f"https://{s.host}/{s.repo}",
        "created_by": s.created_by,
        "created_at": s.created_at.isoformat(),
        "last_status": s.last_status,
        "last_commit": s.last_commit,
        "last_synced_at": s.last_synced_at.isoformat() if s.last_synced_at else None,
        "last_error_code": s.last_error_code,
        "total_files": s.total_files,
        "importable": s.importable,
        "skipped": s.skipped,
        "entries": s.entries,
        "installed": s.installed,
    }


def _source_error(exc: SourceError) -> HTTPException:
    message = str(exc)
    if "not found" in message:
        return HTTPException(status_code=404, detail="Source not found")
    if "at most" in message or "already registered" in message:
        return HTTPException(status_code=409, detail={"code": "source_limit", "message": message})
    return HTTPException(status_code=422, detail={"code": "invalid_source", "message": message})


@router.get("/sources")
async def list_sources(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    await _limit(request, user, "read")
    page = await _sources(request).list(user["user_id"], limit=limit, offset=offset)
    return {
        "items": [_source_view(s) for s in page.items],
        "total": page.total,
        "limit": page.limit,
        "offset": page.offset,
    }


@router.post("/sources")
async def add_source(
    body: SourceCreate,
    request: Request,
    response: Response,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    await _limit(request, user, "write")
    who = str(user.get("username") or user["user_id"])
    repo = _sources(request)
    before = await repo.list(user["user_id"], limit=500)
    existed = any(s.repo == body.repo and s.ref == body.ref for s in before.items)
    try:
        source = await repo.add(user["user_id"], repo=body.repo, ref=body.ref, created_by=who)
    except SourceError as exc:
        raise _source_error(exc) from None
    response.status_code = 200 if existed else 201
    if not existed:
        await _audit(request, user, "skill_source_add", source.id, "success")
    return _source_view(source)


class SuggestedAdd(BaseModel):
    """Add one suggestion by name, or every missing one when no repository is given."""

    model_config = ConfigDict(extra="forbid", strict=True)
    repo: str | None = Field(default=None, min_length=1, max_length=201)


async def _registered_keys(request: Request, owner_id: str) -> set[tuple[str, str]]:
    page = await _sources(request).list(owner_id, limit=500)
    return {(s.repo.lower(), s.ref) for s in page.items}


@router.get("/suggested-sources")
async def suggested_sources(
    request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    """The curated list, marked with which entries are already registered. No network."""
    await _limit(request, user, "read")
    have = await _registered_keys(request, user["user_id"])
    items = [
        {
            "repo": item.repo,
            "ref": item.ref,
            "why": item.why,
            "registered": (item.repo.lower(), item.ref) in have,
        }
        for item in DEFAULT_SOURCES
    ]
    registered = sum(1 for i in items if i["registered"])
    return {"items": items, "registered": registered, "missing": len(items) - registered}


@router.post("/suggested-sources/add")
async def add_suggested_sources(
    body: SuggestedAdd,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, int]:
    """Register suggestions. Downloads, scans and installs nothing; it records where to look."""
    await _limit(request, user, "write")
    if body.repo is not None:
        chosen = find_suggestion(body.repo)
        if chosen is None:
            raise HTTPException(
                status_code=422, detail="that repository is not in the suggested list"
            )
        wanted = [chosen]
    else:
        wanted = list(DEFAULT_SOURCES)
    owner = user["user_id"]
    who = str(user.get("username") or owner)
    have = await _registered_keys(request, owner)
    added = already = failed = 0
    for item in wanted:
        if (item.repo.lower(), item.ref) in have:
            already += 1
            continue
        try:
            await _sources(request).add(owner, repo=item.repo, ref=item.ref, created_by=who)
        except SourceError:
            failed += 1
            continue
        added += 1
    logger.info(
        "skill_suggested_sources_added", owner=owner, added=added, already=already, failed=failed
    )
    if added:
        await _audit(request, user, "skill_source_add_suggested", f"{added}_sources", "success")
    return {"added": added, "already_registered": already, "failed": failed}


@router.get("/sources/{source_id}")
async def get_source(
    source_id: str, request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    await _limit(request, user, "read")
    try:
        return _source_view(await _sources(request).get(user["user_id"], source_id))
    except SourceError as exc:
        raise _source_error(exc) from None


@router.post("/sources/{source_id}/sync")
async def sync_source(
    source_id: str,
    body: NoBody,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Fetch the source's commit and add what it holds as 'imported'. Never scans or installs."""
    await _limit(request, user, "write")
    try:
        result = await _sync(request).sync(user["user_id"], source_id)
    except SourceError as exc:
        raise _source_error(exc) from None
    except SyncBusyError:
        raise HTTPException(
            status_code=409,
            detail={"code": "sync_running", "message": "A sync of this source is already running."},
        ) from None
    await _audit(
        request, user, "skill_source_sync", source_id, "success" if result.ok else "failed"
    )
    return {
        "ok": result.ok,
        "source_id": result.source_id,
        "commit": result.commit,
        "total": result.total,
        "created": result.created,
        "already_present": result.already_present,
        "skipped": result.skipped,
        "failed": result.failed,
        "skip_reasons": result.skip_reasons,
        "duplicate_names": result.duplicate_names,
        "error_code": result.error_code,
    }


@router.delete("/sources/{source_id}")
async def delete_source(
    source_id: str, request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    """Remove a source. Every skill it brought is kept (its provenance is its own repo + commit)."""
    await _limit(request, user, "write")
    try:
        removed = await _sources(request).delete(user["user_id"], source_id)
    except SourceError as exc:
        raise _source_error(exc) from None
    await _audit(request, user, "skill_source_delete", source_id, "success")
    return {"id": removed.id, "entries_detached": removed.entries_detached}


@router.get("/catalog/{catalog_id}/requirements")
async def requirements(
    catalog_id: str,
    request: Request,
    project_id: ProjectId,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Readiness of this skill in ONE project, from live facts (never cached)."""
    await _limit(request, user, "read")
    try:
        entry = await _catalog(request).get(user["user_id"], catalog_id)
    except CatalogError:
        raise _not_found() from None
    facts = await build_project_facts(
        owner_id=user["user_id"],
        project_id=project_id,
        preferences=request.app.state.capability_preferences,
        mcp_repository=request.app.state.mcp_repository,
        native_tools=_native_tools(request),
    )
    result = evaluate_requirements(
        mcp_servers=tuple(entry.needs.get("mcp_servers", ())),
        tools=tuple(entry.needs.get("tools", ())),
        facts=facts,
    )
    return {
        "project_id": result.project_id,
        "ready": result.ready,
        "can_enable": result.can_enable,
        "can_trial": result.can_trial,
        "blocking_reason": result.blocking_reason,
        "summary": result.summary,
        "truncated": result.truncated,
        "advisory": result.advisory,
        "needs": [
            {
                "kind": n.kind,
                "label": n.label,
                "state": n.state.value,
                "reason": n.reason,
                "resolves_to": n.resolves_to,
                "fix": n.fix,
            }
            for n in result.needs
        ],
    }


def _native_tools(request: Request) -> frozenset[str]:
    """The native tools that exist. An EMPTY set is a real answer ("none exist"), not "unset"."""
    configured = getattr(request.app.state, "native_tool_ids", None)
    return DEFAULT_NATIVE_TOOLS if configured is None else frozenset(configured)


__all__ = ["parse_skill_markdown", "router"]
