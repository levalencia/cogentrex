# ruff: noqa: E501
"""Suggested sources: a curated list of well-known public skill repositories, one click to register.

Rules, written before the code:

* the list is data in the code base, reviewed like code: exactly 20 entries, each a valid ``owner/name``,
  no duplicates, github.com only, and each says WHY it is on the list;
* the list is a SUGGESTION. Registering a source downloads nothing, scans nothing and installs nothing: it
  only records where to look (the sync is a separate, deliberate click);
* the suggested-sources route is administrator-only and owner-scoped;
* it reports which suggestions are already registered, so a repeat click adds nothing;
* "add all" registers only the missing ones, never creates a duplicate, and says how many it added;
* it never contacts the network (that is what the sync does), so it is fast and deterministic;
* every state change is audited without repository content.

Deterministic: in-process app, SQLite, mock model, no network.
"""

from __future__ import annotations

import re
from functools import partial
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.skills.default_sources import DEFAULT_SOURCES, SuggestedSource

from .test_catalog_api import BASE, _register

pytestmark = pytest.mark.unit

REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9._-]*$")


@pytest.fixture
def client(tmp_path: Path):
    app = create_app(
        settings=Settings(
            llm_provider="mock", debug=True, database_url=f"sqlite+aiosqlite:///{tmp_path / 'd.db'}"
        )
    )
    with TestClient(app) as c:
        c.headers.update(_register(c, "root", admin=True))
        yield c


# ---- the list itself ------------------------------------------------------------------------------------


def test_there_are_exactly_twenty_suggestions() -> None:
    assert len(DEFAULT_SOURCES) == 20


def test_every_suggestion_is_a_valid_repository_name() -> None:
    for item in DEFAULT_SOURCES:
        assert REPO_RE.match(item.repo), item.repo
        assert ".." not in item.repo and not item.repo.endswith(".git")


def test_no_repository_appears_twice_even_with_different_case() -> None:
    lowered = [item.repo.lower() for item in DEFAULT_SOURCES]

    assert len(lowered) == len(set(lowered))


def test_every_suggestion_says_why_it_is_there() -> None:
    for item in DEFAULT_SOURCES:
        assert isinstance(item, SuggestedSource)
        assert 10 <= len(item.why) <= 200, item.repo


# Names verified against the GitHub API on 2026-12-05: these repositories were renamed (the old name answers
# 301, which the fetcher refuses on purpose) or have a non-"main" default branch.
RENAMED_AWAY = {"k-dense-ai/claude-scientific-skills", "affaan-m/everything-claude-code"}
TOO_LARGE_FOR_THE_DOWNLOAD_CAP = {
    "github/awesome-copilot",  # ~146 MB
    "k-dense-ai/scientific-agent-skills",  # ~471 MB
}  # the cap is 60 MB


def test_no_suggestion_uses_a_name_that_github_now_redirects() -> None:
    names = {item.repo.lower() for item in DEFAULT_SOURCES}

    assert not names & RENAMED_AWAY


def test_no_suggestion_is_larger_than_the_download_cap() -> None:
    names = {item.repo.lower() for item in DEFAULT_SOURCES}

    assert not names & TOO_LARGE_FOR_THE_DOWNLOAD_CAP


def test_composio_uses_its_real_default_branch_master() -> None:
    by_name = {item.repo: item for item in DEFAULT_SOURCES}

    assert by_name["ComposioHQ/awesome-claude-skills"].ref == "master"


def test_the_default_branch_is_main_unless_the_repository_uses_master() -> None:
    for item in DEFAULT_SOURCES:
        assert item.ref in {"main", "master"}, (item.repo, item.ref)


def test_the_owners_own_vault_is_on_the_list() -> None:
    assert "levalencia/agent-god-mode" in {item.repo for item in DEFAULT_SOURCES}


def test_the_sources_already_in_use_are_on_the_list() -> None:
    repos = {item.repo for item in DEFAULT_SOURCES}

    assert {"anthropics/skills", "mattpocock/skills", "openai/skills"} <= repos


def test_a_list_of_links_with_no_skill_files_is_not_suggested() -> None:
    repos = {item.repo.lower() for item in DEFAULT_SOURCES}

    assert not repos & {
        "voltagent/awesome-agent-skills",
        "agentskills/agentskills",
        "anthropics/claude-code",
        "travisvn/awesome-claude-skills",
    }


# ---- the route ------------------------------------------------------------------------------------------


def test_an_ordinary_user_gets_403(tmp_path: Path) -> None:
    app = create_app(
        settings=Settings(
            llm_provider="mock", debug=True, database_url=f"sqlite+aiosqlite:///{tmp_path / 'a.db'}"
        )
    )
    with TestClient(app) as c:
        _register(c, "root", admin=True)
        bob = _register(c, "bob")
        assert c.get(f"{BASE}/suggested-sources", headers=bob).status_code == 403
        assert c.post(f"{BASE}/suggested-sources/add", headers=bob, json={}).status_code == 403


def test_an_anonymous_caller_is_refused(tmp_path: Path) -> None:
    app = create_app(
        settings=Settings(
            llm_provider="mock", debug=True, database_url=f"sqlite+aiosqlite:///{tmp_path / 'n.db'}"
        )
    )
    with TestClient(app) as c:
        assert c.get(f"{BASE}/suggested-sources").status_code in {401, 403}


def test_the_list_shows_twenty_unregistered_suggestions_at_first(client: TestClient) -> None:
    body = client.get(f"{BASE}/suggested-sources").json()

    assert len(body["items"]) == 20
    assert body["registered"] == 0 and body["missing"] == 20
    assert all(item["registered"] is False for item in body["items"])
    assert {"repo", "ref", "why", "registered"} <= set(body["items"][0])


