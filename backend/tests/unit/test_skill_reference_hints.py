"""load_skill_reference: a miss must tell the model what DOES exist.

A live run asked for a reference twice and got only "skill reference not found in visible scope",
although every bundled skill ships references/checklist.md. The model could not tell whether it had
the wrong path, the wrong revision or no references at all, so it gave up and answered from memory.

The message the engine feeds back to the model is the exception text, so the exception must carry
the valid paths. It must also never reveal anything outside the caller's scope.
Deterministic: SQLite, no model, no network.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.services.db_store import DatabaseStore
from app.skills.bootstrap import BundledSkillBootstrap
from app.skills.discovery import SkillDiscoveryService
from app.skills.parser import parse_skill_markdown
from app.skills.persistence import SkillNotFoundError, SkillRepository
from app.tools.skill_discovery import GovernedSkillDiscoveryTools

pytestmark = pytest.mark.unit

SKILL = b"""---
name: guided
description: A skill with two reference files
version: 1.0.0
tags: [guide]
references: [references/a.md, references/b.md]
triggers: [guided]
---
Use the references when needed.
"""


@pytest.fixture
async def env(tmp_path: Path):
    store = DatabaseStore(f"sqlite+aiosqlite:///{tmp_path / 'ref.db'}")
    await store.initialize()
    repo = SkillRepository(store.session_factory)
    bundled = await BundledSkillBootstrap(repo).install()
    mine = await repo.install(
        owner_id="alice",
        parsed=parse_skill_markdown(SKILL),
        source_url="https://example.test/g",
        source_revision="a" * 40,
        trust_state="allowlisted",
        review_state="approved",
        reference_contents={"references/a.md": "AAA", "references/b.md": "BBB"},
    )
    await repo.bind(
        owner_id="alice", project_id="p", package_id=mine.package_id, revision_id=mine.revision_id
    )
    review = next(x for x in bundled if x.name == "code-review")
    await repo.bind(
        owner_id="alice",
        project_id="p",
        package_id=review.package_id,
        revision_id=review.revision_id,
        revision_owner_id="cogentrex",
    )
    service = SkillDiscoveryService(repo)
    tools = GovernedSkillDiscoveryTools(
        service, owner_id="alice", project_id="p", permission_decisions={}
    )
    await tools.discover_capabilities("guided code review")
    yield {"tools": tools, "mine": mine, "review": review, "repo": repo, "service": service}
    await store.close()


async def _miss(tools, revision_id: str, path: str) -> str:
    with pytest.raises(SkillNotFoundError) as caught:
        await tools.load_skill_reference(revision_id, path)
    return str(caught.value)


async def test_a_miss_lists_the_paths_that_exist_for_that_skill(env) -> None:
    message = await _miss(env["tools"], env["mine"].revision_id, "checklist.md")

    assert "references/a.md" in message and "references/b.md" in message
    assert "checklist.md" in message  # it says what was asked for


async def test_a_miss_for_a_bundled_skill_names_its_real_checklist(env) -> None:
    message = await _miss(env["tools"], env["review"].revision_id, "checklist.md")

    assert "references/checklist.md" in message


async def test_the_message_says_what_to_do_next(env) -> None:
    message = await _miss(env["tools"], env["mine"].revision_id, "nope.md")

    assert "exact" in message.lower() and "path" in message.lower()


async def test_a_skill_with_no_reference_files_says_so_instead_of_listing_nothing(
    env, tmp_path
) -> None:
    bare = await env["repo"].install(
        owner_id="alice",
        parsed=parse_skill_markdown(
            b"---\nname: bare\ndescription: no files\nversion: 1.0.0\n"
            b"tags: [x]\ntriggers: [bare]\n---\nBody.\n"
        ),
        source_url="https://example.test/b",
        source_revision="b" * 40,
        trust_state="allowlisted",
        review_state="approved",
    )
    await env["repo"].bind(
        owner_id="alice", project_id="p", package_id=bare.package_id, revision_id=bare.revision_id
    )
    await env["tools"].discover_capabilities("bare")

    message = await _miss(env["tools"], bare.revision_id, "anything.md")

    assert "no reference files" in message.lower()


async def test_a_hit_still_returns_the_content_unchanged(env) -> None:
    result = await env["tools"].load_skill_reference(env["mine"].revision_id, "references/a.md")

    assert result["content"] == "AAA"
    assert result["path"] == "references/a.md"


async def test_a_revision_that_was_not_discovered_is_still_refused_without_listing_anything(
    env,
) -> None:
    fresh = GovernedSkillDiscoveryTools(
        env["service"], owner_id="alice", project_id="p", permission_decisions={}
    )

    with pytest.raises(PermissionError) as caught:
        await fresh.load_skill_reference(env["mine"].revision_id, "references/a.md")

    assert "references/a.md" not in str(caught.value)
    assert "references/b.md" not in str(caught.value)


async def test_another_owners_skill_never_leaks_its_paths(env, tmp_path) -> None:
    secret = await env["repo"].install(
        owner_id="bob",
        parsed=parse_skill_markdown(
            SKILL.replace(b"name: guided", b"name: secret").replace(b"guided]", b"secret]")
        ),
        source_url="https://example.test/s",
        source_revision="c" * 40,
        trust_state="allowlisted",
        review_state="approved",
        reference_contents={"references/a.md": "TOP", "references/b.md": "SECRET"},
    )

    with pytest.raises((SkillNotFoundError, PermissionError, LookupError)) as caught:
        await env["tools"].load_skill_reference(secret.revision_id, "references/a.md")

    text = str(caught.value)
    assert "references/b.md" not in text and "SECRET" not in text


async def test_a_disabled_skill_is_refused_without_listing_its_paths(env) -> None:
    await env["repo"].bind(
        owner_id="alice",
        project_id="p",
        package_id=env["mine"].package_id,
        revision_id=env["mine"].revision_id,
        enabled=False,
    )

    with pytest.raises(LookupError) as caught:
        await env["tools"].load_skill_reference(env["mine"].revision_id, "references/a.md")

    assert "references/b.md" not in str(caught.value)


async def test_a_long_list_of_paths_is_capped(env) -> None:
    files = {f"references/f{i:02}.md": "x" for i in range(32)}
    many = await env["repo"].install(
        owner_id="alice",
        parsed=parse_skill_markdown(
            SKILL.replace(b"name: guided", b"name: many")
            .replace(b"[references/a.md, references/b.md]", ("[" + ", ".join(files) + "]").encode())
            .replace(b"guided]", b"many]")
        ),
        source_url="https://example.test/m",
        source_revision="d" * 40,
        trust_state="allowlisted",
        review_state="approved",
        reference_contents=files,
    )
    await env["repo"].bind(
        owner_id="alice", project_id="p", package_id=many.package_id, revision_id=many.revision_id
    )
    await env["tools"].discover_capabilities("many")

    message = await _miss(env["tools"], many.revision_id, "missing.md")

    assert message.count("references/f") <= 20
    assert "more" in message.lower()
    assert len(message) < 2000


async def test_the_requested_path_is_echoed_safely(env) -> None:
    message = await _miss(env["tools"], env["mine"].revision_id, "x" * 400)

    assert len(message) < 2000
    assert "x" * 400 not in message  # a long requested path is truncated in the message


# ---- discover_capabilities must rank like the automatic selection -------------------------------
#
# The model can search for skills itself. That call used to pass no vectors, so "can someone look
# over my pull request" found nothing there while the automatic selection found code-review: two
# paths in one run that disagreed. It must use the same hybrid ranking.


class _FakeSearch:
    """Stands in for SkillSearchService: fixed similarities, counts how it was asked."""

    def __init__(self, sims: dict[str, float], fail: bool = False) -> None:
        self.sims, self.fail, self.calls = sims, fail, []

    async def similarities(self, *, owner_id: str, project_id: str, query: str):
        self.calls.append((owner_id, project_id, query))
        if self.fail:
            raise RuntimeError("provider down")
        return self.sims, False


async def _with_search(env, search) -> GovernedSkillDiscoveryTools:
    return GovernedSkillDiscoveryTools(
        env["service"], owner_id="alice", project_id="p", permission_decisions={}, search=search
    )


async def test_the_models_own_search_finds_a_skill_by_meaning(env) -> None:
    search = _FakeSearch({"cogentrex.code-review": 0.41})
    tools = await _with_search(env, search)

    plain = await env["tools"].discover_capabilities("can someone look over my pull request")
    hybrid = await tools.discover_capabilities("can someone look over my pull request")

    assert not any(i["capability_id"] == "cogentrex.code-review" for i in plain["selected"])
    chosen = [i for i in hybrid["selected"] if i["capability_id"] == "cogentrex.code-review"]
    assert chosen and any(r.startswith("vector:") for r in chosen[0]["reasons"])
    assert search.calls == [("alice", "p", "can someone look over my pull request")]


async def test_without_a_search_service_it_behaves_exactly_as_before(env) -> None:
    tools = await _with_search(env, None)

    a = await tools.discover_capabilities("guided")
    b = await env["tools"].discover_capabilities("guided")

    assert a == b


async def test_a_search_outage_never_breaks_the_models_own_search(env) -> None:
    tools = await _with_search(env, _FakeSearch({}, fail=True))

    result = await tools.discover_capabilities("guided")

    assert any(i["capability_id"] == "owner.guided" for i in result["selected"])


async def test_an_explicit_id_does_not_trigger_a_vector_search(env) -> None:
    search = _FakeSearch({})
    tools = await _with_search(env, search)

    await tools.discover_capabilities("anything", "owner.guided")

    assert search.calls == []


async def test_a_blank_intent_does_not_call_the_embedding_provider(env) -> None:
    search = _FakeSearch({})
    tools = await _with_search(env, search)

    await tools.discover_capabilities("   ")

    assert search.calls == []


# ---- visible_reference_paths is safe on its own, not only through the tool ----------------------
#
# The tool calls get_reference first, which already refuses anything not visible. But this method is
# public and returns file names, so it must hold the same line when called directly.


async def test_visible_reference_paths_refuses_a_revision_that_is_not_enabled_here(env) -> None:
    with pytest.raises(SkillNotFoundError):
        await env["repo"].visible_reference_paths(
            owner_id="alice", project_id="not-this-project", revision_id=env["mine"].revision_id
        )


async def test_visible_reference_paths_refuses_another_owners_revision(env) -> None:
    other = await env["repo"].install(
        owner_id="bob",
        parsed=parse_skill_markdown(
            SKILL.replace(b"name: guided", b"name: bobs").replace(b"guided]", b"bobs]")
        ),
        source_url="https://example.test/o",
        source_revision="e" * 40,
        trust_state="allowlisted",
        review_state="approved",
        reference_contents={"references/a.md": "x", "references/b.md": "y"},
    )

    with pytest.raises(SkillNotFoundError):
        await env["repo"].visible_reference_paths(
            owner_id="alice", project_id="p", revision_id=other.revision_id
        )


async def test_visible_reference_paths_refuses_a_revision_that_is_not_approved(env) -> None:
    pending = await env["repo"].install(
        owner_id="alice",
        parsed=parse_skill_markdown(
            SKILL.replace(b"name: guided", b"name: pend").replace(b"guided]", b"pend]")
        ),
        source_url="https://example.test/p",
        source_revision="f" * 40,
        trust_state="allowlisted",
        review_state="pending",
        reference_contents={"references/a.md": "x", "references/b.md": "y"},
    )
    await env["repo"].bind(
        owner_id="alice",
        project_id="p",
        package_id=pending.package_id,
        revision_id=pending.revision_id,
    )

    with pytest.raises(SkillNotFoundError):
        await env["repo"].visible_reference_paths(
            owner_id="alice", project_id="p", revision_id=pending.revision_id
        )


async def test_visible_reference_paths_lists_only_this_revisions_files_sorted(env) -> None:
    paths = await env["repo"].visible_reference_paths(
        owner_id="alice", project_id="p", revision_id=env["mine"].revision_id
    )

    assert paths == ["references/a.md", "references/b.md"]


# ---- several searches in one run must not cancel each other -------------------------------------
#
# Live run, 15:12:26: the model searched twice in one iteration, then asked for a reference from the
# skill the FIRST search found. discover_capabilities REPLACED the selected set, so the first skill
# was gone and the tool answered "reference requires a skill selected in the current scope".


async def _second_skill(env):
    other = await env["repo"].install(
        owner_id="alice",
        parsed=parse_skill_markdown(
            SKILL.replace(b"name: guided", b"name: second")
            .replace(b"guided]", b"second]")
            .replace(b"references/a.md, references/b.md", b"references/c.md")
        ),
        source_url="https://example.test/2",
        source_revision="2" * 40,
        trust_state="allowlisted",
        review_state="approved",
        reference_contents={"references/c.md": "CCC"},
    )
    await env["repo"].bind(
        owner_id="alice", project_id="p", package_id=other.package_id, revision_id=other.revision_id
    )
    return other


async def test_a_second_search_does_not_cancel_the_first(env) -> None:
    other = await _second_skill(env)
    await env["tools"].discover_capabilities("guided")  # finds owner.guided
    await env["tools"].discover_capabilities("second")  # finds owner.second

    first = await env["tools"].load_skill_reference(env["mine"].revision_id, "references/a.md")
    second = await env["tools"].load_skill_reference(other.revision_id, "references/c.md")

    assert first["content"] == "AAA"
    assert second["content"] == "CCC"


async def test_a_skill_that_was_never_found_is_still_refused(env) -> None:
    other = await _second_skill(env)
    await env["tools"].discover_capabilities("guided")  # never searches for "second"

    with pytest.raises(PermissionError):
        await env["tools"].load_skill_reference(other.revision_id, "references/c.md")


async def test_remembering_earlier_finds_does_not_widen_what_the_project_allows(env) -> None:
    """A skill disabled AFTER it was found is refused: remembering is not a bypass."""
    await env["tools"].discover_capabilities("guided")
    await env["repo"].bind(
        owner_id="alice",
        project_id="p",
        package_id=env["mine"].package_id,
        revision_id=env["mine"].revision_id,
        enabled=False,
    )

    with pytest.raises(LookupError):
        await env["tools"].load_skill_reference(env["mine"].revision_id, "references/a.md")


async def test_a_search_that_finds_nothing_does_not_forget_earlier_finds(env) -> None:
    await env["tools"].discover_capabilities("guided")
    await env["tools"].discover_capabilities("zzzz nothing matches this")

    result = await env["tools"].load_skill_reference(env["mine"].revision_id, "references/a.md")

    assert result["content"] == "AAA"


async def test_the_permission_error_names_the_skills_that_can_be_loaded(env) -> None:
    other = await _second_skill(env)
    await env["tools"].discover_capabilities("guided")

    with pytest.raises(PermissionError) as caught:
        await env["tools"].load_skill_reference(other.revision_id, "references/c.md")

    text = str(caught.value)
    assert "discover_capabilities" in text
    assert env["mine"].revision_id in text  # the revision it CAN load, so it can correct itself


async def test_the_permission_error_with_nothing_found_says_to_search_first(env) -> None:
    fresh = GovernedSkillDiscoveryTools(
        env["service"], owner_id="alice", project_id="p", permission_decisions={}
    )

    with pytest.raises(PermissionError) as caught:
        await fresh.load_skill_reference(env["mine"].revision_id, "references/a.md")

    assert "discover_capabilities" in str(caught.value)
    assert "references/a.md" not in str(caught.value)  # still names no paths of a refused skill


async def test_a_found_skill_that_is_a_different_users_never_enters_the_set(env) -> None:
    secret = await env["repo"].install(
        owner_id="bob",
        parsed=parse_skill_markdown(
            SKILL.replace(b"name: guided", b"name: bobsecret").replace(b"guided]", b"bobsecret]")
        ),
        source_url="https://example.test/bs",
        source_revision="9" * 40,
        trust_state="allowlisted",
        review_state="approved",
        reference_contents={"references/a.md": "TOP", "references/b.md": "SECRET"},
    )
    await env["tools"].discover_capabilities("bobsecret")

    with pytest.raises((PermissionError, LookupError)) as caught:
        await env["tools"].load_skill_reference(secret.revision_id, "references/a.md")

    assert "SECRET" not in str(caught.value) and "references/b.md" not in str(caught.value)


async def test_the_nothing_found_yet_message_says_so_plainly(env) -> None:
    fresh = GovernedSkillDiscoveryTools(
        env["service"], owner_id="alice", project_id="p", permission_decisions={}
    )

    with pytest.raises(PermissionError) as caught:
        await fresh.load_skill_reference(env["mine"].revision_id, "references/a.md")

    assert "no skill has been found yet" in str(caught.value).lower()
    assert "skills found so far" not in str(caught.value).lower()


async def test_the_list_of_found_skills_is_capped_at_ten(env) -> None:
    for i in range(12):
        extra = await env["repo"].install(
            owner_id="alice",
            parsed=parse_skill_markdown(
                SKILL.replace(b"name: guided", f"name: many{i}".encode())
                .replace(b"guided]", b"many]")
                .replace(b"references/a.md, references/b.md", b"references/x.md")
            ),
            source_url=f"https://example.test/many{i}",
            source_revision=f"{i:040x}",
            trust_state="allowlisted",
            review_state="approved",
            reference_contents={"references/x.md": "x"},
        )
        await env["repo"].bind(
            owner_id="alice",
            project_id="p",
            package_id=extra.package_id,
            revision_id=extra.revision_id,
        )
    await env["tools"].discover_capabilities("many")
    stranger = await _second_skill(env)  # enabled in the project but never found by a search

    with pytest.raises(PermissionError) as caught:
        await env["tools"].load_skill_reference(stranger.revision_id, "references/c.md")

    listed = str(caught.value).split("load references from these):")[1].split(". Call")[0]
    assert len([x for x in listed.split(",") if x.strip()]) <= 10
    assert len(str(caught.value)) < 1500


async def test_the_permission_error_tells_the_model_what_to_do_next(env) -> None:
    other = await _second_skill(env)
    await env["tools"].discover_capabilities("guided")

    with pytest.raises(PermissionError) as caught:
        await env["tools"].load_skill_reference(other.revision_id, "references/c.md")

    text = str(caught.value).lower()
    assert "call discover_capabilities first" in text
    assert "revision_id it returns" in text


# ---- discover_capabilities tells the model the reference paths up front -------------------------
#
# Live run 16:42: the model searched, then asked for three references and guessed the paths wrong
# three times (SkillNotFoundError). The error message rescued it, but a wasted model call (~8 s) on
# every checklist review is avoidable: the search result should simply carry the paths.


def _item(result, capability_id: str) -> dict:
    return next(i for i in result["selected"] if i["capability_id"] == capability_id)


async def test_a_discovered_skill_lists_its_reference_paths(env) -> None:
    result = await env["tools"].discover_capabilities("guided")

    assert _item(result, "owner.guided")["references"] == ["references/a.md", "references/b.md"]


async def test_a_bundled_skill_lists_its_real_checklist(env) -> None:
    result = await env["tools"].discover_capabilities("code review")

    assert _item(result, "cogentrex.code-review")["references"] == ["references/checklist.md"]


async def test_every_listed_path_is_actually_loadable(env) -> None:
    """The contract: what the search advertises, the loader serves."""
    result = await env["tools"].discover_capabilities("guided code review")

    for item in result["selected"]:
        assert item["references"], item["capability_id"]
        for path in item["references"]:
            loaded = await env["tools"].load_skill_reference(item["revision_id"], path)
            assert loaded["path"] == path


async def test_a_skill_with_no_reference_files_lists_none(env) -> None:
    bare = await env["repo"].install(
        owner_id="alice",
        parsed=parse_skill_markdown(
            b"---\nname: bare\ndescription: no files\nversion: 1.0.0\n"
            b"tags: [x]\ntriggers: [bare]\n---\nBody.\n"
        ),
        source_url="https://example.test/b",
        source_revision="b" * 40,
        trust_state="allowlisted",
        review_state="approved",
    )
    await env["repo"].bind(
        owner_id="alice", project_id="p", package_id=bare.package_id, revision_id=bare.revision_id
    )

    result = await env["tools"].discover_capabilities("bare")

    assert _item(result, "owner.bare")["references"] == []


async def test_the_listing_never_carries_file_content(env) -> None:
    result = await env["tools"].discover_capabilities("guided")

    text = str(result)
    assert "AAA" not in text and "BBB" not in text


async def test_another_users_paths_are_never_advertised(env) -> None:
    await env["repo"].install(
        owner_id="bob",
        parsed=parse_skill_markdown(
            SKILL.replace(b"name: guided", b"name: bobs").replace(b"guided]", b"bobs]")
        ),
        source_url="https://example.test/bobs",
        source_revision="8" * 40,
        trust_state="allowlisted",
        review_state="approved",
        reference_contents={"references/a.md": "x", "references/b.md": "y"},
    )

    result = await env["tools"].discover_capabilities("bobs guided")

    assert all(i["capability_id"] != "owner.bobs" for i in result["selected"] + result["rejected"])
    assert "bobs" not in str(result)


async def test_a_disabled_skill_advertises_nothing(env) -> None:
    await env["repo"].bind(
        owner_id="alice",
        project_id="p",
        package_id=env["mine"].package_id,
        revision_id=env["mine"].revision_id,
        enabled=False,
    )

    result = await env["tools"].discover_capabilities("guided")

    assert "references/a.md" not in str(result) and "references/b.md" not in str(result)


async def test_the_listing_is_capped_and_says_when_it_was(env) -> None:
    files = {f"references/f{i:02}.md": "x" for i in range(32)}
    lots = await env["repo"].install(
        owner_id="alice",
        parsed=parse_skill_markdown(
            SKILL.replace(b"name: guided", b"name: lots")
            .replace(b"guided]", b"lots]")
            .replace(b"[references/a.md, references/b.md]", ("[" + ", ".join(files) + "]").encode())
        ),
        source_url="https://example.test/lots",
        source_revision="7" * 40,
        trust_state="allowlisted",
        review_state="approved",
        reference_contents=files,
    )
    await env["repo"].bind(
        owner_id="alice", project_id="p", package_id=lots.package_id, revision_id=lots.revision_id
    )

    item = _item(await env["tools"].discover_capabilities("lots"), "owner.lots")

    assert len(item["references"]) == 20
    assert item["references_more"] == 12


async def test_a_short_list_has_no_more_marker(env) -> None:
    item = _item(await env["tools"].discover_capabilities("guided"), "owner.guided")

    assert item.get("references_more", 0) == 0


async def test_rejected_skills_do_not_advertise_paths_either(env) -> None:
    result = await env["tools"].discover_capabilities("guided")

    for item in result["rejected"]:
        assert "references" not in item  # only skills the model may load carry paths


async def test_discovery_stays_one_extra_query_not_one_per_skill(env, monkeypatch) -> None:
    calls = {"n": 0}
    original = env["repo"].reference_paths_for_visible

    async def counting(**kwargs):
        calls["n"] += 1
        return await original(**kwargs)

    monkeypatch.setattr(env["repo"], "reference_paths_for_visible", counting)

    await env["tools"].discover_capabilities("guided code review")

    assert calls["n"] == 1


# ---- reference_paths_for_visible is safe on its own ----------------------------------------------
#
# Discovery only passes it skills it already selected, so those tests cannot notice if the method's
# OWN visibility rule drifts from get_project_visible_revision. These call it directly with ids it
# must refuse.


async def _paths(env, ids, *, project="p", owner="alice"):
    return await env["repo"].reference_paths_for_visible(
        owner_id=owner, project_id=project, revision_ids=ids
    )


async def test_the_batch_answers_for_visible_revisions_only(env) -> None:
    got = await _paths(env, [env["mine"].revision_id, env["review"].revision_id])

    assert got == {
        env["mine"].revision_id: ["references/a.md", "references/b.md"],
        env["review"].revision_id: ["references/checklist.md"],
    }


async def test_a_revision_enabled_in_another_project_is_absent(env) -> None:
    assert await _paths(env, [env["mine"].revision_id], project="elsewhere") == {}


async def test_a_revision_disabled_in_the_project_is_absent(env) -> None:
    await env["repo"].bind(
        owner_id="alice",
        project_id="p",
        package_id=env["mine"].package_id,
        revision_id=env["mine"].revision_id,
        enabled=False,
    )

    assert await _paths(env, [env["mine"].revision_id]) == {}


async def test_a_bundled_skill_that_was_never_enabled_here_is_absent(env) -> None:
    other = next(
        x for x in await BundledSkillBootstrap(env["repo"]).install() if x.name == "deploy-safety"
    )

    assert await _paths(env, [other.revision_id]) == {}


async def test_another_owners_revision_is_absent(env) -> None:
    theirs = await env["repo"].install(
        owner_id="bob",
        parsed=parse_skill_markdown(
            SKILL.replace(b"name: guided", b"name: theirs").replace(b"guided]", b"theirs]")
        ),
        source_url="https://example.test/theirs",
        source_revision="6" * 40,
        trust_state="allowlisted",
        review_state="approved",
        reference_contents={"references/a.md": "x", "references/b.md": "y"},
    )

    assert await _paths(env, [theirs.revision_id]) == {}


async def test_an_unapproved_revision_is_absent_even_when_bound(env) -> None:
    pending = await env["repo"].install(
        owner_id="alice",
        parsed=parse_skill_markdown(
            SKILL.replace(b"name: guided", b"name: waiting").replace(b"guided]", b"waiting]")
        ),
        source_url="https://example.test/waiting",
        source_revision="5" * 40,
        trust_state="allowlisted",
        review_state="pending",
        reference_contents={"references/a.md": "x", "references/b.md": "y"},
    )
    await env["repo"].bind(
        owner_id="alice",
        project_id="p",
        package_id=pending.package_id,
        revision_id=pending.revision_id,
    )

    assert await _paths(env, [pending.revision_id]) == {}


async def test_a_mixed_batch_returns_only_the_visible_ones(env) -> None:
    got = await _paths(env, ["no-such-revision", env["mine"].revision_id, "another-missing"])

    assert list(got) == [env["mine"].revision_id]


async def test_an_empty_batch_is_empty_and_does_not_touch_the_database(env) -> None:
    assert await _paths(env, []) == {}


async def test_duplicate_ids_do_not_duplicate_paths(env) -> None:
    got = await _paths(env, [env["mine"].revision_id, env["mine"].revision_id])

    assert got[env["mine"].revision_id] == ["references/a.md", "references/b.md"]


# ---- the remaining visibility conditions, one test each ----------------------------------------


async def test_an_untrusted_revision_is_absent_even_when_approved_and_bound(env) -> None:
    risky = await env["repo"].install(
        owner_id="alice",
        parsed=parse_skill_markdown(
            SKILL.replace(b"name: guided", b"name: risky").replace(b"guided]", b"risky]")
        ),
        source_url="https://example.test/risky",
        source_revision="4" * 40,
        trust_state="untrusted",
        review_state="approved",
        reference_contents={"references/a.md": "x", "references/b.md": "y"},
    )
    await env["repo"].bind(
        owner_id="alice", project_id="p", package_id=risky.package_id, revision_id=risky.revision_id
    )

    assert await _paths(env, [risky.revision_id]) == {}


async def test_a_binding_for_a_different_revision_of_the_same_skill_does_not_leak_the_old_one(
    env,
) -> None:
    """The project is bound to v2. v1's paths must not be advertised just because v1 exists."""
    v2 = await env["repo"].install(
        owner_id="alice",
        parsed=parse_skill_markdown(SKILL.replace(b"version: 1.0.0", b"version: 2.0.0")),
        source_url="https://example.test/guided-v2",
        source_revision="3" * 40,
        trust_state="allowlisted",
        review_state="approved",
        reference_contents={"references/a.md": "new a", "references/b.md": "new b"},
    )
    await env["repo"].bind(
        owner_id="alice", project_id="p", package_id=v2.package_id, revision_id=v2.revision_id
    )

    assert await _paths(env, [env["mine"].revision_id]) == {}
    assert await _paths(env, [v2.revision_id]) == {
        v2.revision_id: ["references/a.md", "references/b.md"]
    }


async def test_a_pin_that_is_switched_off_hides_a_bundled_skills_paths(env) -> None:
    await env["repo"].bind(
        owner_id="alice",
        project_id="p",
        package_id=env["review"].package_id,
        revision_id=env["review"].revision_id,
        revision_owner_id="cogentrex",
        enabled=False,
    )

    assert await _paths(env, [env["review"].revision_id]) == {}


async def test_a_pin_by_a_different_owner_does_not_make_a_bundled_skill_visible(env) -> None:
    """Carol enabled it in HER project; alice must not see its paths through carol's pin."""
    other = next(
        x for x in await BundledSkillBootstrap(env["repo"]).install() if x.name == "deploy-safety"
    )
    await env["repo"].bind(
        owner_id="carol",
        project_id="p",
        package_id=other.package_id,
        revision_id=other.revision_id,
        revision_owner_id="cogentrex",
    )

    assert await _paths(env, [other.revision_id], owner="alice") == {}
    assert await _paths(env, [other.revision_id], owner="carol") == {
        other.revision_id: ["references/checklist.md"]
    }
