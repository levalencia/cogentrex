"""Reading Ollama's newline-delimited JSON chat stream into one complete reply.

Ollama streams one JSON object per line. Text arrives in ``message.content`` pieces; the last
object has ``done: true`` plus ``done_reason`` and the token counts. Raises ``StreamFormatError``
for malformed, in-band error, or unfinished streams.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any


class StreamFormatError(ValueError):
    """The stream was malformed, errored in-band, or ended before ``done``."""


async def assemble_ollama_stream(lines: AsyncIterator[str]) -> dict[str, Any]:
    """Return a dict shaped like a non-streaming ``/api/chat`` body, built from the stream."""
    text: list[str] = []
    tool_calls: list[Any] = []
    final: dict[str, Any] | None = None
    model: str | None = None
    saw_message = False

    async for raw in lines:
        line = raw.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            raise StreamFormatError("malformed line") from None
        if type(event) is not dict:
            raise StreamFormatError("line is not an object")
        if "error" in event:
            raise StreamFormatError("provider sent an in-band error")
        if type(event.get("model")) is str:
            model = event["model"]

        message = event.get("message")
        if message is not None:
            if type(message) is not dict:
                raise StreamFormatError("message is not an object")
            saw_message = True
            piece = message.get("content")
            if piece is not None:
                if type(piece) is not str:
                    raise StreamFormatError("content is not text")
                text.append(piece)
            calls = message.get("tool_calls")
            if calls is not None:
                if type(calls) is not list:
                    raise StreamFormatError("tool_calls is not a list")
                tool_calls.extend(calls)

        if event.get("done") is True:
            final = event
            break

    if final is None:
        raise StreamFormatError("stream ended before done")
    if not saw_message:
        raise StreamFormatError("stream carried no message")

    message: dict[str, Any] = {"role": "assistant", "content": "".join(text)}
    if tool_calls:
        message["tool_calls"] = tool_calls
    body: dict[str, Any] = {
        k: final[k] for k in ("done_reason", "prompt_eval_count", "eval_count") if k in final
    }
    body["message"] = message
    if model is not None:
        body["model"] = model
    return body
