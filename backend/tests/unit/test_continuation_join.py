"""Joining the pieces of a reply that was cut at the output cap and then continued.

Observed live on Claude Opus 4.6: asked to "continue exactly where it stopped", the model drops the
whitespace at the boundary (``50: fifty`` + ``51: fifty-one`` joined as ``50: fifty51: fifty-one``,
8 of 12 seams across four trials). So the continuation asks the model to repeat the last words it
wrote, and the join removes that overlap. Pure functions, deterministic.
"""

from __future__ import annotations

import pytest

from app.runtime.output_limit import (
    MAX_OVERLAP_CHARS,
    continue_instruction,
    join_continuation,
    tail_for_overlap,
)

# ---- tail_for_overlap: what the model is asked to repeat -------------------------------------


@pytest.mark.unit
def test_a_long_text_yields_whole_words_from_its_end() -> None:
    text = " ".join(f"word{i:03d}" for i in range(200))  # far longer than the overlap budget
    tail = tail_for_overlap(text)

    assert text.endswith(tail)
    assert 0 < len(tail) <= MAX_OVERLAP_CHARS
    assert tail.startswith("word"), "the tail must begin at a word boundary, not mid-word"
    assert tail.split()[-1] == "word199"


@pytest.mark.unit
def test_tail_of_a_short_text_is_all_of_it() -> None:
    assert tail_for_overlap("hello world") == "hello world"


@pytest.mark.unit
def test_tail_never_exceeds_the_overlap_budget() -> None:
    text = "word " * 400
    assert len(tail_for_overlap(text)) <= MAX_OVERLAP_CHARS


@pytest.mark.unit
def test_tail_of_a_single_very_long_token_is_still_bounded() -> None:
    assert 0 < len(tail_for_overlap("x" * 5000)) <= MAX_OVERLAP_CHARS


@pytest.mark.unit
def test_tail_of_empty_or_whitespace_is_empty() -> None:
    assert tail_for_overlap("") == ""
    assert tail_for_overlap("   \n  ") == ""


@pytest.mark.unit
def test_tail_keeps_internal_newlines_because_they_are_part_of_the_seam() -> None:
    assert tail_for_overlap("1: one\n2: two\n3: three") == "1: one\n2: two\n3: three"


# ---- continue_instruction ---------------------------------------------------------------------


@pytest.mark.unit
def test_instruction_quotes_the_tail_and_asks_for_it_back_first() -> None:
    text = continue_instruction("5: five\n6: si")

    assert "5: five\n6: si" in text
    assert "repeat" in text.lower()
    assert "cut off" in text.lower()


@pytest.mark.unit
def test_instruction_without_a_tail_falls_back_to_the_plain_form() -> None:
    text = continue_instruction("")

    assert "continue" in text.lower()
    assert "<<<" not in text, "no quoted tail when there is nothing to quote"
    assert "word for word" not in text.lower()


# ---- join_continuation: removing the overlap -------------------------------------------------


@pytest.mark.unit
def test_exact_overlap_is_removed() -> None:
    assert join_continuation("alpha beta gamma", "beta gamma delta") == "alpha beta gamma delta"


@pytest.mark.unit
def test_the_live_failure_case_a_cut_mid_word_is_repaired() -> None:
    """The model repeated the tail, so the join is clean even though the cut was mid-word."""
    before = "49: forty-nine\n50: fifty\n51: fifty-o"
    after = "50: fifty\n51: fifty-one\n52: fifty-two"

    assert join_continuation(before, after) == (
        "49: forty-nine\n50: fifty\n51: fifty-one\n52: fifty-two"
    )


@pytest.mark.unit
def test_longest_overlap_wins() -> None:
    assert join_continuation("a b a b", "a b a b c") == "a b a b c"


@pytest.mark.unit
def test_overlap_is_only_taken_at_the_very_end_of_the_existing_text() -> None:
    """A repeated phrase earlier in the text must not be mistaken for the seam."""
    before = "the cat sat. the dog ran. the cat"
    after = "the cat slept."

    assert join_continuation(before, after) == "the cat sat. the dog ran. the cat slept."


@pytest.mark.unit
def test_no_overlap_means_a_plain_join_with_no_invented_whitespace() -> None:
    assert join_continuation("foo", "bar") == "foobar"


