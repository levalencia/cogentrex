"""Streaming for the Anthropic-SDK adapters (AnthropicAdapter, FoundryAdapter).

These tests drive the REAL anthropic SDK through a scripted SSE byte stream (httpx2 MockTransport),
so the SDK's own event parser and message accumulator are exercised. No network, no provider.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

import httpx2
import pytest
from anthropic import AsyncAnthropic

from app.agents.anthropic_adapter import AnthropicAdapter
from app.agents.foundry_adapter import FoundryAdapter
from app.runtime.anthropic import ProviderStreamIncompleteError
from app.runtime.models import Message, Role, ToolDefinition

# ---- SSE helpers --------------------------------------------------------------------------


def _sse(events: Iterable[tuple[str, dict]]) -> bytes:
    return b"".join(
        f"event: {name}\ndata: {json.dumps(data)}\n\n".encode() for name, data in events
    )


def _message_start(input_tokens: int = 11) -> tuple[str, dict]:
    return (
        "message_start",
        {
            "type": "message_start",
            "message": {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": "m",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {"input_tokens": input_tokens, "output_tokens": 1},
            },
        },
    )


def _text_events(pieces: list[str], stop: str = "end_turn", out: int = 7) -> list[tuple[str, dict]]:
    events = [
        _message_start(),
        (
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
        ),
    ]
    for piece in pieces:
        events.append(
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": piece},
                },
            )
        )
    events += [
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop, "stop_sequence": None},
                "usage": {"output_tokens": out},
            },
        ),
        ("message_stop", {"type": "message_stop"}),
    ]
    return events


def _tool_events() -> list[tuple[str, dict]]:
    return [
        _message_start(),
        (
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "Checking. "},
            },
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        (
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {
                    "type": "tool_use",
                    "id": "call-1",
                    "name": "weather",
                    "input": {},
                },
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": '{"city": '},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": '"Ghent"}'},
            },
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 1}),
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use", "stop_sequence": None},
                "usage": {"output_tokens": 19},
            },
        ),
        ("message_stop", {"type": "message_stop"}),
    ]


def _client(handler) -> AsyncAnthropic:
    return AsyncAnthropic(
        api_key="test-key",
        base_url="https://stream.test",
        max_retries=0,
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
    )


def _ok(body: bytes):
    seen: list[dict] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.content))
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    return handler, seen


def _make(kind: str) -> AnthropicAdapter | FoundryAdapter:
    if kind == "anthropic":
        return AnthropicAdapter(api_key="k", model="claude-test")
    return FoundryAdapter(api_key="k", base_url="https://stream.test", model="claude-test")


KINDS = ["anthropic", "foundry"]
USER = [Message(Role.USER, "hi")]

# ---- tests --------------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
async def test_text_stream_is_assembled_into_one_response(kind: str) -> None:
    handler, _ = _ok(_sse(_text_events(["Hel", "lo ", "world."], out=9)))
    adapter = _make(kind)
    adapter._client = _client(handler)

    response = await adapter.complete(USER, max_tokens=500)

    assert response.content == "Hello world."
    assert response.provider_stop_reason == "end_turn"
    assert response.usage.output_tokens == 9
    assert response.usage.input_tokens == 11


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
async def test_request_is_sent_as_a_streaming_request(kind: str) -> None:
    handler, seen = _ok(_sse(_text_events(["ok"])))
    adapter = _make(kind)
    adapter._client = _client(handler)

    await adapter.complete(USER, max_tokens=777)

    assert seen[0]["stream"] is True
    assert seen[0]["max_tokens"] == 777


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
async def test_tool_use_is_rebuilt_from_partial_json_deltas(kind: str) -> None:
    handler, _ = _ok(_sse(_tool_events()))
    adapter = _make(kind)
    adapter._client = _client(handler)

    response = await adapter.complete(
        USER,
        [ToolDefinition("weather", "Look up weather", {"type": "object"})],
        max_tokens=500,
    )

    assert response.content == "Checking. "
    assert len(response.tool_calls) == 1
    call = response.tool_calls[0]
    assert (call.id, call.name, dict(call.arguments)) == ("call-1", "weather", {"city": "Ghent"})
    assert response.provider_stop_reason == "tool_use"


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
async def test_truncated_stream_reports_max_tokens_stop_reason(kind: str) -> None:
    handler, _ = _ok(_sse(_text_events(["partial"], stop="max_tokens", out=500)))
    adapter = _make(kind)
    adapter._client = _client(handler)

    response = await adapter.complete(USER, max_tokens=500)

    assert response.content == "partial"
    assert response.provider_stop_reason == "max_tokens"


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("max_tokens", [4096, 21_333, 21_334, 32_000, 64_000, 128_000])
async def test_large_max_tokens_is_no_longer_refused_by_the_sdk(kind: str, max_tokens: int) -> None:
    """The regression: non-streaming create() raises ValueError('Streaming is required ...')
    above ~21,333 tokens. A streaming request must pass through at any size."""
    handler, seen = _ok(_sse(_text_events(["ok"])))
    adapter = _make(kind)
    adapter._client = _client(handler)

    response = await adapter.complete(USER, max_tokens=max_tokens)

    assert response.content == "ok"
    assert seen[0]["max_tokens"] == max_tokens


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
async def test_http_error_is_raised_not_swallowed(kind: str) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            400,
            json={"type": "error", "error": {"type": "invalid_request_error", "message": "bad"}},
        )

    adapter = _make(kind)
    adapter._client = _client(handler)

    with pytest.raises(Exception) as info:
        await adapter.complete(USER, max_tokens=500)
    assert "400" in str(info.value) or "bad" in str(info.value)


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
async def test_stream_cut_off_before_completion_is_an_error_not_a_silent_partial(kind: str) -> None:
    """A connection that dies mid-stream (no message_stop) must not pass as a finished reply."""
    truncated = _sse(_text_events(["half a sen"])[:-2])  # drop message_delta + message_stop
    handler, _ = _ok(truncated)
    adapter = _make(kind)
    adapter._client = _client(handler)

    with pytest.raises(ProviderStreamIncompleteError):
        await adapter.complete(USER, max_tokens=500)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_json_mode_still_normalises_content_when_streamed() -> None:
    handler, _ = _ok(_sse(_text_events(['"a": 1}'])))
    adapter = _make("anthropic")
    adapter._client = _client(handler)

    response = await adapter.complete(USER, max_tokens=500, response_format="json")

    assert response.content is not None
    assert response.content.lstrip().startswith("{")


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("kind", KINDS)
async def test_chat_shim_returns_plain_text_from_a_stream(kind: str) -> None:
    handler, _ = _ok(_sse(_text_events(["plain ", "text"])))
    adapter = _make(kind)
    adapter._client = _client(handler)

    assert await adapter.chat([{"role": "user", "content": "hi"}], max_tokens=300) == "plain text"


@pytest.mark.unit
def test_wire_streaming_is_not_declared_as_boundary_streaming() -> None:
    """``ProviderCapabilities.streaming`` describes the TYPED BOUNDARY: does the provider hand the
    runtime incremental output? Every adapter streams on the wire but returns one whole reply, so
    none may declare it. Declaring it would claim a feature the boundary does not provide (see
    test_provider_capabilities, 'declare only observed typed features')."""
    from app.agents.ollama_adapter import OllamaAdapter
    from app.agents.openai_adapter import OpenAIAdapter

    assert not OpenAIAdapter("k").capabilities.streaming
    assert not OllamaAdapter().capabilities.streaming
    assert not _make("anthropic").capabilities.streaming
    assert not _make("foundry").capabilities.streaming
