"""The admin-editable final-answer character cap (``max_response_chars``).

Context: the runtime's compliance step truncates every final answer to 10,000 characters
(``CompliancePolicy.max_response_length``). Cutting an HTML reply there removes its closing tag, so
no artifact can be extracted, and it makes the output-token limit meaningless for long answers.
This cap is a separate, character-based safety net, so it is its own setting.
"""

from __future__ import annotations

import pytest

from app.agents.mock_llm import MockLLM
from app.runtime import AgentRuntime, Message, ModelResponse, Role, RuntimeBudget, TokenUsage
from app.runtime.output_limit import (
    DEFAULT_RESPONSE_CHARS,
    MAX_RESPONSE_CHARS,
    MIN_RESPONSE_CHARS,
)
from app.security.compliance import (
    ComplianceChecker,
    CompliancePolicy,
    MandatoryComplianceService,
    default_compliance,
    with_max_response_length,
)
from app.services.artifacts import detect_artifact_in_response
from app.tools.registry import SecureToolRegistry

DONE = ModelResponse
USER = [Message(Role.USER, "go")]


def _html(n_rows: int) -> str:
    rows = "".join(f"<tr><td>row {i}</td></tr>" for i in range(n_rows))
    return f"<!DOCTYPE html><html><body><table>{rows}</table></body></html>"


# ---- constants -------------------------------------------------------------------------------


@pytest.mark.unit
def test_default_matches_the_previous_hard_coded_cap() -> None:
    assert DEFAULT_RESPONSE_CHARS == 10_000
    assert MIN_RESPONSE_CHARS < DEFAULT_RESPONSE_CHARS < MAX_RESPONSE_CHARS


@pytest.mark.unit
def test_the_default_policy_is_unchanged() -> None:
    assert default_compliance._checker.policy.max_response_length == DEFAULT_RESPONSE_CHARS


# ---- per-request policy override -------------------------------------------------------------


@pytest.mark.unit
def test_override_changes_only_the_length_and_keeps_every_other_rule() -> None:
    base = default_compliance
    custom = with_max_response_length(base, 50_000)
    policy = custom._checker.policy
    original = base._checker.policy

    assert policy.max_response_length == 50_000
    assert policy.forbidden_topics == original.forbidden_topics
    assert policy.required_disclaimers == original.required_disclaimers
    assert policy.content_categories == original.content_categories


@pytest.mark.unit
def test_override_never_mutates_the_shared_default() -> None:
    before = default_compliance._checker.policy.max_response_length

    with_max_response_length(default_compliance, 123_456)

    assert default_compliance._checker.policy.max_response_length == before


@pytest.mark.unit
def test_two_overrides_do_not_see_each_others_value() -> None:
    a = with_max_response_length(default_compliance, 20_000)
    b = with_max_response_length(default_compliance, 80_000)

    assert a._checker.policy.max_response_length == 20_000
    assert b._checker.policy.max_response_length == 80_000


@pytest.mark.unit
def test_a_longer_cap_lets_a_long_reply_through_and_a_shorter_one_still_cuts() -> None:
    text = "x" * 30_000

    assert len(with_max_response_length(default_compliance, 50_000).enforce_output(text)) == 30_000
    assert len(with_max_response_length(default_compliance, 1_000).enforce_output(text)) == 1_000


@pytest.mark.unit
def test_forbidden_topics_are_still_enforced_with_a_raised_cap() -> None:
    custom = with_max_response_length(default_compliance, 500_000)

    withheld = custom.enforce_output("a tutorial on bomb-making")

    assert withheld == "[Response withheld by compliance policy]"


@pytest.mark.unit
def test_disclaimers_are_still_added_with_a_raised_cap() -> None:
    custom = with_max_response_length(default_compliance, 500_000)

    assert "not medical advice" in custom.enforce_output("Discussion of treatment and dosage.")


@pytest.mark.unit
@pytest.mark.parametrize("bad", [0, -1, 999, MAX_RESPONSE_CHARS + 1])
def test_override_rejects_values_outside_the_bounds(bad: int) -> None:
    with pytest.raises(ValueError, match="max_response_chars"):
        with_max_response_length(default_compliance, bad)


@pytest.mark.unit
def test_override_works_on_a_custom_service_too() -> None:
    base = MandatoryComplianceService(ComplianceChecker(CompliancePolicy(max_response_length=50)))

    assert with_max_response_length(base, 5_000)._checker.policy.max_response_length == 5_000


# ---- the runtime actually uses it: the artifact scenario -------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_default_cap_reproduces_the_reported_artifact_failure() -> None:
    """The bug as observed: a long HTML reply is cut at 10,000 characters, losing </html>."""
    page = _html(1500)  # well over 10,000 characters
    assert len(page) > 10_000
    provider = MockLLM([DONE(page, usage=TokenUsage(5, 20), provider_stop_reason="end_turn")])

    result = await AgentRuntime(provider, SecureToolRegistry(), budget=RuntimeBudget()).run(USER)

    assert len(result.content) == 10_000
    assert "</html>" not in result.content
    assert detect_artifact_in_response(result.content) == []


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_raised_cap_keeps_the_page_whole_and_an_artifact_is_detected() -> None:
    page = _html(1500)
    provider = MockLLM([DONE(page, usage=TokenUsage(5, 20), provider_stop_reason="end_turn")])
    runtime = AgentRuntime(
        provider,
        SecureToolRegistry(),
        budget=RuntimeBudget(),
        compliance=with_max_response_length(default_compliance, 200_000),
    )

    result = await runtime.run(USER)

    assert result.content == page
    artifacts = detect_artifact_in_response(result.content)
    assert [a["type"] for a in artifacts] == ["html"]
    assert artifacts[0]["content"].endswith("</html>")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_stitched_continuation_is_not_cut_either() -> None:
    cut = lambda t: ModelResponse(  # noqa: E731
        t, usage=TokenUsage(5, 100), provider_stop_reason="max_tokens"
    )
    done = lambda t: ModelResponse(  # noqa: E731
        t, usage=TokenUsage(5, 20), provider_stop_reason="end_turn"
    )
    page = _html(1500)
    third = len(page) // 3
    provider = MockLLM(
        [cut(page[:third]), cut(page[third - 40 : 2 * third]), done(page[2 * third - 40 :])]
    )
    runtime = AgentRuntime(
        provider,
        SecureToolRegistry(),
        budget=RuntimeBudget(),
        compliance=with_max_response_length(default_compliance, 200_000),
    )

    result = await runtime.run(USER)

    assert result.content == page
    assert result.stop_reason.value == "completed"
