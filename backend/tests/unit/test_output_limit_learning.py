"""Output-limit learning from provider rejections, and the wrapper that applies it.

A provider that rejects ``max_tokens`` as too large usually states the limit it will accept. The
wrapper reads it, retries once at that value, remembers it per model, and never asks for more than
it has learned. Deterministic: scripted providers only.
"""

from __future__ import annotations

import pytest

from app.agents.mock_llm import MockLLM
from app.runtime.models import Message, ModelResponse, Role, TokenUsage
from app.runtime.output_limit_learning import (
    LearnedLimits,
    LimitLearningProvider,
    parse_limit_from_rejection,
)

USER = [Message(Role.USER, "hi")]


class _RejectedError(Exception):
    def __init__(self, text: str, status: int = 400) -> None:
        super().__init__(text)
        self.status_code = status


# ---- parsing the limit out of a provider's own words -----------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Anthropic / Foundry
        (
            "max_tokens: 200000 > 128000, which is the maximum allowed number of output tokens",
            128000,
        ),
        # OpenAI-style
        (
            "max_tokens is too large: 100000. This model supports at most 16384 completion tokens",
            16384,
        ),
        ("max_completion_tokens must be less than or equal to 8192", 8192),
        # DeepSeek-style
        ("Invalid max_tokens value, the valid range of max_tokens is [1, 8192]", 8192),
        # generic phrasing
        ("maximum allowed output tokens is 4096", 4096),
        ("requested max_tokens exceeds the limit of 65536", 65536),
    ],
)
def test_limit_is_read_from_common_rejection_wordings(text: str, expected: int) -> None:
    assert parse_limit_from_rejection(text, requested=200_000) == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    "text",
    [
        "",
        "Internal server error",
        "rate limit exceeded, retry after 20 seconds",
        "invalid api key",
        "context length is 200000 tokens, you requested 250000 tokens",  # INPUT problem, not output
        "Unsupported parameter: 'max_tokens' is not supported with this model",
    ],
)
def test_unrelated_or_input_side_errors_yield_no_limit(text: str) -> None:
    assert parse_limit_from_rejection(text, requested=32_000) is None


@pytest.mark.unit
def test_a_number_not_smaller_than_the_request_is_not_a_limit() -> None:
    """'200000 > 128000' names 128000; but a stray number >= what we asked for can't be a cap."""
    assert (
        parse_limit_from_rejection("max_tokens 4096 must be at most 9999", requested=4096) is None
    )


@pytest.mark.unit
def test_nonsense_values_are_ignored() -> None:
    assert parse_limit_from_rejection("max_tokens must be at most 0", requested=4096) is None
    assert (
        parse_limit_from_rejection("max_tokens must be at most 99999999999", requested=4096) is None
    )


# ---- the learned-limit cache -----------------------------------------------------------------


@pytest.mark.unit
def test_cache_returns_the_lowest_learned_value_per_model() -> None:
    cache = LearnedLimits()
    cache.remember("m1", 16384)
    cache.remember("m1", 8192)
    cache.remember("m1", 12000)  # a higher later value never raises the ceiling
    cache.remember("m2", 100)

    assert cache.get("m1") == 8192
    assert cache.get("m2") == 100
    assert cache.get("unknown") is None


@pytest.mark.unit
def test_cache_is_bounded() -> None:
    cache = LearnedLimits(max_models=3)
    for i in range(10):
        cache.remember(f"m{i}", 1000 + i)

    assert len(cache) <= 3


# ---- the provider wrapper --------------------------------------------------------------------


