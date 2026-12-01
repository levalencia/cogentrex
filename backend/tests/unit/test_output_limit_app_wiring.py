"""The learner is actually in the application's provider stack, in the right order."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.runtime.models import Message, ModelResponse, Role, TokenUsage
from app.runtime.output_limit_learning import LimitLearningProvider
from app.security.circuit_breaker import CircuitBreakingProvider


class _RejectedError(Exception):
    status_code = 400

    def __init__(self, text: str) -> None:
        super().__init__(text)


class _CappedProvider:
    """Rejects max_tokens above 8000 using Anthropic's wording."""

    def __init__(self) -> None:
        self.requested: list[int] = []

    async def complete(self, messages, tools=(), *, max_tokens: int = 4096, **_):
        self.requested.append(max_tokens)
        if max_tokens > 8000:
            raise _RejectedError(f"max_tokens: {max_tokens} > 8000, which is the maximum allowed")
        return ModelResponse("ok", usage=TokenUsage(3, 1), provider_stop_reason="end_turn")


@pytest.mark.unit
def test_app_provider_is_breaker_around_learner_around_the_real_provider() -> None:
    app = create_app(settings=Settings(llm_provider="mock", debug=True))
    with TestClient(app) as client:
        outer = client.app.state.model_provider

        assert isinstance(outer, CircuitBreakingProvider)
        assert isinstance(outer.delegate, LimitLearningProvider)
        assert client.app.state.learned_output_limits is not None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_rejection_is_learned_through_the_real_app_stack() -> None:
    inner = _CappedProvider()
    app = create_app(
        settings=Settings(llm_provider="mock", debug=True),
        model_provider_factory=lambda _settings: inner,
    )
    with TestClient(app) as client:
        provider = client.app.state.model_provider
        user = [Message(Role.USER, "hi")]

        first = await provider.complete(user, max_tokens=32_000)
        inner.requested.clear()
        second = await provider.complete(user, max_tokens=32_000)

        assert first.content == second.content == "ok"
        assert inner.requested == [8000], "the second call must start at the learned limit"
        key = "mock:" + app.state.settings.llm_model
        assert client.app.state.learned_output_limits.get(key) == 8000
