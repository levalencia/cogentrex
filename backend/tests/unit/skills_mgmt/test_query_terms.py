# ruff: noqa: E501
"""Catalog query terms: turn what a person types into the words worth searching for.

Rules, written before the code:

* a query is split into lower-case words; punctuation separates words, and the characters ``%`` and ``_``
  are never wildcards (they are dropped, so a search for ``%`` finds nothing instead of everything);
* filler words ("I want skills to start a new project") carry no topic and are removed, but a query made
  ONLY of filler keeps its words, so the search still does something;
* each word is reduced to a short stem ("engineering" -> "engineer", "practices" -> "practic") so the
  plain-text match finds the other forms of the same word;
* duplicates are removed, order is kept, and there is a hard cap on the number of terms;
* short technical words stay: ``oop``, ``ci``, ``go``, ``c#`` are not filler;
* the function is pure and total: it never raises and never returns an empty term.
"""

from __future__ import annotations

import pytest

from app.skills.query_terms import MAX_TERMS, stem, terms_of

pytestmark = pytest.mark.unit


def test_a_plain_phrase_becomes_its_words() -> None:
    assert terms_of("software engineering") == ["software", "engineer"]


def test_case_and_punctuation_do_not_matter() -> None:
    assert terms_of("Python, SvelteKit!  (Testing)") == terms_of("python sveltekit testing")


def test_filler_words_are_removed_from_a_long_request() -> None:
    sentence = (
        "I want skills to start a new project in python and svelte with the best practices, "
        "dependency injection, observability, performance, logging OOP, SOLID Principles, best github practices"
    )

    found = terms_of(sentence)

    for word in (
        "python",
        "svelte",
        "dependency",
        "injection",
        "observability",
        "performance",
        "logging",
        "oop",
        "solid",
        "github",
    ):
        assert any(t == stem(word) for t in found), word
    for filler in ("i", "want", "to", "a", "in", "and", "the", "with"):
        assert filler not in found


def test_a_query_of_only_filler_keeps_its_words() -> None:
    assert terms_of("the new one") != []


def test_short_technical_words_are_not_filler() -> None:
    assert "oop" in terms_of("oop in python")
    assert "ci" in terms_of("ci pipeline")
    assert "go" in terms_of("go services")


def test_duplicates_are_removed_and_order_is_kept() -> None:
    assert terms_of("python svelte python svelte testing") == ["python", "svelte", "test"]


def test_there_is_a_cap_on_the_number_of_terms() -> None:
    many = " ".join(f"topic{n}" for n in range(100))

    assert len(terms_of(many)) == MAX_TERMS


def test_sql_wildcards_are_never_terms() -> None:
    assert terms_of("%") == []
    assert terms_of("_") == []
    assert terms_of("100%") == ["100"]
    assert "_" not in "".join(terms_of("snake_case names"))


def test_empty_and_blank_queries_have_no_terms() -> None:
    assert terms_of("") == []
    assert terms_of("   ") == []
    assert terms_of(None) == []


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("engineering", "engineer"),
        ("engineer", "engineer"),
        ("practices", "practic"),
        (
            "practice",
            "practice",
        ),  # a prefix of "practices", which is what the substring match needs
        ("software", "software"),
        ("svelte", "svelte"),
        ("testing", "test"),
        ("tests", "test"),
        ("python", "python"),
        ("observability", "observability"),
        ("logging", "logg"),
        ("class", "class"),
        ("ci", "ci"),
    ],
)
def test_stemming_is_small_and_predictable(word: str, expected: str) -> None:
    assert stem(word) == expected


def test_stemming_never_returns_an_empty_string() -> None:
    for word in ("s", "es", "ing", "ings", "ses"):
        assert stem(word) != ""
