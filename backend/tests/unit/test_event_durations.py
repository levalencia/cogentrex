"""Exact durations on persisted model and tool events.

The event sink already measured these for OpenTelemetry (model span start to MODEL_RESPONSE, tool
span start to TOOL_CALL_COMPLETED) and then discarded the number before persisting. It now rides
along as ``duration_ms`` so the timeline can draw real bars instead of the gap to the next event.
Deterministic: an injected clock, no sleeping, no network.
"""

from __future__ import annotations

import pytest

from app.observability.log_buffer import OwnerLogBuffer
from app.observability.runtime_events import CompositeEventSink
from app.runtime.events import AgentEvent, AgentEventKind
from app.security.persistence_redactor import PersistenceRedactor
from app.services.run_ledger import _SAFE_FIELDS, safe_event_payload


class _Repo:
    def __init__(self) -> None:
        self.events: list[dict] = []

    async def append_runtime_event(self, **event) -> None:
        self.events.append(event)


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _sink(clock: _Clock, repo: _Repo) -> CompositeEventSink:
    return CompositeEventSink(
        conversation_id="c1",
        run_id="r1",
        model="m",
        redactor=PersistenceRedactor(),
        log_buffer=OwnerLogBuffer(),
        user_id="u1",
        repository=repo,
        clock=clock,
    )


def _persisted(repo: _Repo, kind: AgentEventKind) -> dict:
    return next(e for e in repo.events if e["kind"] == kind.value)["data"]


@pytest.mark.unit
def test_duration_is_an_allowed_field_for_exactly_the_two_kinds_that_measure_it() -> None:
    assert "duration_ms" in _SAFE_FIELDS[AgentEventKind.MODEL_RESPONSE.value]
    assert "duration_ms" in _SAFE_FIELDS[AgentEventKind.TOOL_CALL_COMPLETED.value]
    for kind, fields in _SAFE_FIELDS.items():
        if kind not in (
            AgentEventKind.MODEL_RESPONSE.value,
            AgentEventKind.TOOL_CALL_COMPLETED.value,
        ):
            assert "duration_ms" not in fields, f"{kind} must not accept a duration"


@pytest.mark.unit
def test_a_stored_duration_survives_the_allow_list() -> None:
    safe = safe_event_payload(
        AgentEventKind.MODEL_RESPONSE.value,
        {"provider_stop_reason": "end_turn", "duration_ms": 2150.5},
        PersistenceRedactor(),
    )
    assert safe["duration_ms"] == 2150.5


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_model_response_records_how_long_the_model_call_took() -> None:
    clock, repo = _Clock(), _Repo()
    sink = _sink(clock, repo)

    await sink.emit(AgentEvent(AgentEventKind.RUN_STARTED, 0))
    await sink.emit(AgentEvent(AgentEventKind.ITERATION_STARTED, 1))
    clock.advance(2.15)
    await sink.emit(
        AgentEvent(AgentEventKind.MODEL_RESPONSE, 1, {"provider_stop_reason": "end_turn"})
    )

    assert _persisted(repo, AgentEventKind.MODEL_RESPONSE)["duration_ms"] == pytest.approx(2150.0)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_tool_completion_records_how_long_the_tool_ran() -> None:
    clock, repo = _Clock(), _Repo()
    sink = _sink(clock, repo)

    await sink.emit(AgentEvent(AgentEventKind.RUN_STARTED, 0))
    await sink.emit(
        AgentEvent(AgentEventKind.TOOL_CALL_REQUESTED, 1, {"id": "c1", "name": "calculator"})
    )
    clock.advance(0.38)
    await sink.emit(
        AgentEvent(
            AgentEventKind.TOOL_CALL_COMPLETED,
            1,
            {"id": "c1", "name": "calculator", "status": "ok"},
        )
    )

    data = _persisted(repo, AgentEventKind.TOOL_CALL_COMPLETED)
    assert data["duration_ms"] == pytest.approx(380.0)
    assert data["status"] == "ok"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_two_interleaved_tools_are_timed_independently() -> None:
    clock, repo = _Clock(), _Repo()
    sink = _sink(clock, repo)
    await sink.emit(AgentEvent(AgentEventKind.RUN_STARTED, 0))

    await sink.emit(AgentEvent(AgentEventKind.TOOL_CALL_REQUESTED, 1, {"id": "a", "name": "fast"}))
    clock.advance(0.1)
    await sink.emit(AgentEvent(AgentEventKind.TOOL_CALL_REQUESTED, 1, {"id": "b", "name": "slow"}))
    clock.advance(0.2)
    await sink.emit(AgentEvent(AgentEventKind.TOOL_CALL_COMPLETED, 1, {"id": "a", "name": "fast"}))
    clock.advance(0.9)
    await sink.emit(AgentEvent(AgentEventKind.TOOL_CALL_COMPLETED, 1, {"id": "b", "name": "slow"}))

    done = {
        e["data"]["id"]: e["data"]["duration_ms"]
        for e in repo.events
        if e["kind"] == AgentEventKind.TOOL_CALL_COMPLETED.value
    }
    assert done == {"a": pytest.approx(300.0), "b": pytest.approx(1100.0)}


