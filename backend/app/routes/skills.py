# ruff: noqa: B008
"""Durable owner/project-scoped skill catalog and governance API."""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.security.auth import get_current_user, require_admin
from app.security.dependencies import enforce_rate_limit
from app.skills._log import logger
from app.skills.builder import ReferenceFile, SkillBuildError, build_skill
from app.skills.bundled import COGENTREX_OWNER_ID
from app.skills.catalog import SkillCatalogProvider
from app.skills.installer import PinnedSkillSource, SkillInstallationService, SkillSourceError
from app.skills.persistence import SkillNotFoundError, SkillRepository
from app.skills.registry import SkillRegistry, create_default_skills
from app.skills.search import SkillSearchService

router = APIRouter(prefix="/api/skills", tags=["skills"])


def get_skill_registry() -> SkillRegistry:
    """Compatibility adapter returning a fresh immutable built-in catalog."""
    return create_default_skills()


ProjectId = Annotated[
    str, Field(min_length=1, max_length=255, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,254}$")
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class CatalogItem(StrictModel):
    id: str
    revision_id: str | None = None
    revision_owner_id: str | None = None
    name: str
    description: str
    kind: str = "skill"
    source: str
    version: str
    trust_state: str
    enabled: bool
    pinned: bool
    risk_classes: list[str]
    source_label: str = "installed"
    availability: str = "installed"
    external_id: str | None = None
    repository: str | None = None
    path: str | None = None
    revision: str | None = None


class SearchRequest(StrictModel):
    query: str = Field(min_length=1, max_length=500)
    project_id: ProjectId | None = None
    limit: int = Field(default=20, ge=1, le=100)


class InstallRequest(StrictModel):
    repository: str = Field(min_length=3, max_length=255)
    revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    path: str = Field(default="SKILL.md", min_length=1, max_length=500)


class ReferenceFileIn(StrictModel):
    path: str = Field(min_length=1, max_length=1024)
    content: str = Field(max_length=65_536)


class SkillCreateRequest(StrictModel):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9][a-z0-9._-]*$")
    description: str = Field(min_length=1, max_length=2000)
    content: str = Field(min_length=1, max_length=262144)
    tags: list[str] = Field(default_factory=list, max_length=64)
    triggers: list[str] = Field(default_factory=list, max_length=32)
    negative_triggers: list[str] = Field(default_factory=list, max_length=32)
    references: list[ReferenceFileIn] = Field(default_factory=list, max_length=32)
    # Unlocks a scan WARNING only. A dangerous verdict can never be unlocked by anything.
    accept_warnings_reason: str | None = Field(default=None, max_length=1000)


class ProjectSearchRequest(StrictModel):
    query: str = Field(min_length=1, max_length=500)
    project_id: ProjectId = "default"
    limit: int = Field(default=8, ge=1, le=25)

    @field_validator("query")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("query must not be blank")
        return value


class BindingRequest(StrictModel):
    revision_id: str = Field(min_length=1, max_length=64)
    revision_owner_id: str | None = Field(default=None, min_length=1, max_length=255)
    enabled: bool = True
    # "Always include" for every request in the project. Separate from `enabled`, which only makes
    # the skill a candidate ranked by relevance. Enabling alone never pins.
    pinned: bool = False


class ReviewRequest(StrictModel):
    owner_id: str = Field(min_length=1, max_length=255)


async def _limit(request: Request, user: dict[str, Any], action: str) -> None:
    await enforce_rate_limit(request, user, f"skills_{action}")


def _repo(request: Request) -> SkillRepository:
    return cast(SkillRepository, request.app.state.skill_repository)


async def _items(
    request: Request, owner_id: str, project_id: str | None = None, query: str = ""
) -> list[CatalogItem]:
    catalogs = [
        *(await _repo(request).list_catalog(owner_id=owner_id, query=query)),
        *(await _repo(request).list_catalog(owner_id=COGENTREX_OWNER_ID, query=query)),
    ]
    # revision id -> pinned, for every revision enabled in this project. "Enabled" (a candidate the
    # selector ranks by relevance) and "pinned" (always included) are separate facts.
    enabled_flags = (
        {}
        if project_id is None
        else await _repo(request).list_enabled_flags(owner_id=owner_id, project_id=project_id)
    )
    result: list[CatalogItem] = []
    for package, revision in catalogs:
        enabled = revision.id in enabled_flags
        result.append(
            CatalogItem(
                id=package.id,
                revision_id=revision.id,
                revision_owner_id=revision.owner_id,
                name=package.name,
                description=revision.description,
                source=revision.source_url,
                version=revision.declared_version,
                trust_state=revision.review_state,
                enabled=enabled,
                pinned=enabled and enabled_flags[revision.id],
                risk_classes=["read"],
            )
        )
    return sorted(result, key=lambda item: (item.name, item.revision_owner_id or ""))


