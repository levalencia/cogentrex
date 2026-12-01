"""Streaming for the Ollama adapter (newline-delimited JSON from /api/chat).

Scripted NDJSON through httpx.MockTransport. No network, no model.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

import httpx
import pytest

from app.agents.ollama_adapter import OllamaAdapter, OllamaAdapterError
from app.runtime.models import Message, Role, TokenUsage, ToolDefinition

USER = [Message(Role.USER, "hi")]


def _line(obj: dict) -> str:
    return json.dumps(obj)


def _chunk(content: str = "", **extra: object) -> dict:
    return {
        "model": "stream-model",
        "message": {"role": "assistant", "content": content},
        "done": False,
        **extra,
    }


def _final(reason: str = "stop", prompt: int = 11, evals: int = 5, **extra: object) -> dict:
    return {
        "model": "stream-model",
        "message": {"role": "assistant", "content": ""},
        "done": True,
        "done_reason": reason,
        "prompt_eval_count": prompt,
        "eval_count": evals,
        **extra,
    }


def _adapter(lines: Iterable[str | dict], seen: list[dict] | None = None, status: int = 200):
    body = "".join((ln if isinstance(ln, str) else _line(ln)) + "\n" for ln in lines).encode()

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(json.loads(request.content))
        return httpx.Response(
            status, headers={"content-type": "application/x-ndjson"}, content=body
        )

    adapter = OllamaAdapter(model="llama-test", native_tools_enabled=True)
    adapter._client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://localhost:11434"
    )
    return adapter


# ---- request shape ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_request_asks_for_a_stream_and_keeps_the_output_cap() -> None:
    seen: list[dict] = []
    adapter = _adapter([_chunk("ok"), _final()], seen)

    await adapter.complete(USER, max_tokens=777)

    assert seen[0]["stream"] is True
    assert seen[0]["options"] == {"num_predict": 777}


@pytest.mark.unit
@pytest.mark.asyncio
async def test_chat_shim_also_streams() -> None:
    seen: list[dict] = []
    adapter = _adapter([_chunk("plain "), _chunk("text"), _final()], seen)

    assert await adapter.chat([{"role": "user", "content": "hi"}], max_tokens=50) == "plain text"
    assert seen[0]["stream"] is True


# ---- text ------------------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_text_pieces_are_joined_and_counts_come_from_the_final_line() -> None:
    adapter = _adapter([_chunk("Hel"), _chunk("lo "), _chunk("world."), _final(prompt=21, evals=9)])

    result = await adapter.complete(USER, max_tokens=100)

    assert result.content == "Hello world."
    assert result.provider_stop_reason == "stop"
    assert result.usage == TokenUsage(21, 9)
    assert result.actual_model == "stream-model"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_length_done_reason_is_preserved_for_continuation() -> None:
    adapter = _adapter([_chunk("cut off"), _final(reason="length", evals=100)])

    result = await adapter.complete(USER, max_tokens=100)

    assert result.content == "cut off"
    assert result.provider_stop_reason == "length"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_blank_lines_between_objects_are_ignored() -> None:
    adapter = _adapter([_chunk("a"), "", _chunk("b"), "", _final()])

    assert (await adapter.complete(USER, max_tokens=50)).content == "ab"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_final_line_may_carry_the_last_piece_of_text() -> None:
    last = _final()
    last["message"] = {"role": "assistant", "content": "!"}
    adapter = _adapter([_chunk("hi"), last])

    assert (await adapter.complete(USER, max_tokens=50)).content == "hi!"


# ---- tool calls ------------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_tool_calls_arriving_on_a_chunk_are_collected() -> None:
    call = {"function": {"name": "weather", "arguments": {"city": "Ghent"}}}
    chunk = _chunk("")
    chunk["message"]["tool_calls"] = [call]
    adapter = _adapter([chunk, _final()])

    result = await adapter.complete(
        USER, [ToolDefinition("weather", "Look up weather", {"type": "object"})], max_tokens=100
    )

    assert [c.name for c in result.tool_calls] == ["weather"]
    assert dict(result.tool_calls[0].arguments) == {"city": "Ghent"}


@pytest.mark.unit
@pytest.mark.asyncio
async def test_tool_calls_from_several_chunks_are_all_kept_in_order() -> None:
    first = _chunk("")
    first["message"]["tool_calls"] = [{"function": {"name": "a", "arguments": {"x": 1}}}]
    second = _chunk("")
    second["message"]["tool_calls"] = [{"function": {"name": "b", "arguments": {"y": 2}}}]
    adapter = _adapter([first, second, _final()])

    result = await adapter.complete(USER, max_tokens=100)

    assert [(c.name, dict(c.arguments)) for c in result.tool_calls] == [
        ("a", {"x": 1}),
        ("b", {"y": 2}),
    ]
    assert len({c.id for c in result.tool_calls}) == 2


@pytest.mark.unit
@pytest.mark.asyncio
async def test_unsupported_tool_call_still_fails_closed_when_tools_are_not_enabled() -> None:
    from app.runtime.capabilities import UnsupportedProviderCapability

    chunk = _chunk("")
    chunk["message"]["tool_calls"] = [{"function": {"name": "x", "arguments": {}}}]
    body = "".join(_line(o) + "\n" for o in (chunk, _final())).encode()
    adapter = OllamaAdapter(model="llama-test", native_tools_enabled=False)
    adapter._client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body)),
        base_url="http://localhost:11434",
    )

    with pytest.raises(UnsupportedProviderCapability):
        await adapter.complete(USER, max_tokens=50)


# ---- failure modes ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_http_error_status_is_raised() -> None:
    adapter = _adapter([{"error": "model not found"}], status=404)

    with pytest.raises(httpx.HTTPStatusError):
        await adapter.complete(USER, max_tokens=50)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_stream_that_ends_without_a_done_line_is_an_error() -> None:
    adapter = _adapter([_chunk("half a sen")])

    with pytest.raises(OllamaAdapterError):
        await adapter.complete(USER, max_tokens=50)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_malformed_line_is_an_error() -> None:
    adapter = _adapter([_chunk("a"), "{not json"])

    with pytest.raises(OllamaAdapterError):
        await adapter.complete(USER, max_tokens=50)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_in_band_error_object_is_an_error() -> None:
    adapter = _adapter([_chunk("a"), {"error": "out of memory"}])

    with pytest.raises(OllamaAdapterError):
        await adapter.complete(USER, max_tokens=50)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_stream_with_no_message_at_all_is_rejected() -> None:
    """A done line with no ``message`` has nothing to parse. The strict parser rejects it, as it
    always did for a body without a message."""
    adapter = _adapter([{"model": "m", "done": True, "done_reason": "stop"}])

    with pytest.raises(OllamaAdapterError):
        await adapter.complete(USER, max_tokens=50)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_empty_string_reply_matches_the_non_streaming_parser() -> None:
    """The non-streaming parser accepts ``content: ""`` (a model that said nothing); streaming
    must not be stricter or looser than that, or behaviour would change with the transport."""
    from app.agents.ollama_adapter import _parse_response

    direct = _parse_response(
        {"message": {"role": "assistant", "content": ""}, "done": True},
        selected_model="m",
        request_namespace="n",
    )
    streamed = await _adapter([_final()]).complete(USER, max_tokens=50)

    assert streamed.content == direct.content == ""


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("max_tokens", [2048, 21_334, 32_000, 128_000])
async def test_any_output_cap_is_sent_unchanged(max_tokens: int) -> None:
    seen: list[dict] = []
    adapter = _adapter([_chunk("ok"), _final()], seen)

    await adapter.complete(USER, max_tokens=max_tokens)

    assert seen[0]["options"]["num_predict"] == max_tokens
