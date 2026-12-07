"""The readiness list of native tools must match the tools the runtime registers.

``DEFAULT_NATIVE_TOOLS`` is the one place readiness learns which tools exist. If someone adds,
renames or removes a built-in tool and forgets it, readiness would call a skill ready when its tool
is gone (or missing when it is there). These tests compare it with the real registry.
"""

from __future__ import annotations

import pytest

from app.skills.facts import DEFAULT_NATIVE_TOOLS
from app.skills.readiness import TOOL_MAP
from app.tools.builtin import register_builtin_tools
from app.tools.registry import SecureToolRegistry

pytestmark = pytest.mark.unit


def _registered() -> set[str]:
    registry = SecureToolRegistry()
    register_builtin_tools(registry)
    return {f"native.{tool['name']}" for tool in registry.list_tools()}


def test_the_readiness_tool_list_matches_the_real_builtin_registry() -> None:
    assert set(DEFAULT_NATIVE_TOOLS) == _registered()


def test_every_tool_the_mapping_points_at_really_exists() -> None:
    missing = set(TOOL_MAP.values()) - _registered()

    assert not missing, f"TOOL_MAP points at tools that are not registered: {sorted(missing)}"
