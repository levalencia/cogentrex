"""Hybrid skill ranking: lexical score plus vector similarity, with explicit, testable rules.

Pure functions only: no database, no provider, no clock. The service layer supplies vectors.

Design (mirrors the agent-god-mode worker, tightened):

* the lexical selector stays the authority on EXCLUSION: a negative trigger, a disabled skill or a
  path-scope mismatch removes a skill no matter how similar its vector is;
* a vector similarity below ``MIN_SIMILARITY`` is noise and contributes nothing, so an unrelated
  skill is never selected merely because every vector has some positive cosine;
* a skill reached only through its vector (no trigger, no word overlap) qualifies in one of two
  ways: it is the CLEAR LEADER (at least ``VECTOR_ONLY_FLOOR`` and ``VECTOR_ONLY_MARGIN`` ahead of
  the runner-up), or it reaches the strict ``VECTOR_ONLY_MIN``. A fixed bar alone was wrong on
  real vectors: correct paraphrases scored 0.26 to 0.34 while the noise stayed at or below 0.20;
* a single shared word is weak evidence. When vectors exist and this skill's vector says
  "unrelated" (below the floor), the word match alone no longer selects it;
* pins and forced choices outrank everything and are never filtered by similarity.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

MIN_SIMILARITY = 0.20  # below this a similarity is treated as zero (the agent-god-mode threshold)
# Tuned on a live run (text-embedding-3-small, 12 queries x 10 skills): correct matches scored
# 0.26 to 0.48, noise at most 0.20. See tests/unit/test_skill_vector_real_numbers.py.
VECTOR_ONLY_FLOOR = 0.25  # the clear leader of a vector-only match must reach this
VECTOR_ONLY_MARGIN = 0.05  # ...and be this far ahead of the next skill
VECTOR_ONLY_MIN = 0.35  # a skill that is not the clear leader still needs this
VECTOR_SCALE = 100  # similarity 1.0 is worth about one trigger phrase


class VectorDimensionError(ValueError):
    """Two vectors with different lengths were compared (different embedding models)."""


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine similarity in [-1, 1]. 0.0 for a zero vector. Raises on a length mismatch."""
    if len(a) != len(b):
        raise VectorDimensionError(f"vector length {len(a)} does not match {len(b)}")
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    value = dot / (norm_a * norm_b)
    return max(-1.0, min(1.0, value))


def effective_similarity(similarity: float) -> float:
    """Similarity as the ranker uses it: values under the noise floor count as zero."""
    return similarity if similarity >= MIN_SIMILARITY else 0.0


def embedding_text(
    *, name: str, description: str, triggers: Sequence[str] = (), tags: Sequence[str] = ()
) -> str:
    """The text that represents a skill in vector space (name, description, triggers, tags).

    Deterministic and bounded, so the same skill always embeds the same string and a long trigger
    list cannot blow past an embedding model's input limit.
    """
    parts = [f"Name: {name}", f"Description: {description}"]
    if triggers:
        parts.append("Use when: " + "; ".join(triggers))
    if tags:
        parts.append("Tags: " + ", ".join(tags))
    return "\n".join(parts)[:4000]


@dataclass(frozen=True, slots=True)
class RankInput:
    capability_id: str
    lexical_score: int
    lexical_reasons: tuple[str, ...]
    similarity: float | None  # None = no vector available for this skill
    excluded: bool = False  # negative trigger / path scope / disabled: never selectable
    pinned: bool = False
    forced: bool = False


@dataclass(frozen=True, slots=True)
class Ranked:
    capability_id: str
    score: int
    reasons: tuple[str, ...]
    similarity: float | None


def _has_lexical_signal(reasons: Sequence[str]) -> bool:
    return any(r.startswith(("trigger:", "metadata_overlap:")) for r in reasons)


