"""Learn a model's output-token ceiling from the provider's own rejection, and apply it.

Why this exists: providers disagree on how high ``max_tokens`` may go, most cannot be asked (the
Foundry Anthropic endpoint answers ``models.retrieve`` with ``api_not_supported``), and a static
table goes stale. But a provider that refuses a too-large ``max_tokens`` normally says what it will
accept. ``LimitLearningProvider`` reads that number, retries once at it, remembers it per model, and
clamps later requests so the rejection is paid for once, not on every chat turn.

Nothing here invents a limit: a limit is only learned from the provider's text, must be smaller
than what was requested, and must be a sane positive integer. Anything else is re-raised unchanged.
"""

from __future__ import annotations

import inspect
import re
from collections import OrderedDict
from collections.abc import Sequence
from typing import Any

import structlog

from app.runtime.capabilities import get_provider_capabilities
from app.runtime.models import Message, ModelResponse, ToolDefinition

logger = structlog.get_logger()

# An output cap above this is not a real per-reply limit; treat such numbers as noise.
_SANE_MAX = 2_000_000

# Wordings seen from Anthropic/Foundry, OpenAI-style APIs, and DeepSeek-style APIs. Each pattern
# captures the number the provider says it WILL accept. Order matters: most specific first.
_PATTERNS: tuple[re.Pattern[str], ...] = (
    # "max_tokens: 200000 > 128000, which is the maximum allowed ..."
    re.compile(r"max_tokens\W+\d+\s*>\s*(\d+)", re.I),
    # "valid range of max_tokens is [1, 8192]"
    re.compile(r"range of max_(?:completion_)?tokens is\s*\[\s*\d+\s*,\s*(\d+)\s*\]", re.I),
    # "supports at most 16384 completion tokens"
    re.compile(r"(?:supports\s+)?at most\s+(\d+)\s+(?:completion\s+|output\s+)?tokens", re.I),
    # "must be less than or equal to 8192" / "must be at most 4096"
    re.compile(
        r"max_(?:completion_)?tokens[^.\n]{0,40}?"
        r"(?:less than or equal to|at most|no more than|<=)\s*(\d+)",
        re.I,
    ),
    # "maximum allowed output tokens is 4096"
    re.compile(r"maximum[^.\n]{0,30}?(?:output|completion)?\s*tokens[^0-9\n]{0,15}?(\d+)", re.I),
    # "exceeds the limit of 65536"
    re.compile(r"max_(?:completion_)?tokens[^.\n]{0,40}?exceeds[^0-9\n]{0,25}?(\d+)", re.I),
)

# Errors about the INPUT side mention numbers too. They must never be read as an output limit.
_INPUT_SIDE = re.compile(
    r"context length|context window|prompt is too long|input tokens|too many tokens in", re.I
)


def parse_limit_from_rejection(text: str, *, requested: int) -> int | None:
    """Return the output cap the provider says it accepts, or ``None`` if it didn't say.

    Only a positive integer strictly below ``requested`` and within a sane range is returned.
    """
    if not text or "max_" not in text.lower() and "maximum" not in text.lower():
        return None
    if _INPUT_SIDE.search(text) and "max_tokens" not in text.lower():
        return None
    for pattern in _PATTERNS:
        match = pattern.search(text)
        if match is None:
            continue
        value = int(match.group(1))
        if 0 < value < requested and value <= _SANE_MAX:
            return value
    return None


class LearnedLimits:
    """Per-model ceilings learned from rejections. Bounded; a ceiling can only go down."""

    def __init__(self, max_models: int = 64) -> None:
        self._limits: OrderedDict[str, int] = OrderedDict()
        self._max_models = max_models

    def get(self, model_key: str) -> int | None:
        return self._limits.get(model_key)

    def remember(self, model_key: str, limit: int) -> None:
        current = self._limits.get(model_key)
        if current is None or limit < current:
            self._limits[model_key] = limit
        self._limits.move_to_end(model_key)
        while len(self._limits) > self._max_models:
            self._limits.popitem(last=False)

    def __len__(self) -> int:
        return len(self._limits)


def _rejection_text(error: BaseException) -> str:
    """Best available provider wording: the structured body message, else the exception text."""
    body = getattr(error, "body", None)
    if isinstance(body, dict):
        inner = body.get("error")
        if isinstance(inner, dict) and isinstance(inner.get("message"), str):
            return inner["message"]
        if isinstance(body.get("message"), str):
            return body["message"]
    response = getattr(error, "response", None)
    if response is not None:
        try:
            data = response.json()
            if isinstance(data, dict):
                inner = data.get("error")
                if isinstance(inner, dict) and isinstance(inner.get("message"), str):
                    return inner["message"]
                if isinstance(inner, str):
                    return inner
        except Exception:  # noqa: BLE001 - a body we cannot read simply yields no limit
            pass
    return str(error)


def _is_client_error(error: BaseException) -> bool:
    status = getattr(error, "status_code", None)
    if status is None:
        response = getattr(error, "response", None)
        status = getattr(response, "status_code", None)
    return isinstance(status, int) and 400 <= status < 500


class LimitLearningProvider:
    """Wrap a model provider: clamp to a learned limit, learn one from a rejection, retry once."""

    def __init__(self, inner: Any, learned: LearnedLimits, *, model_key: str) -> None:
        self._inner = inner
        self._learned = learned
        self._model_key = model_key
        # The runtime reads these with ``inspect.getattr_static`` (via
        # ``get_provider_capabilities``), which never consults ``__getattr__``. They must be real
        # attributes, copied from the inner provider the same way CircuitBreakingProvider copies
        # them, or the wrapped provider looks text-only and every request is rejected.
        self.capabilities = get_provider_capabilities(inner)
        self.routes_capabilities = (
            inspect.getattr_static(inner, "routes_capabilities", False) is True
        )

    def __getattr__(self, name: str) -> Any:
        # Anything else (model, legacy helpers, ...) still comes from the wrapped provider.
        return getattr(self._inner, name)

    async def complete(
        self,
        messages: Sequence[Message],
        tools: Sequence[ToolDefinition] = (),
        *,
        max_tokens: int = 4096,
        **kwargs: Any,
    ) -> ModelResponse:
        known = self._learned.get(self._model_key)
        effective = min(max_tokens, known) if known is not None else max_tokens
        try:
            return await self._inner.complete(messages, tools, max_tokens=effective, **kwargs)
        except Exception as error:
            if not _is_client_error(error):
                raise
            limit = parse_limit_from_rejection(_rejection_text(error), requested=effective)
            if limit is None:
                raise
            self._learned.remember(self._model_key, limit)
            logger.info(
                "output_limit_learned",
                model=self._model_key,
                requested=effective,
                learned=limit,
            )
            return await self._inner.complete(messages, tools, max_tokens=limit, **kwargs)