def test_a_source_registered_by_hand_shows_as_registered(client: TestClient) -> None:
    client.post(f"{BASE}/sources", json={"repo": "anthropics/skills", "ref": "main"})

    body = client.get(f"{BASE}/suggested-sources").json()

    by_repo = {item["repo"]: item["registered"] for item in body["items"]}
    assert by_repo["anthropics/skills"] is True
    assert body["registered"] == 1 and body["missing"] == 19


def test_repository_names_match_without_regard_to_case(client: TestClient) -> None:
    client.post(f"{BASE}/sources", json={"repo": "Anthropics/Skills", "ref": "main"})

    by_repo = {
        i["repo"]: i["registered"] for i in client.get(f"{BASE}/suggested-sources").json()["items"]
    }

    assert by_repo["anthropics/skills"] is True


def test_add_all_registers_every_missing_suggestion(client: TestClient) -> None:
    result = client.post(f"{BASE}/suggested-sources/add", json={})

    assert result.status_code == 200, result.text
    assert result.json() == {"added": 20, "already_registered": 0, "failed": 0}
    assert client.get(f"{BASE}/sources").json()["total"] == 20


def test_add_all_twice_adds_nothing_the_second_time(client: TestClient) -> None:
    client.post(f"{BASE}/suggested-sources/add", json={})

    again = client.post(f"{BASE}/suggested-sources/add", json={}).json()

    assert again == {"added": 0, "already_registered": 20, "failed": 0}
    assert client.get(f"{BASE}/sources").json()["total"] == 20


def test_add_all_skips_what_is_already_there_and_adds_the_rest(client: TestClient) -> None:
    client.post(f"{BASE}/sources", json={"repo": "mattpocock/skills", "ref": "main"})

    result = client.post(f"{BASE}/suggested-sources/add", json={}).json()

    assert result == {"added": 19, "already_registered": 1, "failed": 0}


def test_one_suggestion_can_be_added_alone(client: TestClient) -> None:
    result = client.post(f"{BASE}/suggested-sources/add", json={"repo": "huggingface/skills"})

    assert result.json() == {"added": 1, "already_registered": 0, "failed": 0}
    repos = [s["repo"] for s in client.get(f"{BASE}/sources").json()["items"]]
    assert repos == ["huggingface/skills"]


def test_a_repository_that_is_not_suggested_is_refused(client: TestClient) -> None:
    result = client.post(f"{BASE}/suggested-sources/add", json={"repo": "evil/repo"})

    assert result.status_code == 422
    assert client.get(f"{BASE}/sources").json()["total"] == 0


def test_unknown_fields_are_refused(client: TestClient) -> None:
    assert client.post(f"{BASE}/suggested-sources/add", json={"ref": "x"}).status_code == 422


def test_registering_downloads_and_imports_nothing(client: TestClient) -> None:
    client.post(f"{BASE}/suggested-sources/add", json={})

    assert client.get(f"{BASE}/catalog").json()["total"] == 0
    statuses = {s["last_status"] for s in client.get(f"{BASE}/sources").json()["items"]}
    assert statuses == {"never"}


def test_suggestions_are_registered_for_the_caller_only(client: TestClient) -> None:
    client.post(f"{BASE}/suggested-sources/add", json={})
    state = client.app.state  # type: ignore[attr-defined]
    me = client.get("/api/auth/me").json()["user_id"]

    mine = client.portal.call(partial(state.skill_sources.list, me, limit=500))  # type: ignore[union-attr]
    theirs = client.portal.call(  # type: ignore[union-attr]
        partial(state.skill_sources.list, "someone-else", limit=500)
    )

    assert mine.total == 20
    assert theirs.total == 0


def test_the_audit_entry_names_who_and_how_many_but_not_a_repository(client: TestClient) -> None:
    from structlog.testing import capture_logs

    with capture_logs() as logs:
        client.post(f"{BASE}/suggested-sources/add", json={})

    events = [item for item in logs if item.get("event") == "skill_suggested_sources_added"]
    assert events and events[0]["added"] == 20
    assert "anthropics/skills" not in repr(events)


def test_the_list_marks_a_source_registered_under_a_different_case_of_the_name(
    client: TestClient,
) -> None:
    client.post(f"{BASE}/sources", json={"repo": "HuggingFace/Skills", "ref": "main"})

    items = {
        i["repo"]: i["registered"] for i in client.get(f"{BASE}/suggested-sources").json()["items"]
    }

    assert items["huggingface/skills"] is True


def test_add_all_does_not_add_a_second_copy_of_a_source_registered_in_another_case(
    client: TestClient,
) -> None:
    client.post(f"{BASE}/sources", json={"repo": "HuggingFace/Skills", "ref": "main"})

    result = client.post(f"{BASE}/suggested-sources/add", json={}).json()

    assert result["already_registered"] == 1 and result["added"] == 19
    assert client.get(f"{BASE}/sources").json()["total"] == 20


def test_adding_is_rate_limited_like_every_other_write(tmp_path: Path) -> None:
    app = create_app(
        settings=Settings(
            llm_provider="mock",
            debug=True,
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'r.db'}",
            rate_limit_requests=3,
        )
    )
    with TestClient(app) as c:
        c.headers.update(_register(c, "root", admin=True))
        codes = [
            c.post(f"{BASE}/suggested-sources/add", json={"repo": "huggingface/skills"}).status_code
            for _ in range(8)
        ]

    assert 429 in codes
