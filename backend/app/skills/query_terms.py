"""Catalog query terms: turn what a person types into the words worth searching for.

The catalog search used to look for the whole phrase, in order, inside the name and description.
That finds nothing for "software engineering" unless a skill says exactly that, and nothing at all
for a sentence such as "I want skills to start a new project in python and svelte". This module is
the first half of the fix: it reduces a query to its topic words. The repository then matches each
word on its own, so word order and word form stop mattering.

Pure and total: no database, no network, no clock.
Tests: ``tests/unit/skills_mgmt/test_query_terms.py``.
"""

from __future__ import annotations

import re

MAX_TERMS = 12

# Words that say how to ask, not what to ask about. Kept short on purpose: a technical word that
# looks like filler ("go", "ci", "oop") must not be here, so only words that are filler in every
# engineering context are listed.
_FILLER = frozenset(
    (
        "a",
        "about",
        "all",
        "also",
        "am",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "begin",
        "being",
        "best",
        "better",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "done",
        "each",
        "every",
        "find",
        "for",
        "from",
        "get",
        "give",
        "good",
        "great",
        "had",
        "has",
        "have",
        "having",
        "help",
        "here",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "just",
        "like",
        "look",
        "looking",
        "make",
        "may",
        "me",
        "might",
        "mine",
        "more",
        "most",
        "much",
        "must",
        "my",
        "need",
        "needed",
        "needs",
        "new",
        "nor",
        "of",
        "on",
        "one",
        "ones",
        "onto",
        "or",
        "our",
        "over",
        "per",
        "please",
        "project",
        "projects",
        "shall",
        "should",
        "show",
        "skill",
        "skills",
        "so",
        "some",
        "start",
        "starting",
        "stuff",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "thing",
        "things",
        "this",
        "those",
        "to",
        "under",
        "up",
        "us",
        "use",
        "used",
        "using",
        "very",
        "via",
        "want",
        "wanted",
        "wants",
        "was",
        "way",
        "ways",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "whom",
        "why",
        "will",
        "with",
        "without",
        "would",
        "you",
        "your",
    )
)

_WORD = re.compile(r"[a-z0-9#+.]+")
_SUFFIXES = ("ings", "ing", "ies", "es", "s")


def stem(word: str) -> str:
    """A deliberately small stemmer: enough to match the forms of a word, never an empty string.

    "engineering" and "engineer" meet at "engineer"; "practices" and "practice" meet at "practic";
    short words and words that end in "ss" are left alone ("class" must not become "clas").
    """
    word = word.lower()
    if len(word) <= 3 or word.endswith("ss"):
        return word
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def terms_of(query: str | None) -> list[str]:
    """The stems worth searching for, in the order they were typed, without repeats."""
    if not query or not query.strip():
        return []
    words = [w.strip(".") for w in _WORD.findall(query.lower())]
    words = [w for w in words if w]
    topic = [w for w in words if w not in _FILLER]
    chosen = topic or words  # a query made only of filler keeps its words
    seen: dict[str, None] = {}
    for word in chosen:
        seen.setdefault(stem(word), None)
        if len(seen) >= MAX_TERMS:
            break
    return list(seen)
