"""Enabled versus pinned: a skill that is enabled for a project is a candidate, not an obligation.

Before: enabling a bundled skill always wrote a pin, and a pin scores +10,000, so the skill was
injected on EVERY request in the project whatever the user asked. The relevance scoring (triggers,
metadata overlap, negative triggers) could never decide anything. The architecture doc's demo says
"a relevant skill selected while unrelated skills remain unloaded". These tests state that.

Deterministic: SQLite, the real bundled skills, no model, no network.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.db_store import DatabaseStore
from app.skills.bootstrap import BundledSkillBootstrap
from app.skills.bundled import COGENTREX_OWNER_ID
from app.skills.discovery import DiscoveryRequest, SkillDiscoveryService
from app.skills.persistence import SkillRepository

pytestmark = pytest.mark.unit

OWNER = "alice"
UNRELATED = "what is 12 times 34"
REVIEW_REQUEST = "Please do a code review of this function: def add(a, b): return a - b"


@pytest.fixture
async def world(tmp_path: Path):
    store = DatabaseStore(f"sqlite+aiosqlite:///{tmp_path / 'enable-vs-pin.db'}")
    await store.initialize()
    repo = SkillRepository(store.session_factory)
    installed = {s.name: s for s in await BundledSkillBootstrap(repo).install()}
    yield store, repo, installed
    await store.close()


async def _enable(repo, installed, name, project="p", **kwargs):
    skill = installed[name]
    await repo.bind(
        owner_id=OWNER,
        project_id=project,
        package_id=skill.package_id,
        revision_id=skill.revision_id,
        revision_owner_id=COGENTREX_OWNER_ID,
        **kwargs,
    )


async def _discover(repo, intent, project="p", **kwargs):
    return await SkillDiscoveryService(repo).discover(
        DiscoveryRequest(
            owner_id=OWNER,
            project_id=project,
            intent=intent,
            context_budget=16_384,
            permission_decisions={"capability.code.read": "allow"},
            **kwargs,
        )
    )


def _selected(result) -> list[str]:
    return [c.capability_id for c in result.selected]


def _reasons(result, capability_id) -> tuple[str, ...]:
    for item in (*result.selected, *result.rejected):
        if item.capability_id == capability_id:
            return item.reasons
    return ()


# ---- the bug, stated as behaviour -----------------------------------------------------------


async def test_an_enabled_skill_is_not_injected_into_an_unrelated_request(world) -> None:
    _, repo, installed = world
    await _enable(repo, installed, "code-review")  # enabled; the default must NOT force it

    result = await _discover(repo, UNRELATED)

    assert _selected(result) == [], "an unrelated message must not pull in an enabled skill"


async def test_an_enabled_skill_is_selected_by_its_trigger_phrase(world) -> None:
    _, repo, installed = world
    await _enable(repo, installed, "code-review")

    result = await _discover(repo, REVIEW_REQUEST)

    assert _selected(result) == ["cogentrex.code-review"]
    reasons = _reasons(result, "cogentrex.code-review")
    assert any(r.startswith("trigger:") for r in reasons)
    assert "project_pin" not in reasons


async def test_enabling_a_skill_does_not_pin_it_by_default(world) -> None:
    _, repo, installed = world
    await _enable(repo, installed, "code-review")

    pins = await repo.list_pin_ids(owner_id=OWNER, project_id="p")

    assert pins == ()


# ---- a pin is an explicit extra ---------------------------------------------------------------


async def test_a_pinned_skill_is_always_selected_even_for_an_unrelated_request(world) -> None:
    _, repo, installed = world
    await _enable(repo, installed, "code-review", pinned=True)

    result = await _discover(repo, UNRELATED)

    assert _selected(result) == ["cogentrex.code-review"]
    assert "project_pin" in _reasons(result, "cogentrex.code-review")


async def test_pinning_and_unpinning_toggles_only_the_pin(world) -> None:
    _, repo, installed = world
    await _enable(repo, installed, "code-review", pinned=True)
    skill = installed["code-review"]
    assert len(await repo.list_pin_ids(owner_id=OWNER, project_id="p")) == 1

    await _enable(repo, installed, "code-review", pinned=False)

    assert await repo.list_pin_ids(owner_id=OWNER, project_id="p") == ()
    still_visible = await repo.list_project_discoverable(owner_id=OWNER, project_id="p")
    assert [r.id for r in still_visible] == [skill.revision_id], "unpinning must not disable it"


async def test_disabling_removes_it_whether_or_not_it_was_pinned(world) -> None:
    _, repo, installed = world
    await _enable(repo, installed, "code-review", pinned=True)

    await _enable(repo, installed, "code-review", enabled=False, pinned=True)

    assert await repo.list_pin_ids(owner_id=OWNER, project_id="p") == ()
    assert await repo.list_project_discoverable(owner_id=OWNER, project_id="p") == []
    assert _selected(await _discover(repo, REVIEW_REQUEST)) == []


# ---- the rest of the ranking now actually runs ------------------------------------------------


async def test_a_negative_trigger_excludes_an_enabled_skill(world) -> None:
    _, repo, installed = world
    await _enable(repo, installed, "code-review")

    result = await _discover(repo, "Please do not review this code, just explain it")

    assert "cogentrex.code-review" not in _selected(result)
    assert any(r.startswith("negative_trigger:") for r in _reasons(result, "cogentrex.code-review"))


async def test_several_enabled_skills_compete_and_only_the_relevant_one_wins(world) -> None:
    _, repo, installed = world
    for name in ("code-review", "deploy-safety", "test-engineering", "incident-response"):
        await _enable(repo, installed, name)

    result = await _discover(repo, "write tests for this parser, tdd style")

    assert _selected(result) == ["cogentrex.test-engineering"]
    rejected = {c.capability_id for c in result.rejected}
    assert {"cogentrex.code-review", "cogentrex.deploy-safety"} <= rejected


async def test_unrelated_enabled_skills_are_reported_as_rejected_with_a_reason(world) -> None:
    _, repo, installed = world
    await _enable(repo, installed, "code-review")
    await _enable(repo, installed, "deploy-safety")

    result = await _discover(repo, UNRELATED)

    assert _selected(result) == []
    assert _reasons(result, "cogentrex.code-review") == ("not_relevant",)
    assert _reasons(result, "cogentrex.deploy-safety") == ("not_relevant",)


async def test_the_selection_limit_applies_to_enabled_skills(world) -> None:
    _, repo, installed = world
    for name in ("code-review", "security-review", "documentation", "test-engineering"):
        await _enable(repo, installed, name)

    result = await _discover(
        repo,
        "code review with a security review, write docs and write tests",
        limit=2,
    )

    assert len(result.selected) == 2
    assert any("selection_limit" in c.reasons for c in result.rejected)


# ---- scope ------------------------------------------------------------------------------------


async def test_enabling_in_one_project_does_not_enable_it_in_another(world) -> None:
    _, repo, installed = world
    await _enable(repo, installed, "code-review", project="one")

    assert _selected(await _discover(repo, REVIEW_REQUEST, project="one")) != []
    assert _selected(await _discover(repo, REVIEW_REQUEST, project="two")) == []


async def test_a_pin_in_one_project_does_not_pin_it_in_another(world) -> None:
    _, repo, installed = world
    await _enable(repo, installed, "code-review", project="one", pinned=True)
    await _enable(repo, installed, "code-review", project="two", pinned=False)

    assert len(await repo.list_pin_ids(owner_id=OWNER, project_id="one")) == 1
    assert await repo.list_pin_ids(owner_id=OWNER, project_id="two") == ()


# ---- a skill the user installed themselves behaves the same way -------------------------------

OWN_SKILL = b"""---
name: house-style
description: Apply the house writing style
version: 1.0.0
tags: [style]
triggers: [house style]
negative_triggers: [ignore style]
---
Write in the house style.
"""


async def _install_own(repo):
    from app.skills.parser import parse_skill_markdown

    return await repo.install(
        owner_id=OWNER,
        parsed=parse_skill_markdown(OWN_SKILL),
        source_url="https://example.test/house-style",
        source_revision="a" * 40,
        trust_state="allowlisted",
        review_state="approved",
    )


async def test_a_user_installed_skill_is_enabled_but_not_pinned_by_default(world) -> None:
    _, repo, _ = world
    own = await _install_own(repo)
    await repo.bind(
        owner_id=OWNER, project_id="p", package_id=own.package_id, revision_id=own.revision_id
    )

    assert await repo.list_pin_ids(owner_id=OWNER, project_id="p") == ()
    assert _selected(await _discover(repo, UNRELATED)) == []
    assert _selected(await _discover(repo, "apply the house style to this text")) == [
        "owner.house-style"
    ]


async def test_a_user_installed_skill_can_be_pinned_explicitly(world) -> None:
    _, repo, _ = world
    own = await _install_own(repo)
    await repo.bind(
        owner_id=OWNER,
        project_id="p",
        package_id=own.package_id,
        revision_id=own.revision_id,
        pinned=True,
    )

    assert _selected(await _discover(repo, UNRELATED)) == ["owner.house-style"]


# ---- the catalog reports enabled and pinned as two different facts -----------------------------


async def test_enabled_flags_report_pinned_separately_from_enabled(world) -> None:
    _, repo, installed = world
    await _enable(repo, installed, "code-review")  # enabled, not pinned
    await _enable(repo, installed, "deploy-safety", pinned=True)  # enabled and pinned
    await _enable(repo, installed, "documentation", enabled=False)  # disabled

    flags = await repo.list_enabled_flags(owner_id=OWNER, project_id="p")

    assert flags[installed["code-review"].revision_id] is False
    assert flags[installed["deploy-safety"].revision_id] is True
    assert installed["documentation"].revision_id not in flags, "a disabled skill is not listed"


async def test_enabled_flags_are_scoped_to_the_project(world) -> None:
    _, repo, installed = world
    await _enable(repo, installed, "code-review", project="one")

    assert await repo.list_enabled_flags(owner_id=OWNER, project_id="two") == {}