class _Scripted:
    """Records requested max_tokens; rejects anything above ``ceiling`` like a real provider."""

    model = "scripted-model"

    def __init__(
        self, ceiling: int, wording: str = "max_tokens: {req} > {cap}, the maximum"
    ) -> None:
        self.ceiling = ceiling
        self.wording = wording
        self.requested: list[int] = []

    async def complete(self, messages, tools=(), *, max_tokens: int = 4096, **_):
        self.requested.append(max_tokens)
        if max_tokens > self.ceiling:
            raise _RejectedError(self.wording.format(req=max_tokens, cap=self.ceiling))
        return ModelResponse("ok", usage=TokenUsage(5, 2), provider_stop_reason="end_turn")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_rejection_is_retried_once_at_the_learned_limit() -> None:
    inner = _Scripted(ceiling=8000)
    provider = LimitLearningProvider(inner, LearnedLimits(), model_key="scripted-model")

    response = await provider.complete(USER, max_tokens=32_000)

    assert response.content == "ok"
    assert inner.requested == [32_000, 8000]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_learned_limit_is_applied_up_front_on_later_calls() -> None:
    inner = _Scripted(ceiling=8000)
    provider = LimitLearningProvider(inner, LearnedLimits(), model_key="scripted-model")

    await provider.complete(USER, max_tokens=32_000)
    inner.requested.clear()
    await provider.complete(USER, max_tokens=32_000)

    assert inner.requested == [8000], "second call must not repeat the rejected request"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_request_below_the_learned_limit_is_left_alone() -> None:
    inner = _Scripted(ceiling=8000)
    provider = LimitLearningProvider(inner, LearnedLimits(), model_key="scripted-model")
    await provider.complete(USER, max_tokens=32_000)
    inner.requested.clear()

    await provider.complete(USER, max_tokens=2048)

    assert inner.requested == [2048]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_each_model_learns_independently() -> None:
    cache = LearnedLimits()
    small = LimitLearningProvider(_Scripted(ceiling=4096), cache, model_key="small")
    big = LimitLearningProvider(_Scripted(ceiling=64000), cache, model_key="big")

    await small.complete(USER, max_tokens=32_000)
    await big.complete(USER, max_tokens=32_000)

    assert cache.get("small") == 4096
    assert cache.get("big") is None, "big accepted 32000, so nothing was learned for it"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_unrelated_errors_are_not_swallowed_or_retried() -> None:
    class _Down:
        calls = 0

        async def complete(self, *a, **k):
            _Down.calls += 1
            raise _RejectedError("Internal server error", status=500)

    provider = LimitLearningProvider(_Down(), LearnedLimits(), model_key="m")

    with pytest.raises(_RejectedError):
        await provider.complete(USER, max_tokens=4096)
    assert _Down.calls == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_second_rejection_after_the_retry_is_raised_not_looped() -> None:
    class _Stubborn:
        calls = 0

        async def complete(self, messages, tools=(), *, max_tokens=4096, **_):
            _Stubborn.calls += 1
            raise _RejectedError(f"max_tokens: {max_tokens} > 100, which is the maximum")

    provider = LimitLearningProvider(_Stubborn(), LearnedLimits(), model_key="m")

    with pytest.raises(_RejectedError):
        await provider.complete(USER, max_tokens=5000)
    assert _Stubborn.calls == 2, "exactly one retry, never a loop"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_other_keyword_arguments_are_forwarded_untouched() -> None:
    seen: dict = {}

    class _Spy:
        async def complete(self, messages, tools=(), **kwargs):
            seen.update(kwargs)
            return ModelResponse("ok", usage=TokenUsage(1, 1))

    provider = LimitLearningProvider(_Spy(), LearnedLimits(), model_key="m")
    await provider.complete(USER, max_tokens=100, response_format="json")

    assert seen == {"max_tokens": 100, "response_format": "json"}


@pytest.mark.unit
@pytest.mark.asyncio
async def test_wrapper_exposes_the_inner_providers_capabilities() -> None:
    inner = MockLLM(["x"])
    provider = LimitLearningProvider(inner, LearnedLimits(), model_key="m")

    assert provider.capabilities == inner.capabilities


@pytest.mark.unit
def test_capabilities_are_visible_to_the_runtimes_static_lookup() -> None:
    """Regression: the runtime reads capabilities with ``inspect.getattr_static`` (via
    ``get_provider_capabilities``), which does NOT go through ``__getattr__``. A wrapper that only
    forwards dynamically looks text-only to the runtime and every request is rejected."""
    import inspect

    from app.runtime.capabilities import (
        TEXT_ONLY_CAPABILITIES,
        ProviderCapabilities,
        get_provider_capabilities,
    )

    class _Rich:
        capabilities = ProviderCapabilities(native_tools=True, usage=True, stop_reason=True)

        async def complete(self, *a, **k): ...

    wrapped = LimitLearningProvider(_Rich(), LearnedLimits(), model_key="m")

    assert isinstance(inspect.getattr_static(wrapped, "capabilities", None), ProviderCapabilities)
    assert get_provider_capabilities(wrapped) == _Rich.capabilities
    assert get_provider_capabilities(wrapped) != TEXT_ONLY_CAPABILITIES


@pytest.mark.unit
def test_routes_capabilities_flag_is_visible_statically_too() -> None:
    import inspect

    class _Routing:
        routes_capabilities = True

        async def complete(self, *a, **k): ...

    wrapped = LimitLearningProvider(_Routing(), LearnedLimits(), model_key="m")

    assert inspect.getattr_static(wrapped, "routes_capabilities", False) is True
