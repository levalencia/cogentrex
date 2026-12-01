"""Streaming for the OpenAI-compatible adapter (OpenAI, Azure OpenAI, DeepSeek, proxies).

Scripted SSE byte streams through httpx.MockTransport. No network, no provider.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

import httpx
import pytest

from app.agents.openai_adapter import OpenAIAdapter, OpenAIAdapterError
from app.runtime.models import Message, Role, TokenUsage, ToolDefinition

USER = [Message(Role.USER, "hi")]


def _chunk(delta: dict, finish: str | None = None, **extra: object) -> dict:
    return {
        "id": "c1",
        "object": "chat.completion.chunk",
        "model": "stream-model",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        **extra,
    }


def _usage_chunk(prompt: int, completion: int, **details: object) -> dict:
    usage: dict = {"prompt_tokens": prompt, "completion_tokens": completion}
    usage.update(details)
    return {
        "id": "c1",
        "object": "chat.completion.chunk",
        "model": "stream-model",
        "choices": [],
        "usage": usage,
    }


def _sse(chunks: Iterable[dict | str], *, done: bool = True) -> bytes:
    out = b""
    for chunk in chunks:
        payload = chunk if isinstance(chunk, str) else json.dumps(chunk)
        out += f"data: {payload}\n\n".encode()
    if done:
        out += b"data: [DONE]\n\n"
    return out


def _adapter(body: bytes, seen: list[dict] | None = None, status: int = 200) -> OpenAIAdapter:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(json.loads(request.content))
        return httpx.Response(status, headers={"content-type": "text/event-stream"}, content=body)

    adapter = OpenAIAdapter("test", model="configured-model", native_tools_enabled=True)
    adapter._client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.openai.com/v1"
    )
    return adapter


def _text(pieces: list[str], finish: str = "stop") -> list[dict]:
    chunks = [_chunk({"role": "assistant", "content": ""})]
    chunks += [_chunk({"content": p}) for p in pieces]
    chunks.append(_chunk({}, finish))
    return chunks


# ---- request shape ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_request_asks_for_a_stream_and_for_usage() -> None:
    seen: list[dict] = []
    adapter = _adapter(_sse(_text(["ok"]) + [_usage_chunk(5, 2)]), seen)

    await adapter.complete(USER, max_tokens=321)

    assert seen[0]["stream"] is True
    assert seen[0]["stream_options"] == {"include_usage": True}
    assert seen[0]["max_tokens"] == 321


# ---- text ------------------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_text_deltas_are_joined_in_order() -> None:
    adapter = _adapter(_sse(_text(["Hel", "lo ", "world."]) + [_usage_chunk(12, 4)]))

    result = await adapter.complete(USER, max_tokens=100)

    assert result.content == "Hello world."
    assert result.provider_stop_reason == "stop"
    assert result.usage == TokenUsage(12, 4)
    assert result.actual_model == "stream-model"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_length_finish_reason_is_preserved_for_continuation() -> None:
    adapter = _adapter(_sse(_text(["cut off"], finish="length") + [_usage_chunk(9, 100)]))

    result = await adapter.complete(USER, max_tokens=100)

    assert result.content == "cut off"
    assert result.provider_stop_reason == "length"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_keepalive_comments_and_blank_lines_are_ignored() -> None:
    body = b": keep-alive\n\n" + _sse(_text(["a", "b"]) + [_usage_chunk(1, 1)])
    adapter = _adapter(b"\n" + body)

    assert (await adapter.complete(USER, max_tokens=50)).content == "ab"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_crlf_line_endings_are_accepted() -> None:
    body = _sse(_text(["x"]) + [_usage_chunk(1, 1)]).replace(b"\n", b"\r\n")
    adapter = _adapter(body)

    assert (await adapter.complete(USER, max_tokens=50)).content == "x"


# ---- tool calls ------------------------------------------------------------------------------


def _tool_chunks() -> list[dict]:
    return [
        _chunk({"role": "assistant", "content": None}),
        _chunk(
            {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": "weather", "arguments": ""},
                    }
                ]
            }
        ),
        _chunk({"tool_calls": [{"index": 0, "function": {"arguments": '{"city": '}}]}),
        _chunk({"tool_calls": [{"index": 0, "function": {"arguments": '"Ghent"}'}}]}),
        _chunk({}, "tool_calls"),
        _usage_chunk(30, 12),
    ]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_tool_call_arguments_are_rebuilt_from_fragments() -> None:
    adapter = _adapter(_sse(_tool_chunks()))

    result = await adapter.complete(
        USER, [ToolDefinition("weather", "Look up weather", {"type": "object"})], max_tokens=100
    )

    assert result.content is None
    assert len(result.tool_calls) == 1
    call = result.tool_calls[0]
    assert (call.id, call.name, dict(call.arguments)) == ("call-1", "weather", {"city": "Ghent"})
    assert result.provider_stop_reason == "tool_calls"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_two_parallel_tool_calls_keep_their_own_arguments() -> None:
    chunks = [
        _chunk({"role": "assistant", "content": None}),
        _chunk(
            {
                "tool_calls": [
                    {
                        "index": 0,
                        "id": "a",
                        "type": "function",
                        "function": {"name": "one", "arguments": ""},
                    },
                    {
                        "index": 1,
                        "id": "b",
                        "type": "function",
                        "function": {"name": "two", "arguments": ""},
                    },
                ]
            }
        ),
        _chunk({"tool_calls": [{"index": 1, "function": {"arguments": '{"y":'}}]}),
        _chunk({"tool_calls": [{"index": 0, "function": {"arguments": '{"x": 1}'}}]}),
        _chunk({"tool_calls": [{"index": 1, "function": {"arguments": " 2}"}}]}),
        _chunk({}, "tool_calls"),
        _usage_chunk(5, 5),
    ]
    adapter = _adapter(_sse(chunks))

    result = await adapter.complete(USER, max_tokens=100)

    by_id = {c.id: (c.name, dict(c.arguments)) for c in result.tool_calls}
    assert by_id == {"a": ("one", {"x": 1}), "b": ("two", {"y": 2})}


@pytest.mark.unit
@pytest.mark.asyncio
async def test_invalid_tool_arguments_fail_closed_like_the_non_streaming_path() -> None:
    chunks = _tool_chunks()
    chunks[3] = _chunk({"tool_calls": [{"index": 0, "function": {"arguments": '"Ghent"}'}}]})
    adapter = _adapter(
        _sse(chunks)
    )  # arguments now start with '{"city": ' + ... but second fragment broken

    broken = _tool_chunks()
    broken[2] = _chunk({"tool_calls": [{"index": 0, "function": {"arguments": "{not json"}}]})
    broken[3] = _chunk({"tool_calls": [{"index": 0, "function": {"arguments": "}"}}]})
    adapter = _adapter(_sse(broken))

    with pytest.raises(OpenAIAdapterError):
        await adapter.complete(USER, max_tokens=100)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_text_and_tool_call_in_one_reply() -> None:
    chunks = [
        _chunk({"role": "assistant", "content": "Checking. "}),
        *_tool_chunks()[1:],
    ]
    adapter = _adapter(_sse(chunks))

    result = await adapter.complete(USER, max_tokens=100)

    assert result.content == "Checking. "
    assert [c.name for c in result.tool_calls] == ["weather"]


# ---- usage handling --------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_cached_prompt_tokens_are_read_from_the_usage_chunk() -> None:
    usage = _usage_chunk(100, 10, prompt_tokens_details={"cached_tokens": 40})
    adapter = _adapter(_sse(_text(["ok"]) + [usage]))

    result = await adapter.complete(USER, max_tokens=50)

    assert result.usage == TokenUsage(100, 10, 40, None)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_usage_embedded_in_the_last_content_chunk_is_accepted() -> None:
    """Some servers put usage on the final choice chunk instead of a separate empty-choices one."""
    chunks = _text(["ok"])
    chunks[-1] = _chunk({}, "stop", usage={"prompt_tokens": 7, "completion_tokens": 3})
    adapter = _adapter(_sse(chunks))

    assert (await adapter.complete(USER, max_tokens=50)).usage == TokenUsage(7, 3)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_missing_usage_yields_empty_usage_not_a_crash_or_a_guess() -> None:
    """Proxies that ignore stream_options send no usage. Return TokenUsage() exactly as the
    non-streaming path already does for a response without one; never invent numbers."""
    adapter = _adapter(_sse(_text(["ok"])))

    result = await adapter.complete(USER, max_tokens=50)

    assert result.content == "ok"
    assert result.usage == TokenUsage()


# ---- failure modes ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_http_error_status_is_raised() -> None:
    adapter = _adapter(b'{"error": {"message": "max_tokens too large"}}', status=400)

    with pytest.raises(httpx.HTTPStatusError):
        await adapter.complete(USER, max_tokens=999_999)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_stream_without_done_marker_or_finish_reason_is_an_error() -> None:
    """A connection that dies mid-reply must not be returned as a finished answer."""
    adapter = _adapter(_sse(_text(["half a sen"])[:-1], done=False))

    with pytest.raises(OpenAIAdapterError):
        await adapter.complete(USER, max_tokens=50)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_done_marker_alone_with_a_finish_reason_is_complete() -> None:
    adapter = _adapter(_sse(_text(["fine"])))  # finish_reason present, no usage chunk

    assert (await adapter.complete(USER, max_tokens=50)).content == "fine"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_malformed_json_event_is_an_error() -> None:
    adapter = _adapter(
        _sse(
            [
                _chunk({"content": "a"}),
                "{not json",
            ]
        )
    )

    with pytest.raises(OpenAIAdapterError):
        await adapter.complete(USER, max_tokens=50)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_in_band_error_event_is_an_error() -> None:
    adapter = _adapter(_sse([_chunk({"content": "a"}), {"error": {"message": "overloaded"}}]))

    with pytest.raises(OpenAIAdapterError):
        await adapter.complete(USER, max_tokens=50)


# ---- legacy chat() ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_chat_shim_still_returns_plain_text() -> None:
    adapter = _adapter(_sse(_text(["plain ", "text"]) + [_usage_chunk(2, 2)]))

    assert await adapter.chat([{"role": "user", "content": "hi"}], max_tokens=50) == "plain text"


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("max_tokens", [4096, 21_334, 32_000, 128_000])
async def test_any_max_tokens_value_is_sent_unchanged(max_tokens: int) -> None:
    seen: list[dict] = []
    adapter = _adapter(_sse(_text(["ok"]) + [_usage_chunk(1, 1)]), seen)

    await adapter.complete(USER, max_tokens=max_tokens)

    assert seen[0]["max_tokens"] == max_tokens
