"""Live Ollama streaming checks. Opt-in: needs a running local Ollama server and a pulled model.

Run with:
  COGENTREX_LIVE_OLLAMA=1 OLLAMA_TEST_MODEL=qwen2.5:0.5b \
    uv run pytest tests/live/test_ollama_live.py -m live

Deliberately small prompts and a tiny model: this proves the wire format of a REAL server
(NDJSON framing, final-line counts, tool-call shape, length cut-off), not model quality.
Never part of the default run.
"""

from __future__ import annotations

import os

import httpx
import pytest

from app.agents.ollama_adapter import OllamaAdapter
from app.runtime.models import Message, Role, ToolDefinition

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("COGENTREX_LIVE_OLLAMA") != "1",
        reason="set COGENTREX_LIVE_OLLAMA=1 to run against a local Ollama server",
    ),
]

MODEL = os.environ.get("OLLAMA_TEST_MODEL", "qwen2.5:0.5b")
BASE = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")


def _adapter(**kwargs) -> OllamaAdapter:
    return OllamaAdapter(model=MODEL, base_url=BASE, **kwargs)


@pytest.mark.asyncio
async def test_ollama_live_text_stream_is_assembled_with_real_counts() -> None:
    adapter = _adapter()

    result = await adapter.complete(
        [Message(Role.USER, "Reply with exactly the word: pong")], max_tokens=40
    )

    assert result.content and result.content.strip()
    assert result.provider_stop_reason in {"stop", "length"}
    assert result.usage.output_tokens > 0
    assert result.usage.input_tokens > 0
    assert result.actual_provider == "ollama"


@pytest.mark.asyncio
async def test_ollama_live_wire_format_is_really_one_json_object_per_line() -> None:
    """Looks at the raw bytes once, so the scripted tests are known to match a real server."""
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": "Say hi"}],
        "stream": True,
        "options": {"num_predict": 20},
    }
    lines: list[str] = []
    async with (
        httpx.AsyncClient(base_url=BASE, timeout=120.0) as client,
        client.stream("POST", "/api/chat", json=payload) as response,
    ):
        response.raise_for_status()
        async for line in response.aiter_lines():
            if line.strip():
                lines.append(line)

    import json

    objects = [json.loads(line) for line in lines]
    assert len(objects) >= 2, "a real stream should have several lines, not one big body"
    assert all(o.get("done") is False for o in objects[:-1])
    assert objects[-1]["done"] is True
    assert "done_reason" in objects[-1]
    assert objects[-1].get("eval_count", 0) > 0


@pytest.mark.asyncio
async def test_ollama_live_length_cutoff_is_reported_for_continuation() -> None:
    adapter = _adapter()

    result = await adapter.complete(
        [Message(Role.USER, "Write a long story about a lighthouse keeper.")], max_tokens=16
    )

    assert result.provider_stop_reason == "length"
    assert result.content
    assert result.usage.output_tokens <= 20


@pytest.mark.asyncio
async def test_ollama_live_large_output_cap_is_accepted_without_error() -> None:
    """The regression that motivated streaming: a big cap must not be refused client-side."""
    adapter = _adapter()

    result = await adapter.complete(
        [Message(Role.USER, "Reply with exactly the word: ok")], max_tokens=32_000
    )

    assert result.content
    assert result.provider_stop_reason in {"stop", "length"}


@pytest.mark.asyncio
async def test_ollama_live_tool_call_shape_is_parsed() -> None:
    """Qwen2.5 supports native tool calling; a 0.5B model may decline to call the tool, so this
    only requires that IF it calls it, the streamed call is parsed into a valid ToolCall."""
    adapter = _adapter(native_tools_enabled=True)
    tool = ToolDefinition(
        "get_weather",
        "Get the current weather for a city",
        {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    )

    result = await adapter.complete(
        [Message(Role.USER, "What is the weather in Ghent? Use the tool.")],
        [tool],
        max_tokens=200,
    )

    if result.tool_calls:
        call = result.tool_calls[0]
        assert call.name == "get_weather"
        assert isinstance(dict(call.arguments), dict)
    else:
        pytest.skip("model answered in text instead of calling the tool (0.5B models do this)")