@pytest.mark.unit
def test_no_overlap_keeps_whitespace_the_model_did_send() -> None:
    assert join_continuation("foo", " bar") == "foo bar"
    assert join_continuation("foo\n", "bar") == "foo\nbar"


@pytest.mark.unit
def test_leading_whitespace_before_a_repeated_tail_is_tolerated() -> None:
    assert join_continuation("alpha beta", "\nalpha beta gamma") == "alpha beta gamma"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        # The model repeated a SHORT last word (one character), exactly as it was asked to.
        ("so I", "I think", "so I think"),
        ("it is a", "a test", "it is a test"),
        ("see x", "x is 3", "see x is 3"),
        ("a b", "b c", "a b c"),
        ("go b", "b is", "go b is"),
        # a one-character "word" need not be a letter: dashes and symbols are real last tokens
        ("a -", "- b", "a - b"),
        ("done ☃", "☃ next", "done ☃ next"),
        ("x 1", "1 2", "x 1 2"),
    ],
)
def test_a_repeated_one_character_last_word_is_still_removed(
    before: str, after: str, expected: str
) -> None:
    """Regression, found by checking the deployed container: a repeated tail of one character
    ('I', 'a', 'x') was below the overlap floor, so 'so I' + 'I think' became 'so II think'."""
    assert join_continuation(before, after) == expected


@pytest.mark.unit
def test_a_mid_word_coincidence_is_not_eaten_as_an_overlap() -> None:
    """A shared LETTER inside a word is not a repeated tail: the overlap must start at a word
    boundary in the old text."""
    assert join_continuation("the end", "e of it") == "the ende of it"
    assert join_continuation("foo bar", "r baz") == "foo barr baz"


@pytest.mark.unit
def test_a_whole_new_piece_that_equals_the_tail_adds_nothing() -> None:
    assert join_continuation("alpha beta", "alpha beta") == "alpha beta"


@pytest.mark.unit
def test_empty_inputs() -> None:
    assert join_continuation("", "abc") == "abc"
    assert join_continuation("abc", "") == "abc"
    assert join_continuation("", "") == ""


@pytest.mark.unit
def test_overlap_search_is_bounded() -> None:
    """A huge existing text must not make the join quadratic."""
    before = "word " * 200_000
    after = "word word new"
    result = join_continuation(before, after)

    assert result.endswith("new")
    assert len(result) < len(before) + len(after)


@pytest.mark.unit
def test_unicode_is_handled() -> None:
    assert join_continuation("héllo wörld ñandú", "wörld ñandú ☃") == "héllo wörld ñandú ☃"


# ---- text that ends in whitespace (lists, code, paragraphs) ----------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    ("existing", "added", "expected"),
    [
        # model supplies the newline itself: it must not become a blank line
        ("1: one\n2: two\n3: three\n", "\n4: four\n", "1: one\n2: two\n3: three\n4: four\n"),
        # model carries straight on: the newline that was already there is kept
        ("1: one\n2: two\n3: three\n", "4: four\n", "1: one\n2: two\n3: three\n4: four\n"),
        # model adds a blank line where one already exists: still exactly one blank line
        ("alpha beta gamma\n\n", "\n\ndelta", "alpha beta gamma\n\ndelta"),
        ("alpha beta gamma\n\n", "delta", "alpha beta gamma\n\ndelta"),
        # model asks for MORE whitespace than was shown: the extra is added
        (
            "def f():\n    return 1\n",
            "\n\ndef g():\n    pass\n",
            "def f():\n    return 1\n\ndef g():\n    pass\n",
        ),
        (
            "def f():\n    return 1\n",
            "def g():\n    pass\n",
            "def f():\n    return 1\ndef g():\n    pass\n",
        ),
        ("trailing space ", " next", "trailing space next"),
        ("trailing space ", "next", "trailing space next"),
        # model supplies LESS whitespace than was already shown: what was shown stays
        ("a b c\n\n", "\nd", "a b c\n\nd"),
    ],
)
def test_a_cut_ending_in_whitespace_neither_duplicates_the_tail_nor_loses_the_separator(
    existing: str, added: str, expected: str
) -> None:
    """Regressions found by property tests. The tail the model is asked to repeat has its trailing
    whitespace stripped, so a cut ending in a newline never matched and the tail was appended
    twice; and replacing the old whitespace with the model's would have rewritten text the user
    has already seen."""
    tail = tail_for_overlap(existing)

    assert join_continuation(existing, tail + added) == expected


