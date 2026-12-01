"""Output-limit prompt wiring: the configured value must reach the SYSTEM prompt.

Mirrors tests/unit/test_tool_budget_wiring.py for the per-reply output cap.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from app.runtime.context import build_effective_context, build_messages
from app.runtime.models import Role
from app.runtime.output_limit import output_limit_notice
from app.runtime.support import prepare_effective_context, prepare_messages


class _NoTools:
    def list_tools(self):
        return []


class _EmptyMemory:
    async def retrieve_with_metadata(self, conversation_id, limit=20, user_id="default"):
        del conversation_id, limit, user_id
        return []


@pytest.mark.unit
@pytest.mark.asyncio
async def test_effective_context_states_the_configured_output_limit() -> None:
    context = await build_effective_context(
        "hello",
        "conv-1",
        _EmptyMemory(),
        _NoTools(),
        user_id="owner",
        project_id="project",
        run_id="run-1",
        max_output_tokens=7777,
    )
    system = context.messages[0]
    assert system.role is Role.SYSTEM
    assert output_limit_notice(7777).strip() in system.content


@pytest.mark.unit
@pytest.mark.asyncio
async def test_no_notice_when_the_limit_is_not_provided() -> None:
    """Callers that do not pass a limit keep the exact previous prompt (no notice)."""
    context = await build_effective_context(
        "hello",
        "conv-1",
        _EmptyMemory(),
        _NoTools(),
        user_id="owner",
        project_id="project",
        run_id="run-1",
    )
    assert "Output limit:" not in context.messages[0].content


@pytest.mark.unit
@pytest.mark.asyncio
async def test_build_messages_states_the_configured_output_limit() -> None:
    messages = await build_messages(
        "hello", "conv-1", _EmptyMemory(), _NoTools(), max_output_tokens=5000
    )
    assert output_limit_notice(5000).strip() in messages[0].content


@pytest.mark.unit
@pytest.mark.asyncio
async def test_prepare_effective_context_propagates_output_limit() -> None:
    context = await prepare_effective_context(
        "hello",
        "conv-1",
        _EmptyMemory(),
        _NoTools(),
        "",
        user_id="owner",
        project_id="project",
        run_id="run-1",
        max_output_tokens=6100,
    )
    assert output_limit_notice(6100).strip() in context.messages[0].content


@pytest.mark.unit
@pytest.mark.asyncio
async def test_prepare_messages_propagates_output_limit() -> None:
    messages = await prepare_messages(
        "hello", "conv-1", _EmptyMemory(), _NoTools(), "", max_output_tokens=6200
    )
    assert output_limit_notice(6200).strip() in messages[0].content


@pytest.mark.unit
@pytest.mark.asyncio
async def test_request_context_preparer_propagates_output_limit() -> None:
    """The full prepare() path used by both /chat and /stream must render the limit."""
    from app.services.request_context import RequestContextPreparationService

    def _empty_selection() -> MagicMock:
        return MagicMock(
            blocks=[],
            manifest=MagicMock(
                skill_ids=(),
                instruction_revisions=(),
                skill_revisions=(),
                selected_capability_ids=(),
                rejected_capability_ids=(),
                context_cost_bytes=0,
            ),
        )

    discovery = AsyncMock()
    discovery.discover = AsyncMock(return_value=_empty_selection())
    enrichment = AsyncMock()
    enrichment.enrich = AsyncMock(return_value=_empty_selection())
    snapshots = AsyncMock()
    snapshots.record = AsyncMock(return_value=None)
    preferences = AsyncMock()
    preferences.list = AsyncMock(return_value=[])
    tools = MagicMock()
    tools.list_tools = lambda: []
    tools.definitions = lambda: ()
    tools.get_tool = lambda name: None
    service = RequestContextPreparationService(discovery, enrichment, snapshots, preferences)

    class _MemoryWithMessage:
        async def retrieve_with_metadata(self, conversation_id, limit=20, user_id="default"):
            del conversation_id, limit, user_id
            return [{"id": 1, "role": "user", "content": "hello"}]

    prepared = await service.prepare(
        owner_id="owner",
        project_id="project",
        intent="hello",
        current_path=None,
        run_id="run-1",
        conversation_id="conv-1",
        memory=_MemoryWithMessage(),
        tools=tools,
        images=None,
        persistent_memory_text="",
        memory_ids=(),
        current_message_id=1,
        application_secret="s" * 32,
        max_context_bytes=100_000,
        max_tokens=50_000,
        max_output_tokens=8123,
    )
    assert output_limit_notice(8123).strip() in prepared.effective_context.messages[0].content
