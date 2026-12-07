"""Does a skill's world exist here, now, in this project?

Tests: ``tests/unit/skills_mgmt/test_readiness.py``. A skill DESCRIBES what it needs (named tools
and MCP servers); it never GRANTS anything, because tool policy still decides. Each need
resolves to:

* ``ready``       it exists and is usable;
* ``missing``     it does not exist here;
* ``blocked``     it exists but is switched off or unhealthy;
* ``unavailable`` Cogentrex deliberately has no equivalent (for example a shell).

Readiness is computed per project from live facts and is never stored on the skill.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from app.skills._log import logger as _logger

logger = _logger

MAX_NEEDS = 64

# Other agents' tool names -> the Cogentrex capability that really does the same job. A name that is
# NOT here has no equivalent and is reported as such instead of being guessed. Cogentrex's native
# tools are: calculator, datetime, list_directory, read_file, web_search, write_file.
TOOL_MAP: dict[str, str] = {
    "read": "native.read_file",
    "write": "native.write_file",
    "websearch": "native.web_search",
}
# Why the common ones are unavailable, so the UI can explain instead of just refusing.
_UNAVAILABLE_REASONS = {
    "bash": "needs a shell; Cogentrex gives the model none outside the sandbox",
    "task": "needs sub-agent delegation, which the model cannot call here",
    "taskcreate": "needs sub-agent delegation, which the model cannot call here",
    "skill": "needs to invoke another skill by name; Cogentrex uses discovery instead",
    "askuserquestion": "needs an interactive question tool, which this chat lacks",
}
_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class NeedState(StrEnum):
    READY = "ready"
    MISSING = "missing"
    BLOCKED = "blocked"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class McpServerFact:
    name: str
    enabled: bool
    health: str  # "healthy" | "unknown" | "error" | "disabled"


@dataclass(frozen=True, slots=True)
class ProjectFacts:
    """What exists in ONE project right now. The caller builds it from live data every time."""

    project_id: str
    native_tools: frozenset[str]
    disabled_capabilities: frozenset[str]
    mcp_servers: tuple[McpServerFact, ...]


@dataclass(frozen=True, slots=True)
class Need:
    kind: str  # "mcp" | "tool"
    label: str
    state: NeedState
    reason: str
    resolves_to: str | None = None
    fix: str | None = None


@dataclass(frozen=True, slots=True)
class Readiness:
    project_id: str
    needs: tuple[Need, ...]
    ready: bool
    can_enable: bool
    can_trial: bool
    blocking_reason: str | None
    summary: dict[str, int]
    truncated: bool = False
    advisory: bool = True  # it describes; the tool policy decides


def _clean(text: str) -> str:
    return re.sub(r"[<>\x00-\x1f\x7f]", "", text).strip()[:120]


def _dedupe(values: tuple[str, ...]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        key = value.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(value.strip())
    return out


def _mcp_need(name: str, facts: ProjectFacts) -> Need:
    label = _clean(name)
    if not _SAFE_NAME.fullmatch(name.strip()):
        return Need(
            "mcp", label or "(invalid)", NeedState.UNAVAILABLE, "the server name is not valid"
        )
    wanted = name.strip().lower()
    found = next((s for s in facts.mcp_servers if s.name.lower() == wanted), None)
    if found is None:
        return Need(
            "mcp",
            label,
            NeedState.MISSING,
            f"Add an MCP server named '{label}' for project '{facts.project_id}'",
            fix="settings/mcp",
        )
    if not found.enabled or found.health == "disabled":
        return Need(
            "mcp",
            label,
            NeedState.BLOCKED,
            f"The MCP server '{label}' is disabled",
            fix="settings/mcp",
        )
    if found.health == "error":
        return Need(
            "mcp",
            label,
            NeedState.BLOCKED,
            f"The MCP server '{label}' is in an error state; check it in Settings",
            fix="settings/mcp",
        )
    if found.health == "unknown":
        return Need(
            "mcp",
            label,
            NeedState.READY,
            f"The MCP server '{label}' has not been checked yet",
            fix="settings/mcp",
        )
    return Need(
        "mcp", label, NeedState.READY, f"The MCP server '{label}' is configured and healthy"
    )


def _tool_need(name: str, facts: ProjectFacts) -> Need:
    label = _clean(name)
    key = name.strip().lower()
    if not _SAFE_NAME.fullmatch(name.strip()):
        return Need(
            "tool", label or "(invalid)", NeedState.UNAVAILABLE, "the tool name is not valid"
        )
    capability = TOOL_MAP.get(key)
    if capability is None:
        reason = _UNAVAILABLE_REASONS.get(key) or f"No Cogentrex equivalent exists for '{label}'"
        if key in _UNAVAILABLE_REASONS:
            reason = f"'{label}' {reason}"
        else:
            reason = f"No Cogentrex equivalent exists for '{label}'"
        return Need("tool", label, NeedState.UNAVAILABLE, reason)
    if capability in facts.disabled_capabilities:
        return Need(
            "tool",
            label,
            NeedState.BLOCKED,
            f"'{capability}' is disabled in project '{facts.project_id}'",
            resolves_to=capability,
            fix="settings/capabilities",
        )
    if capability not in facts.native_tools:
        return Need(
            "tool",
            label,
            NeedState.MISSING,
            f"'{capability}' is not available in project '{facts.project_id}'",
            resolves_to=capability,
            fix="settings/capabilities",
        )
    return Need(
        "tool", label, NeedState.READY, f"'{capability}' is available", resolves_to=capability
    )


def evaluate_requirements(
    *, mcp_servers: tuple[str, ...], tools: tuple[str, ...], facts: ProjectFacts
) -> Readiness:
    """Resolve every need against ONE project's live facts. Pure and deterministic."""
    servers = sorted(_dedupe(tuple(mcp_servers)), key=str.lower)
    named = sorted(_dedupe(tuple(tools)), key=str.lower)
    needs = [_mcp_need(s, facts) for s in servers] + [_tool_need(t, facts) for t in named]
    truncated = len(needs) > MAX_NEEDS
    needs = needs[:MAX_NEEDS]
    summary = {state.value: sum(1 for n in needs if n.state is state) for state in NeedState}
    ready = all(n.state is NeedState.READY for n in needs)
    first_problem = next((n for n in needs if n.state is not NeedState.READY), None)
    result = Readiness(
        project_id=facts.project_id,
        needs=tuple(needs),
        ready=ready,
        can_enable=ready,
        can_trial=True,
        blocking_reason=None if first_problem is None else first_problem.reason,
        summary=summary,
        truncated=truncated,
    )
    logger.info(
        "skill_requirements_evaluated",
        project=facts.project_id,
        ready=ready,
        needs=len(needs),
        ready_count=summary["ready"],
        missing=summary["missing"],
        blocked=summary["blocked"],
        unavailable=summary["unavailable"],
        truncated=truncated,
    )
    return result