def vector_only_ids(similarities: Mapping[str, float]) -> frozenset[str]:
    """Ids that may be selected on their vector alone.

    * every skill at or above ``VECTOR_ONLY_MIN`` qualifies;
    * the single best skill also qualifies when it reaches ``VECTOR_ONLY_FLOOR`` and leads the
      runner-up by at least ``VECTOR_ONLY_MARGIN`` (a lone skill only needs the floor).

    A leader needs a margin because the margin is what separates "this one is clearly it" from "a
    cluster of similar-looking skills", where picking one would be a coin flip.
    """
    if not similarities:
        return frozenset()
    ordered = sorted(similarities.items(), key=lambda kv: (-kv[1], kv[0]))
    qualified = {key for key, value in ordered if value >= VECTOR_ONLY_MIN}
    best_key, best = ordered[0]
    runner_up = ordered[1][1] if len(ordered) > 1 else None
    # round() guards the boundary: 0.25 - 0.20 is 0.04999999999999999 in binary floating point
    if best >= VECTOR_ONLY_FLOOR and (
        runner_up is None or round(best - runner_up, 6) >= VECTOR_ONLY_MARGIN
    ):
        qualified.add(best_key)
    return frozenset(qualified)


def weak_word_match(
    reasons: Sequence[str], similarity: float | None, *, vectors_exist: bool
) -> bool:
    """True when the ONLY lexical evidence is one shared word and the vector says "unrelated".

    One shared word with no trigger is the weakest signal there is; before vectors existed it was
    all there was, so it is kept when there are no vectors to contradict it. Two or more words, a
    trigger, or a path scope are real evidence and are never called weak here.
    """
    if not vectors_exist or similarity is None:
        return False
    if any(r.startswith(("trigger:", "path_scope_match")) for r in reasons):
        return False
    overlaps = [r for r in reasons if r.startswith("metadata_overlap:")]
    if len(overlaps) != 1 or overlaps[0] != "metadata_overlap:1":
        return False
    return similarity < VECTOR_ONLY_FLOOR


def rank(items: Sequence[RankInput]) -> tuple[list[Ranked], list[Ranked]]:
    """Return ``(selectable, rejected)``, both ordered best first with a stable tie-break."""
    selectable: list[Ranked] = []
    rejected: list[Ranked] = []
    known = {i.capability_id: i.similarity for i in items if i.similarity is not None}
    leaders = vector_only_ids(known)
    for item in items:
        sim = item.similarity
        useful = effective_similarity(sim) if sim is not None else 0.0
        reasons = list(item.lexical_reasons)
        score = item.lexical_score
        if item.excluded:
            rejected.append(Ranked(item.capability_id, 0, tuple(reasons), sim))
            continue
        if item.forced:
            score += 20_000
            reasons.append("user_selected")
        if item.pinned:
            score += 10_000
            if "project_pin" not in reasons:
                reasons.append("project_pin")
        if useful > 0:
            score += round(useful * VECTOR_SCALE)
            reasons.append(f"vector:{useful:.2f}")
        override = item.forced or item.pinned
        weak_vector_only = (
            not override
            and not _has_lexical_signal(item.lexical_reasons)
            and item.capability_id not in leaders
        )
        weak_words = not override and weak_word_match(
            item.lexical_reasons, sim, vectors_exist=bool(known)
        )
        if score <= 0 or weak_vector_only or weak_words:
            rejected.append(Ranked(item.capability_id, 0, ("not_relevant",), sim))
        else:
            selectable.append(Ranked(item.capability_id, score, tuple(reasons), sim))
    order = lambda r: (-r.score, r.capability_id)  # noqa: E731 - tiny, used twice
    selectable.sort(key=order)
    rejected.sort(key=lambda r: r.capability_id)
    return selectable, rejected


def best_vector_scores(
    query: Sequence[float], vectors: Mapping[str, Sequence[float]]
) -> dict[str, float]:
    """Similarity of the query to each stored vector. A mismatched dimension is skipped, not fatal.

    Vectors from a different embedding model have a different length; comparing them would be
    meaningless, so they are left out and the skill falls back to its lexical score.
    """
    scores: dict[str, float] = {}
    for key, vector in vectors.items():
        try:
            scores[key] = cosine(query, vector)
        except VectorDimensionError:
            continue
    return scores
