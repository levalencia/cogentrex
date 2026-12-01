"""The runtime stitches continuation pieces with overlap removal and keeps the stream clean.

Scripted models only. The live behaviour that motivated this (the model dropping boundary
whitespace) was measured against Claude Opus 4.6; here the model is scripted to behave the way the
new instruction asks, and also the way it behaved before, so both are covered.
"""

from __future__ import annotations

import pytest

from app.agents.mock_llm import MockLLM
from app.runtime import (
    AgentEventKind,
    AgentRuntime,
    Message,
    ModelResponse,
    RecordingEventSink,
    Role,
    RuntimeBudget,
    StopReason,
    TokenUsage,
)
from app.tools.registry import SecureToolRegistry


def _cut(text: str) -> ModelResponse:
    return ModelResponse(text, usage=TokenUsage(10, 100), provider_stop_reason="max_tokens")


def _done(text: str) -> ModelResponse:
    return ModelResponse(text, usage=TokenUsage(10, 20), provider_stop_reason="end_turn")


def _runtime(provider, sink=None, **budget) -> AgentRuntime:
    return AgentRuntime(
        provider,
        SecureToolRegistry(),
        events=sink,
        budget=RuntimeBudget(**budget),
    )


USER = [Message(Role.USER, "go")]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_model_that_repeats_the_tail_is_stitched_without_duplication() -> None:
    provider = MockLLM(
        [
            _cut("49: forty-nine\n50: fifty\n51: fifty-o"),
            _done("50: fifty\n51: fifty-one\n52: fifty-two"),
        ]
    )

    result = await _runtime(provider).run(USER)

    assert result.content == "49: forty-nine\n50: fifty\n51: fifty-one\n52: fifty-two"
    assert result.stop_reason is StopReason.COMPLETED


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_model_that_ignores_the_instruction_is_joined_exactly_as_received() -> None:
    """The old behaviour (no repeat) must still produce the old text, not something worse."""
    provider = MockLLM([_cut("alpha beta "), _done("gamma delta")])

    result = await _runtime(provider).run(USER)

    assert result.content == "alpha beta gamma delta"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_continuation_prompt_quotes_the_tail_of_the_text_so_far() -> None:
    provider = MockLLM([_cut("one two three four five six seven"), _done("six seven eight")])

    await _runtime(provider).run(USER)

    asked = provider.call_history[1]["messages"][-1]
    assert asked.role is Role.USER
    assert "five six seven" in asked.content
    assert "repeat" in asked.content.lower()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_each_later_continuation_quotes_the_tail_of_the_accumulated_text() -> None:
    provider = MockLLM(
        [
            _cut("a b c d "),
            _cut("c d e f "),  # repeats the tail, then adds e f
            _done("e f g h"),
        ]
    )

    result = await _runtime(provider).run(USER)

    third = provider.call_history[2]["messages"][-1].content
    assert "e f" in third
    assert result.content == "a b c d e f g h"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_exhausted_continuations_return_the_clean_stitched_text() -> None:
    provider = MockLLM([_cut("one two "), _cut("one two three "), _cut("two three four ")])

    result = await _runtime(provider, max_continuations=2).run(USER)

    assert result.stop_reason is StopReason.PROVIDER_LENGTH_LIMIT
    assert result.content == "one two three four "


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_stream_to_the_browser_never_repeats_the_overlap() -> None:
    """The user watches text arrive. Replayed words would show as duplicated text on screen."""
    provider = MockLLM(
        [
            _cut("alpha beta gamma delta"),
            _done("gamma delta epsilon"),
        ]
    )
    sink = RecordingEventSink()

    result = await _runtime(provider, sink).run(USER)

    streamed = "".join(
        event.data["text"] for event in sink.events if event.kind is AgentEventKind.TEXT_DELTA
    )
    assert streamed == result.content == "alpha beta gamma delta epsilon"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_stream_is_exact_when_the_model_does_not_repeat() -> None:
    provider = MockLLM([_cut("hello "), _done("world")])
    sink = RecordingEventSink()

    result = await _runtime(provider, sink).run(USER)

    streamed = "".join(
        event.data["text"] for event in sink.events if event.kind is AgentEventKind.TEXT_DELTA
    )
    assert streamed == result.content == "hello world"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_single_uncut_reply_is_unchanged() -> None:
    provider = MockLLM([_done("just one reply")])

    result = await _runtime(provider).run(USER)

    assert result.content == "just one reply"
    assert len(provider.call_history) == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_usage_counts_every_call_including_the_repeated_words() -> None:
    """The repeat is real output the provider generated and billed: it must be counted."""
    provider = MockLLM([_cut("a b c"), _done("b c d")])

    result = await _runtime(provider).run(USER)

    assert result.usage.output_tokens == 100 + 20
