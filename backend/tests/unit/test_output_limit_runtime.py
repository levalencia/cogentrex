"""Output-limit behaviour of AgentRuntime: configurable cap, prompt notice, bounded continuation.

Deterministic tests with scripted models. No provider, no network.
"""

from __future__ import annotations

import pytest

from app.agents.mock_llm import MockLLM
from app.runtime import (
    AgentRuntime,
    Message,
    ModelResponse,
    Role,
    RuntimeBudget,
    StopReason,
    TokenUsage,
    ToolCall,
)
from app.tools.registry import SecureToolRegistry


def _cut(text: str, out: int = 100) -> ModelResponse:
    """A response the provider truncated at its output cap."""
    return ModelResponse(
        text,
        usage=TokenUsage(input_tokens=10, output_tokens=out),
        provider_stop_reason="max_tokens",
    )


def _done(text: str, out: int = 20) -> ModelResponse:
    return ModelResponse(
        text, usage=TokenUsage(input_tokens=10, output_tokens=out), provider_stop_reason="end_turn"
    )


def _runtime(provider: MockLLM, **budget: int) -> AgentRuntime:
    return AgentRuntime(provider, SecureToolRegistry(), budget=RuntimeBudget(**budget))


# --- the configurable cap ------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_provider_receives_the_configured_output_cap() -> None:
    provider = MockLLM([_done("ok")])
    await _runtime(provider, max_output_tokens=1500).run([Message(Role.USER, "hi")])
    assert provider.call_history[0]["max_tokens"] == 1500


@pytest.mark.unit
@pytest.mark.asyncio
async def test_default_cap_is_unchanged_at_4096() -> None:
    provider = MockLLM([_done("ok")])
    await _runtime(provider).run([Message(Role.USER, "hi")])
    assert provider.call_history[0]["max_tokens"] == 4096


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cap_never_exceeds_remaining_token_budget() -> None:
    provider = MockLLM([_done("ok")])
    await _runtime(provider, max_output_tokens=8000, max_tokens=500).run([Message(Role.USER, "hi")])
    assert provider.call_history[0]["max_tokens"] == 500


@pytest.mark.unit
@pytest.mark.parametrize("bad", [0, -5, 255, 128_001, 10**9])
def test_budget_rejects_out_of_range_output_cap(bad: int) -> None:
    with pytest.raises(ValueError, match="max_output_tokens"):
        RuntimeBudget(max_output_tokens=bad)


@pytest.mark.unit
def test_context_reserve_covers_the_configured_cap() -> None:
    budget = RuntimeBudget(max_output_tokens=9000)
    assert budget.context_output_reserve_tokens >= 9000


# --- continuation --------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_truncated_text_is_continued_and_stitched() -> None:
    provider = MockLLM([_cut("Part one. "), _cut("Part two. "), _done("Part three.")])
    result = await _runtime(provider).run([Message(Role.USER, "write a long report")])

    assert result.stop_reason is StopReason.COMPLETED
    assert result.content == "Part one. Part two. Part three."
    assert len(provider.call_history) == 3


@pytest.mark.unit
@pytest.mark.asyncio
async def test_continuation_replays_partial_text_then_asks_to_continue() -> None:
    provider = MockLLM([_cut("Alpha beta "), _done("gamma.")])
    await _runtime(provider).run([Message(Role.USER, "go")])

    second = provider.call_history[1]["messages"]
    assert second[-2].role is Role.ASSISTANT
    assert second[-2].content == "Alpha beta "
    assert second[-1].role is Role.USER
    assert "continue" in second[-1].content.lower()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_continuations_are_bounded() -> None:
    provider = MockLLM([_cut("a "), _cut("b "), _cut("c "), _cut("d "), _cut("e ")])
    result = await _runtime(provider, max_continuations=2).run([Message(Role.USER, "x")])

    # one original call + two continuations, then it must stop
    assert len(provider.call_history) == 3
    assert result.stop_reason is StopReason.PROVIDER_LENGTH_LIMIT


@pytest.mark.unit
@pytest.mark.asyncio
async def test_exhausted_continuations_keep_all_text_gathered() -> None:
    provider = MockLLM([_cut("one "), _cut("two "), _cut("three ")])
    result = await _runtime(provider, max_continuations=2).run([Message(Role.USER, "x")])

    assert result.stop_reason is StopReason.PROVIDER_LENGTH_LIMIT
    assert result.content == "one two three "


@pytest.mark.unit
@pytest.mark.asyncio
async def test_zero_continuations_preserves_the_old_behaviour() -> None:
    provider = MockLLM([_cut("partial")])
    result = await _runtime(provider, max_continuations=0).run([Message(Role.USER, "x")])

    assert result.stop_reason is StopReason.PROVIDER_LENGTH_LIMIT
    assert len(provider.call_history) == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_token_budget_still_stops_a_continuation_loop() -> None:
    provider = MockLLM([_cut("a ", out=400) for _ in range(10)])
    result = await _runtime(provider, max_tokens=900, max_continuations=9).run(
        [Message(Role.USER, "x")]
    )

    assert result.stop_reason in {
        StopReason.TOKEN_BUDGET_EXHAUSTED,
        StopReason.PROVIDER_LENGTH_LIMIT,
    }
    assert len(provider.call_history) < 10
    assert result.usage.total_tokens <= 900 + 410  # at most one call over, never a runaway


@pytest.mark.unit
@pytest.mark.asyncio
async def test_iteration_budget_still_bounds_continuations() -> None:
    provider = MockLLM([_cut("a ") for _ in range(10)])
    result = await _runtime(provider, max_iterations=2, max_continuations=9).run(
        [Message(Role.USER, "x")]
    )
    assert len(provider.call_history) <= 2
    assert result.stop_reason is not StopReason.COMPLETED


# --- truncated tool calls must never be executed or continued --------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_truncated_response_with_tool_call_is_not_continued() -> None:
    called: list[str] = []
    registry = SecureToolRegistry()

    async def noop(query: str) -> dict:
        called.append(query)
        return {}

    registry.register(
        "web_search",
        noop,
        "Search",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    )
    cut_with_call = ModelResponse(
        "thinking ",
        tool_calls=(ToolCall("c1", "web_search", {"query": "half-written"}),),
        usage=TokenUsage(input_tokens=10, output_tokens=100),
        provider_stop_reason="max_tokens",
    )
    provider = MockLLM([cut_with_call, _done("never reached")])
    result = await AgentRuntime(provider, registry, budget=RuntimeBudget()).run(
        [Message(Role.USER, "x")]
    )

    assert called == []
    assert result.stop_reason is StopReason.PROVIDER_LENGTH_LIMIT
    assert len(provider.call_history) == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_truncated_empty_response_is_not_continued() -> None:
    provider = MockLLM([_cut(""), _done("late")])
    result = await _runtime(provider).run([Message(Role.USER, "x")])

    assert result.stop_reason is StopReason.PROVIDER_LENGTH_LIMIT
    assert len(provider.call_history) == 1


# --- prompt notice ---------------------------------------------------------------------------


@pytest.mark.unit
def test_output_limit_notice_states_the_exact_limit() -> None:
    from app.runtime.output_limit import output_limit_notice

    notice = output_limit_notice(1500)
    assert "1500" in notice
    assert "continue" in notice.lower()
    assert notice.endswith("\n") or notice.endswith(".")


@pytest.mark.unit
def test_output_limit_notice_is_deterministic() -> None:
    from app.runtime.output_limit import output_limit_notice

    assert output_limit_notice(4096) == output_limit_notice(4096)
    assert output_limit_notice(4096) != output_limit_notice(2048)
