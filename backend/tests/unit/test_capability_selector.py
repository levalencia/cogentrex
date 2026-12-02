from __future__ import annotations

import pytest

from app.capabilities.index import CapabilityIndex
from app.capabilities.models import CapabilityDescriptor, CapabilityKind, PermissionDecision
from app.capabilities.selector import SelectionRequest, select_capabilities

pytestmark = pytest.mark.unit


def cap(
    identifier: str,
    *,
    kind: CapabilityKind = CapabilityKind.SKILL,
    description: str = "",
    triggers: tuple[str, ...] = (),
    negative: tuple[str, ...] = (),
    permissions: tuple[str, ...] = (),
    cost: int = 10,
    priority: int = 0,
) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        id=identifier,
        kind=kind,
        name=identifier,
        description=description,
        triggers=triggers,
        negative_triggers=negative,
        required_permissions=permissions,
        context_cost=cost,
        priority=priority,
        version="1",
        content_hash="a" * 64,
    )


def test_index_supports_all_kinds_and_rejects_duplicate_ids() -> None:
    values = [
        cap("skill", kind=CapabilityKind.SKILL),
        cap("native", kind=CapabilityKind.NATIVE),
        cap("mcp", kind=CapabilityKind.MCP),
    ]
    index = CapabilityIndex(values)
    assert [x.id for x in index.all()] == ["mcp", "native", "skill"]
    with pytest.raises(ValueError, match="duplicate"):
        CapabilityIndex([values[0], values[0]])


def test_deterministic_scoring_reasons_and_tie_breaking() -> None:
    index = CapabilityIndex(
        [
            cap(
                "z-review",
                description="review python code",
                triggers=("code review", "python"),
                priority=1,
            ),
            cap(
                "a-review",
                description="review python code",
                triggers=("code review", "python"),
                priority=1,
            ),
            cap("docs", triggers=("documentation",)),
        ]
    )
    request = SelectionRequest(intent="Please do a Python code review", context_budget=100)
    first = select_capabilities(index, request)
    second = select_capabilities(index, request)
    assert first == second
    assert [x.descriptor.id for x in first.selected] == ["a-review", "z-review"]
    assert first.selected[0].score > 0
    assert "trigger:code review" in first.selected[0].reasons
    assert [x.descriptor.id for x in first.rejected] == ["docs"]
    assert first.rejected[0].reasons == ("not_relevant",)


def test_negative_trigger_prevents_selection_even_with_positive_match_and_pin() -> None:
    index = CapabilityIndex([cap("review", triggers=("review",), negative=("do not review",))])
    result = select_capabilities(
        index,
        SelectionRequest(
            intent="do not review this", pinned_ids=frozenset({"review"}), context_budget=100
        ),
    )
    assert result.selected == ()
    assert result.rejected[0].reasons == ("negative_trigger:do not review",)


def test_denied_capabilities_are_invisible_before_selection() -> None:
    index = CapabilityIndex(
        [
            cap("safe", triggers=("deploy",), permissions=("read",)),
            cap(
                "secret-deploy",
                kind=CapabilityKind.MCP,
                triggers=("deploy",),
                permissions=("network",),
            ),
        ]
    )
    result = select_capabilities(
        index,
        SelectionRequest(
            intent="deploy",
            permission_decisions={
                "read": PermissionDecision.ALLOW,
                "network": PermissionDecision.DENY,
            },
            context_budget=100,
        ),
    )
    assert [x.descriptor.id for x in result.selected] == ["safe"]
    assert all(x.descriptor.id != "secret-deploy" for x in (*result.selected, *result.rejected))
    assert result.hidden_ids == ("secret-deploy",)


def test_required_permission_is_default_deny_when_policy_is_absent() -> None:
    index = CapabilityIndex([cap("network-tool", triggers=("fetch",), permissions=("network",))])
    result = select_capabilities(index, SelectionRequest(intent="fetch", context_budget=100))
    assert result.selected == result.rejected == ()
    assert result.hidden_ids == ("network-tool",)


def test_ask_is_visible_and_selected_with_approval_reason() -> None:
    index = CapabilityIndex([cap("write", triggers=("format",), permissions=("write",))])
    result = select_capabilities(
        index,
        SelectionRequest(
            intent="format code", permission_decisions={"write": "ask"}, context_budget=100
        ),
    )
    assert result.selected[0].requires_approval is True
    assert "permission_ask:write" in result.selected[0].reasons


def test_pins_rank_first_but_do_not_bypass_policy_negative_or_budget() -> None:
    index = CapabilityIndex(
        [cap("auto", triggers=("test",), cost=5), cap("pin", cost=7), cap("too-big", cost=100)]
    )
    result = select_capabilities(
        index,
        SelectionRequest(
            intent="test", pinned_ids=frozenset({"pin", "too-big"}), context_budget=12
        ),
    )
    assert [x.descriptor.id for x in result.selected] == ["pin", "auto"]
    assert result.context_cost == 12
    assert next(x for x in result.rejected if x.descriptor.id == "too-big").reasons == (
        "context_budget",
    )


