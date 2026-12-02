"""Skill search: embed skills once, embed the query, rank hybrid, and never fail the chat.

Indexing is lazy and cheap: a skill revision is embedded once per embedding model and the vector
is stored (``skill_embeddings``). A search embeds only the query, then combines each skill's
lexical score with its vector similarity through the shared selector, so exclusions (negative
triggers, permissions, path scope) and the context budget apply exactly as they do in a chat.

Safety properties:

* the embedding provider can be down, misconfigured or a mock: search then falls back to the
  lexical ranking and says so (``degraded``) instead of raising;
* a ``mock`` provider returns meaningless vectors, so it is never used for ranking;
* a stored vector is trusted only while the hash of the embedded text still matches;
* every read is scoped to the owner and to the skills enabled for the project.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Protocol

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.capabilities.index import CapabilityIndex
from app.capabilities.models import CapabilityDescriptor
from app.capabilities.selector import SelectionRequest, select_capabilities
from app.services.db_store import SkillEmbeddingRow
from app.skills.bundled import COGENTREX_OWNER_ID
from app.skills.parser import parse_skill_markdown
from app.skills.persistence import SkillRepository
from app.skills.ranking import best_vector_scores, embedding_text

logger = structlog.get_logger()

MAX_QUERY_CHARS = 2000
DEFAULT_LIMIT = 8
MAX_LIMIT = 25


class EmbeddingProvider(Protocol):
    model: str
    dimensions: int
    capability: Any

    async def embed(self, text: str) -> list[float]: ...

    async def embed_batch(self, texts: list[str]) -> list[list[float]]: ...


@dataclass(frozen=True, slots=True)
class IndexReport:
    embedded: int = 0
    reused: int = 0
    failed: int = 0


@dataclass(frozen=True, slots=True)
class SkillMatch:
    capability_id: str
    revision_id: str
    package_id: str
    name: str
    description: str
    score: int
    reason: str
    similarity: float | None
    enabled: bool
    pinned: bool
    degraded: bool


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class SkillSearchService:
    def __init__(
        self,
        repository: SkillRepository,
        sessions: async_sessionmaker[AsyncSession],
        embeddings: EmbeddingProvider,
    ) -> None:
        self._repo = repository
        self._sessions = sessions
        self._embeddings = embeddings

    @property
    def vectors_usable(self) -> bool:
        """False for a mock provider: its vectors carry no meaning, so they are never used."""
        return not bool(getattr(self._embeddings.capability, "mock", False))

    async def _enabled(self, owner_id: str, project_id: str) -> tuple[list[Any], dict[str, bool]]:
        rows = await self._repo.list_project_discoverable(owner_id=owner_id, project_id=project_id)
        flags = await self._repo.list_enabled_flags(owner_id=owner_id, project_id=project_id)
        return rows, flags

    @staticmethod
    def _text_of(row: Any) -> str:
        parsed = parse_skill_markdown(row.content.encode("utf-8"))
        return embedding_text(
            name=parsed.name,
            description=row.description,
            triggers=parsed.triggers,
            tags=parsed.tags,
        )

    async def index_project(self, *, owner_id: str, project_id: str) -> IndexReport:
        """Embed every enabled revision that has no fresh vector for the current model."""
        rows, _ = await self._enabled(owner_id, project_id)
        if not rows or not self.vectors_usable:
            return IndexReport()
        model = self._embeddings.model
        wanted = {row.id: (row, self._text_of(row)) for row in rows}
        async with self._sessions() as session:
            existing = {
                e.revision_id: e
                for e in (
                    await session.scalars(
                        select(SkillEmbeddingRow).where(
                            SkillEmbeddingRow.revision_id.in_(list(wanted)),
                            SkillEmbeddingRow.model == model,
                        )
                    )
                ).all()
            }
        stale = [
            rid
            for rid, (_, text) in wanted.items()
            if rid not in existing or existing[rid].text_hash != _hash(text)
        ]
        reused = len(wanted) - len(stale)
        if not stale:
            return IndexReport(reused=reused)
        texts = [wanted[rid][1] for rid in stale]
        try:
            vectors = await self._embeddings.embed_batch(texts)
        except Exception as exc:
            logger.warning("skill_index_embedding_failed", error_type=type(exc).__name__)
            return IndexReport(reused=reused, failed=len(stale))
        now = datetime.now(tz=UTC)
        async with self._sessions() as session, session.begin():
            for rid, text, vector in zip(stale, texts, vectors, strict=True):
                row = wanted[rid][0]
                current = await session.get(SkillEmbeddingRow, (rid, model))
                payload = json.dumps(vector, separators=(",", ":"))
                if current is None:
                    session.add(
                        SkillEmbeddingRow(
                            revision_id=rid,
                            owner_id=row.owner_id,
                            model=model,
                            dimensions=len(vector),
                            embedding_json=payload,
                            text_hash=_hash(text),
                            created_at=now,
                        )
                    )
                else:
                    current.dimensions = len(vector)
                    current.embedding_json = payload
                    current.text_hash = _hash(text)
                    current.created_at = now
        return IndexReport(embedded=len(stale), reused=reused)

    async def _vectors(self, revision_ids: list[str]) -> dict[str, list[float]]:
        async with self._sessions() as session:
            rows = (
                await session.scalars(
                    select(SkillEmbeddingRow).where(
                        SkillEmbeddingRow.revision_id.in_(revision_ids),
                        SkillEmbeddingRow.model == self._embeddings.model,
                    )
                )
            ).all()
        return {r.revision_id: json.loads(r.embedding_json) for r in rows}

    async def similarities(
        self, *, owner_id: str, project_id: str, query: str
    ) -> tuple[dict[str, float], bool]:
        """``(capability id -> cosine, degraded)``. Empty and degraded when vectors are unusable."""
        text = query.strip()[:MAX_QUERY_CHARS]
        if not text:
            return {}, False
        if not self.vectors_usable:
            return {}, True
        rows, _ = await self._enabled(owner_id, project_id)
        if not rows:
            return {}, False
        report = await self.index_project(owner_id=owner_id, project_id=project_id)
        if report.failed:
            return {}, True
        try:
            query_vector = await self._embeddings.embed(text)
        except Exception as exc:
            logger.warning("skill_query_embedding_failed", error_type=type(exc).__name__)
            return {}, True
        stored = await self._vectors([row.id for row in rows])
        by_revision = best_vector_scores(query_vector, stored)
        result: dict[str, float] = {}
        for row in rows:
            if row.id in by_revision:
                result[self._capability_id(row)] = by_revision[row.id]
        return result, False

    @staticmethod
    def _capability_id(row: Any) -> str:
        prefix = "cogentrex" if row.owner_id == COGENTREX_OWNER_ID else "owner"
        return f"{prefix}.{parse_skill_markdown(row.content.encode('utf-8')).name}"

    def _descriptors(self, rows: list[Any], flags: dict[str, bool]) -> list[CapabilityDescriptor]:
        import json as _json

        descriptors = []
        for row in rows:
            parsed = parse_skill_markdown(row.content.encode("utf-8"))
            descriptors.append(
                CapabilityDescriptor(
                    id=self._capability_id(row),
                    kind="skill",
                    name=parsed.name,
                    description=row.description,
                    triggers=tuple(_json.loads(row.triggers_json)),
                    negative_triggers=tuple(_json.loads(row.negative_triggers_json)),
                    tags=tuple(_json.loads(row.tags_json)),
                    context_cost=row.context_cost,
                    priority=0,
                    version=row.declared_version,
                    content_hash=row.content_hash,
                )
            )
        return descriptors

    async def search(
        self,
        *,
        owner_id: str,
        project_id: str,
        query: str,
        limit: int = DEFAULT_LIMIT,
        context_budget: int = 1_000_000,
    ) -> list[SkillMatch]:
        """Skills enabled in the project, best first, each with the reason it was returned."""
        text = query.strip()
        if not text:
            return []
        limit = max(1, min(limit, MAX_LIMIT))
        rows, flags = await self._enabled(owner_id, project_id)
        if not rows:
            return []
        sims, degraded = await self.similarities(
            owner_id=owner_id, project_id=project_id, query=text
        )
        descriptors = self._descriptors(rows, flags)
        by_id = {self._capability_id(row): row for row in rows}
        pinned = frozenset(self._capability_id(row) for row in rows if flags.get(row.id) is True)
        # A pin forces a skill into EVERY request; in a search it is only a label, not a ranking
        # boost, otherwise pinned skills would drown out what the user actually asked for.
        selection = select_capabilities(
            CapabilityIndex(descriptors),
            SelectionRequest(
                intent=text,
                context_budget=context_budget,
                limit=limit,
                similarities=sims,
            ),
        )
        results: list[SkillMatch] = []
        for match in selection.selected:
            row = by_id[match.descriptor.id]
            results.append(
                SkillMatch(
                    capability_id=match.descriptor.id,
                    revision_id=row.id,
                    package_id=row.package_id,
                    name=match.descriptor.name,
                    description=match.descriptor.description,
                    score=match.score,
                    reason=",".join(match.reasons) or "selected",
                    similarity=sims.get(match.descriptor.id),
                    enabled=True,
                    pinned=match.descriptor.id in pinned,
                    degraded=degraded,
                )
            )
        return [replace(r) for r in results]
