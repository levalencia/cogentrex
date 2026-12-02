"""GET /api/runs/{run_id}/skill-selection: why each skill was, or was not, used for one run.

This is the answer to "why did (or didn't) a skill run?" that the Run tab could not give: it reads
the run's stored context snapshot and adds the one fact the snapshot lacks, how many skills were
even enabled for the project, so an empty result is explained instead of silent.
Deterministic: in-process app, SQLite, mock model, no network.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

pytestmark = pytest.mark.unit

UNRELATED = "what is 12 times 34"
REVIEW = "Please do a code review of: def add(a, b): return a - b"


def _app(tmp_path: Path, name: str = "sel.db"):
    return create_app(
        settings=Settings(
            llm_provider="mock", debug=True, database_url=f"sqlite+aiosqlite:///{tmp_path / name}"
        )
    )


@pytest.fixture
def client(tmp_path: Path):
    with TestClient(_app(tmp_path)) as c:
        token = c.post(
            "/api/auth/register",
            json={"username": "sel", "password": "secret123", "email": "sel@example.com"},
        ).json()["access_token"]
        c.headers.update({"Authorization": f"Bearer {token}"})
        yield c


def _enable(client: TestClient, name: str, project: str = "default", **flags: Any) -> None:
    item = next(
        r
        for r in client.get(f"/api/skills/catalog?project_id={project}").json()
        if r["name"] == name
    )
    client.put(
        f"/api/skills/projects/{project}/{item['id']}",
        json={
            "revision_id": item["revision_id"],
            "revision_owner_id": item["revision_owner_id"],
            "enabled": True,
            **flags,
        },
    )


def _chat(client: TestClient, message: str, **extra: Any) -> str:
    return client.post("/api/chat", json={"message": message, **extra}).json()["run_id"]


def _selection(client: TestClient, run_id: str) -> dict[str, Any]:
    response = client.get(f"/api/runs/{run_id}/skill-selection")
    assert response.status_code == 200, response.text
    return response.json()


def test_a_run_with_no_skills_enabled_says_exactly_that(client: TestClient) -> None:
    body = _selection(client, _chat(client, UNRELATED))

    assert body["enabled_skills"] == 0
    assert body["selected"] == []
    assert body["project_id"] == "default"
    assert "No skills are enabled" in body["summary"]


def test_enabled_but_unmatched_skills_are_explained(client: TestClient) -> None:
    _enable(client, "code-review")
    _enable(client, "deploy-safety")

    body = _selection(client, _chat(client, UNRELATED))

    assert body["enabled_skills"] == 2
    assert body["selected"] == []
    assert "none matched" in body["summary"].lower()


def test_a_skill_chosen_by_its_trigger_is_listed_with_that_reason(client: TestClient) -> None:
    _enable(client, "code-review")

    body = _selection(client, _chat(client, REVIEW))

    assert [s["name"] for s in body["selected"]] == ["cogentrex.code-review"]
    assert "trigger:code review" in body["selected"][0]["reason"]
    assert body["selected"][0]["how"] == "matched"
    assert body["selected"][0]["revision_id"]


def test_a_pinned_skill_is_labelled_as_pinned(client: TestClient) -> None:
    _enable(client, "code-review", pinned=True)

    body = _selection(client, _chat(client, UNRELATED))

    assert body["selected"][0]["how"] == "pinned"


def test_a_user_picked_skill_is_labelled_as_chosen(client: TestClient) -> None:
    _enable(client, "code-review")

    body = _selection(client, _chat(client, UNRELATED, skill_ids=["cogentrex.code-review"]))

    assert body["selected"][0]["how"] == "chosen"
    assert "user_selected" in body["selected"][0]["reason"]


def test_rejected_skills_are_listed_but_never_with_their_content(client: TestClient) -> None:
    _enable(client, "code-review")
    _enable(client, "deploy-safety")

    body = _selection(client, _chat(client, "please do a code review, do not deploy"))

    assert [s["name"] for s in body["selected"]] == ["cogentrex.code-review"]
    assert "cogentrex.deploy-safety" in [r["name"] for r in body["rejected"]]
    assert "content" not in str(body).lower() or "instructions" not in str(body).lower()


def test_the_summary_states_the_counts(client: TestClient) -> None:
    _enable(client, "code-review")
    _enable(client, "deploy-safety")

    body = _selection(client, _chat(client, REVIEW))

    assert "1 of 2" in body["summary"]


def test_a_run_in_another_project_reports_that_projects_skills(client: TestClient) -> None:
    _enable(client, "code-review", project="alpha")

    in_alpha = _selection(client, _chat(client, REVIEW, project_id="alpha"))
    in_default = _selection(client, _chat(client, REVIEW))

    assert in_alpha["project_id"] == "alpha" and in_alpha["enabled_skills"] == 1
    assert in_default["project_id"] == "default" and in_default["enabled_skills"] == 0


def test_an_unknown_run_is_a_404(client: TestClient) -> None:
    assert client.get("/api/runs/does-not-exist/skill-selection").status_code == 404


def test_another_users_run_is_a_404_not_a_leak(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, "leak.db")) as c:

        def register(name: str) -> dict[str, str]:
            token = c.post(
                "/api/auth/register",
                json={"username": name, "password": "secret123", "email": f"{name}@example.com"},
            ).json()["access_token"]
            return {"Authorization": f"Bearer {token}"}

        alice, bob = register("alice"), register("bob")
        run_id = c.post("/api/chat", json={"message": REVIEW}, headers=alice).json()["run_id"]

        assert c.get(f"/api/runs/{run_id}/skill-selection", headers=bob).status_code == 404


def test_the_endpoint_requires_a_login(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, "anon.db")) as c:
        assert c.get("/api/runs/x/skill-selection").status_code in {401, 403}


def test_a_run_whose_snapshot_is_missing_still_answers_instead_of_failing(
    client: TestClient,
) -> None:
    """Older runs predate the snapshot: say what is known rather than break the whole tab."""
    from sqlalchemy import delete

    from app.services.db_store import ContextSnapshotRow

    run_id = _chat(client, UNRELATED)

    async def drop() -> None:
        async with client.app.state.context_snapshots._sessions() as session, session.begin():
            await session.execute(delete(ContextSnapshotRow))

    client.portal.call(drop)

    body = _selection(client, run_id)

    assert body["selected"] == [] and body["rejected"] == []
    assert body["snapshot_available"] is False
    assert "not recorded" in body["summary"].lower()
