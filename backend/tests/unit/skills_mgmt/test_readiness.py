# ruff: noqa: E501  # parametrize data is kept on one line so each case reads as one fact
"""Requirements and readiness: does a skill's world exist HERE, NOW, in THIS project?

The question Luis asked: "a tool can live without the skill, but a skill that uses a tool needs the tool
beforehand, right?". Yes. Today ``required_capability_ids`` is only stored; nothing compares it to the tools
that exist. These tests state the behaviour that closes the gap.

Rules, written before the code:

* a skill DESCRIBES what it needs; it never GRANTS a tool (the tool policy still decides);
* each need resolves to a real thing or to an explicit reason it cannot:
  ``ready`` | ``missing`` (does not exist) | ``blocked`` (exists but off or unhealthy) | ``unavailable``
  (no Cogentrex equivalent exists, by design, e.g. a shell);
* overall readiness is ready only when EVERY need is ready; a skill with no needs is always ready;
* readiness is computed per project and recomputed from live facts, never cached on the skill;
* an unavailable or missing need blocks ENABLING; a trial run is still allowed (so an admin can see what the
  skill does), and the answer says so;
* the result carries reasons a person can act on, and never skill text.

Pure functions: no database, no network, no model.
"""

from __future__ import annotations

import pytest
from structlog.testing import capture_logs

from app.skills.readiness import (
    TOOL_MAP,
    McpServerFact,
    NeedState,
    ProjectFacts,
    Readiness,
    evaluate_requirements,
)

pytestmark = pytest.mark.unit


def facts(
    native: set[str] | None = None,
    disabled: set[str] | None = None,
    servers: list[McpServerFact] | None = None,
    project: str = "default",
) -> ProjectFacts:
    return ProjectFacts(
        project_id=project,
        native_tools=frozenset(native or set()),
        disabled_capabilities=frozenset(disabled or set()),
        mcp_servers=tuple(servers or ()),
    )


def server(name: str = "rube", enabled: bool = True, health: str = "healthy") -> McpServerFact:
    return McpServerFact(name=name, enabled=enabled, health=health)


def need(result: Readiness, label: str):
    return next(n for n in result.needs if n.label == label)


# ---- a skill with nothing to need is always ready --------------------------------------------------


def test_a_skill_with_no_needs_is_always_ready() -> None:
    result = evaluate_requirements(mcp_servers=(), tools=(), facts=facts())

    assert result.ready is True
    assert result.needs == ()
    assert result.can_enable is True and result.can_trial is True


def test_no_needs_stays_ready_even_with_nothing_in_the_project() -> None:
    assert evaluate_requirements(mcp_servers=(), tools=(), facts=facts(native=set())).ready is True


# ---- named tools resolve through the mapping ------------------------------------------------------


def test_a_mapped_tool_that_exists_is_ready() -> None:
    result = evaluate_requirements(
        mcp_servers=(), tools=("Read",), facts=facts(native={"native.read_file"})
    )

    n = need(result, "Read")
    assert n.state is NeedState.READY
    assert n.resolves_to == "native.read_file"
    assert result.ready is True


def test_a_mapped_tool_that_does_not_exist_here_is_missing() -> None:
    result = evaluate_requirements(mcp_servers=(), tools=("Read",), facts=facts(native=set()))

    assert need(result, "Read").state is NeedState.MISSING
    assert result.ready is False


def test_a_mapped_tool_that_the_project_disabled_is_blocked_not_missing() -> None:
    result = evaluate_requirements(
        mcp_servers=(),
        tools=("Read",),
        facts=facts(native={"native.read_file"}, disabled={"native.read_file"}),
    )

    n = need(result, "Read")
    assert n.state is NeedState.BLOCKED
    assert "disabled" in n.reason.lower()


def test_a_tool_with_no_cogentrex_equivalent_is_unavailable_by_design() -> None:
    result = evaluate_requirements(
        mcp_servers=(), tools=("Bash",), facts=facts(native={"native.read_file"})
    )

    n = need(result, "Bash")
    assert n.state is NeedState.UNAVAILABLE
    assert n.resolves_to is None
    assert "shell" in n.reason.lower()


