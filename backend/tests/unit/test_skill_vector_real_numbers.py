"""Vector selection tuned on REAL numbers: cosines recorded from a live run on 2026-12-02.

Model: Foundry ``text-embedding-3-small`` (1536 dimensions), 12 queries against the 10 bundled
skills. For each query only the TOP THREE cosines were recorded; every skill not listed is given
0.10, below the noise floor. That is an assumption (the real values were lower than the third
listed one, so it is conservative), not a measurement, and it is why these tests are fixtures and
not a benchmark. They pin the behaviour so a threshold change fails a named case.

What the live run showed, before this tuning:
* the right skill was top-1 on every query that has a right skill, with cosines of 0.26 to 0.48;
* the old fixed bar of 0.35 missed three paraphrases (0.26, 0.28, 0.34);
* two noise skills were selected on a single shared word although the vector said "unrelated".
"""

from __future__ import annotations

import pytest

from app.capabilities.index import CapabilityIndex
from app.capabilities.models import CapabilityDescriptor
from app.capabilities.selector import SelectionRequest, select_capabilities
from app.skills.bundled import bundled_skills
from app.skills.ranking import (
    VECTOR_ONLY_FLOOR,
    VECTOR_ONLY_MARGIN,
    VECTOR_ONLY_MIN,
    RankInput,
    rank,
    vector_only_ids,
    weak_word_match,
)

pytestmark = pytest.mark.unit

UNMEASURED = 0.10

# query -> the top-3 cosines recorded live
PROBE: dict[str, dict[str, float]] = {
    "what is 12 times 34": {
        "performance-analysis": 0.13,
        "incident-response": 0.13,
        "documentation": 0.10,
    },
    "hi, how are you today?": {
        "api-design": 0.20,
        "performance-analysis": 0.17,
        "documentation": 0.16,
    },
    "my app is sluggish": {
        "performance-analysis": 0.26,
        "api-design": 0.17,
        "security-review": 0.16,
    },
    "why is my program slow? it needs to be faster": {
        "performance-analysis": 0.28,
        "code-review": 0.15,
        "debugging": 0.13,
    },
    "Please do a code review of this function": {
        "code-review": 0.48,
        "security-review": 0.36,
        "performance-analysis": 0.21,
    },
    "we have an incident, the API is returning 500s": {
        "incident-response": 0.39,
        "api-design": 0.31,
        "deploy-safety": 0.20,
    },
    "make sure the release goes out safely": {
        "deploy-safety": 0.44,
        "security-review": 0.24,
        "code-review": 0.22,
    },
    "how do I change a table without losing data": {
        "database-migrations": 0.34,
        "deploy-safety": 0.19,
        "documentation": 0.15,
    },
    "help me design a REST API for orders": {
        "api-design": 0.46,
        "documentation": 0.22,
        "database-migrations": 0.20,
    },
    "write tests for a function that parses dates": {
        "test-engineering": 0.28,
        "debugging": 0.22,
        "code-review": 0.21,
    },
    "can someone look over my pull request": {
        "code-review": 0.41,
        "security-review": 0.34,
        "deploy-safety": 0.23,
    },
    "the database schema needs a new column": {
        "database-migrations": 0.39,
        "api-design": 0.20,
        "documentation": 0.20,
    },
}


def _index() -> CapabilityIndex:
    return CapabilityIndex(
        [
            CapabilityDescriptor(
                id=f"cogentrex.{x.parsed.name}",
                kind="skill",
                name=x.parsed.name,
                description=x.parsed.description,
                triggers=tuple(x.parsed.triggers),
                negative_triggers=tuple(x.parsed.negative_triggers),
                tags=tuple(x.parsed.tags),
                context_cost=x.parsed.context_cost,
                version="1",
                content_hash="a" * 64,
            )
            for x in bundled_skills()
        ]
    )


def _select(query: str) -> list[str]:
    names = [x.parsed.name for x in bundled_skills()]
    recorded = PROBE[query]
    sims = {f"cogentrex.{n}": recorded.get(n, UNMEASURED) for n in names}
    result = select_capabilities(
        _index(),
        SelectionRequest(intent=query, context_budget=1_000_000, limit=3, similarities=sims),
    )
    return [m.descriptor.id.removeprefix("cogentrex.") for m in result.selected]


# ---- the numbers that drove the change -----------------------------------------------------


def test_the_constants_are_what_the_live_run_justified() -> None:
    assert (
        VECTOR_ONLY_FLOOR == 0.25
    )  # correct paraphrases started at 0.26; noise topped out at 0.20
    assert VECTOR_ONLY_MARGIN == 0.05
    assert VECTOR_ONLY_MIN == 0.35  # a skill that is NOT the clear leader still needs the old bar


@pytest.mark.parametrize(
    ("query", "expected_first"),
    [
        ("my app is sluggish", "performance-analysis"),  # 0.26: missed by the old 0.35 bar
        ("why is my program slow? it needs to be faster", "performance-analysis"),  # 0.28
        ("how do I change a table without losing data", "database-migrations"),  # 0.34
        ("can someone look over my pull request", "code-review"),  # no shared word at all
    ],
)
def test_paraphrases_with_no_shared_word_now_find_the_right_skill(
    query: str, expected_first: str
) -> None:
    assert _select(query)[0] == expected_first


@pytest.mark.parametrize("query", ["what is 12 times 34", "hi, how are you today?"])
def test_a_message_about_nothing_selects_nothing(query: str) -> None:
    assert _select(query) == []