@router.get("", response_model=list[CatalogItem])
@router.get("/catalog", response_model=list[CatalogItem])
async def catalog(
    request: Request,
    project_id: ProjectId | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> list[CatalogItem]:
    await _limit(request, user, "read")
    return await _items(request, user["user_id"], project_id)


@router.post("/search", response_model=list[CatalogItem])
async def search(
    body: SearchRequest, request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> list[CatalogItem]:
    await _limit(request, user, "search")
    installed = await _items(request, user["user_id"], body.project_id, body.query)
    seen_names = {item.name.casefold() for item in installed}
    seen_sources = {item.source for item in installed}
    provider = cast(SkillCatalogProvider, request.app.state.skill_catalog_provider)
    external = await provider.search(body.query, limit=body.limit)
    merged = list(installed)
    for item in external:
        if item.name.casefold() in seen_names or item.source_url in seen_sources:
            continue
        seen_names.add(item.name.casefold())
        seen_sources.add(item.source_url)
        merged.append(
            CatalogItem(
                id=f"external:{item.external_id}",
                name=item.name,
                description=item.description,
                source=item.source_url,
                version=item.revision or "unversioned",
                trust_state="available",
                enabled=False,
                pinned=False,
                risk_classes=[],
                source_label="agent-god-mode",
                availability="available",
                external_id=item.external_id,
                repository=item.repository,
                path=item.path,
                revision=item.revision,
            )
        )
    return merged[: body.limit]


async def _scan_before_create(
    request: Request, user: dict[str, Any], body: SkillCreateRequest, built: Any
) -> None:
    """The same safety scan an imported skill gets. Dangerous is final; a warning needs a reason.

    Runs BEFORE anything is stored, so a refusal never leaves a half-written package.
    """
    from app.skills.importer.scanner import Verdict, scan_bundle

    report = scan_bundle(
        skill_md=built.parsed.raw_content,
        references=built.references,
        skill_name=body.name,
    )
    reason = (body.accept_warnings_reason or "").strip()
    who = str(user.get("username") or user["user_id"])
    findings = [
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
    emit = logger.warning if report.verdict is Verdict.DANGEROUS else logger.info
    emit(
        "skill_create_scanned",
        verdict=report.verdict.value,
        findings=len(report.findings),
        references=len(built.references),
    )

    async def audit(result: str) -> None:
        await request.app.state.audit_logger.log(
            agent_id=who,
            action="skill.create",
            resource=body.name,
            parameters={"verdict": report.verdict.value, "findings": len(report.findings)},
            result=result,
            security_level="info" if result in {"success", "warning_accepted"} else "warning",
        )

    if report.verdict is Verdict.DANGEROUS:
        await audit("refused_dangerous")
        raise HTTPException(
            422,
            detail={
                "code": "skill_blocked",
                "verdict": report.verdict.value,
                "message": "The safety scan found a dangerous pattern. This cannot be overridden.",
                "findings": findings,
            },
        )
    if report.verdict is Verdict.WARN:
        if not reason:
            await audit("refused_warning")
            raise HTTPException(
                409,
                detail={
                    "code": "skill_warning",
                    "verdict": report.verdict.value,
                    "message": (
                        "The safety scan found warnings. Read them, then confirm with a reason."
                    ),
                    "findings": findings,
                },
            )
        await audit("warning_accepted")


@router.post(
    "",
    response_model=CatalogItem,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin)],
)
async def create_skill(
    body: SkillCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> CatalogItem:
    """Create a skill, optionally with reference files. Administrators only.

    The skill is created in the administrator's own scope. Skill text becomes prompt text, so who
    may author it is a security decision: it stays admin-only (a security test pins the 403 for
    everyone else). A skill that carries files is not auto-approved, so a person reviews them
    before they can be loaded.
    """
    await _limit(request, user, "admin")
    try:
        built = build_skill(
            name=body.name,
            description=body.description,
            content=body.content,
            tags=body.tags,
            triggers=body.triggers,
            negative_triggers=body.negative_triggers,
            references=[ReferenceFile(f.path, f.content) for f in body.references],
        )
    except SkillBuildError as exc:
        raise HTTPException(422, detail={"code": "invalid_skill", "message": str(exc)}) from None
    await _scan_before_create(request, user, body, built)
    installed = await _repo(request).install(
        owner_id=user["user_id"],
        parsed=built.parsed,
        source_url="managed",
        source_revision="managed",
        trust_state="verified",
        # A skill that carries files waits for a person to review them; a body-only skill is
        # prompt text the owner wrote for themselves and is usable immediately.
        review_state="pending" if built.references else "approved",
        reference_contents=built.references or None,
    )
    row = await _repo(request).get_revision(
        owner_id=user["user_id"],
        package_id=installed.package_id,
        revision_id=installed.revision_id,
    )
    await request.app.state.audit_logger.log(
        agent_id=str(user.get("username") or user["user_id"]),
        action="skill.create",
        resource=body.name,
        parameters={"references": len(built.references)},
        result="success",
        security_level="info",
    )
    return CatalogItem(
        id=installed.package_id,
        revision_id=row.id,
        revision_owner_id=row.owner_id,
        name=body.name,
        description=row.description,
        source="managed",
        version=row.declared_version,
        trust_state=row.review_state,
        enabled=False,
        pinned=False,
        risk_classes=["read"],
    )


@router.get("/{package_id}/references")
async def list_references(
    package_id: str, request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    """The reference files of the caller's latest revision of a skill (paths and sizes only)."""
    await _limit(request, user, "read")
    found = next(
        (
            (package, revision)
            for package, revision in await _repo(request).list_catalog(owner_id=user["user_id"])
            if package.id == package_id
        ),
        None,
    )
    if found is None:
        raise HTTPException(404, detail={"code": "skill_not_found"})
    _, revision = found
    files = await _repo(request).list_reference_files(
        owner_id=user["user_id"], package_id=package_id, revision_id=revision.id
    )
    return {
        "package_id": package_id,
        "revision_id": revision.id,
        "items": [{"path": f.path, "byte_count": f.byte_count} for f in files],
    }


@router.post("/install-requests", response_model=CatalogItem, status_code=status.HTTP_202_ACCEPTED)
async def install(
    body: InstallRequest, request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> CatalogItem:
    await _limit(request, user, "install")
    try:
        installed = await cast(SkillInstallationService, request.app.state.skill_installer).install(
            owner_id=user["user_id"],
            source=PinnedSkillSource(body.repository, body.revision, body.path),
        )
        row = await _repo(request).get_revision(
            owner_id=user["user_id"],
            package_id=installed.package_id,
            revision_id=installed.revision_id,
        )
    except SkillSourceError as error:
        raise HTTPException(422, detail={"code": str(error)}) from None
    return CatalogItem(
        id=installed.package_id,
        name=next(
            package.name
            for package, _ in await _repo(request).list_catalog(owner_id=user["user_id"])
            if package.id == installed.package_id
        ),
        description=row.description,
        source=row.source_url,
        version=row.declared_version,
        trust_state=row.review_state,
        enabled=False,
        pinned=False,
        risk_classes=["read"],
    )


@router.post(
    "/{package_id}/revisions/{revision_id}/approve",
    response_model=CatalogItem,
    dependencies=[Depends(require_admin)],
)
async def approve(
    package_id: str,
    revision_id: str,
    body: ReviewRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> CatalogItem:
    await _limit(request, user, "admin")
    try:
        row = await _repo(request).set_review_state(
            owner_id=body.owner_id,
            package_id=package_id,
            revision_id=revision_id,
            review_state="approved",
        )
    except SkillNotFoundError:
        raise HTTPException(404, detail={"code": "skill_not_found"}) from None
    package = next(
        p
        for p, r in await _repo(request).list_catalog(owner_id=body.owner_id)
        if p.id == package_id
    )
    return CatalogItem(
        id=package.id,
        name=package.name,
        description=row.description,
        source=row.source_url,
        version=row.declared_version,
        trust_state=row.review_state,
        enabled=False,
        pinned=False,
        risk_classes=["read"],
    )


@router.post(
    "/{package_id}/revisions/{revision_id}/revoke",
    response_model=CatalogItem,
    dependencies=[Depends(require_admin)],
)
async def revoke(
    package_id: str,
    revision_id: str,
    body: ReviewRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> CatalogItem:
    await _limit(request, user, "admin")
    try:
        row = await _repo(request).set_review_state(
            owner_id=body.owner_id,
            package_id=package_id,
            revision_id=revision_id,
            review_state="rejected",
        )
    except SkillNotFoundError:
        raise HTTPException(404, detail={"code": "skill_not_found"}) from None
    package = next(
        p
        for p, r in await _repo(request).list_catalog(owner_id=body.owner_id)
        if p.id == package_id
    )
    return CatalogItem(
        id=package.id,
        name=package.name,
        description=row.description,
        source=row.source_url,
        version=row.declared_version,
        trust_state=row.review_state,
        enabled=False,
        pinned=False,
        risk_classes=["read"],
    )


@router.post("/project-search")
async def project_search(
    body: ProjectSearchRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Skills enabled in a project that match a word or sentence, best first, with the reason.

    Hybrid: lexical triggers and word overlap plus vector similarity. It never returns a skill
    body, never reads another owner's skills, and degrades to lexical-only (``degraded: true``)
    when the embedding provider is down or is a mock.
    """
    await _limit(request, user, "read")
    service = cast(SkillSearchService, request.app.state.skill_search)
    matches = await service.search(
        owner_id=user["user_id"],
        project_id=body.project_id,
        query=body.query,
        limit=body.limit,
    )
    return {
        "project_id": body.project_id,
        "query": body.query,
        "degraded": any(m.degraded for m in matches) or await _degraded(service, matches),
        "items": [
            {
                "capability_id": m.capability_id,
                "revision_id": m.revision_id,
                "package_id": m.package_id,
                "name": m.name,
                "description": m.description,
                "score": m.score,
                "reason": m.reason,
                "similarity": None if m.similarity is None else round(m.similarity, 4),
                "pinned": m.pinned,
                "enabled": m.enabled,
            }
            for m in matches
        ],
    }


async def _degraded(service: SkillSearchService, matches: list[Any]) -> bool:
    """With no results there is no per-item flag; report whether vectors are usable at all."""
    return (not matches) and not service.vectors_usable


async def _require_ready(
    request: Request, owner_id: str, project_id: str, revision_id: str
) -> None:
    """A skill that came through the catalog cannot be ENABLED where its tools do not exist.

    Only skills with a catalog entry are checked: the ten bundled skills declare descriptive
    capability ids that never mapped to tools, and disabling is never blocked.
    """
    from app.skills.facts import DEFAULT_NATIVE_TOOLS, build_project_facts
    from app.skills.readiness import evaluate_requirements

    entry = await request.app.state.skill_catalog.by_revision(owner_id, revision_id)
    if entry is None:
        return
    configured = getattr(request.app.state, "native_tool_ids", None)
    facts = await build_project_facts(
        owner_id=owner_id,
        project_id=project_id,
        preferences=request.app.state.capability_preferences,
        mcp_repository=request.app.state.mcp_repository,
        native_tools=DEFAULT_NATIVE_TOOLS if configured is None else frozenset(configured),
    )
    result = evaluate_requirements(
        mcp_servers=tuple(entry.needs.get("mcp_servers", ())),
        tools=tuple(entry.needs.get("tools", ())),
        facts=facts,
    )
    if not result.can_enable:
        raise HTTPException(
            409,
            detail={
                "code": "skill_not_ready",
                "message": result.blocking_reason or "the skill's requirements are not met",
                "needs": [
                    {"label": n.label, "state": n.state.value, "reason": n.reason}
                    for n in result.needs
                    if n.state.value != "ready"
                ],
            },
        )


@router.put("/projects/{project_id}/{package_id}", response_model=CatalogItem)
async def bind(
    project_id: ProjectId,
    package_id: str,
    body: BindingRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> CatalogItem:
    await _limit(request, user, "write")
    revision_owner_id = body.revision_owner_id or user["user_id"]
    if revision_owner_id not in {user["user_id"], COGENTREX_OWNER_ID}:
        raise HTTPException(403, detail={"code": "skill_owner_forbidden"})
    try:
        revision = await _repo(request).get_revision(
            owner_id=revision_owner_id,
            package_id=package_id,
            revision_id=body.revision_id,
        )
        if revision.review_state != "approved" and body.enabled:
            raise HTTPException(409, detail={"code": "skill_not_approved"})
        if revision_owner_id == COGENTREX_OWNER_ID and revision.trust_state != "verified":
            raise HTTPException(409, detail={"code": "bundled_skill_not_verified"})
        if body.enabled and revision_owner_id != COGENTREX_OWNER_ID:
            await _require_ready(request, user["user_id"], project_id, revision.id)
        await _repo(request).bind(
            owner_id=user["user_id"],
            project_id=project_id,
            package_id=package_id,
            revision_id=body.revision_id,
            revision_owner_id=revision_owner_id,
            enabled=body.enabled,
            # a pin without the skill being enabled would be an invisible, inert row
            pinned=body.pinned and body.enabled,
        )
    except SkillNotFoundError:
        raise HTTPException(404, detail={"code": "skill_not_found"}) from None
    return next(x for x in await _items(request, user["user_id"], project_id) if x.id == package_id)


@router.get("/projects/{project_id}/effective", response_model=dict[str, Any])
async def effective(
    project_id: ProjectId, request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    await _limit(request, user, "read")
    items = await _items(request, user["user_id"], project_id)
    enabled = [x for x in items if x.enabled]
    return {
        "project_id": project_id,
        "items": enabled,
        "summary": {
            "enabled": len(enabled),
            "pinned": sum(x.pinned for x in enabled),
            "context_cost_bytes": 0,
        },
    }
