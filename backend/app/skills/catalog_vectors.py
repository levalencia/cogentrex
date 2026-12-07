"""Catalog vector index: search the imported catalog by meaning, and know the cost first.

The word search finds skills that share words with a query. It cannot connect "start a new
project with good structure" to a skill called "scaffold-service". A vector index can: each entry
is turned into a list of numbers that captures its topic, the query is too, and the closest win.

Three promises make this safe to run on thousands of skills:

* nothing is embedded unless the caller asks. ``estimate`` counts what WOULD be embedded and calls
  no provider, so the cost is read before it is spent;
* indexing is done in small bounded batches that can be repeated: ``index_batch`` embeds at most N
  entries that still need a vector and says how many are left, and an unchanged entry is never
  embedded twice;
* the index is optional. A mock provider, a provider that is down, or an empty index all produce
  "no vector result", and the caller keeps its word-search order. A search never fails because of
  this module.

Owner scoped, and keyed by embedding model so vectors of different models never meet.
Tests: ``tests/unit/skills_mgmt/test_catalog_vectors.py``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.db_store import SkillCatalogEmbeddingRow, SkillCatalogRow
from app.skills._log import logger as _logger
from app.skills.ranking import MIN_SIMILARITY, VectorDimensionError, cosine, embedding_text
from app.skills.search import EmbeddingProvider

logger = _logger

MAX_BATCH = 500  # one call never embeds more than this
EMBED_CHUNK = 64  # entries sent to the provider in one request
MAX_RESULTS = 200
# A deliberately pessimistic bound (real text is about 4 characters per token): an estimate
# that errs high is safe to show, one that errs low is not.
CHARS_PER_TOKEN = 3


@dataclass(frozen=True, slots=True)
class IndexEstimate:
    total: int
    indexed: int
    pending: int
    characters: int  # of the pending entries only
    approx_tokens: int  # upper bound
    model: str
    usable: bool  # False for a mock provider: its vectors carry no meaning


@dataclass(frozen=True, slots=True)
class IndexReport:
    embedded: int
    failed: int
    remaining: int


@dataclass(frozen=True, slots=True)
class VectorMatch:
    catalog_id: str
    similarity: float


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _text_of(row: Any) -> str:
    """What represents an entry in vector space: its name and description, which are short."""
    return embedding_text(name=row.display_name, description=row.description)


class CatalogVectorIndex:
    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], embeddings: EmbeddingProvider
    ) -> None:
        self._sessions = sessions
        self._embeddings = embeddings

    @property
    def usable(self) -> bool:
        return not bool(getattr(self._embeddings.capability, "mock", False))

    async def _pending(self, owner_id: str, limit: int | None) -> tuple[list[Any], int, int]:
        """Entries with no fresh vector: (rows to embed, total entries, fresh count)."""
        model = self._embeddings.model
        async with self._sessions() as session:
            entries = (
                await session.execute(
                    select(
                        SkillCatalogRow.catalog_id,
                        SkillCatalogRow.display_name,
                        SkillCatalogRow.description,
                    )
                    .where(SkillCatalogRow.owner_id == owner_id)
                    .order_by(SkillCatalogRow.catalog_id)
                )
            ).all()
            stored = dict(
                (
                    await session.execute(
                        select(
                            SkillCatalogEmbeddingRow.catalog_id, SkillCatalogEmbeddingRow.text_hash
                        ).where(
                            SkillCatalogEmbeddingRow.owner_id == owner_id,
                            SkillCatalogEmbeddingRow.model == model,
                        )
                    )
                ).all()
            )
        pending = [e for e in entries if stored.get(e.catalog_id) != _hash(_text_of(e))]
        fresh = len(entries) - len(pending)
        return (pending if limit is None else pending[:limit]), len(entries), fresh

    async def estimate(self, owner_id: str) -> IndexEstimate:
        """What indexing would cost. Reads the database only; no provider is called."""
        pending, total, fresh = await self._pending(owner_id, None)
        characters = sum(len(_text_of(e)) for e in pending)
        return IndexEstimate(
            total=total,
            indexed=fresh,
            pending=len(pending),
            characters=characters,
            approx_tokens=-(-characters // CHARS_PER_TOKEN),
            model=self._embeddings.model,
            usable=self.usable,
        )

    async def index_batch(self, owner_id: str, *, limit: int) -> IndexReport:
        """Embed at most ``limit`` entries that still need a vector, then say how many are left."""
        if not 1 <= limit <= MAX_BATCH:
            raise ValueError(f"limit must be between 1 and {MAX_BATCH}")
        pending_all, _, _ = await self._pending(owner_id, None)
        if not self.usable:
            return IndexReport(0, 0, len(pending_all))
        todo = pending_all[:limit]
        embedded = failed = 0
        model = self._embeddings.model
        for start in range(0, len(todo), EMBED_CHUNK):
            chunk = todo[start : start + EMBED_CHUNK]
            texts = [_text_of(e) for e in chunk]
            try:
                vectors = await self._embeddings.embed_batch(texts)
                if len(vectors) != len(chunk):
                    raise ValueError("provider returned an unexpected number of vectors")
            except Exception as exc:  # a provider may fail in many ways; none may break the caller
                failed += len(chunk)
                logger.warning("catalog_index_failed", owner=owner_id, error=type(exc).__name__)
                continue
            async with self._sessions() as session, session.begin():
                for entry, text, vector in zip(chunk, texts, vectors, strict=True):
                    await session.merge(
                        SkillCatalogEmbeddingRow(
                            owner_id=owner_id,
                            catalog_id=entry.catalog_id,
                            model=model,
                            dimensions=len(vector),
                            embedding_json=json.dumps(vector),
                            text_hash=_hash(text),
                            created_at=datetime.now(UTC),
                        )
                    )
            embedded += len(chunk)
        logger.info(
            "catalog_indexed",
            owner=owner_id,
            embedded=embedded,
            failed=failed,
            remaining=len(pending_all) - embedded,
        )
        return IndexReport(embedded, failed, len(pending_all) - embedded)

    async def indexed_count(self, owner_id: str) -> int:
        async with self._sessions() as session:
            return int(
                await session.scalar(
                    select(func.count())
                    .select_from(SkillCatalogEmbeddingRow)
                    .where(
                        SkillCatalogEmbeddingRow.owner_id == owner_id,
                        SkillCatalogEmbeddingRow.model == self._embeddings.model,
                    )
                )
                or 0
            )

    async def rank(
        self, owner_id: str, query: str, *, limit: int = MAX_RESULTS
    ) -> list[VectorMatch]:
        """Catalog ids closest in meaning to the query, best first. Empty when it cannot say."""
        if not self.usable or not query.strip():
            return []
        if await self.indexed_count(owner_id) == 0:
            return []  # nothing to compare with: do not even embed the query
        try:
            query_vector = await self._embeddings.embed(query[:2000])
        except Exception as exc:
            logger.warning("catalog_query_embed_failed", owner=owner_id, error=type(exc).__name__)
            return []
        model = self._embeddings.model
        async with self._sessions() as session:
            rows = (
                await session.execute(
                    select(
                        SkillCatalogEmbeddingRow.catalog_id, SkillCatalogEmbeddingRow.embedding_json
                    ).where(
                        SkillCatalogEmbeddingRow.owner_id == owner_id,
                        SkillCatalogEmbeddingRow.model == model,
                    )
                )
            ).all()
        scored: list[VectorMatch] = []
        for catalog_id, raw in rows:
            try:
                similarity = cosine(query_vector, json.loads(raw))
            except (VectorDimensionError, ValueError):
                continue
            if similarity >= MIN_SIMILARITY:
                scored.append(VectorMatch(catalog_id, similarity))
        scored.sort(key=lambda m: (-m.similarity, m.catalog_id))
        return scored[: max(1, min(limit, MAX_RESULTS))]