def test_path_scope_and_limit_are_deterministic() -> None:
    index = CapabilityIndex(
        [
            cap("global", triggers=("build",), cost=1),
            CapabilityDescriptor(
                id="web",
                kind="native",
                name="web",
                description="",
                triggers=("build",),
                path_scopes=("src/web",),
                context_cost=1,
            ),
            CapabilityDescriptor(
                id="api",
                kind="native",
                name="api",
                description="",
                triggers=("build",),
                path_scopes=("src/api",),
                context_cost=1,
            ),
        ]
    )
    result = select_capabilities(
        index,
        SelectionRequest(
            intent="build", current_path="src/web/page.py", context_budget=10, limit=1
        ),
    )
    assert [x.descriptor.id for x in result.selected] == ["web"]
    assert next(x for x in result.rejected if x.descriptor.id == "api").reasons == ("path_scope",)


# ---- metadata overlap must be a signal, not noise --------------------------------------------
#
# Found live: with four skills enabled, "write tests for this parser, tdd style" also selected
# code-review, whose only link was the word "for" in its description. A function word is not
# evidence that a skill is relevant.


def _overlap_request(intent: str) -> SelectionRequest:
    return SelectionRequest(intent=intent, context_budget=1000)


def test_a_stop_word_alone_is_not_a_reason_to_select() -> None:
    index = CapabilityIndex(
        [cap("reviewer", description="Review code for correctness and the style")]
    )

    result = select_capabilities(index, _overlap_request("write something for the team"))

    assert result.selected == ()
    assert result.rejected[0].reasons == ("not_relevant",)


def test_several_stop_words_together_still_do_not_select() -> None:
    index = CapabilityIndex(
        [cap("reviewer", description="a guide to the use of this tool for you")]
    )

    result = select_capabilities(index, _overlap_request("how to use this for the best"))

    assert result.selected == ()


def test_a_real_content_word_still_counts_as_overlap() -> None:
    index = CapabilityIndex([cap("reviewer", description="Review code for correctness")])

    result = select_capabilities(index, _overlap_request("check the correctness of my parser"))

    assert [x.descriptor.id for x in result.selected] == ["reviewer"]
    assert "metadata_overlap:1" in result.selected[0].reasons


def test_the_overlap_count_ignores_stop_words_but_keeps_content_words() -> None:
    index = CapabilityIndex(
        [cap("reviewer", description="Review code for correctness and security")]
    )

    result = select_capabilities(index, _overlap_request("review the code for security"))

    assert "metadata_overlap:3" in result.selected[0].reasons  # review, code, security


def test_a_trigger_phrase_is_unaffected_by_the_stop_word_rule() -> None:
    index = CapabilityIndex([cap("reviewer", triggers=("for the team",))])

    result = select_capabilities(index, _overlap_request("a note for the team"))

    assert "trigger:for the team" in result.selected[0].reasons


def test_the_stop_word_rule_is_case_insensitive() -> None:
    index = CapabilityIndex([cap("reviewer", description="Review code FOR correctness")])

    result = select_capabilities(index, _overlap_request("Write It For ME"))

    assert result.selected == ()


def test_stop_words_in_the_skill_name_do_not_count_either() -> None:
    index = CapabilityIndex([cap("tools-for-the-job")])

    result = select_capabilities(index, _overlap_request("a plan for the job"))

    assert [x.descriptor.id for x in result.selected] == ["tools-for-the-job"]
    assert (
        "metadata_overlap:1" in result.selected[0].reasons
    )  # only "job" counts; "tools"... not in intent


# ---- vector similarity inside the selector ----------------------------------------------------
#
# The selector is the single place scores are combined. Similarities arrive from outside (they
# need an embedding provider); the rules for using them live in app/skills/ranking.py.


def _sim_request(intent: str, sims: dict[str, float], **kw) -> SelectionRequest:
    return SelectionRequest(intent=intent, context_budget=1000, similarities=sims, **kw)


def test_without_similarities_the_selector_behaves_exactly_as_before() -> None:
    index = CapabilityIndex([cap("a", triggers=("code review",))])

    plain = select_capabilities(index, SelectionRequest(intent="code review", context_budget=100))
    with_empty = select_capabilities(
        index, SelectionRequest(intent="code review", context_budget=100, similarities={})
    )

    assert plain == with_empty


def test_a_strong_similarity_selects_a_skill_with_no_word_in_common() -> None:
    index = CapabilityIndex([cap("perf", description="Measure runtime speed")])

    result = select_capabilities(index, _sim_request("why is my program sluggish", {"perf": 0.6}))

    assert [x.descriptor.id for x in result.selected] == ["perf"]
    assert result.selected[0].reasons == ("vector:0.60",)


