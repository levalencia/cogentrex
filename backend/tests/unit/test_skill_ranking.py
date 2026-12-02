"""Pure hybrid-ranking rules: no database, no provider, no model.

Written against the rules in ``app/skills/ranking.py``. The service layer that supplies vectors
is tested separately; here every rule is checked with hand-built numbers so a change to a
threshold or a weight fails a named test.
"""

from __future__ import annotations

import math
import random

import pytest

from app.skills.ranking import (
    MIN_SIMILARITY,
    VECTOR_ONLY_MIN,
    RankInput,
    VectorDimensionError,
    best_vector_scores,
    cosine,
    effective_similarity,
    embedding_text,
    rank,
)

pytestmark = pytest.mark.unit


def item(cid: str, *, lex: int = 0, reasons=(), sim=None, **flags) -> RankInput:
    return RankInput(cid, lex, tuple(reasons), sim, **flags)


def ids(ranked) -> list[str]:
    return [r.capability_id for r in ranked]


# ---- cosine ----------------------------------------------------------------------------------


def test_cosine_of_identical_vectors_is_one() -> None:
    assert cosine([1, 2, 3], [1, 2, 3]) == pytest.approx(1.0)


def test_cosine_of_orthogonal_vectors_is_zero() -> None:
    assert cosine([1, 0], [0, 1]) == pytest.approx(0.0)


def test_cosine_of_opposite_vectors_is_minus_one() -> None:
    assert cosine([1, 1], [-1, -1]) == pytest.approx(-1.0)


def test_cosine_ignores_magnitude() -> None:
    assert cosine([1, 2], [10, 20]) == pytest.approx(1.0)


def test_cosine_of_a_zero_vector_is_zero_not_an_error() -> None:
    assert cosine([0, 0], [1, 1]) == 0.0
    assert cosine([1, 1], [0, 0]) == 0.0


def test_cosine_rejects_different_lengths_instead_of_truncating() -> None:
    with pytest.raises(VectorDimensionError):
        cosine([1, 2, 3], [1, 2])


def test_cosine_is_symmetric_and_bounded_for_random_vectors() -> None:
    rng = random.Random(3)
    for _ in range(300):
        a = [rng.uniform(-1, 1) for _ in range(16)]
        b = [rng.uniform(-1, 1) for _ in range(16)]
        value = cosine(a, b)
        assert -1.0 <= value <= 1.0
        assert math.isclose(value, cosine(b, a), abs_tol=1e-12)


# ---- the noise floor -------------------------------------------------------------------------


def test_a_similarity_under_the_floor_counts_as_zero() -> None:
    assert effective_similarity(MIN_SIMILARITY - 0.01) == 0.0
    assert effective_similarity(MIN_SIMILARITY) == MIN_SIMILARITY
    assert effective_similarity(0.9) == 0.9


def test_a_negative_similarity_counts_as_zero() -> None:
    assert effective_similarity(-0.8) == 0.0


# ---- ranking ---------------------------------------------------------------------------------


def test_an_unrelated_skill_with_a_small_similarity_is_not_selected() -> None:
    selectable, rejected = rank([item("a", sim=0.12)])

    assert selectable == []
    assert rejected[0].reasons == ("not_relevant",)


def test_a_skill_reached_only_by_a_strong_vector_is_selected_with_its_reason() -> None:
    selectable, _ = rank([item("perf", sim=0.62)])

    assert ids(selectable) == ["perf"]
    assert selectable[0].reasons == ("vector:0.62",)


def test_vector_only_needs_the_stricter_bar() -> None:
    selectable, rejected = rank(
        [item("weak", sim=VECTOR_ONLY_MIN - 0.01), item("ok", sim=VECTOR_ONLY_MIN)]
    )

    assert ids(selectable) == ["ok"]
    assert ids(rejected) == ["weak"]


def test_a_lexical_hit_needs_no_vector_at_all() -> None:
    selectable, _ = rank([item("cr", lex=120, reasons=("trigger:code review",), sim=None)])

    assert ids(selectable) == ["cr"]


def test_a_lexical_hit_plus_a_modest_similarity_is_selected_even_below_the_vector_only_bar() -> (
    None
):
    selectable, _ = rank([item("cr", lex=120, reasons=("trigger:code review",), sim=0.25)])

    assert ids(selectable) == ["cr"]


