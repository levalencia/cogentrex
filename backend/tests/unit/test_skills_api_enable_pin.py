"""Skills API: enabled and pinned are two separate facts, end to end through the HTTP routes.

Deterministic: in-process app, SQLite, the real bundled skills, no model, no network.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

pytestmark = pytest.mark.unit


@pytest.fixture
def client(tmp_path: Path):
    settings = Settings(
        llm_provider="mock",
        debug=True,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'skills-api.db'}",
    )
    with TestClient(create_app(settings=settings)) as c:
        token = c.post(
            "/api/auth/register",
            json={"username": "skill-user", "password": "secret123", "email": "su@example.com"},
        ).json()["access_token"]
        c.headers.update({"Authorization": f"Bearer {token}"})
        yield c


def _item(client: TestClient, name: str, project: str = "default") -> dict[str, Any]:
    rows = client.get(f"/api/skills/catalog?project_id={project}").json()
    return next(r for r in rows if r["name"] == name)


def _put(client: TestClient, item: dict[str, Any], project: str = "default", **flags: Any):
    body = {
        "revision_id": item["revision_id"],
        "revision_owner_id": item["revision_owner_id"],
        **flags,
    }
    return client.put(f"/api/skills/projects/{project}/{item['id']}", json=body)


def test_enabling_without_a_pin_flag_does_not_pin(client: TestClient) -> None:
    item = _item(client, "code-review")

    response = _put(client, item, enabled=True)

    assert response.status_code == 200
    assert response.json()["enabled"] is True
    assert response.json()["pinned"] is False


def test_the_catalog_reports_enabled_and_pinned_separately(client: TestClient) -> None:
    _put(client, _item(client, "code-review"), enabled=True, pinned=False)
    _put(client, _item(client, "deploy-safety"), enabled=True, pinned=True)

    rows = {r["name"]: r for r in client.get("/api/skills/catalog?project_id=default").json()}

    assert (rows["code-review"]["enabled"], rows["code-review"]["pinned"]) == (True, False)
    assert (rows["deploy-safety"]["enabled"], rows["deploy-safety"]["pinned"]) == (True, True)
    assert (rows["documentation"]["enabled"], rows["documentation"]["pinned"]) == (False, False)


def test_pinning_an_enabled_skill_and_unpinning_it_keeps_it_enabled(client: TestClient) -> None:
    item = _item(client, "code-review")
    _put(client, item, enabled=True, pinned=False)

    pinned = _put(client, item, enabled=True, pinned=True).json()
    unpinned = _put(client, item, enabled=True, pinned=False).json()

    assert (pinned["enabled"], pinned["pinned"]) == (True, True)
    assert (unpinned["enabled"], unpinned["pinned"]) == (True, False)


def test_disabling_reports_both_flags_false(client: TestClient) -> None:
    item = _item(client, "code-review")
    _put(client, item, enabled=True, pinned=True)

    off = _put(client, item, enabled=False, pinned=True).json()

    assert (off["enabled"], off["pinned"]) == (False, False)


def test_a_pin_can_not_exist_without_being_enabled(client: TestClient) -> None:
    item = _item(client, "code-review")

    response = _put(client, item, enabled=False, pinned=True)

    assert response.status_code == 200
    assert response.json()["pinned"] is False


def test_enabled_state_is_per_project(client: TestClient) -> None:
    item = _item(client, "code-review")
    _put(client, item, project="alpha", enabled=True, pinned=True)

    alpha = _item(client, "code-review", project="alpha")
    beta = _item(client, "code-review", project="beta")

    assert (alpha["enabled"], alpha["pinned"]) == (True, True)
    assert (beta["enabled"], beta["pinned"]) == (False, False)


def test_the_effective_summary_counts_enabled_and_pinned_apart(client: TestClient) -> None:
    _put(client, _item(client, "code-review"), enabled=True, pinned=False)
    _put(client, _item(client, "deploy-safety"), enabled=True, pinned=True)

    summary = client.get("/api/skills/projects/default/effective").json()["summary"]

    assert summary["enabled"] == 2
    assert summary["pinned"] == 1


def test_an_unrelated_chat_does_not_use_an_enabled_but_unpinned_skill(client: TestClient) -> None:
    _put(client, _item(client, "code-review"), enabled=True, pinned=False)

    answer = client.post("/api/chat", json={"message": "what is 12 times 34"}).json()

    assert answer["skills_used"] == [] or answer["skills_used"] == 0


def test_a_chat_that_matches_uses_an_enabled_unpinned_skill_by_trigger(client: TestClient) -> None:
    _put(client, _item(client, "code-review"), enabled=True, pinned=False)

    answer = client.post(
        "/api/chat", json={"message": "Please do a code review of: def add(a, b): return a - b"}
    ).json()

    used = answer["skills_used"]
    assert used and used[0]["name"] == "cogentrex.code-review"
    assert "trigger:code review" in used[0]["reason"]
    assert "project_pin" not in used[0]["reason"]


def test_a_pinned_skill_is_used_for_an_unrelated_chat(client: TestClient) -> None:
    _put(client, _item(client, "code-review"), enabled=True, pinned=True)

    answer = client.post("/api/chat", json={"message": "what is 12 times 34"}).json()

    used = answer["skills_used"]
    assert used and "project_pin" in used[0]["reason"]