def test_a_weak_similarity_alone_does_not_select() -> None:
    index = CapabilityIndex([cap("perf", description="Measure runtime speed")])

    result = select_capabilities(index, _sim_request("hello there", {"perf": 0.22}))

    assert result.selected == ()
    assert result.rejected[0].reasons == ("not_relevant",)


def test_a_lone_skill_at_the_floor_is_selected_on_its_vector() -> None:
    """0.25 was a reject under the old fixed 0.35 bar; live data showed 0.26 to 0.34 are right."""
    index = CapabilityIndex([cap("perf", description="Measure runtime speed")])

    result = select_capabilities(index, _sim_request("my app is sluggish", {"perf": 0.25}))

    assert [x.descriptor.id for x in result.selected] == ["perf"]


def test_two_skills_close_together_are_both_rejected_without_a_margin() -> None:
    index = CapabilityIndex(
        [cap("a", description="alpha topic"), cap("b", description="beta topic")]
    )

    result = select_capabilities(index, _sim_request("something", {"a": 0.28, "b": 0.27}))

    assert result.selected == ()


def test_similarity_reorders_candidates_that_are_otherwise_tied() -> None:
    index = CapabilityIndex([cap("a", triggers=("review",)), cap("b", triggers=("review",))])

    result = select_capabilities(index, _sim_request("review this", {"a": 0.2, "b": 0.9}))

    assert [x.descriptor.id for x in result.selected] == ["b", "a"]


def test_the_selection_limit_keeps_the_most_similar() -> None:
    index = CapabilityIndex([cap(n, description=n) for n in ("a", "b", "c", "d")])

    result = select_capabilities(
        index, _sim_request("anything", {"a": 0.5, "b": 0.9, "c": 0.7, "d": 0.6}, limit=2)
    )

    assert [x.descriptor.id for x in result.selected] == ["b", "c"]
    assert {x.descriptor.id for x in result.rejected} == {"a", "d"}


def test_a_negative_trigger_beats_any_similarity() -> None:
    index = CapabilityIndex([cap("r", triggers=("review",), negative=("do not review",))])

    result = select_capabilities(index, _sim_request("do not review this", {"r": 1.0}))

    assert result.selected == ()
    assert result.rejected[0].reasons[0].startswith("negative_trigger:")


def test_a_denied_capability_stays_hidden_whatever_its_similarity() -> None:
    index = CapabilityIndex([cap("secret", permissions=("write",))])

    result = select_capabilities(
        index,
        SelectionRequest(
            intent="x",
            context_budget=100,
            permission_decisions={"write": "deny"},
            similarities={"secret": 1.0},
        ),
    )

    assert result.selected == ()
    assert "secret" in result.hidden_ids


def test_a_similarity_does_not_bypass_the_context_budget() -> None:
    index = CapabilityIndex([cap("big", cost=500, description="big")])

    result = select_capabilities(
        index, SelectionRequest(intent="x", context_budget=10, similarities={"big": 0.99})
    )

    assert result.selected == ()
    assert result.rejected[0].reasons == ("context_budget",)


def test_a_forced_skill_is_selected_and_labelled_and_outranks_a_pin() -> None:
    index = CapabilityIndex([cap("pin"), cap("pick")])

    result = select_capabilities(
        index,
        SelectionRequest(
            intent="whatever",
            context_budget=1000,
            pinned_ids=frozenset({"pin"}),
            forced_ids=frozenset({"pick"}),
        ),
    )

    assert [x.descriptor.id for x in result.selected] == ["pick", "pin"]
    assert "user_selected" in result.selected[0].reasons


def test_a_forced_skill_still_respects_a_negative_trigger() -> None:
    index = CapabilityIndex([cap("r", negative=("do not review",))])

    result = select_capabilities(
        index,
        SelectionRequest(intent="do not review", context_budget=100, forced_ids=frozenset({"r"})),
    )

    assert result.selected == ()


def test_a_forced_skill_still_respects_the_context_budget() -> None:
    index = CapabilityIndex([cap("big", cost=500)])

    result = select_capabilities(
        index,
        SelectionRequest(intent="x", context_budget=10, forced_ids=frozenset({"big"})),
    )

    assert result.selected == ()


def test_a_forced_skill_is_not_counted_against_a_similarity_floor() -> None:
    index = CapabilityIndex([cap("pick", description="unrelated")])

    result = select_capabilities(
        index,
        SelectionRequest(
            intent="x",
            context_budget=100,
            forced_ids=frozenset({"pick"}),
            similarities={"pick": 0.0},
        ),
    )

    assert [x.descriptor.id for x in result.selected] == ["pick"]