def test_the_vector_adds_to_the_lexical_score() -> None:
    plain, _ = rank([item("cr", lex=120, reasons=("trigger:x",))])
    boosted, _ = rank([item("cr", lex=120, reasons=("trigger:x",), sim=0.8)])

    assert boosted[0].score == plain[0].score + 80


def test_ranking_puts_the_stronger_combined_score_first() -> None:
    selectable, _ = rank(
        [
            item("lexical-only", lex=120, reasons=("trigger:x",)),
            item("both", lex=120, reasons=("trigger:x",), sim=0.9),
            item("vector-only", sim=0.5),
        ]
    )

    assert ids(selectable) == ["both", "lexical-only", "vector-only"]


def test_ties_break_by_id_so_the_result_is_deterministic() -> None:
    selectable, _ = rank(
        [item("b", lex=50, reasons=("trigger:x",)), item("a", lex=50, reasons=("trigger:x",))]
    )

    assert ids(selectable) == ["a", "b"]


def test_an_excluded_skill_is_rejected_even_with_a_perfect_vector() -> None:
    selectable, rejected = rank(
        [item("neg", reasons=("negative_trigger:do not review",), sim=1.0, excluded=True)]
    )

    assert selectable == []
    assert rejected[0].reasons == ("negative_trigger:do not review",)


def test_an_excluded_skill_stays_rejected_when_pinned_or_forced() -> None:
    """Pins and picks outrank the ranking, but never the exclusion rules."""
    selectable, _ = rank([item("x", excluded=True, pinned=True, forced=True, sim=1.0)])

    assert selectable == []


def test_a_pin_selects_regardless_of_similarity() -> None:
    selectable, _ = rank([item("p", pinned=True, sim=0.0)])

    assert ids(selectable) == ["p"]
    assert "project_pin" in selectable[0].reasons


def test_a_forced_skill_is_selected_with_a_clear_reason_and_outranks_a_pin() -> None:
    selectable, _ = rank([item("pin", pinned=True), item("pick", forced=True)])

    assert ids(selectable) == ["pick", "pin"]
    assert "user_selected" in selectable[0].reasons


def test_the_project_pin_reason_is_not_duplicated() -> None:
    selectable, _ = rank([item("p", pinned=True, reasons=("project_pin",))])

    assert selectable[0].reasons.count("project_pin") == 1


def test_no_vector_for_a_skill_falls_back_to_lexical_only() -> None:
    selectable, rejected = rank(
        [item("has", lex=120, reasons=("trigger:x",), sim=None), item("none", lex=0, sim=None)]
    )

    assert ids(selectable) == ["has"]
    assert ids(rejected) == ["none"]


def test_empty_input_gives_empty_output() -> None:
    assert rank([]) == ([], [])


# ---- query vs stored vectors -----------------------------------------------------------------


def test_best_vector_scores_scores_every_matching_vector() -> None:
    scores = best_vector_scores([1.0, 0.0], {"a": [1.0, 0.0], "b": [0.0, 1.0]})

    assert scores == {"a": pytest.approx(1.0), "b": pytest.approx(0.0)}


def test_vectors_of_a_different_dimension_are_skipped_not_fatal() -> None:
    scores = best_vector_scores([1.0, 0.0], {"ok": [1.0, 0.0], "other-model": [1.0, 0.0, 0.0]})

    assert set(scores) == {"ok"}


def test_no_stored_vectors_gives_no_scores() -> None:
    assert best_vector_scores([1.0], {}) == {}


# ---- what is embedded ------------------------------------------------------------------------


def test_the_embedding_text_has_name_description_triggers_and_tags() -> None:
    text = embedding_text(
        name="perf",
        description="Measure speed",
        triggers=("benchmark", "optimize"),
        tags=("performance",),
    )

    assert text == (
        "Name: perf\nDescription: Measure speed\nUse when: benchmark; optimize\nTags: performance"
    )


def test_the_embedding_text_omits_empty_sections() -> None:
    assert embedding_text(name="a", description="b") == "Name: a\nDescription: b"


def test_the_embedding_text_is_deterministic_and_bounded() -> None:
    long = embedding_text(name="a", description="d" * 10_000, triggers=("t",) * 50)

    assert len(long) == 4000
    assert long == embedding_text(name="a", description="d" * 10_000, triggers=("t",) * 50)
