"""Live facts for the requirements panel: what exists in ONE project right now.

The caller builds a fresh ``ProjectFacts`` for every request. Nothing here is cached on the skill,
so a tool that disappears, a project that disables a capability or an MCP server that goes unhealthy
changes the answer on the next call.
"""

from __future__ import annotations

from typing import Any

from app.skills._log import logger as _logger
from app.skills.readiness import McpServerFact, ProjectFacts

logger = _logger

# The model-callable native tools Cogentrex registers (app/tools/builtin.py). Kept here as the ONE
# place the readiness check learns about them; test_facts.py compares it with the real
# registry so it cannot drift silently.
DEFAULT_NATIVE_TOOLS = frozenset(
    {
        "native.calculator",
        "native.datetime",
        "native.list_directory",
        "native.read_file",
        "native.web_search",
        "native.write_file",
    }
)


async def build_project_facts(
    *,
    owner_id: str,
    project_id: str,
    preferences: Any,
    mcp_repository: Any,
    native_tools: frozenset[str] = DEFAULT_NATIVE_TOOLS,
) -> ProjectFacts:
    """Read a project's disabled capabilities and MCP servers; add the native tools."""
    disabled: set[str] = set()
    try:
        for row in await preferences.list(owner_id=owner_id, project_id=project_id):
            if not row.enabled:
                disabled.add(row.capability_id)
    except Exception as exc:  # a read failure must not turn into "everything is ready"
        logger.warning("skill_facts_preferences_failed", error_type=type(exc).__name__)
        raise
    servers: list[McpServerFact] = []
    try:
        for record in await mcp_repository.list(owner_id=owner_id, project_id=project_id):
            servers.append(
                McpServerFact(
                    name=record.name,
                    enabled=bool(record.enabled),
                    health=str(getattr(record.health, "value", record.health)),
                )
            )
    except Exception as exc:
        logger.warning("skill_facts_mcp_failed", error_type=type(exc).__name__)
        raise
    return ProjectFacts(
        project_id=project_id,
        native_tools=frozenset(native_tools),
        disabled_capabilities=frozenset(disabled),
        mcp_servers=tuple(servers),
    )
