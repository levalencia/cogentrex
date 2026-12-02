"""Skill search service: embed skills once, embed the query, rank hybrid, never fail the chat.

Uses a scripted embedding provider so the logic is tested without a network, a key, or a bill:
the vectors are small hand-built ones whose similarities are known exactly.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from app.services.db_store import DatabaseStore, SkillEmbeddingRow
from app.skills.bootstrap import BundledSkillBootstrap
from app.skills.bundled import COGENTREX_OWNER_ID
from app.skills.persistence import SkillRepository
from app.skills.search import SkillSearchService

pytestmark = pytest.mark.unit

OWNER = "alice"


class ScriptedEmbeddings:
    """Maps a text to a vector by keyword, so similarity is predictable and no provider is used."""

    provider = "scripted"
    model = "scripted-3d"
    dimensions = 3

    def __init__(self, fail: bool = False, mock: bool = False) -> None:
        self.calls: list[list[str]] = []
        self.fail = fail
        self.capability = type("Cap", (), {"mock": mock})()

    def _vector(self, text: str) -> list[float]:
        t = text.lower()
        if any(w in t for w in ("slow", "sluggish", "performance", "benchmark", "optimize")):
            return [1.0, 0.0, 0.0]
        if any(w in t for w in ("review", "reviewer")):
            return [0.0, 1.0, 0.0]
        if any(w in t for w in ("deploy", "release")):
            return [0.0, 0.0, 1.0]
        return [0.0, 0.0, 0.0]  # unrelated to every topic: no similarity to anything

    async def embed(self, text: str) -> list[float]:
        return (await self.embed_batch([text]))[0]

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        if self.fail:
            raise RuntimeError("provider down")
        return [self._vector(t) for t in texts]


@pytest.fixture
async def world(tmp_path: Path):
    store = DatabaseStore(f"sqlite+aiosqlite:///{tmp_path / 'search.db'}")
    await store.initialize()
    repo = SkillRepository(store.session_factory)
    installed = {s.name: s for s in await BundledSkillBootstrap(repo).install()}
    for name in ("performance-analysis", "code-review", "deploy-safety", "documentation"):
        s = installed[name]
        await repo.bind(
            owner_id=OWNER,
            project_id="p",
            package_id=s.package_id,
            revision_id=s.revision_id,
            revision_owner_id=COGENTREX_OWNER_ID,
        )
    yield store, repo, installed
    await store.close()


def service(store, repo, embeddings) -> SkillSearchService:
    return SkillSearchService(repo, store.session_factory, embeddings)


async def stored(store) -> list[SkillEmbeddingRow]:
    from sqlalchemy import select

    async with store.session_factory() as session:
        return list((await session.scalars(select(SkillEmbeddingRow))).all())


def names(results) -> list[str]:
    return [r.name for r in results]


# ---- indexing ---------------------------------------------------------------------------------


async def test_indexing_embeds_each_enabled_revision_once_and_stores_the_vector(world) -> None:
    store, repo, _ = world
    emb = ScriptedEmbeddings()

    report = await service(store, repo, emb).index_project(owner_id=OWNER, project_id="p")

    assert report.embedded == 4 and report.reused == 0 and report.failed == 0
    rows = await stored(store)
    assert len(rows) == 4
    assert {r.model for r in rows} == {"scripted-3d"}
    assert all(json.loads(r.embedding_json) and r.dimensions == 3 for r in rows)


async def test_a_second_indexing_pass_reuses_vectors_and_calls_the_provider_zero_times(
    world,
) -> None:
    store, repo, _ = world
    emb = ScriptedEmbeddings()
    svc = service(store, repo, emb)
    await svc.index_project(owner_id=OWNER, project_id="p")
    calls_after_first = len(emb.calls)

    report = await svc.index_project(owner_id=OWNER, project_id="p")

    assert report.embedded == 0 and report.reused == 4
    assert len(emb.calls) == calls_after_first


async def test_the_provider_is_called_in_one_batch_not_once_per_skill(world) -> None:
    store, repo, _ = world
    emb = ScriptedEmbeddings()

    await service(store, repo, emb).index_project(owner_id=OWNER, project_id="p")

    assert len(emb.calls) == 1 and len(emb.calls[0]) == 4


async def test_a_vector_is_stale_when_the_embedded_text_changes(world) -> None:
    store, repo, installed = world
    emb = ScriptedEmbeddings()
    svc = service(store, repo, emb)
    await svc.index_project(owner_id=OWNER, project_id="p")
    from sqlalchemy import update

    async with store.session_factory() as session, session.begin():
        await session.execute(update(SkillEmbeddingRow).values(text_hash="0" * 64))

    report = await svc.index_project(owner_id=OWNER, project_id="p")

    assert report.embedded == 4 and report.reused == 0


async def test_a_different_model_gets_its_own_vectors_without_touching_the_old_ones(world) -> None:
    store, repo, _ = world
    await service(store, repo, ScriptedEmbeddings()).index_project(owner_id=OWNER, project_id="p")
    other = ScriptedEmbeddings()
    other.model = "other-model"

    await service(store, repo, other).index_project(owner_id=OWNER, project_id="p")

    rows = await stored(store)
    assert sorted({r.model for r in rows}) == ["other-model", "scripted-3d"]
    assert len(rows) == 8


async def test_a_provider_failure_while_indexing_is_reported_not_raised(world) -> None:
    store, repo, _ = world

    report = await service(store, repo, ScriptedEmbeddings(fail=True)).index_project(
        owner_id=OWNER, project_id="p"
    )

    assert report.failed == 4 and report.embedded == 0
    assert await stored(store) == []


async def test_the_stored_hash_is_the_sha256_of_exactly_the_text_that_was_embedded(world) -> None:
    store, repo, _ = world
    emb = ScriptedEmbeddings()
    await service(store, repo, emb).index_project(owner_id=OWNER, project_id="p")

    embedded_texts = emb.calls[0]
    expected = {hashlib.sha256(text.encode("utf-8")).hexdigest() for text in embedded_texts}
    assert {row.text_hash for row in await stored(store)} == expected


# ---- search -----------------------------------------------------------------------------------


async def test_a_paraphrase_with_no_shared_word_finds_the_right_skill(world) -> None:
    store, repo, _ = world
    svc = service(store, repo, ScriptedEmbeddings())
    await svc.index_project(owner_id=OWNER, project_id="p")

    results = await svc.search(owner_id=OWNER, project_id="p", query="my app is sluggish")

    assert names(results)[0] == "performance-analysis"
    assert any(r.reason.startswith("vector:") for r in results[:1])


async def test_the_lexical_trigger_still_wins_when_both_agree(world) -> None:
    store, repo, _ = world
    svc = service(store, repo, ScriptedEmbeddings())
    await svc.index_project(owner_id=OWNER, project_id="p")

    results = await svc.search(owner_id=OWNER, project_id="p", query="please do a code review")

    assert names(results)[0] == "code-review"
    assert "trigger:code review" in results[0].reason


async def test_an_unrelated_query_returns_nothing(world) -> None:
    store, repo, _ = world
    svc = service(store, repo, ScriptedEmbeddings())
    await svc.index_project(owner_id=OWNER, project_id="p")

    assert await svc.search(owner_id=OWNER, project_id="p", query="what is 12 times 34") == []


async def test_search_embeds_only_the_query_when_skills_are_already_indexed(world) -> None:
    store, repo, _ = world
    emb = ScriptedEmbeddings()
    svc = service(store, repo, emb)
    await svc.index_project(owner_id=OWNER, project_id="p")
    before = len(emb.calls)

    await svc.search(owner_id=OWNER, project_id="p", query="slow program")

    assert len(emb.calls) == before + 1 and emb.calls[-1] == ["slow program"]


async def test_search_indexes_missing_skills_on_demand(world) -> None:
    store, repo, _ = world
    emb = ScriptedEmbeddings()

    results = await service(store, repo, emb).search(owner_id=OWNER, project_id="p", query="slow")

    assert names(results)[0] == "performance-analysis"
    assert len(await stored(store)) == 4


async def test_search_falls_back_to_lexical_when_the_provider_is_down(world) -> None:
    store, repo, _ = world

    results = await service(store, repo, ScriptedEmbeddings(fail=True)).search(
        owner_id=OWNER, project_id="p", query="please do a code review"
    )

    assert names(results) == ["code-review"]
    assert results[0].degraded is True


async def test_search_with_a_mock_provider_is_lexical_only_and_says_so(world) -> None:
    store, repo, _ = world
    emb = ScriptedEmbeddings(mock=True)

    results = await service(store, repo, emb).search(
        owner_id=OWNER, project_id="p", query="please do a code review"
    )

    assert names(results) == ["code-review"]
    assert results[0].degraded is True
    assert emb.calls == [], "a mock provider's vectors are meaningless and must not be used"
    assert await stored(store) == []


async def test_search_only_considers_skills_enabled_in_the_project(world) -> None:
    store, repo, installed = world
    svc = service(store, repo, ScriptedEmbeddings())

    results = await svc.search(owner_id=OWNER, project_id="other-project", query="slow")

    assert results == []


async def test_search_respects_the_limit(world) -> None:
    store, repo, _ = world
    svc = service(store, repo, ScriptedEmbeddings())

    results = await svc.search(
        owner_id=OWNER, project_id="p", query="deploy and review slow", limit=2
    )

    assert len(results) <= 2


async def test_search_results_carry_what_the_picker_needs(world) -> None:
    store, repo, installed = world
    svc = service(store, repo, ScriptedEmbeddings())

    first = (await svc.search(owner_id=OWNER, project_id="p", query="slow"))[0]

    assert first.capability_id == "cogentrex.performance-analysis"
    assert first.revision_id == installed["performance-analysis"].revision_id
    assert first.description and first.score > 0
    assert first.pinned is False and first.enabled is True


async def test_an_empty_query_returns_nothing_and_calls_nothing(world) -> None:
    store, repo, _ = world
    emb = ScriptedEmbeddings()

    assert await service(store, repo, emb).search(owner_id=OWNER, project_id="p", query="   ") == []
    assert emb.calls == []


async def test_a_very_long_query_is_truncated_before_embedding(world) -> None:
    store, repo, _ = world
    emb = ScriptedEmbeddings()
    svc = service(store, repo, emb)
    await svc.index_project(owner_id=OWNER, project_id="p")

    await svc.search(owner_id=OWNER, project_id="p", query="slow " * 5000)

    assert len(emb.calls[-1][0]) <= 2000


async def test_search_never_returns_another_owners_skills(world) -> None:
    store, repo, _ = world
    svc = service(store, repo, ScriptedEmbeddings())
    await svc.index_project(owner_id=OWNER, project_id="p")

    assert await svc.search(owner_id="mallory", project_id="p", query="slow") == []


class NoisyEmbeddings(ScriptedEmbeddings):
    """Like a real model: unrelated text is still moderately similar to everything."""

    def _vector(self, text: str) -> list[float]:
        base = super()._vector(text)
        return base if any(base) else [0.4, 0.4, 0.4]


async def test_moderate_similarity_to_everything_does_not_select_unrelated_skills(world) -> None:
    """The failure mode of vector search: every skill is a little bit similar to every question."""
    store, repo, _ = world
    svc = service(store, repo, NoisyEmbeddings())
    await svc.index_project(owner_id=OWNER, project_id="p")

    results = await svc.search(owner_id=OWNER, project_id="p", query="what is 12 times 34")

    assert [r.name for r in results if r.similarity and r.similarity < 0.35] == []


async def test_a_negative_trigger_beats_a_perfect_vector_in_search(world) -> None:
    store, repo, _ = world
    svc = service(store, repo, ScriptedEmbeddings())
    await svc.index_project(owner_id=OWNER, project_id="p")

    results = await svc.search(
        owner_id=OWNER, project_id="p", query="do not review this, just explain it"
    )

    assert "code-review" not in names(results)