@pytest.mark.parametrize(
    ("query", "only"),
    [
        ("my app is sluggish", ["performance-analysis"]),
        ("make sure the release goes out safely", ["deploy-safety"]),
        ("how do I change a table without losing data", ["database-migrations"]),
        ("can someone look over my pull request", ["code-review"]),
        ("write tests for a function that parses dates", ["test-engineering"]),
        ("the database schema needs a new column", ["database-migrations"]),
        ("help me design a REST API for orders", ["api-design"]),
    ],
)
def test_exactly_the_right_skill_is_selected_and_no_noise_rides_along(
    query: str, only: list[str]
) -> None:
    assert _select(query) == only


def test_a_single_shared_word_no_longer_selects_a_skill_the_vector_calls_unrelated() -> None:
    """'REST API for orders' shares one word with database-migrations (cosine 0.20)."""
    selected = _select("help me design a REST API for orders")

    assert "database-migrations" not in selected
    assert "test-engineering" not in selected


def test_the_clear_lexical_matches_are_still_first() -> None:
    assert _select("Please do a code review of this function")[0] == "code-review"
    assert _select("we have an incident, the API is returning 500s")[0] == "incident-response"


# ---- the rules as pure functions -----------------------------------------------------------


def test_the_clear_leader_above_the_floor_qualifies_alone() -> None:
    assert vector_only_ids({"perf": 0.26, "api": 0.17, "doc": 0.10}) == frozenset({"perf"})


def test_a_leader_without_a_margin_does_not_qualify() -> None:
    assert vector_only_ids({"a": 0.28, "b": 0.27}) == frozenset()


def test_a_leader_below_the_floor_does_not_qualify() -> None:
    assert vector_only_ids({"a": 0.24, "b": 0.05}) == frozenset()


def test_the_margin_is_inclusive_and_the_floor_is_inclusive() -> None:
    assert vector_only_ids({"a": 0.25, "b": 0.20}) == frozenset({"a"})
    assert vector_only_ids({"a": 0.2499, "b": 0.0}) == frozenset()


def test_anything_at_the_strict_bar_qualifies_even_when_it_is_not_the_leader() -> None:
    assert vector_only_ids({"a": 0.50, "b": 0.36, "c": 0.35, "d": 0.34}) == frozenset(
        {"a", "b", "c"}
    )


def test_no_similarities_means_nothing_qualifies() -> None:
    assert vector_only_ids({}) == frozenset()


def test_a_single_skill_needs_only_the_floor() -> None:
    assert vector_only_ids({"only": 0.26}) == frozenset({"only"})
    assert vector_only_ids({"only": 0.24}) == frozenset()


def test_negative_similarities_never_qualify() -> None:
    assert vector_only_ids({"a": -0.9, "b": -0.5}) == frozenset()


@pytest.mark.parametrize(
    ("reasons", "sim", "vectors_exist", "weak"),
    [
        (("metadata_overlap:1",), 0.20, True, True),  # one word, vector says unrelated
        (("metadata_overlap:1",), 0.24, True, True),
        (("metadata_overlap:1",), 0.25, True, False),  # at the floor the vector agrees
        (("metadata_overlap:2",), 0.05, True, False),  # two words is a real signal
        (("trigger:code review",), 0.05, True, False),  # a trigger is never "weak"
        (("trigger:x", "metadata_overlap:1"), 0.05, True, False),
        (("metadata_overlap:1",), None, True, False),  # no vector for this skill: no evidence
        (("metadata_overlap:1",), 0.05, False, False),  # no vectors at all: old behaviour
        (("path_scope_match",), 0.05, True, False),
        ((), 0.05, True, False),
    ],
)
def test_weak_word_match_rule(reasons, sim, vectors_exist, weak) -> None:
    assert weak_word_match(reasons, sim, vectors_exist=vectors_exist) is weak


# ---- rank(): the same rules in the standalone ranker ---------------------------------------------


def _rank(items: list[RankInput]):
    selectable, rejected = rank(items)
    return [r.capability_id for r in selectable], [r.capability_id for r in rejected]


def test_rank_selects_the_clear_leader_with_no_lexical_signal() -> None:
    chosen, rejected = _rank(
        [
            RankInput("perf", 0, (), 0.26),
            RankInput("api", 0, (), 0.17),
            RankInput("doc", 0, (), 0.10),
        ]
    )

    assert chosen == ["perf"]
    assert set(rejected) == {"api", "doc"}


def test_rank_drops_a_one_word_match_the_vector_calls_unrelated() -> None:
    chosen, rejected = _rank(
        [
            RankInput("api-design", 100, ("trigger:rest api",), 0.46),
            RankInput("db", 1, ("metadata_overlap:1",), 0.20),
        ]
    )

    assert chosen == ["api-design"]
    assert rejected == ["db"]


def test_rank_keeps_a_one_word_match_when_there_are_no_vectors_at_all() -> None:
    chosen, _ = _rank([RankInput("db", 1, ("metadata_overlap:1",), None)])

    assert chosen == ["db"]


def test_pins_and_forced_choices_ignore_all_of_this() -> None:
    chosen, _ = _rank(
        [
            RankInput("pinned", 0, (), 0.01, pinned=True),
            RankInput("forced", 0, (), 0.01, forced=True),
        ]
    )

    assert chosen == ["forced", "pinned"]
