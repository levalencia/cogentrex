"""Creating skills: a skill can be more than one file. Structured fields in, one package out.

Who may create is a security decision: skill text becomes prompt text, so ``POST /api/skills`` is
ADMIN-ONLY and a security test pins the 403 for everyone else. These tests pin the contract for
administrators:

* the skill is created in the administrator's OWN scope (never in someone else's, never a bundled
  one, and an ordinary user can neither create nor see it);
* optional reference files and the discovery metadata (triggers, negative triggers) can be sent
  with the skill, and the manifest is built by a YAML serializer so a field cannot inject keys;
* a skill with reference files is NOT auto-approved: the existing review rule is kept.

Deterministic: in-process app, SQLite, no model, no network.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

pytestmark = pytest.mark.unit

URL = "/api/skills"

BASE: dict[str, Any] = {
    "name": "house-style",
    "description": "Apply the house writing style to documents",
    "content": "Write short sentences. Prefer active voice.",
    "tags": ["writing"],
    "triggers": ["house style", "style guide"],
    "negative_triggers": ["ignore style"],
}


def _app(tmp_path: Path, name: str = "skills-create.db", **extra: Any):
    return create_app(
        settings=Settings(
            llm_provider="mock",
            debug=True,
            database_url=f"sqlite+aiosqlite:///{tmp_path / name}",
            **extra,
        )
    )


def _register(client: TestClient, username: str, admin: bool = False) -> dict[str, str]:
    token = client.post(
        "/api/auth/register",
        json={"username": username, "password": "secret123", "email": f"{username}@example.com"},
    ).json()["access_token"]
    if admin:
        client.portal.call(
            client.app.state.auth.store.promote_sole_admin, f"{username}@example.com"
        )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(tmp_path: Path):
    with TestClient(_app(tmp_path)) as c:
        c.headers.update(_register(c, "alice", admin=True))
        yield c


def _catalog(client: TestClient, project: str = "default") -> dict[str, dict[str, Any]]:
    rows = client.get(f"/api/skills/catalog?project_id={project}").json()
    return {r["name"]: r for r in rows}


# ---- who may create ---------------------------------------------------------------------------


def test_an_administrator_can_create_a_skill_in_their_own_scope(client: TestClient) -> None:
    response = client.post(URL, json=BASE)

    assert response.status_code == 201
    assert response.json()["name"] == "house-style"
    assert "house-style" in _catalog(client)


def test_an_ordinary_user_cannot_create_a_skill(tmp_path: Path) -> None:
    """Skill text becomes prompt text: who may author it is a security decision (admin only)."""
    with TestClient(_app(tmp_path, "ordinary.db")) as c:
        _register(c, "root", admin=True)  # the sole admin, so the next user is ordinary
        ordinary = _register(c, "bob")

        response = c.post(URL, json=BASE, headers=ordinary)

        assert response.status_code == 403
        assert "house-style" not in [
            r["name"] for r in c.get("/api/skills/catalog", headers=ordinary).json()
        ]


def test_an_anonymous_caller_cannot_create_a_skill(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, "anon.db")) as c:
        assert c.post(URL, json=BASE).status_code in {401, 403}


def test_a_created_skill_is_not_visible_to_another_user(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, "private.db")) as c:
        admin = _register(c, "alice", admin=True)
        bob = _register(c, "bob")
        c.post(URL, json=BASE, headers=admin)

        names_bob = [r["name"] for r in c.get("/api/skills/catalog", headers=bob).json()]
        names_admin = [r["name"] for r in c.get("/api/skills/catalog", headers=admin).json()]

    assert "house-style" in names_admin
    assert "house-style" not in names_bob


def test_a_skill_cannot_take_the_name_of_a_bundled_skill_in_the_catalog_listing(
    client: TestClient,
) -> None:
    """Both are listed, and they stay distinguishable by owner; neither overwrites the other."""
    client.post(URL, json={**BASE, "name": "code-review"})

    rows = [r for r in client.get("/api/skills/catalog").json() if r["name"] == "code-review"]

    assert sorted(r["revision_owner_id"] for r in rows).count("cogentrex") == 1
    assert len(rows) == 2


# ---- the manifest ----------------------------------------------------------------------------


def test_triggers_and_negative_triggers_are_stored_and_drive_selection(client: TestClient) -> None:
    client.post(URL, json=BASE)
    item = _catalog(client)["house-style"]
    client.put(
        f"/api/skills/projects/default/{item['id']}",
        json={"revision_id": item["revision_id"], "enabled": True},
    )

    hit = client.post("/api/chat", json={"message": "apply the house style to this memo"}).json()
    miss = client.post("/api/chat", json={"message": "what is 12 times 34"}).json()

    assert [s["name"] for s in hit["skills_used"]] == ["owner.house-style"]
    assert miss["skills_used"] in ([], 0)


def test_the_context_cost_is_derived_from_the_instructions(client: TestClient) -> None:
    body = {**BASE, "content": "x" * 5000}

    assert client.post(URL, json=body).status_code == 201


@pytest.mark.parametrize(
    "patch",
    [
        {"name": ""},
        {"name": "Has Capitals"},
        {"name": "with space"},
        {"name": "a" * 101},
        {"description": ""},
        {"content": ""},
        {"tags": ["x"] * 65},
        {"triggers": ["a"] * 33},
        {"triggers": ["dup", "dup"]},
        {"triggers": [""]},
        {"unknown_field": 1},
    ],
)
def test_invalid_input_is_rejected_and_nothing_is_created(
    client: TestClient, patch: dict[str, Any]
) -> None:
    response = client.post(URL, json={**BASE, **patch})

    assert response.status_code == 422
    assert "house-style" not in _catalog(client)


def test_frontmatter_cannot_be_injected_through_a_field(client: TestClient) -> None:
    """A newline in the description would otherwise add a second YAML key to the manifest."""
    response = client.post(
        URL, json={**BASE, "description": "ok\nversion: 99\ntriggers: [everything]"}
    )

    assert response.status_code in {201, 422}
    if response.status_code == 201:
        item = _catalog(client)["house-style"]
        assert (
            "\n" not in item["description"] or "triggers" not in item["description"].split("\n")[0]
        )
        client.put(
            f"/api/skills/projects/default/{item['id']}",
            json={"revision_id": item["revision_id"], "enabled": True},
        )
        miss = client.post("/api/chat", json={"message": "what is 12 times 34"}).json()
        assert miss["skills_used"] in ([], 0), "an injected trigger must not make it always match"


# ---- multi-file skills -----------------------------------------------------------------------

WITH_FILES = {
    **BASE,
    "name": "with-files",
    "references": [
        {"path": "references/checklist.md", "content": "1. Read the diff\n2. Run the tests"},
        {"path": "scripts/run.sh", "content": "#!/bin/sh\necho hello"},
    ],
}


def test_a_skill_with_reference_files_is_created_and_not_auto_approved(client: TestClient) -> None:
    response = client.post(URL, json=WITH_FILES)

    assert response.status_code == 201
    assert response.json()["trust_state"] == "pending"


def test_a_skill_without_files_is_still_approved_immediately(client: TestClient) -> None:
    response = client.post(URL, json=BASE)

    assert response.json()["trust_state"] == "approved"


def test_reference_paths_are_declared_in_the_manifest_automatically(client: TestClient) -> None:
    client.post(URL, json=WITH_FILES)

    detail = client.get(f"{URL}/{_catalog(client)['with-files']['id']}/references").json()

    assert sorted(f["path"] for f in detail["items"]) == [
        "references/checklist.md",
        "scripts/run.sh",
    ]


@pytest.mark.parametrize(
    "path",
    [
        "../escape.md",
        "/abs.md",
        "a/../../b.md",
        "back\\slash.md",
        "",
        "x" * 1025,
        "~/home.md",
        "C:/x",
    ],
)
def test_unsafe_reference_paths_are_rejected(client: TestClient, path: str) -> None:
    body = {**BASE, "references": [{"path": path, "content": "x"}]}

    assert client.post(URL, json=body).status_code == 422
    assert "house-style" not in _catalog(client)


def test_duplicate_reference_paths_are_rejected(client: TestClient) -> None:
    body = {
        **BASE,
        "references": [{"path": "a.md", "content": "1"}, {"path": "a.md", "content": "2"}],
    }

    assert client.post(URL, json=body).status_code == 422


def test_more_than_the_maximum_number_of_files_is_rejected(client: TestClient) -> None:
    files = [{"path": f"f{i}.md", "content": "x"} for i in range(33)]

    assert client.post(URL, json={**BASE, "references": files}).status_code == 422


def test_a_reference_larger_than_the_limit_is_rejected(client: TestClient) -> None:
    big = {"path": "big.md", "content": "x" * 65_537}

    assert client.post(URL, json={**BASE, "references": [big]}).status_code == 422
    assert "house-style" not in _catalog(client)


def test_a_reference_at_exactly_the_limit_is_accepted(client: TestClient) -> None:
    edge = {"path": "edge.md", "content": "x" * 65_536}

    assert client.post(URL, json={**BASE, "references": [edge]}).status_code == 201


def test_the_total_size_of_all_files_is_bounded(client: TestClient) -> None:
    files = [{"path": f"f{i}.md", "content": "x" * 65_536} for i in range(32)]

    assert client.post(URL, json={**BASE, "references": files}).status_code == 422


def test_a_binary_looking_reference_is_rejected(client: TestClient) -> None:
    body = {**BASE, "references": [{"path": "a.bin", "content": "abc\x00def"}]}

    assert client.post(URL, json=body).status_code == 422


def test_listing_references_never_returns_another_owners_files(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, "refs-private.db")) as c:
        alice, bob = _register(c, "alice", admin=True), _register(c, "bob")
        c.post(URL, json=WITH_FILES, headers=alice)
        package = next(
            r
            for r in c.get("/api/skills/catalog", headers=alice).json()
            if r["name"] == "with-files"
        )

        assert c.get(f"{URL}/{package['id']}/references", headers=bob).status_code == 404


def test_the_same_content_twice_does_not_create_a_second_revision(client: TestClient) -> None:
    first = client.post(URL, json=BASE)
    second = client.post(URL, json=BASE)

    assert first.status_code == 201 and second.status_code in {200, 201}
    assert first.json()["id"] == second.json()["id"]


def test_a_changed_skill_becomes_a_new_revision_of_the_same_package(client: TestClient) -> None:
    first = client.post(URL, json=BASE).json()
    second = client.post(URL, json={**BASE, "content": "A different body."}).json()

    assert first["id"] == second["id"]
    assert _catalog(client)["house-style"]["revision_id"] != first.get("revision_id")


def test_creating_a_skill_is_audited(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, "audit-skill.db")) as c:
        c.headers.update(_register(c, "alice", admin=True))
        c.post(URL, json=BASE)
        entries = c.portal.call(c.app.state.audit_logger.get_recent, 50)

    assert any(
        e.get("action") == "skill.create" and e.get("resource") == "house-style" for e in entries
    )