@pytest.mark.unit
def test_the_model_may_repeat_the_trailing_whitespace_too() -> None:
    assert join_continuation("a b c\n", "b c\nd e") == "a b c\nd e"


@pytest.mark.unit
def test_whitespace_is_never_invented_or_dropped_when_nothing_overlaps() -> None:
    assert join_continuation("line one\n", "line two") == "line one\nline two"
    assert join_continuation("line one\n", "\nline two") == "line one\n\nline two"


@pytest.mark.unit
def test_property_repeating_the_tail_never_duplicates_it() -> None:
    """Deterministic randomised check of the contract the whole feature relies on: if the model
    repeats the tail it was asked for and then carries on in a separate word or line, the new text
    appears exactly once,
    straight after the old text, and nothing is added that the model did not write."""
    import random

    rng = random.Random(7)
    alphabet = ["a", "b", "I", "x", "the", "cat", "end", "1:", "50:", "\n", " ", "-", "é", "☃"]

    def text(n: int) -> str:
        return "".join(rng.choice(alphabet) for _ in range(n))

    checked = 0
    for _ in range(4000):
        existing = text(rng.randint(1, 14))
        tail = tail_for_overlap(existing)
        if not tail:
            continue
        # A repeated tail fused straight onto new letters ("b" + "ZZ" -> "bZZ") is a different
        # word, not a repeat; no join can or should treat it as one. A model carries on in a
        # separate word or on a new line, so those are the shapes checked.
        for added in ("\nZZ", " ZZ", "\n\nZZ"):
            result = join_continuation(existing, tail + added)
            assert result.startswith(existing), (existing, tail, added, result)
            assert result.count("ZZ") == 1, (existing, tail, added, result)
            assert result.endswith("ZZ"), (existing, tail, added, result)
            # nothing but whitespace may sit between the old text and the new words
            assert result[len(existing) : -2].strip() == "", (existing, tail, added, result)
        checked += 1
    assert checked > 3000


@pytest.mark.unit
def test_property_the_result_always_keeps_what_was_already_shown() -> None:
    """The stream to the browser appends only ``result[len(existing):]``. That is only correct if
    the result always begins with ``existing`` unchanged."""
    import random

    rng = random.Random(11)
    alphabet = ["a", "b", "I", "the", "\n", " ", "-", "é", "1:"]

    def text(n: int) -> str:
        return "".join(rng.choice(alphabet) for _ in range(n))

    for _ in range(6000):
        existing, new = text(rng.randint(0, 12)), text(rng.randint(0, 12))
        assert join_continuation(existing, new).startswith(existing), (existing, new)


# ---- text with little or no whitespace (minified HTML, JSON, base64) -------------------------


@pytest.mark.unit
def test_a_long_repeat_is_removed_even_when_it_starts_mid_token() -> None:
    """Minified markup has no word boundaries to anchor on. A long exact repeat of the end of the
    old text is not a coincidence, so it is removed wherever it starts."""
    existing = "<tr><td>row 507</td></tr><tr><td>row 508</td></tr"
    new = "ow 507</td></tr><tr><td>row 508</td></tr><tr><td>row 509</td></tr>"

    assert join_continuation(existing, new) == (
        "<tr><td>row 507</td></tr><tr><td>row 508</td></tr><tr><td>row 509</td></tr>"
    )


@pytest.mark.unit
def test_a_short_mid_word_match_is_still_not_a_seam() -> None:
    """The long-repeat allowance must not reopen the shared-letter bug."""
    assert join_continuation("the end", "e of it") == "the ende of it"
    assert join_continuation("foo bar", "r baz") == "foo barr baz"
    assert join_continuation("<b>abc", "bc def") == "<b>abcbc def"


@pytest.mark.unit
def test_the_tail_the_model_is_asked_for_always_round_trips_on_minified_text() -> None:
    page = "<table>" + "".join(f"<tr><td>{i}</td></tr>" for i in range(400)) + "</table>"
    for cut in (300, 777, 1500, 2999):
        existing = page[:cut]
        tail = tail_for_overlap(existing)
        assert tail and existing.endswith(tail)
        assert join_continuation(existing, tail + page[cut : cut + 60]) == page[: cut + 60]
