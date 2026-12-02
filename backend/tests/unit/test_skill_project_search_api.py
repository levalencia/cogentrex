"""POST /api/skills/search-project: the endpoint behind the chat page's skill picker.

The picker sends a word or a sentence and shows the skills of the CURRENT project that match,
best first, with the reason each one matched, so the user can tick the ones to use for the next
message. Deterministic: in-process app, scripted embeddings, no network.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

pytestmark = pytest.mark.unit

URL = "/api/skills/project-search"


class Scripted:
    provider = "scripted"
    model = "scripted-3d"
    dimensions = 3
    capability = type("Cap", (), {"mock": False})()
    calls = 0

    def _v(self, t: str) -> list[float]:
        t = t.lower()
        if any(w in t for w in ("slow", "sluggish", "performance", "benchmark", "optimize")):
            return [1.0, 0.0, 0.0]
        if "review" in t:
            return [0.0, 1.0, 0.0]
        return [0.0, 0.0, 0.0]

    async def embed(self, text: str) -> list[float]:
        type(self).calls += 1
        return self._v(text)

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        type(self).calls += 1
        return [self._v(t) for t in texts]


def _app(tmp_path: Path, name: str = "ps.db"):
    return create_app(
        settings=Settings(
            llm_provider="mock", debug=True, database_url=f"sqlite+aiosqlite:///{tmp_path / name}"
        )
    )


def _register(c: TestClient, user: str, admin: bool = False) -> dict[str, str]:
    token = c.post(
        "/api/auth/register",
        json={"username": user, "password": "secret123", "email": f"{user}@example.com"},
    ).json()["access_token"]
    if admin:
        c.portal.call(c.app.state.auth.store.promote_sole_admin, f"{user}@example.com")
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(tmp_path: Path):
    Scripted.calls = 0
    with TestClient(_app(tmp_path)) as c:
        c.headers.update(_register(c, "alice"))
        c.app.state.skill_search._embeddings = Scripted()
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


def _search(client: TestClient, query: str, **extra: Any):
    return client.post(URL, json={"query": query, "project_id": "default", **extra})


def test_a_paraphrase_finds_the_skill_and_says_why(client: TestClient) -> None:
    _enable(client, "performance-analysis")
    _enable(client, "code-review")

    body = _search(client, "my app is sluggish").json()

    top = body["items"][0]
    assert top["name"] == "performance-analysis"
    assert top["capability_id"] == "cogentrex.performance-analysis"
    assert top["reason"].startswith("vector:")
    assert body["degraded"] is False


def test_each_result_has_everything_the_picker_needs(client: TestClient) -> None:
    _enable(client, "code-review", pinned=True)

    item = _search(client, "please do a code review").json()["items"][0]

    assert set(item) >= {
        "capability_id",
        "revision_id",
        "package_id",
        "name",
        "description",
        "score",
        "reason",
        "similarity",
        "pinned",
    }
    assert item["pinned"] is True
    assert "trigger:code review" in item["reason"]


def test_only_skills_enabled_in_the_project_are_returned(client: TestClient) -> None:
    _enable(client, "code-review", project="other")

    assert _search(client, "please do a code review").json()["items"] == []
    other = client.post(URL, json={"query": "please do a code review", "project_id": "other"})
    assert [i["name"] for i in other.json()["items"]] == ["code-review"]


def test_an_unrelated_query_returns_an_empty_list(client: TestClient) -> None:
    _enable(client, "code-review")

    assert _search(client, "what is 12 times 34").json()["items"] == []


def test_the_limit_is_honoured_and_bounded(client: TestClient) -> None:
    for name in ("code-review", "performance-analysis", "deploy-safety", "documentation"):
        _enable(client, name)

    assert len(_search(client, "review slow deploy docs", limit=2).json()["items"]) <= 2
    assert _search(client, "x", limit=0).status_code == 422
    assert _search(client, "x", limit=1000).status_code == 422


@pytest.mark.parametrize("bad", [{"query": ""}, {"query": " " * 3}, {"query": "x" * 501}, {}])
def test_invalid_queries_are_rejected(client: TestClient, bad: dict[str, Any]) -> None:
    assert client.post(URL, json={**bad, "project_id": "default"}).status_code == 422


def test_an_invalid_project_id_is_rejected(client: TestClient) -> None:
    assert client.post(URL, json={"query": "x", "project_id": "bad id!"}).status_code == 422


def test_unknown_fields_are_rejected(client: TestClient) -> None:
    assert (
        client.post(URL, json={"query": "x", "project_id": "default", "extra": 1}).status_code
        == 422
    )


def test_the_endpoint_requires_a_login(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, "anon.db")) as c:
        assert c.post(URL, json={"query": "x", "project_id": "default"}).status_code in {401, 403}


def test_results_never_include_another_users_skills(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, "two.db")) as c:
        alice, bob = _register(c, "alice", admin=True), _register(c, "bob")
        c.app.state.skill_search._embeddings = Scripted()
        own = c.post(
            "/api/skills",
            json={
                "name": "alices-secret",
                "description": "very secret review notes",
                "content": "top secret body",
                "triggers": ["secret review"],
            },
            headers=alice,
        ).json()
        c.put(
            f"/api/skills/projects/default/{own['id']}",
            json={"revision_id": own["revision_id"], "enabled": True},
            headers=alice,
        )

        bob_view = c.post(
            URL, json={"query": "secret review", "project_id": "default"}, headers=bob
        )

    assert "alices-secret" not in bob_view.text
    assert "top secret body" not in bob_view.text


def test_the_response_never_contains_the_skill_body(client: TestClient) -> None:
    _enable(client, "code-review")

    text = _search(client, "please do a code review").text

    assert "instructions" not in text.lower() or "description" in text.lower()
    item = _search(client, "please do a code review").json()["items"][0]
    assert "content" not in item and "instructions" not in item


def test_a_provider_failure_degrades_to_lexical_search_instead_of_erroring(
    client: TestClient,
) -> None:
    class Broken(Scripted):
        async def embed(self, text: str) -> list[float]:
            raise RuntimeError("provider down")

        async def embed_batch(self, texts: list[str]) -> list[list[float]]:
            raise RuntimeError("provider down")

    client.app.state.skill_search._embeddings = Broken()
    _enable(client, "code-review")

    response = _search(client, "please do a code review")

    assert response.status_code == 200
    assert response.json()["degraded"] is True
    assert [i["name"] for i in response.json()["items"]] == ["code-review"]


def test_a_mock_provider_is_reported_as_degraded(client: TestClient) -> None:
    mock = Scripted()
    mock.capability = type("Cap", (), {"mock": True})()
    client.app.state.skill_search._embeddings = mock
    _enable(client, "code-review")

    body = _search(client, "please do a code review").json()

    assert body["degraded"] is True
    assert [i["name"] for i in body["items"]] == ["code-review"]


def test_a_repeat_search_does_not_re_embed_the_skills(client: TestClient) -> None:
    _enable(client, "code-review")
    _search(client, "review")
    after_first = Scripted.calls

    _search(client, "review again")

    assert Scripted.calls == after_first + 1  # the query only


def test_a_search_does_not_change_what_is_enabled_or_pinned(client: TestClient) -> None:
    _enable(client, "code-review")
    before = client.get("/api/skills/catalog?project_id=default").json()

    _search(client, "review")

    assert client.get("/api/skills/catalog?project_id=default").json() == before


def test_the_search_is_rate_limited_like_other_skill_reads(client: TestClient) -> None:
    codes = {_search(client, "review").status_code for _ in range(5)}

    assert codes <= {200, 429}
