"""Durable metadata-first skill discovery and bounded lazy loading."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any

from app.capabilities.index import CapabilityIndex
from app.capabilities.models import CapabilityDescriptor, PermissionDecision
from app.capabilities.selector import SelectionRequest, select_capabilities
from app.skills.bundled import COGENTREX_OWNER_ID
from app.skills.catalog import ExternalSkillMetadata, SkillCatalogProvider
from app.skills.parser import parse_skill_markdown
from app.skills.persistence import SkillNotFoundError, SkillRepository


@dataclass(frozen=True, slots=True)
class DiscoveryRequest:
    owner_id: str
    project_id: str
    intent: str
    explicit_ids: tuple[str, ...] = ()
    permission_decisions: Mapping[str, PermissionDecision | str] = field(
        default_factory=lambda: MappingProxyType({})
    )
    context_budget: int = 16_384
    limit: int | None = None
    current_path: str | None = None
    disabled_ids: frozenset[str] = frozenset()
    # Skills the user chose for THIS request (capability ids). Unlike ``explicit_ids`` (an
    # invocation that must be visible and is treated as a pin), these may not be a candidate that
    # the ranking would pick: they are added on top, and still obey every exclusion rule.
    forced_ids: frozenset[str] = frozenset()
    # Cosine similarity of the intent to each capability id, from the skill search service.
    similarities: Mapping[str, float] = field(default_factory=lambda: MappingProxyType({}))


@dataclass(frozen=True, slots=True)
class DiscoveryCandidate:
    capability_id: str
    revision_id: str
    package_id: str
    metadata: Mapping[str, Any]
    reasons: tuple[str, ...] = ()
    # Reference file paths the model may load for this skill (paths only, never content). Filled in
    # for selected candidates; empty for rejected ones, which cannot be loaded.
    reference_paths: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DiscoveryResult:
    candidates: tuple[DiscoveryCandidate, ...]
    selected: tuple[DiscoveryCandidate, ...]
    rejected: tuple[DiscoveryCandidate, ...]
    hidden_ids: tuple[str, ...]
    context_cost: int
    available: tuple[ExternalSkillMetadata, ...] = ()

    @property
    def visible_ids(self) -> tuple[str, ...]:
        return tuple(item.capability_id for item in self.candidates)


@dataclass(frozen=True, slots=True)
class LoadedSkill:
    capability_id: str
    revision_id: str
    content: str
    content_hash: str
    references: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LoadedReference:
    revision_id: str
    path: str
    content: str
    content_hash: str
    byte_count: int


MAX_LISTED_PATHS = 20
MAX_ECHOED_PATH = 120


def _reference_miss_message(requested: str, available: list[str]) -> str:
    """A bounded, model-readable explanation of a missing reference."""
    shown = requested if len(requested) <= MAX_ECHOED_PATH else requested[:MAX_ECHOED_PATH] + "..."
    if not available:
        return (
            f"reference '{shown}' not found: this skill has no reference files. "
            "Answer from the skill instructions you already have."
        )
    listed = ", ".join(available[:MAX_LISTED_PATHS])
    more = len(available) - MAX_LISTED_PATHS
    suffix = f" (and {more} more)" if more > 0 else ""
    return (
        f"reference '{shown}' not found for this skill. "
        f"Available reference paths: {listed}{suffix}. "
        "Call load_skill_reference again with one of these exact paths."
    )


class SkillDiscoveryService:
    def __init__(
        self, repository: SkillRepository, catalog_provider: SkillCatalogProvider | None = None
    ) -> None:
        self._repository = repository
        self._catalog_provider = catalog_provider

    @property
    def repository(self) -> SkillRepository:
        return self._repository

    async def visible_capability_ids(
        self, *, owner_id: str, project_id: str, disabled_ids: frozenset[str] = frozenset()
    ) -> frozenset[str]:
        """Capability ids of the skills enabled for this owner and project."""
        rows = await self._repository.list_project_discoverable(
            owner_id=owner_id, project_id=project_id
        )
        ids = set()
        for row in rows:
            parsed = parse_skill_markdown(row.content.encode("utf-8"))
            prefix = "cogentrex" if row.owner_id == COGENTREX_OWNER_ID else "owner"
            ids.add(f"{prefix}.{parsed.name}")
        return frozenset(ids - set(disabled_ids))

    async def discover(self, request: DiscoveryRequest) -> DiscoveryResult:
        rows = await self._repository.list_project_discoverable(
            owner_id=request.owner_id, project_id=request.project_id
        )
        pins = set(
            await self._repository.list_pin_ids(
                owner_id=request.owner_id, project_id=request.project_id
            )
        )
        descriptors: list[CapabilityDescriptor] = []
        by_id: dict[str, Any] = {}
        for row in rows:
            parsed = parse_skill_markdown(row.content.encode("utf-8"))
            prefix = "cogentrex" if row.owner_id == COGENTREX_OWNER_ID else "owner"
            capability_id = f"{prefix}.{parsed.name}"
            descriptor = CapabilityDescriptor(
                id=capability_id,
                kind="skill",
                name=parsed.name,
                description=row.description,
                triggers=tuple(json.loads(row.triggers_json)),
                negative_triggers=tuple(json.loads(row.negative_triggers_json)),
                tags=tuple(json.loads(row.tags_json)),
                # Skill metadata never grants tool permissions. Required capabilities
                # remain descriptive and are evaluated by the independent tool policy.
                context_cost=row.context_cost,
                priority=100 if row.id in pins else 0,
                version=row.declared_version,
                content_hash=row.content_hash,
            )
            if capability_id not in request.disabled_ids:
                descriptors.append(descriptor)
                by_id[capability_id] = row
        explicit = set(request.explicit_ids)
        if explicit - set(by_id):
            raise LookupError("explicit skill invocation is not visible in scope")
        if request.forced_ids - set(by_id):
            raise LookupError("forced skill is not enabled in this project")
        pinned_ids = {cid for cid, row in by_id.items() if row.id in pins} | explicit
        selection = select_capabilities(
            CapabilityIndex(descriptors),
            SelectionRequest(
                intent=request.intent,
                pinned_ids=frozenset(pinned_ids),
                current_path=request.current_path,
                permission_decisions=request.permission_decisions,
                context_budget=request.context_budget,
                limit=request.limit,
                similarities=request.similarities,
                forced_ids=request.forced_ids,
            ),
        )

        def candidate(match: Any) -> DiscoveryCandidate:
            row = by_id[match.descriptor.id]
            metadata = {
                "name": match.descriptor.name,
                "description": match.descriptor.description,
                "version": match.descriptor.version,
                "tags": match.descriptor.tags,
                "triggers": match.descriptor.triggers,
                "negative_triggers": match.descriptor.negative_triggers,
                "required_capability_ids": tuple(json.loads(row.required_capability_ids_json)),
                "context_cost": match.descriptor.context_cost,
                "content_hash": match.descriptor.content_hash,
            }
            return DiscoveryCandidate(
                match.descriptor.id, row.id, row.package_id, metadata, match.reasons
            )

        chosen_plain = tuple(candidate(item) for item in selection.selected)
        # One batched lookup for every selected skill, scoped by the same visibility rule as the
        # loader, so the search never advertises a path the loader would refuse.
        paths = (
            await self._repository.reference_paths_for_visible(
                owner_id=request.owner_id,
                project_id=request.project_id,
                revision_ids=[item.revision_id for item in chosen_plain],
            )
            if chosen_plain
            else {}
        )
        chosen = tuple(
            replace(item, reference_paths=tuple(paths.get(item.revision_id, ())))
            for item in chosen_plain
        )
        rejected = tuple(candidate(item) for item in selection.rejected)
        visible = tuple(sorted((*chosen, *rejected), key=lambda item: item.capability_id))
        available = (
            ()
            if self._catalog_provider is None
            else await self._catalog_provider.search(request.intent, limit=request.limit or 20)
        )
        return DiscoveryResult(
            visible, chosen, rejected, selection.hidden_ids, selection.context_cost, available
        )

    async def load_selected(
        self, *, owner_id: str, project_id: str, revision_id: str
    ) -> LoadedSkill:
        row = await self._repository.get_project_visible_revision(
            owner_id=owner_id, project_id=project_id, revision_id=revision_id
        )
        parsed = parse_skill_markdown(row.content.encode("utf-8"))
        prefix = "cogentrex" if row.owner_id == COGENTREX_OWNER_ID else "owner"
        return LoadedSkill(
            f"{prefix}.{parsed.name}",
            row.id,
            parsed.instructions,
            row.content_hash,
            parsed.references,
        )

    async def load_reference(
        self,
        *,
        owner_id: str,
        project_id: str,
        revision_id: str,
        path: str,
        disabled_ids: frozenset[str] = frozenset(),
        max_bytes: int = 16_384,
    ) -> LoadedReference:
        if not 1 <= max_bytes <= 65_536:
            raise ValueError("max_bytes must be between 1 and 65536")
        revision = await self._repository.get_project_visible_revision(
            owner_id=owner_id, project_id=project_id, revision_id=revision_id
        )
        parsed = parse_skill_markdown(revision.content.encode("utf-8"))
        prefix = "cogentrex" if revision.owner_id == COGENTREX_OWNER_ID else "owner"
        if f"{prefix}.{parsed.name}" in disabled_ids:
            raise PermissionError("skill is disabled in the current scope")
        try:
            row = await self._repository.get_reference(
                owner_id=owner_id,
                project_id=project_id,
                revision_id=revision_id,
                path=path,
                max_bytes=max_bytes,
            )
        except SkillNotFoundError as exc:
            # The model asked for a path that does not exist. Say which paths DO exist, so it can
            # correct itself in one step instead of giving up. Scoped by the same visibility check
            # as the lookup above, paths only, bounded.
            available = await self._repository.visible_reference_paths(
                owner_id=owner_id, project_id=project_id, revision_id=revision_id
            )
            raise SkillNotFoundError(_reference_miss_message(path, available)) from exc
        return LoadedReference(
            row.revision_id, row.path, row.content, row.content_hash, row.byte_count
        )
