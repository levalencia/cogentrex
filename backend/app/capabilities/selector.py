"""Deterministic policy-first capability selection with context budgeting."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from app.capabilities.index import CapabilityIndex
from app.capabilities.models import CapabilityDescriptor, PermissionDecision
from app.skills.ranking import MIN_SIMILARITY, VECTOR_SCALE, vector_only_ids, weak_word_match

_WORD_RE = re.compile(r"[a-z0-9]+")

# Function words carry no evidence that a capability is relevant. Metadata overlap used to count
# them, so "write tests for this parser" selected a code-review skill whose description merely
# contained the word "for". They are ignored when counting overlap; trigger phrases are unaffected.
_STOP_WORDS = frozenset(
    {
        "a", "about", "after", "all", "also", "an", "and", "any", "are", "as", "at", "be",
        "been", "but", "by", "can", "do", "does", "for", "from", "has", "have", "how", "i",
        "if", "in", "into", "is", "it", "its", "me", "my", "no", "not", "of", "on", "or",
        "our", "please", "so", "that", "the", "their", "them", "then", "there", "these",
        "this", "those", "to", "up", "us", "use", "was", "we", "were", "what", "when",
        "where", "which", "who", "why", "will", "with", "would", "you", "your",
    }
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class SelectionRequest:
    intent: str
    pinned_ids: frozenset[str] = frozenset()
    current_path: str | None = None
    permission_decisions: Mapping[str, PermissionDecision | str] = field(
        default_factory=lambda: MappingProxyType({})
    )
    context_budget: int = 0
    limit: int | None = None
    # Cosine similarity of the request to each capability (id -> value). Optional: with none, the
    # selector is purely lexical, exactly as before. See app/skills/ranking.py for the rules.
    similarities: Mapping[str, float] = field(default_factory=lambda: MappingProxyType({}))
    # Capabilities the user explicitly chose for THIS request. Outranks a pin, but never the
    # exclusion rules (permission, negative trigger, path scope) or the context budget.
    forced_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if self.context_budget < 0:
            raise ValueError("context_budget must be non-negative")
        if self.limit is not None and self.limit < 0:
            raise ValueError("limit must be non-negative")


@dataclass(frozen=True, slots=True)
class CapabilityMatch:
    descriptor: CapabilityDescriptor
    score: int
    reasons: tuple[str, ...]
    requires_approval: bool = False


@dataclass(frozen=True, slots=True)
class SelectionResult:
    selected: tuple[CapabilityMatch, ...]
    rejected: tuple[CapabilityMatch, ...]
    hidden_ids: tuple[str, ...]
    context_cost: int


def select_capabilities(index: CapabilityIndex, request: SelectionRequest) -> SelectionResult:
    """Filter deny before visibility, then score and budget visible descriptors."""
    intent = _normalize(request.intent)
    intent_words = set(_WORD_RE.findall(intent))
    hidden: list[str] = []
    candidates: list[CapabilityMatch] = []
    rejected: list[CapabilityMatch] = []
    # Which capabilities may be selected on their vector alone is decided across ALL of them
    # (the leader and its margin), so it is computed once, not per descriptor.
    leaders = vector_only_ids(dict(request.similarities))

    for descriptor in index.all():
        if not descriptor.enabled:
            hidden.append(descriptor.id)
            continue
        decisions = {
            permission: PermissionDecision(request.permission_decisions.get(permission, "deny"))
            for permission in descriptor.required_permissions
        }
        if any(value is PermissionDecision.DENY for value in decisions.values()):
            hidden.append(descriptor.id)
            continue
        negative = next(
            (
                trigger
                for trigger in descriptor.negative_triggers
                if _contains_phrase(intent, _normalize(trigger))
            ),
            None,
        )
        if negative is not None:
            rejected.append(CapabilityMatch(descriptor, 0, (f"negative_trigger:{negative}",)))
            continue
        if not _path_matches(descriptor.path_scopes, request.current_path):
            rejected.append(CapabilityMatch(descriptor, 0, ("path_scope",)))
            continue

        reasons: list[str] = []
        score = descriptor.priority
        forced = descriptor.id in request.forced_ids
        if forced:
            score += 20_000
            reasons.append("user_selected")
        if descriptor.id in request.pinned_ids:
            score += 10_000
            reasons.append("project_pin")
        for trigger in descriptor.triggers:
            normalized = _normalize(trigger)
            if normalized and _contains_phrase(intent, normalized):
                score += 100 + len(_WORD_RE.findall(normalized)) * 10
                reasons.append(f"trigger:{trigger}")
        metadata_words = set(
            _WORD_RE.findall(
                _normalize(
                    f"{descriptor.name} {descriptor.description} {' '.join(descriptor.tags)}"
                )
            )
        )
        overlap = len((intent_words - _STOP_WORDS) & metadata_words)
        if overlap:
            score += overlap
            reasons.append(f"metadata_overlap:{overlap}")
        if descriptor.path_scopes:
            score += 25
            reasons.append("path_scope_match")
        similarity = request.similarities.get(descriptor.id)
        useful = similarity if similarity is not None and similarity >= MIN_SIMILARITY else 0.0
        if useful > 0:
            score += round(useful * VECTOR_SCALE)
            reasons.append(f"vector:{useful:.2f}")
        asking = tuple(key for key, value in decisions.items() if value is PermissionDecision.ASK)
        reasons.extend(f"permission_ask:{key}" for key in asking)
        match = CapabilityMatch(descriptor, score, tuple(reasons), bool(asking))
        # A capability reached ONLY by a vector (no trigger, no word overlap, not pinned or chosen)
        # must be the clear leader or clear the strict bar; one weak signal is how unrelated skills
        # got selected before. And a single shared word that the vector contradicts is not enough.
        lexical = any(r.startswith(("trigger:", "metadata_overlap:")) for r in reasons)
        pinned_or_chosen = forced or descriptor.id in request.pinned_ids
        weak_vector_only = (
            not lexical and not pinned_or_chosen and score > 0 and descriptor.id not in leaders
        )
        weak_words = not pinned_or_chosen and weak_word_match(
            reasons, similarity, vectors_exist=bool(request.similarities)
        )
        if score > 0 and not weak_vector_only and not weak_words:
            candidates.append(match)
        else:
            rejected.append(CapabilityMatch(descriptor, 0, ("not_relevant",), bool(asking)))

    candidates.sort(key=lambda item: (-item.score, item.descriptor.id))
    selected: list[CapabilityMatch] = []
    spent = 0
    for match in candidates:
        if request.limit is not None and len(selected) >= request.limit:
            rejected.append(
                CapabilityMatch(
                    match.descriptor, match.score, ("selection_limit",), match.requires_approval
                )
            )
        elif spent + match.descriptor.context_cost > request.context_budget:
            rejected.append(
                CapabilityMatch(
                    match.descriptor, match.score, ("context_budget",), match.requires_approval
                )
            )
        else:
            selected.append(match)
            spent += match.descriptor.context_cost
    rejected.sort(key=lambda item: item.descriptor.id)
    return SelectionResult(tuple(selected), tuple(rejected), tuple(sorted(hidden)), spent)


def _normalize(value: str) -> str:
    return " ".join(_WORD_RE.findall(value.casefold()))


def _contains_phrase(text: str, phrase: str) -> bool:
    return bool(phrase) and f" {phrase} " in f" {text} "


def _path_matches(scopes: tuple[str, ...], current_path: str | None) -> bool:
    if not scopes:
        return True
    if current_path is None:
        return False
    normalized = current_path.replace("\\", "/").strip("/")
    if ".." in normalized.split("/"):
        return False
    return any(
        scope == "." or normalized == scope or normalized.startswith(f"{scope}/")
        for scope in scopes
    )
