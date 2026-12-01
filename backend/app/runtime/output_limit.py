"""Output-limit helpers shared by the runtime and the prompt builder.

The provider cuts a reply at ``max_tokens`` and bills every token generated up to that point. The
model is not told about the cap unless we say so, so a long answer ends mid-sentence. These helpers
state the limit to the model and describe how a truncated reply is continued.
"""

from __future__ import annotations

# Bounds for the per-reply output cap an administrator may set.
#
# The lower bound keeps a reply useful. The upper bound is NOT a promise that every model accepts
# it: model ceilings differ (Claude Opus 4.6 documents 128,000; many models allow far less), and
# most providers cannot be asked. Streaming removes the client-side refusal that once forced a low
# number here, and a provider that rejects a value states what it will take, which the runtime
# learns and clamps to (see output_limit_learning.py). So this bound only has to be a sane outer
# fence. The database CHECK constraint (migration 20260930_27) is pinned to these numbers by a test.
MIN_OUTPUT_TOKENS = 256
MAX_OUTPUT_TOKENS = 128_000
DEFAULT_OUTPUT_TOKENS = 4096


# The final-answer character cap enforced by the compliance step (see security/compliance.py).
# Separate from the token cap above: that bounds what the MODEL may write per call, this bounds
# what the finished answer may be before it is stored and shown. The default is the value that was
# hard-coded before, so nothing changes until an administrator acts. The range is a sane outer
# fence: 1,000 keeps an answer usable; 2,000,000 is about 500,000 tokens, far above any model's
# output ceiling, so it can only be reached by stitching continuations.
MIN_RESPONSE_CHARS = 1_000
MAX_RESPONSE_CHARS = 2_000_000
DEFAULT_RESPONSE_CHARS = 10_000

# How many times a reply cut by the output cap may be continued before the run stops.
DEFAULT_MAX_CONTINUATIONS = 3
MAX_CONTINUATIONS_CEILING = 10

# How much of the end of a cut-off reply the model is asked to repeat, and the most the join will
# look back over. Small on purpose: the repeat costs output tokens on every continuation.
MAX_OVERLAP_CHARS = 200
# Below this length a repeated tail must be a whole one-character word ('I', 'a', 'x', '-'):
# the character in the new text must be followed by whitespace or by nothing, never by letters.
MIN_OVERLAP_CHARS = 2

_PLAIN_CONTINUE = (
    "Your previous reply was cut off by the output length limit. "
    "Continue exactly where it stopped. Do not repeat anything already written."
)


def tail_for_overlap(text: str) -> str:
    """The last few words of ``text``, for the model to repeat so the join can find the seam.

    Whole words where possible, never more than ``MAX_OVERLAP_CHARS``. Internal newlines are kept:
    they are part of what the model must reproduce to land in the right place.
    """
    stripped = text.rstrip()
    if not stripped:
        return ""
    if len(stripped) <= MAX_OVERLAP_CHARS:
        return stripped.lstrip()
    window = stripped[-MAX_OVERLAP_CHARS:]
    # Start at a word boundary inside the window so the tail does not begin mid-word.
    boundary = next((i for i, ch in enumerate(window) if ch.isspace()), -1)
    if 0 <= boundary < len(window) - 1:
        window = window[boundary + 1 :]
    return window.lstrip()


def continue_instruction(tail: str) -> str:
    """The user turn that asks for the rest of a cut-off reply.

    Asking for the last words back is what makes the pieces joinable: models asked only to
    "continue exactly where you stopped" drop the whitespace at the boundary.
    """
    if not tail:
        return _PLAIN_CONTINUE
    return (
        "Your previous reply was cut off by the output length limit. Continue it. Begin by "
        "repeating, word for word, the last words you wrote, which were:\n"
        f"<<<{tail}>>>\n"
        "Then carry straight on after them. Do not repeat anything earlier, and do not add any "
        "introduction."
    )


# An exact repeat at least this long is not a coincidence, so it needs no word boundary. Minified
# markup, JSON and base64 have no whitespace to anchor on, and the tail the model is asked to repeat
# then starts mid-token. Short repeats still need a boundary: that is what stops a shared letter
# ("the end" + "e of it") from being eaten.
LONG_OVERLAP_CHARS = 24


def _overlap_at_end(base: str, probe: str) -> int:
    """Length of the longest repeated tail: a suffix of ``base`` that ``probe`` starts with.

    A short overlap must begin at a word boundary in ``base`` (a shared letter inside a word is not
    a seam), and a one-character overlap only counts as a whole one-character word: any single
    character set off by whitespace. An overlap of ``LONG_OVERLAP_CHARS`` or more is accepted
    wherever it starts. 0 if none.
    """
    limit = min(len(base), len(probe), MAX_OVERLAP_CHARS)
    for size in range(limit, 0, -1):
        if not base.endswith(probe[:size]):
            continue
        start = len(base) - size
        if size < LONG_OVERLAP_CHARS and start > 0 and not base[start - 1].isspace():
            continue
        if size < MIN_OVERLAP_CHARS and not (size == len(probe) or probe[size].isspace()):
            continue
        return size
    return 0


def join_continuation(existing: str, new: str) -> str:
    """Append ``new`` to ``existing``, removing the words the model repeated at the seam.

    The result ALWAYS begins with ``existing`` exactly as it was. That matters: the text already
    reached the reader, and the live stream sends only ``result[len(existing):]``.

    The model was asked to repeat the last words it wrote, and that tail is handed to it with its
    trailing whitespace stripped, so the repeat is matched against the end of ``existing`` with its
    trailing whitespace ignored. Only the repeated words are removed. The whitespace that follows
    them is then reconciled, never doubled and never rewritten:

    * the model carried straight on: the separator already shown is kept;
    * the model wrote a separator too: the longer of the two wins, extending what was shown
      (a newline the model repeats is not turned into a blank line).

    Only the very end of ``existing`` can overlap, so a phrase repeated earlier in the text is
    never mistaken for the seam. With no overlap the pieces are joined exactly as received: no
    whitespace is invented.
    """
    if not existing:
        return new
    if not new:
        return existing
    probe = new.lstrip()
    stripped = existing.rstrip()
    size = _overlap_at_end(stripped, probe) if stripped else 0
    if size == 0:
        return existing + new
    rest = probe[size:]
    if not rest:
        return existing
    trailing = existing[len(stripped) :]
    words = rest.lstrip()
    separator = rest[: len(rest) - len(words)]
    if not separator:
        return existing + rest  # carried straight on: keep the separator that was already there
    if separator.startswith(trailing):
        return existing + separator[len(trailing) :] + words
    if trailing.startswith(separator):
        return existing + words
    return existing + separator + words  # the two disagree (rare): keep both, lose nothing


def output_limit_notice(limit_tokens: int) -> str:
    """One deterministic sentence telling the model its per-reply output limit."""
    return (
        f"\nOutput limit: each reply you write is limited to about {limit_tokens} tokens. "
        "Prefer concise answers. If a reply is cut off you will be asked to continue "
        "from exactly where you stopped.\n"
    )