@pytest.mark.parametrize("name", ["Bash", "Task", "TaskCreate", "Skill", "AskUserQuestion"])
def test_agent_runtime_tools_have_no_equivalent(name: str) -> None:
    assert (
        need(evaluate_requirements(mcp_servers=(), tools=(name,), facts=facts()), name).state
        is NeedState.UNAVAILABLE
    )


@pytest.mark.parametrize(
    ("name", "capability"),
    [
        ("Read", "native.read_file"),
        ("Write", "native.write_file"),
        ("WebSearch", "native.web_search"),
    ],
)
def test_the_mapping_points_named_tools_at_real_cogentrex_capabilities(
    name: str, capability: str
) -> None:
    assert TOOL_MAP[name.lower()] == capability  # keys are lowercase: lookups are case-insensitive


def test_every_mapped_capability_is_a_native_capability_id() -> None:
    assert all(v.startswith("native.") for v in TOOL_MAP.values())


def test_the_mapping_is_case_insensitive() -> None:
    result = evaluate_requirements(
        mcp_servers=(), tools=("read",), facts=facts(native={"native.read_file"})
    )

    assert result.ready is True


def test_an_unknown_tool_name_is_unavailable_with_a_clear_reason() -> None:
    result = evaluate_requirements(mcp_servers=(), tools=("FrobnicateTool",), facts=facts())

    n = need(result, "FrobnicateTool")
    assert n.state is NeedState.UNAVAILABLE
    assert "no cogentrex equivalent" in n.reason.lower()


def test_glob_and_grep_are_unavailable_because_cogentrex_has_no_recursive_search_tool() -> None:
    """Said plainly, from the tool list: calculator, datetime, list_directory, read_file, web_search, write_file.

    Glob and Grep would need a recursive search tool. Mapping them to list_directory or read_file would
    claim a capability the model does not have, so they are reported as unavailable, with a reason.
    """
    result = evaluate_requirements(
        mcp_servers=(),
        tools=("Glob", "Grep"),
        facts=facts(native={"native.list_directory", "native.read_file"}),
    )

    for name in ("Glob", "Grep"):
        n = need(result, name)
        assert n.state is NeedState.UNAVAILABLE, name
        assert "no cogentrex equivalent" in n.reason.lower()
    assert result.ready is False


# ---- MCP servers are matched by NAME ----------------------------------------------------------------


def test_an_mcp_server_that_is_configured_and_healthy_is_ready() -> None:
    result = evaluate_requirements(
        mcp_servers=("rube",), tools=(), facts=facts(servers=[server("rube")])
    )

    assert need(result, "rube").state is NeedState.READY
    assert result.ready is True


def test_an_mcp_server_that_is_not_configured_is_missing_and_says_how_to_fix_it() -> None:
    result = evaluate_requirements(mcp_servers=("rube",), tools=(), facts=facts())

    n = need(result, "rube")
    assert n.state is NeedState.MISSING
    assert "add" in n.reason.lower() and "rube" in n.reason
    assert n.fix == "settings/mcp"


def test_an_mcp_server_that_is_disabled_is_blocked() -> None:
    result = evaluate_requirements(
        mcp_servers=("rube",), tools=(), facts=facts(servers=[server("rube", enabled=False)])
    )

    assert need(result, "rube").state is NeedState.BLOCKED


def test_an_mcp_server_in_error_is_blocked_with_its_health() -> None:
    result = evaluate_requirements(
        mcp_servers=("rube",), tools=(), facts=facts(servers=[server("rube", health="error")])
    )

    n = need(result, "rube")
    assert n.state is NeedState.BLOCKED
    assert "error" in n.reason.lower()


def test_an_mcp_server_whose_health_is_unknown_is_still_ready_but_says_so() -> None:
    result = evaluate_requirements(
        mcp_servers=("rube",), tools=(), facts=facts(servers=[server("rube", health="unknown")])
    )

    n = need(result, "rube")
    assert n.state is NeedState.READY
    assert "not been checked" in n.reason.lower()


def test_server_names_match_case_insensitively() -> None:
    assert (
        evaluate_requirements(
            mcp_servers=("Rube",), tools=(), facts=facts(servers=[server("rube")])
        ).ready
        is True
    )


def test_a_server_with_a_similar_name_does_not_match() -> None:
    result = evaluate_requirements(
        mcp_servers=("rube",), tools=(), facts=facts(servers=[server("rube-staging")])
    )

    assert need(result, "rube").state is NeedState.MISSING