@pytest.mark.unit
@pytest.mark.asyncio
async def test_each_model_call_is_timed_from_its_own_iteration_start() -> None:
    clock, repo = _Clock(), _Repo()
    sink = _sink(clock, repo)
    await sink.emit(AgentEvent(AgentEventKind.RUN_STARTED, 0))

    await sink.emit(AgentEvent(AgentEventKind.ITERATION_STARTED, 1))
    clock.advance(1.0)
    await sink.emit(AgentEvent(AgentEventKind.MODEL_RESPONSE, 1, {}))
    clock.advance(5.0)  # tool time between the calls must NOT leak into the next model call
    await sink.emit(AgentEvent(AgentEventKind.ITERATION_STARTED, 2))
    clock.advance(0.5)
    await sink.emit(AgentEvent(AgentEventKind.MODEL_RESPONSE, 2, {}))

    durations = [
        e["data"]["duration_ms"]
        for e in repo.events
        if e["kind"] == AgentEventKind.MODEL_RESPONSE.value
    ]
    assert durations == [pytest.approx(1000.0), pytest.approx(500.0)]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_other_event_kinds_carry_no_duration() -> None:
    clock, repo = _Clock(), _Repo()
    sink = _sink(clock, repo)
    await sink.emit(AgentEvent(AgentEventKind.RUN_STARTED, 0))
    await sink.emit(AgentEvent(AgentEventKind.ITERATION_STARTED, 1))
    await sink.emit(
        AgentEvent(AgentEventKind.POLICY_DECIDED, 1, {"id": "c1", "name": "x", "action": "allow"})
    )
    await sink.emit(AgentEvent(AgentEventKind.RUN_STOPPED, 1, {"reason": "completed"}))

    for event in repo.events:
        if event["kind"] not in (
            AgentEventKind.MODEL_RESPONSE.value,
            AgentEventKind.TOOL_CALL_COMPLETED.value,
        ):
            assert "duration_ms" not in event["data"], event["kind"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_completion_with_no_matching_request_still_records_a_duration() -> None:
    """The sink already tolerates an unmatched completion; it must not crash on the new field."""
    clock, repo = _Clock(), _Repo()
    sink = _sink(clock, repo)
    await sink.emit(AgentEvent(AgentEventKind.RUN_STARTED, 0))
    await sink.emit(
        AgentEvent(AgentEventKind.TOOL_CALL_COMPLETED, 1, {"id": "orphan", "name": "x"})
    )

    data = _persisted(repo, AgentEventKind.TOOL_CALL_COMPLETED)
    assert data["duration_ms"] == pytest.approx(0.0)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_duration_is_never_negative() -> None:
    clock, repo = _Clock(), _Repo()
    sink = _sink(clock, repo)
    await sink.emit(AgentEvent(AgentEventKind.RUN_STARTED, 0))
    await sink.emit(AgentEvent(AgentEventKind.ITERATION_STARTED, 1))
    clock.advance(-3.0)  # a clock that stepped backwards
    await sink.emit(AgentEvent(AgentEventKind.MODEL_RESPONSE, 1, {}))

    assert _persisted(repo, AgentEventKind.MODEL_RESPONSE)["duration_ms"] >= 0


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_live_log_entry_carries_the_duration_too() -> None:
    clock, repo = _Clock(), _Repo()
    buffer = OwnerLogBuffer()
    sink = CompositeEventSink(
        conversation_id="c1",
        run_id="r1",
        model="m",
        redactor=PersistenceRedactor(),
        log_buffer=buffer,
        user_id="u1",
        repository=repo,
        clock=clock,
    )
    await sink.emit(AgentEvent(AgentEventKind.RUN_STARTED, 0))
    await sink.emit(AgentEvent(AgentEventKind.ITERATION_STARTED, 1))
    clock.advance(0.75)
    await sink.emit(AgentEvent(AgentEventKind.MODEL_RESPONSE, 1, {}))

    entry = buffer.recent(owner_id="u1", include_all=False, limit=10)[-1]
    assert entry["data"]["data"]["duration_ms"] == pytest.approx(750.0)
