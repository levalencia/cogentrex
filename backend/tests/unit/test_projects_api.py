"""Projects API: list and create, owner-scoped, with the same name rule the chat request enforces.

A project has always been a free string. A row in ``project_workspaces`` appears lazily the first
time a skill or instruction is bound, so there was no way to see, pick or create one. These tests
pin the API that gives the Settings page a real project switcher.

Deterministic: in-process app, SQLite, no model, no network.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

pytestmark = pytest.mark.unit

URL = "/api/projects"


def _app(tmp_path: Path, name: str = "projects.db"):
    return create_app(
        settings=Settings(
            llm_provider="mock", debug=True, database_url=f"sqlite+aiosqlite:///{tmp_path / name}"
        )
    )


def _register(client: TestClient, username: str) -> dict[str, str]:
    token = client.post(
        "/api/auth/register",
        json={"username": username, "password": "secret123", "email": f"{username}@example.com"},
    ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(tmp_path: Path):
    with TestClient(_app(tmp_path)) as c:
        c.headers.update(_register(c, "alice"))
        yield c


def _ids(client: TestClient) -> list[str]:
    return [p["project_id"] for p in client.get(URL).json()["items"]]


def test_a_new_user_sees_only_the_default_project(client: TestClient) -> None:
    body = client.get(URL).json()

    assert _ids(client) == ["default"]
    assert body["items"][0]["is_default"] is True
    assert body["items"][0]["enabled_skills"] == 0


def test_a_project_can_be_created_and_then_listed(client: TestClient) -> None:
    response = client.post(URL, json={"project_id": "skill-test"})

    assert response.status_code == 201
    assert response.json()["project_id"] == "skill-test"
    assert response.json()["created"] is True
    assert _ids(client) == ["default", "skill-test"]


def test_creating_twice_is_idempotent_and_reports_it(client: TestClient) -> None:
    client.post(URL, json={"project_id": "alpha"})

    again = client.post(URL, json={"project_id": "alpha"})

    assert again.status_code == 200
    assert again.json()["created"] is False
    assert _ids(client).count("alpha") == 1


def test_default_is_always_listed_and_creating_it_is_a_harmless_noop(client: TestClient) -> None:
    again = client.post(URL, json={"project_id": "default"})

    assert again.status_code == 200
    assert again.json()["created"] is False
    assert _ids(client) == ["default"]


@pytest.mark.parametrize(
    "bad",
    ["", " ", "has space", "slash/inside", "semi;colon", "ünïcode", "a" * 101, ".", "..", "-lead"],
)
def test_invalid_names_are_rejected_and_nothing_is_created(client: TestClient, bad: str) -> None:
    response = client.post(URL, json={"project_id": bad})

    assert response.status_code == 422
    assert _ids(client) == ["default"]


@pytest.mark.parametrize("good", ["a", "A1", "my.project", "my_project", "my-project", "a" * 100])
def test_names_the_chat_request_accepts_are_accepted_here(client: TestClient, good: str) -> None:
    assert client.post(URL, json={"project_id": good}).status_code in {200, 201}


def test_surrounding_whitespace_is_trimmed_not_stored(client: TestClient) -> None:
    response = client.post(URL, json={"project_id": "  trimmed  "})

    assert response.status_code == 201
    assert response.json()["project_id"] == "trimmed"
    assert "trimmed" in _ids(client)


def test_unknown_fields_and_wrong_types_are_rejected(client: TestClient) -> None:
    assert client.post(URL, json={"project_id": "x", "extra": 1}).status_code == 422
    assert client.post(URL, json={"project_id": 5}).status_code == 422
    assert client.post(URL, json={}).status_code == 422


def test_the_list_counts_enabled_skills_per_project(client: TestClient) -> None:
    client.post(URL, json={"project_id": "alpha"})
    item = next(
        r
        for r in client.get("/api/skills/catalog?project_id=alpha").json()
        if r["name"] == "code-review"
    )
    client.put(
        f"/api/skills/projects/alpha/{item['id']}",
        json={
            "revision_id": item["revision_id"],
            "revision_owner_id": item["revision_owner_id"],
            "enabled": True,
        },
    )

    counts = {p["project_id"]: p["enabled_skills"] for p in client.get(URL).json()["items"]}

    assert counts == {"default": 0, "alpha": 1}


def test_a_project_that_only_exists_through_a_skill_binding_is_listed(client: TestClient) -> None:
    """The old way a project came to exist (lazily, on first bind) must show up in the list."""
    item = next(
        r
        for r in client.get("/api/skills/catalog?project_id=lazy").json()
        if r["name"] == "code-review"
    )
    client.put(
        f"/api/skills/projects/lazy/{item['id']}",
        json={
            "revision_id": item["revision_id"],
            "revision_owner_id": item["revision_owner_id"],
            "enabled": True,
        },
    )

    assert "lazy" in _ids(client)


def test_projects_are_private_to_their_owner(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, "two-users.db")) as c:
        alice = _register(c, "alice")
        bob = _register(c, "bob")
        c.post(URL, json={"project_id": "alices-secret"}, headers=alice)

        assert "alices-secret" in [
            p["project_id"] for p in c.get(URL, headers=alice).json()["items"]
        ]
        assert "alices-secret" not in [
            p["project_id"] for p in c.get(URL, headers=bob).json()["items"]
        ]


def test_two_owners_can_use_the_same_project_name_independently(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, "same-name.db")) as c:
        alice = _register(c, "alice")
        bob = _register(c, "bob")

        a = c.post(URL, json={"project_id": "shared-name"}, headers=alice)
        b = c.post(URL, json={"project_id": "shared-name"}, headers=bob)

        assert a.json()["created"] is True and b.json()["created"] is True


def test_the_api_requires_a_login(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, "anon.db")) as c:
        assert c.get(URL).status_code in {401, 403}
        assert c.post(URL, json={"project_id": "x"}).status_code in {401, 403}


def test_the_list_is_ordered_with_default_first_then_by_name(client: TestClient) -> None:
    for name in ("zeta", "alpha", "mid"):
        client.post(URL, json={"project_id": name})

    assert _ids(client) == ["default", "alpha", "mid", "zeta"]


def test_creating_a_project_is_audited(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, "audit.db")) as c:
        c.headers.update(_register(c, "alice"))
        c.post(URL, json={"project_id": "audited"})
        c.post(URL, json={"project_id": "audited"})  # a repeat must not be audited again
        entries = c.portal.call(c.app.state.audit_logger.get_recent, 50)

    created = [e for e in entries if e.get("action") == "project.create"]
    assert len(created) == 1
    assert created[0]["resource"] == "audited"