def test_the_same_server_in_another_project_does_not_count() -> None:
    """Facts are per project: the caller passes only THIS project's servers, and the result names the project."""
    result = evaluate_requirements(mcp_servers=("rube",), tools=(), facts=facts(project="alpha"))

    assert result.project_id == "alpha"
    assert need(result, "rube").state is NeedState.MISSING


# ---- overall readiness -----------------------------------------------------------------------------


def test_every_need_must_be_ready_for_the_skill_to_be_ready() -> None:
    result = evaluate_requirements(
        mcp_servers=("rube",),
        tools=("Read", "Bash"),
        facts=facts(native={"native.read_file"}, servers=[server("rube")]),
    )

    assert need(result, "Read").state is NeedState.READY
    assert need(result, "rube").state is NeedState.READY
    assert need(result, "Bash").state is NeedState.UNAVAILABLE
    assert result.ready is False


def test_a_not_ready_skill_cannot_be_enabled_but_can_be_tried() -> None:
    result = evaluate_requirements(mcp_servers=("rube",), tools=(), facts=facts())

    assert result.can_enable is False
    assert result.can_trial is True


def test_the_enable_block_names_the_first_problem_in_plain_words() -> None:
    result = evaluate_requirements(mcp_servers=("rube",), tools=("Bash",), facts=facts())

    assert result.blocking_reason
    assert "rube" in result.blocking_reason or "Bash" in result.blocking_reason


def test_a_ready_skill_has_no_blocking_reason() -> None:
    assert evaluate_requirements(mcp_servers=(), tools=(), facts=facts()).blocking_reason is None


def test_needs_are_listed_in_a_stable_order_servers_first() -> None:
    result = evaluate_requirements(mcp_servers=("b", "a"), tools=("Write", "Read"), facts=facts())

    assert [n.label for n in result.needs] == ["a", "b", "Read", "Write"]


def test_the_order_is_sorted_not_merely_reversed_input() -> None:
    """Three items whose reverse is NOT their sorted order, so a reversal cannot pass by chance."""
    result = evaluate_requirements(
        mcp_servers=("b", "c", "a"), tools=("Write", "WebSearch", "Read"), facts=facts()
    )

    assert [n.label for n in result.needs] == ["a", "b", "c", "Read", "WebSearch", "Write"]


def test_the_order_does_not_depend_on_the_order_of_the_input() -> None:
    one = evaluate_requirements(mcp_servers=("b", "a", "c"), tools=("Write", "Read"), facts=facts())
    two = evaluate_requirements(mcp_servers=("c", "a", "b"), tools=("Read", "Write"), facts=facts())

    assert one.needs == two.needs


def test_duplicate_needs_are_collapsed() -> None:
    result = evaluate_requirements(
        mcp_servers=("rube", "rube"), tools=("Read", "read", "Read"), facts=facts()
    )

    assert [n.label for n in result.needs] == ["rube", "Read"]


def test_the_state_counts_are_summarised_for_the_ui() -> None:
    result = evaluate_requirements(
        mcp_servers=("rube",), tools=("Read", "Bash"), facts=facts(native={"native.read_file"})
    )

    assert result.summary == {"ready": 1, "missing": 1, "blocked": 0, "unavailable": 1}


# ---- safety ------------------------------------------------------------------------------------------


def test_needs_never_grant_a_tool() -> None:
    result = evaluate_requirements(
        mcp_servers=(), tools=("Read",), facts=facts(native={"native.read_file"})
    )

    assert not hasattr(result, "grants") and not hasattr(result, "permissions")
    assert result.advisory is True  # it describes, the tool policy decides


def test_an_absurd_number_of_needs_is_bounded() -> None:
    result = evaluate_requirements(
        mcp_servers=tuple(f"srv{i}" for i in range(500)),
        tools=tuple(f"T{i}" for i in range(500)),
        facts=facts(),
    )

    assert len(result.needs) <= 64
    assert result.truncated is True


