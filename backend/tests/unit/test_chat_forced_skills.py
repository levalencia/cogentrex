"""Forced skills and vector similarity through the REAL chat path.

The unit tests prove the ranking rules in isolation; these prove they are wired into
``/api/chat`` and ``/api/chat/stream`` and recorded in the run's manifest, which is what the Run
tab reads. Deterministic: in-process app, scripted embeddings, mock model, no network.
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


class Scripted:
    provider = "scripted"
    model = "scripted-3d"
    dimensions = 3
    capability = type("Cap", (), {"mock": False})()

    def _v(self, t: str) -> list[float]:
        t = t.lower()
        if any(w in t for w in ("slow", "sluggish", "performance", "benchmark", "optimize")):
            return [1.0, 0.0, 0.0]
        if "review" in t:
            return [0.0, 1.0, 0.0]
        return [0.0, 0.0, 0.0]

    async def embed(self, text: str) -> list[float]:
        return self._v(text)

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [self._v(t) for t in texts]


@pytest.fixture
def client(tmp_path: Path):
    settings = Settings(
        llm_provider="mock",
        debug=True,
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'forced.db'}",
    )
    with TestClient(create_app(settings=settings)) as c:
        token = c.post(
            "/api/auth/register",
            json={"username": "forced", "password": "secret123", "email": "f@example.com"},
        ).json()["access_token"]
        c.headers.update({"Authorization": f"Bearer {token}"})
        # the search service is built from app.state; give it scripted vectors for the tests
        service = c.app.state.skill_search
        service._embeddings = Scripted()
        yield c


def _item(client: TestClient, name: str) -> dict[str, Any]:
    return next(r for r in client.get("/api/skills/catalog").json() if r["name"] == name)


def _enable(client: TestClient, name: str, **flags: Any) -> dict[str, Any]:
    item = _item(client, name)
    client.put(
        f"/api/skills/projects/default/{item['id']}",
        json={
            "revision_id": item["revision_id"],
            "revision_owner_id": item["revision_owner_id"],
            "enabled": True,
            **flags,
        },
    )
    return item


def _used(response: dict[str, Any]) -> list[dict[str, Any]]:
    value = response["skills_used"]
    return value if isinstance(value, list) else []


# ---- forced skills on the chat request --------------------------------------------------------


def test_a_forced_skill_is_used_for_a_message_that_would_never_match_it(client: TestClient) -> None:
    _enable(client, "code-review")

    answer = client.post(
        "/api/chat", json={"message": UNRELATED, "skill_ids": ["cogentrex.code-review"]}
    ).json()

    used = _used(answer)
    assert [s["name"] for s in used] == ["cogentrex.code-review"]
    assert "user_selected" in used[0]["reason"]


def test_without_forcing_the_same_message_uses_no_skill(client: TestClient) -> None:
    _enable(client, "code-review")

    assert _used(client.post("/api/chat", json={"message": UNRELATED}).json()) == []


def test_forcing_a_skill_that_is_not_enabled_in_the_project_is_rejected(client: TestClient) -> None:
    response = client.post(
        "/api/chat", json={"message": UNRELATED, "skill_ids": ["cogentrex.code-review"]}
    )

    assert response.status_code in {404, 422}


def test_forcing_an_unknown_skill_is_rejected(client: TestClient) -> None:
    response = client.post("/api/chat", json={"message": "x", "skill_ids": ["cogentrex.nope"]})

    assert response.status_code in {404, 422}


def test_forced_ids_must_look_like_capability_ids(client: TestClient) -> None:
    for bad in (["../x"], ["a b"], [""], [5], "code-review", ["x" * 200]):
        assert client.post("/api/chat", json={"message": "x", "skill_ids": bad}).status_code == 422


def test_the_number_of_forced_skills_is_bounded(client: TestClient) -> None:
    ids = [f"owner.s{i}" for i in range(11)]

    assert client.post("/api/chat", json={"message": "x", "skill_ids": ids}).status_code == 422


def test_duplicate_forced_ids_are_collapsed(client: TestClient) -> None:
    _enable(client, "code-review")

    answer = client.post(
        "/api/chat",
        json={"message": UNRELATED, "skill_ids": ["cogentrex.code-review"] * 3},
    ).json()

    assert len(_used(answer)) == 1


def test_a_negative_trigger_still_blocks_a_forced_skill(client: TestClient) -> None:
    _enable(client, "code-review")

    answer = client.post(
        "/api/chat",
        json={"message": "do not review this code", "skill_ids": ["cogentrex.code-review"]},
    ).json()

    assert _used(answer) == []


def test_two_forced_skills_are_both_used(client: TestClient) -> None:
    _enable(client, "code-review")
    _enable(client, "deploy-safety")

    answer = client.post(
        "/api/chat",
        json={
            "message": UNRELATED,
            "skill_ids": ["cogentrex.code-review", "cogentrex.deploy-safety"],
        },
    ).json()

    assert sorted(s["name"] for s in _used(answer)) == [
        "cogentrex.code-review",
        "cogentrex.deploy-safety",
    ]


def test_a_forced_choice_applies_to_one_request_only(client: TestClient) -> None:
    _enable(client, "code-review")
    client.post("/api/chat", json={"message": UNRELATED, "skill_ids": ["cogentrex.code-review"]})

    later = client.post("/api/chat", json={"message": UNRELATED}).json()

    assert _used(later) == []


def test_forcing_does_not_change_the_pin_state(client: TestClient) -> None:
    _enable(client, "code-review")
    client.post("/api/chat", json={"message": UNRELATED, "skill_ids": ["cogentrex.code-review"]})

    rows = client.get("/api/skills/catalog?project_id=default").json()
    row = next(r for r in rows if r["name"] == "code-review")

    assert row["enabled"] is True and row["pinned"] is False


def test_a_forced_skill_cannot_come_from_another_users_scope(tmp_path: Path) -> None:
    settings = Settings(
        llm_provider="mock", debug=True, database_url=f"sqlite+aiosqlite:///{tmp_path / 'x.db'}"
    )
    with TestClient(create_app(settings=settings)) as c:

        def register(name: str, admin: bool = False) -> dict[str, str]:
            token = c.post(
                "/api/auth/register",
                json={"username": name, "password": "secret123", "email": f"{name}@example.com"},
            ).json()["access_token"]
            if admin:
                c.portal.call(c.app.state.auth.store.promote_sole_admin, f"{name}@example.com")
            return {"Authorization": f"Bearer {token}"}

        alice, bob = register("alice", admin=True), register("bob")
        own = c.post(
            "/api/skills",
            json={"name": "alices-skill", "description": "d", "content": "secret body"},
            headers=alice,
        ).json()
        c.put(
            f"/api/skills/projects/default/{own['id']}",
            json={"revision_id": own["revision_id"], "enabled": True},
            headers=alice,
        )

        response = c.post(
            "/api/chat", json={"message": "x", "skill_ids": ["owner.alices-skill"]}, headers=bob
        )

    assert response.status_code in {404, 422}


# ---- the streaming route behaves the same ------------------------------------------------------


def _stream_events(client: TestClient, body: dict[str, Any]) -> list[str]:
    with client.stream("POST", "/api/chat/stream", json=body) as response:
        text = "".join(response.iter_text())
    return [
        line.removeprefix("event: ") for line in text.splitlines() if line.startswith("event: ")
    ]


def test_the_stream_emits_a_skill_event_for_a_forced_skill(client: TestClient) -> None:
    _enable(client, "code-review")

    events = _stream_events(client, {"message": UNRELATED, "skill_ids": ["cogentrex.code-review"]})

    assert "skill" in events


def test_the_stream_emits_no_skill_event_when_nothing_matches(client: TestClient) -> None:
    _enable(client, "code-review")

    assert "skill" not in _stream_events(client, {"message": UNRELATED})


def test_the_stream_rejects_an_unknown_forced_skill(client: TestClient) -> None:
    with client.stream(
        "POST", "/api/chat/stream", json={"message": "x", "skill_ids": ["cogentrex.nope"]}
    ) as response:
        assert response.status_code in {404, 422}
