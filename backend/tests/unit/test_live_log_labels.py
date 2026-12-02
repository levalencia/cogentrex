"""Live Logs tab: every harness event is labelled with what it actually is.

Before, every entry in the live buffer was named ``runtime_event`` with the real kind buried in
``data``, so the Logs tab printed an identical line for all 25 event kinds. The label is now the
event kind and the iteration travels at the top level, so a reader can tell a model response from
a policy decision at a glance. Deterministic: scripted events, no network.
"""

from __future__ import annotations

import pytest

from app.observability.log_buffer import OwnerLogBuffer
from app.observability.runtime_events import CompositeEventSink
from app.runtime.events import AgentEvent, AgentEventKind
from app.security.persistence_redactor import PersistenceRedactor

OWNER = "user-1"


class _Tracer:
    """The sink needs a tracer; spans are irrelevant here."""

    def start_span(self, *args, **kwargs):  # pragma: no cover - exercised implicitly
        return self

    def __getattr__(self, name):
        return lambda *a, **k: self


def _sink(buffer: OwnerLogBuffer) -> CompositeEventSink:
    return CompositeEventSink(
        conversation_id="conv-1",
        run_id="run-1",
        model="model",
        redactor=PersistenceRedactor(),
        log_buffer=buffer,
        user_id=OWNER,
    )


async def _emit(sink: CompositeEventSink, kind: AgentEventKind, iteration: int, **data) -> None:
    await sink.emit(AgentEvent(kind, iteration, data))


def _entries(buffer: OwnerLogBuffer) -> list[dict]:
    return buffer.recent(owner_id=OWNER, include_all=False, limit=200)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_entry_is_named_after_the_event_kind_not_runtime_event() -> None:
    buffer = OwnerLogBuffer()
    sink = _sink(buffer)

    await _emit(sink, AgentEventKind.RUN_STARTED, 0)
    await _emit(sink, AgentEventKind.MODEL_RESPONSE, 1)
    await _emit(sink, AgentEventKind.TOOL_CALL_REQUESTED, 1, id="c1", name="calculator")

    names = [entry["event"] for entry in _entries(buffer)]
    assert names == ["run_started", "model_response", "tool_call_requested"]
    assert "runtime_event" not in names


@pytest.mark.unit
@pytest.mark.asyncio
async def test_every_event_kind_gets_its_own_distinct_label() -> None:
    buffer = OwnerLogBuffer()
    sink = _sink(buffer)

    for kind in AgentEventKind:
        await _emit(sink, kind, 1)

    names = [entry["event"] for entry in _entries(buffer)]
    assert names == [kind.value for kind in AgentEventKind]
    assert len(set(names)) == len(AgentEventKind)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_iteration_is_a_top_level_field() -> None:
    buffer = OwnerLogBuffer()
    sink = _sink(buffer)

    await _emit(sink, AgentEventKind.ITERATION_STARTED, 2)

    (entry,) = _entries(buffer)
    assert entry["iteration"] == 2


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_run_id_is_top_level_so_the_ui_can_filter_to_one_run() -> None:
    buffer = OwnerLogBuffer()
    sink = _sink(buffer)

    await _emit(sink, AgentEventKind.RUN_STARTED, 0)

    (entry,) = _entries(buffer)
    assert entry["run_id"] == "run-1"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_the_existing_data_payload_is_unchanged_for_current_consumers() -> None:
    buffer = OwnerLogBuffer()
    sink = _sink(buffer)

    await _emit(sink, AgentEventKind.TOOL_CALL_COMPLETED, 1, id="c1", name="calculator")

    (entry,) = _entries(buffer)
    data = entry["data"]
    assert data["event_kind"] == "tool_call_completed"
    assert data["iteration"] == 1
    assert data["run_id"] == "run-1"
    assert data["data"]["name"] == "calculator"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_failure_level_is_reported_for_a_failed_stop() -> None:
    buffer = OwnerLogBuffer()
    sink = _sink(buffer)

    await _emit(sink, AgentEventKind.RUN_STOPPED, 1, reason="provider_error", error="boom")
    await _emit(sink, AgentEventKind.RUN_STOPPED, 1, reason="completed")

    failed, fine = _entries(buffer)
    assert failed["level"] == "error"
    assert fine["level"] == "info"


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind",
    [
        AgentEventKind.BUDGET_BLOCKED,
        AgentEventKind.PROVIDER_CAPABILITY_REJECTED,
        AgentEventKind.STRUCTURED_OUTPUT_REJECTED,
        AgentEventKind.TOOL_DENIED,
    ],
)
async def test_rejections_and_denials_are_warnings(kind: AgentEventKind) -> None:
    buffer = OwnerLogBuffer()
    sink = _sink(buffer)

    await _emit(sink, kind, 1)

    (entry,) = _entries(buffer)
    assert entry["level"] == "warn"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_entries_stay_owner_scoped() -> None:
    buffer = OwnerLogBuffer()
    sink = _sink(buffer)

    await _emit(sink, AgentEventKind.RUN_STARTED, 0)

    assert buffer.recent(owner_id="someone-else", include_all=False, limit=50) == []