@pytest.mark.parametrize("bad", ["", "   ", "../evil", "a" * 200, "a b", "a;rm -rf /"])
def test_invalid_server_names_are_reported_not_trusted(bad: str) -> None:
    result = evaluate_requirements(
        mcp_servers=(bad,), tools=(), facts=facts(servers=[server("rube")])
    )

    assert all(n.state is not NeedState.READY for n in result.needs)


@pytest.mark.parametrize("bad", ["../evil", "a" * 200, "a b", "a;rm -rf /", "bad name"])
def test_a_malformed_server_name_is_called_invalid_not_missing(bad: str) -> None:
    """Saying 'add a server named ../evil' would invite someone to create it."""
    result = evaluate_requirements(
        mcp_servers=(bad,), tools=(), facts=facts(servers=[server("rube")])
    )

    (n,) = result.needs
    assert n.state is NeedState.UNAVAILABLE
    assert "not valid" in n.reason.lower()
    assert "add an mcp server" not in n.reason.lower()
    assert n.fix is None


@pytest.mark.parametrize("bad", ["../evil", "a" * 200, "a b", "a;rm -rf /", "bad name"])
def test_a_malformed_tool_name_is_called_invalid_not_unknown(bad: str) -> None:
    result = evaluate_requirements(mcp_servers=(), tools=(bad,), facts=facts())

    (n,) = result.needs
    assert n.state is NeedState.UNAVAILABLE
    assert "not valid" in n.reason.lower()


def test_reasons_never_contain_markup_or_control_characters() -> None:
    result = evaluate_requirements(
        mcp_servers=("<script>alert(1)</script>",), tools=("\x00Read",), facts=facts()
    )

    for n in result.needs:
        assert "<" not in n.reason and "\x00" not in n.reason


def test_labels_are_cleaned_too_because_the_ui_shows_them() -> None:
    """The label is echoed to the page; markup in it would be an injection path."""
    result = evaluate_requirements(
        mcp_servers=("<b>bold</b>", "<script>alert(1)</script>"),
        tools=("\x00Read", "a\x1bb"),
        facts=facts(),
    )

    assert len(result.needs) == 4
    for n in result.needs:
        assert not any(ch in n.label for ch in "<>\x00\x1b"), repr(n.label)


def test_the_result_is_immutable() -> None:
    result = evaluate_requirements(mcp_servers=(), tools=("Read",), facts=facts())

    with pytest.raises((AttributeError, TypeError)):
        result.ready = True  # type: ignore[misc]


def test_evaluating_twice_gives_the_same_answer() -> None:
    args = {
        "mcp_servers": ("rube",),
        "tools": ("Read", "Bash"),
        "facts": facts(native={"native.read_file"}),
    }

    assert evaluate_requirements(**args) == evaluate_requirements(**args)


def test_the_facts_are_not_modified_by_evaluating() -> None:
    f = facts(native={"native.read_file"}, servers=[server("rube")])
    before = (f.native_tools, f.mcp_servers)

    evaluate_requirements(mcp_servers=("rube",), tools=("Read",), facts=f)

    assert (f.native_tools, f.mcp_servers) == before


# ---- logging (Luis asked for logging in the tests) ---------------------------------------------------


def test_a_ready_evaluation_logs_one_info_event_with_counts() -> None:
    with capture_logs() as logs:
        evaluate_requirements(
            mcp_servers=("rube",),
            tools=("Read",),
            facts=facts(native={"native.read_file"}, servers=[server("rube")]),
        )

    events = [e for e in logs if e["event"] == "skill_requirements_evaluated"]
    assert len(events) == 1
    e = events[0]
    assert e["ready"] is True and e["project"] == "default"
    assert e["needs"] == 2 and e["log_level"] == "info"


def test_a_not_ready_evaluation_logs_the_states_but_never_skill_text() -> None:
    with capture_logs() as logs:
        evaluate_requirements(mcp_servers=("rube",), tools=("Bash",), facts=facts())

    e = next(e for e in logs if e["event"] == "skill_requirements_evaluated")
    assert e["ready"] is False
    assert e["missing"] == 1 and e["unavailable"] == 1
    assert e["log_level"] == "info"


def test_an_invalid_need_name_is_logged_without_echoing_it() -> None:
    with capture_logs() as logs:
        evaluate_requirements(mcp_servers=("<script>alert(1)</script>",), tools=(), facts=facts())

    assert "<script>" not in repr(logs)
