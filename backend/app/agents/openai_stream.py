"""Server-sent-event reading and reply assembly for OpenAI-compatible chat-completions streams.

Kept separate from the adapter so the wire format (lines, ``data:`` events, partial tool-call
fragments, usage placement) is testable on its own. Raises ``StreamFormatError`` for anything that
is not a complete, well-formed reply; the adapter turns that into its sanitized error type.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any


class StreamFormatError(ValueError):
    """The stream was malformed, errored in-band, or ended before the reply was complete."""


@dataclass(slots=True)
class _ToolFragment:
    id: str = ""
    name: str = ""
    arguments: list[str] = field(default_factory=list)


@dataclass(slots=True)
class AssembledReply:
    """One complete reply rebuilt from stream events, in the non-streaming response shape."""

    content: str | None
    tool_calls: list[dict[str, Any]]
    finish_reason: str | None
    usage: dict[str, Any] | None
    model: str | None

    def as_completion(self) -> dict[str, Any]:
        """Return a dict shaped like a non-streaming ``chat.completion`` body.

        This lets the adapter reuse its existing strict parser, so a streamed reply is validated by
        exactly the same rules as a non-streamed one.
        """
        message: dict[str, Any] = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            message["tool_calls"] = self.tool_calls
        body: dict[str, Any] = {
            "choices": [{"message": message, "finish_reason": self.finish_reason}],
        }
        if self.model is not None:
            body["model"] = self.model
        if self.usage is not None:
            body["usage"] = self.usage
        return body


async def iter_sse_data(lines: AsyncIterator[str]) -> AsyncIterator[str]:
    """Yield the payload of each ``data:`` event, joining multi-line data and skipping comments."""
    buffer: list[str] = []
    async for raw in lines:
        line = raw.rstrip("\r\n")
        if line == "":
            if buffer:
                yield "\n".join(buffer)
                buffer = []
            continue
        if line.startswith(":"):
            continue
        field_name, _, value = line.partition(":")
        if field_name == "data":
            buffer.append(value[1:] if value.startswith(" ") else value)
    if buffer:
        yield "\n".join(buffer)


async def assemble_stream(lines: AsyncIterator[str]) -> AssembledReply:
    text: list[str] = []
    tools: dict[int, _ToolFragment] = {}
    finish_reason: str | None = None
    usage: dict[str, Any] | None = None
    model: str | None = None
    saw_done = False

    async for data in iter_sse_data(lines):
        if data.strip() == "[DONE]":
            saw_done = True
            break
        try:
            event = json.loads(data)
        except (json.JSONDecodeError, ValueError):
            raise StreamFormatError("malformed event") from None
        if type(event) is not dict:
            raise StreamFormatError("event is not an object")
        if "error" in event:
            raise StreamFormatError("provider sent an in-band error")

        if type(event.get("model")) is str:
            model = event["model"]
        if type(event.get("usage")) is dict:
            usage = event["usage"]

        choices = event.get("choices")
        if choices is None:
            continue
        if type(choices) is not list:
            raise StreamFormatError("choices is not a list")
        if not choices:
            continue  # the empty-choices chunk that carries usage
        choice = choices[0]
        if type(choice) is not dict:
            raise StreamFormatError("choice is not an object")

        delta = choice.get("delta") or {}
        if type(delta) is not dict:
            raise StreamFormatError("delta is not an object")
        piece = delta.get("content")
        if piece is not None:
            if type(piece) is not str:
                raise StreamFormatError("content is not text")
            text.append(piece)
        for fragment in delta.get("tool_calls") or ():
            _merge_tool_fragment(tools, fragment)
        reason = choice.get("finish_reason")
        if reason is not None:
            if type(reason) is not str:
                raise StreamFormatError("finish_reason is not text")
            finish_reason = reason

    if finish_reason is None and not saw_done:
        raise StreamFormatError("stream ended before the reply was complete")
    if finish_reason is None:
        raise StreamFormatError("stream finished without a finish_reason")

    return AssembledReply(
        content="".join(text) if text else None,
        tool_calls=[_finish_tool(i, tools[i]) for i in sorted(tools)],
        finish_reason=finish_reason,
        usage=usage,
        model=model,
    )


def _merge_tool_fragment(tools: dict[int, _ToolFragment], fragment: object) -> None:
    if type(fragment) is not dict:
        raise StreamFormatError("tool_call fragment is not an object")
    index = fragment.get("index")
    if type(index) is not int or index < 0:
        raise StreamFormatError("tool_call fragment has no valid index")
    slot = tools.setdefault(index, _ToolFragment())
    if type(fragment.get("id")) is str and fragment["id"]:
        slot.id = fragment["id"]
    function = fragment.get("function")
    if function is None:
        return
    if type(function) is not dict:
        raise StreamFormatError("tool_call function is not an object")
    if type(function.get("name")) is str and function["name"]:
        slot.name = function["name"]
    args = function.get("arguments")
    if args is not None:
        if type(args) is not str:
            raise StreamFormatError("tool_call arguments are not text")
        slot.arguments.append(args)


def _finish_tool(index: int, slot: _ToolFragment) -> dict[str, Any]:
    return {
        "id": slot.id,
        "type": "function",
        "function": {"name": slot.name, "arguments": "".join(slot.arguments)},
    }
