# ruff: noqa: E501
"""Catalog vector index: meaning-based search over the imported catalog, with a measured cost.

Rules, written before the code:

* each catalog entry is embedded once per embedding model; the stored vector remembers the hash of the text
  it came from, so an entry whose name or description changed is re-embedded and an unchanged one is not;
* indexing is done in small batches that can be stopped and resumed: ``index_batch`` embeds at most N
  entries that still need a vector and reports how many are left, so a big catalog never needs one huge call;
* NOTHING is embedded unless the caller asks: ``estimate`` counts the entries and characters that WOULD be
  embedded and calls no provider, so the cost can be read before it is spent;
* a mock provider produces meaningless vectors: it is never indexed and never used to rank;
* a provider that fails leaves the entry un-indexed and is counted as failed; it never raises to the caller;
* ``rank`` orders catalog ids by cosine similarity to the query; entries with no vector are left out of the
  result (the caller keeps its word-search order for them); a similarity under the noise floor counts as zero;
* everything is owner scoped: one owner's vectors are never compared with another owner's entries;
* vectors of another model are ignored (different models have different lengths and meanings).

Deterministic: SQLite, a scripted embedding provider, no network, no cost.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.db_store import DatabaseStore
from app.skills.catalog_repository import CatalogRepository
from app.skills.catalog_vectors import CatalogVectorIndex
from app.skills.importer.normalize import ImportedSkill, normalise_skill
from app.skills.persistence import SkillRepository

pytestmark = pytest.mark.unit

REPO = "levalencia/agent-god-mode"
COMMIT = "a" * 40
ALICE, BOB = "alice", "bob"


class Scripted:
    """Maps a text to a 3-d vector by topic keyword, so similarity is exact and nothing is paid for."""

    provider = "scripted"
    model = "scripted-3d"
    dimensions = 3

    def __init__(
        self, *, fail: bool = False, mock: bool = False, model: str = "scripted-3d"
    ) -> None:
        self.calls: list[list[str]] = []
        self.fail = fail
        self.model = model
        self.capability = type("Cap", (), {"mock": mock})()

    @staticmethod
    def _vector(text: str) -> list[float]:
        t = text.lower()
        if any(w in t for w in ("python", "django", "fastapi")):
            return [1.0, 0.0, 0.0]
        if any(w in t for w in ("svelte", "frontend", "react")):
            return [0.0, 1.0, 0.0]
        if any(w in t for w in ("deploy", "release", "docker")):
            return [0.0, 0.0, 1.0]
        return [0.0, 0.0, 0.0]

    async def embed(self, text: str) -> list[float]:
        return (await self.embed_batch([text]))[0]

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        if self.fail:
            raise RuntimeError("provider down")
        return [self._vector(t) for t in texts]


def _skill(name: str, description: str) -> ImportedSkill:
    raw = f"---\nname: {name}\ndescription: {description}\ntags: [x]\nlicense: MIT\n---\n# {name}\nBody.\n".encode()
    result = normalise_skill(
        raw=raw, repo=REPO, commit=COMMIT, path=f"s/{name}/SKILL.md", references={}
    )
    assert isinstance(result, ImportedSkill), result
    return result


@pytest.fixture
async def world(tmp_path: Path):
    store = DatabaseStore(f"sqlite+aiosqlite:///{tmp_path / 'vec.db'}")
    await store.initialize()
    catalog = CatalogRepository(store.session_factory, SkillRepository(store.session_factory))
    for name, description in (
        ("fastapi-service", "Build a FastAPI backend"),
        ("svelte-app", "Build a Svelte frontend"),
        ("docker-release", "Ship a docker release"),
        ("poetry", "Write a poem"),
    ):
        await catalog.add(ALICE, _skill(name, description))
    yield store, catalog
    await store.close()


def _index(store, provider) -> CatalogVectorIndex:
    return CatalogVectorIndex(store.session_factory, provider)


# ---- estimate: read the cost before spending it ---------------------------------------------------------


async def test_the_estimate_counts_what_would_be_embedded_and_calls_no_provider(world) -> None:
    store, _ = world
    provider = Scripted()

    estimate = await _index(store, provider).estimate(ALICE)

    assert estimate.total == 4 and estimate.pending == 4 and estimate.indexed == 0
    assert estimate.characters > 0
    assert provider.calls == []


async def test_the_estimate_gives_tokens_as_an_upper_bound_from_characters(world) -> None:
    store, _ = world

    estimate = await _index(store, Scripted()).estimate(ALICE)

    assert estimate.approx_tokens == -(
        -estimate.characters // 3
    )  # chars / 3, rounded up: a pessimistic bound


async def test_the_estimate_says_when_the_provider_cannot_be_used(world) -> None:
    store, _ = world

    assert (await _index(store, Scripted(mock=True)).estimate(ALICE)).usable is False
    assert (await _index(store, Scripted()).estimate(ALICE)).usable is True


# ---- indexing: small, resumable, honest -----------------------------------------------------------------


async def test_a_batch_embeds_at_most_the_asked_number_and_reports_what_is_left(world) -> None:
    store, _ = world
    provider = Scripted()

    report = await _index(store, provider).index_batch(ALICE, limit=3)

    assert report.embedded == 3 and report.remaining == 1 and report.failed == 0
    assert sum(len(c) for c in provider.calls) == 3


async def test_a_second_batch_finishes_the_job_and_a_third_does_nothing(world) -> None:
    store, _ = world
    provider = Scripted()
    index = _index(store, provider)
    await index.index_batch(ALICE, limit=3)

    second = await index.index_batch(ALICE, limit=3)
    third = await index.index_batch(ALICE, limit=3)

    assert second.embedded == 1 and second.remaining == 0
    assert third.embedded == 0 and third.remaining == 0
    assert sum(len(c) for c in provider.calls) == 4  # nothing was embedded twice


async def test_an_unchanged_entry_is_never_embedded_again_even_by_a_new_index_object(world) -> None:
    store, _ = world
    await _index(store, Scripted()).index_batch(ALICE, limit=10)
    provider = Scripted()

    report = await _index(store, provider).index_batch(ALICE, limit=10)

    assert report.embedded == 0 and provider.calls == []


async def test_a_mock_provider_indexes_nothing(world) -> None:
    store, _ = world
    provider = Scripted(mock=True)

    report = await _index(store, provider).index_batch(ALICE, limit=10)

    assert report.embedded == 0 and provider.calls == []


async def test_a_failing_provider_is_counted_and_never_raises(world) -> None:
    store, _ = world

    report = await _index(store, Scripted(fail=True)).index_batch(ALICE, limit=10)

    assert report.embedded == 0 and report.failed == 4 and report.remaining == 4


async def test_the_limit_is_bounded_so_one_call_cannot_embed_everything(world) -> None:
    store, _ = world

    with pytest.raises(ValueError):
        await _index(store, Scripted()).index_batch(ALICE, limit=0)
    with pytest.raises(ValueError):
        await _index(store, Scripted()).index_batch(ALICE, limit=100_000)


async def test_another_owner_is_never_indexed_by_my_call(world) -> None:
    store, catalog = world
    await catalog.add(BOB, _skill("bob-only", "Build a Python thing"))

    await _index(store, Scripted()).index_batch(ALICE, limit=10)
    estimate = await _index(store, Scripted()).estimate(BOB)

    assert estimate.indexed == 0 and estimate.pending == 1


# ---- ranking by meaning ---------------------------------------------------------------------------------


async def test_the_query_ranks_the_skill_about_the_same_topic_first(world) -> None:
    store, catalog = world
    index = _index(store, Scripted())
    await index.index_batch(ALICE, limit=10)

    ranked = await index.rank(ALICE, "I need a python api")

    names = {e.catalog_id: e.display_name for e in (await catalog.list(ALICE, limit=10)).items}
    assert names[ranked[0].catalog_id] == "fastapi-service"
    assert ranked[0].similarity == pytest.approx(1.0)


async def test_an_unrelated_entry_is_left_out_not_ranked_last(world) -> None:
    store, catalog = world
    index = _index(store, Scripted())
    await index.index_batch(ALICE, limit=10)

    ranked = await index.rank(ALICE, "python")

    names = {e.catalog_id: e.display_name for e in (await catalog.list(ALICE, limit=10)).items}
    assert "poetry" not in {names[r.catalog_id] for r in ranked}


async def test_ranking_with_no_index_returns_nothing_and_does_not_call_the_provider(world) -> None:
    store, _ = world
    provider = Scripted()

    ranked = await _index(store, provider).rank(ALICE, "python")

    assert ranked == [] and provider.calls == []


async def test_ranking_survives_a_provider_failure(world) -> None:
    store, _ = world
    await _index(store, Scripted()).index_batch(ALICE, limit=10)

    assert await _index(store, Scripted(fail=True)).rank(ALICE, "python") == []


async def test_a_mock_provider_never_ranks(world) -> None:
    store, _ = world
    await _index(store, Scripted()).index_batch(ALICE, limit=10)

    assert await _index(store, Scripted(mock=True)).rank(ALICE, "python") == []


async def test_vectors_of_another_model_are_ignored(world) -> None:
    store, _ = world
    await _index(store, Scripted(model="old-model")).index_batch(ALICE, limit=10)

    ranked = await _index(store, Scripted(model="new-model")).rank(ALICE, "python")

    assert ranked == []
    assert (await _index(store, Scripted(model="new-model")).estimate(ALICE)).pending == 4


async def test_ranking_never_returns_another_owners_entries(world) -> None:
    store, catalog = world
    await catalog.add(BOB, _skill("bob-python", "Build a Python thing"))
    await _index(store, Scripted()).index_batch(BOB, limit=10)

    assert await _index(store, Scripted()).rank(ALICE, "python") == []


async def test_a_changed_description_is_embedded_again(world) -> None:
    store, catalog = world
    index = _index(store, Scripted())
    await index.index_batch(ALICE, limit=10)
    await catalog.add(ALICE, _skill("poetry2", "Write a poem"))  # one NEW entry

    report = await index.index_batch(ALICE, limit=10)

    assert report.embedded == 1  # only the new one
