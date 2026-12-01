"""The circuit breaker's provider boundary must say WHY a call failed, safely.

Before: every failure became "Model provider temporarily unavailable" with nothing logged, so a
request-validation error that happened on every call looked like an outage. These tests require the
true cause to be logged (exception type and HTTP status, never the message body) while the error
raised to callers stays the same stable, non-leaking one.
"""

from __future__ import annotations

import pytest
import structlog
from structlog.testing import capture_logs

from app.runtime.models import Message, ModelResponse, Role, TokenUsage
from app.security.circuit_breaker import (
    CircuitBreaker,
    CircuitBreakingProvider,
    ProviderUnavailableError,
)

USER = [Message(Role.USER, "hi")]
SECRET = "sk-live-SUPERSECRET-0123456789"


class _ProviderError(Exception):
    def __init__(self, text: str, status_code: int | None = None) -> None:
        super().__init__(text)
        self.status_code = status_code


def _wrap(inner) -> CircuitBreakingProvider:
    return CircuitBreakingProvider(inner, CircuitBreaker(5, 30.0, name="test"))


class _Raises:
    def __init__(self, error: BaseException) -> None:
        self.error = error

    async def complete(self, *a, **k):
        raise self.error


@pytest.fixture(autouse=True)
def _real_logger(monkeypatch):
    from app.security import circuit_breaker

    monkeypatch.setattr(circuit_breaker, "logger", structlog.get_logger())


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_underlying_failure_type_is_logged() -> None:
    provider = _wrap(
        _Raises(ValueError("Streaming is required for operations that may take longer"))
    )

    with capture_logs() as logs, pytest.raises(ProviderUnavailableError):
        await provider.complete(USER, max_tokens=32_000)

    failures = [entry for entry in logs if entry["event"] == "provider_call_failed"]
    assert len(failures) == 1
    assert failures[0]["error_type"] == "ValueError"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_http_status_is_logged_when_the_error_carries_one() -> None:
    provider = _wrap(_Raises(_ProviderError("bad request", status_code=400)))

    with capture_logs() as logs, pytest.raises(ProviderUnavailableError):
        await provider.complete(USER, max_tokens=100)

    failure = next(entry for entry in logs if entry["event"] == "provider_call_failed")
    assert failure["error_type"] == "_ProviderError"
    assert failure["status_code"] == 400


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_error_message_is_never_logged_or_raised() -> None:
    """A provider's message can echo the prompt or a credential. Type and status only."""
    provider = _wrap(_Raises(_ProviderError(f"invalid key {SECRET} for request", status_code=401)))

    with capture_logs() as logs, pytest.raises(ProviderUnavailableError) as raised:
        await provider.complete(USER, max_tokens=100)

    assert SECRET not in repr(logs)
    assert SECRET not in str(raised.value)
    assert str(raised.value) == "Model provider temporarily unavailable"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_client_error_is_distinguished_from_an_outage_in_the_log() -> None:
    client_error = _wrap(_Raises(_ProviderError("bad", status_code=422)))
    outage = _wrap(_Raises(_ProviderError("boom", status_code=503)))

    with capture_logs() as logs:
        for provider in (client_error, outage):
            with pytest.raises(ProviderUnavailableError):
                await provider.complete(USER, max_tokens=100)

    kinds = [entry["failure_kind"] for entry in logs if entry["event"] == "provider_call_failed"]
    assert kinds == ["client_error", "server_or_network"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_successful_call_logs_nothing_extra() -> None:
    class _Ok:
        async def complete(self, *a, **k):
            return ModelResponse("ok", usage=TokenUsage(1, 1))

    with capture_logs() as logs:
        await _wrap(_Ok()).complete(USER, max_tokens=100)

    assert not [entry for entry in logs if entry["event"] == "provider_call_failed"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_open_breaker_rejection_keeps_its_own_stable_error() -> None:
    breaker = CircuitBreaker(1, 60.0, name="test")
    provider = CircuitBreakingProvider(_Raises(RuntimeError("down")), breaker)

    with pytest.raises(ProviderUnavailableError):
        await provider.complete(USER, max_tokens=100)
    with pytest.raises(ProviderUnavailableError) as second:
        await provider.complete(USER, max_tokens=100)

    assert str(second.value) == "Model provider temporarily unavailable"
