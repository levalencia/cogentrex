# ruff: noqa: E501
"""Catalog facets (``GET /api/skills-admin/facets``): how many skills sit in each status and each source.

Rules, written before the route:

* administrators only, owner-scoped;
* standard faceting: the status counts honour the source, search and tag filters but NOT the status filter
  itself (so picking "Installed" does not make every other chip read 0); the source counts honour the status,
  search and tag filters but not the source filter;
* a skill that was never scanned is its own status ("imported"); the numbers add up to the total;
* skills added from the command line have no source: they are counted as ``none``;
* nothing in the response carries skill text.

Deterministic: in-process app, SQLite, mock model, no network.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

from .test_catalog_api import BASE, _register, _seed, _skill

pytestmark = pytest.mark.unit


@pytest.fixture
def client(tmp_path: Path):
    app = create_app(
        settings=Settings(
            llm_provider="mock", debug=True, database_url=f"sqlite+aiosqlite:///{tmp_path / 'f.db'}"
        )
    )
    with TestClient(app) as c:
        c.headers.update(_register(c, "root", admin=True))
        yield c


def _facets(client: TestClient, query: str = "") -> dict:
    r = client.get(f"{BASE}/facets{query}")
    assert r.status_code == 200, r.text
    return r.json()


def _status(body: dict) -> dict[str, int]:
    return {item["value"]: item["count"] for item in body["status"]}


def _add_source(client: TestClient, repo: str) -> str:
    owner = client.get("/api/auth/me").json()["user_id"]
    state = client.app.state  # type: ignore[attr-defined]
    source = client.portal.call(  # type: ignore[union-attr]
        lambda: state.skill_sources.add(owner, repo=repo, ref="main", created_by="root")
    )
    return source.id


def _seed_from(client: TestClient, source_id: str | None, name: str) -> str:
    owner = client.get("/api/auth/me").json()["user_id"]
    state = client.app.state  # type: ignore[attr-defined]
    entry = client.portal.call(  # type: ignore[union-attr]
        lambda: state.skill_catalog.add(owner, _skill(name), source_id=source_id)
    )
    return entry.catalog_id


def test_an_ordinary_user_gets_403(tmp_path: Path) -> None:
    app = create_app(
        settings=Settings(
            llm_provider="mock", debug=True, database_url=f"sqlite+aiosqlite:///{tmp_path / 'a.db'}"
        )
    )
    with TestClient(app) as c:
        _register(c, "root", admin=True)
        assert c.get(f"{BASE}/facets", headers=_register(c, "bob")).status_code == 403


def test_an_anonymous_caller_is_refused(tmp_path: Path) -> None:
    app = create_app(
        settings=Settings(
            llm_provider="mock", debug=True, database_url=f"sqlite+aiosqlite:///{tmp_path / 'n.db'}"
        )
    )
    with TestClient(app) as c:
        assert c.get(f"{BASE}/facets").status_code in {401, 403}


def test_an_empty_catalog_has_no_facets(client: TestClient) -> None:
    body = _facets(client)

    assert body["total"] == 0 and body["status"] == [] and body["sources"] == []


def test_every_status_is_counted_and_they_add_up_to_the_total(client: TestClient) -> None:
    a = _seed(client, _skill("alpha"))
    _seed(client, _skill("beta"))
    _seed(client, _skill("gamma"))
    client.post(f"{BASE}/catalog/{a}/scan")

    body = _facets(client)

    counts = _status(body)
    assert counts == {"imported": 2, "verified": 1}
    assert sum(counts.values()) == body["total"] == 3


def test_a_never_scanned_skill_is_reported_as_imported(client: TestClient) -> None:
    _seed(client, _skill("alpha"))

    assert _status(_facets(client)) == {"imported": 1}


def test_skills_from_the_command_line_are_counted_as_none(client: TestClient) -> None:
    _seed(client, _skill("cli-one"))
    _seed(client, _skill("cli-two"))

    body = _facets(client)

    assert body["no_source"] == 2 and body["sources"] == []


def test_each_source_is_counted_with_its_repository(client: TestClient) -> None:
    s1 = _add_source(client, "acme/skills")
    s2 = _add_source(client, "other/skills")
    for n in ("a1", "a2", "a3"):
        _seed_from(client, s1, n)
    _seed_from(client, s2, "b1")
    _seed(client, _skill("cli"))

    body = _facets(client)

    by_repo = {item["repo"]: item["count"] for item in body["sources"]}
    assert by_repo == {"acme/skills": 3, "other/skills": 1}
    assert body["no_source"] == 1
    assert {item["id"] for item in body["sources"]} == {s1, s2}


def test_status_counts_follow_the_source_filter(client: TestClient) -> None:
    s1 = _add_source(client, "acme/skills")
    first = _seed_from(client, s1, "a1")
    _seed_from(client, s1, "a2")
    _seed(client, _skill("cli"))
    client.post(f"{BASE}/catalog/{first}/scan")

    body = _facets(client, f"?source_id={s1}")

    assert _status(body) == {"imported": 1, "verified": 1}
    assert body["total"] == 2


def test_the_status_filter_does_not_zero_the_other_status_chips(client: TestClient) -> None:
    a = _seed(client, _skill("alpha"))
    _seed(client, _skill("beta"))
    client.post(f"{BASE}/catalog/{a}/scan")

    body = _facets(client, "?status=verified")

    assert _status(body) == {"imported": 1, "verified": 1}


def test_source_counts_follow_the_status_filter(client: TestClient) -> None:
    s1 = _add_source(client, "acme/skills")
    s2 = _add_source(client, "other/skills")
    scanned = _seed_from(client, s1, "a1")
    _seed_from(client, s1, "a2")
    _seed_from(client, s2, "b1")
    client.post(f"{BASE}/catalog/{scanned}/scan")

    body = _facets(client, "?status=verified")

    # every registered source stays listed so the chips do not jump around; its count follows the filter
    assert {item["repo"]: item["count"] for item in body["sources"]} == {
        "acme/skills": 1,
        "other/skills": 0,
    }


def test_the_source_filter_does_not_zero_the_other_source_chips(client: TestClient) -> None:
    s1 = _add_source(client, "acme/skills")
    s2 = _add_source(client, "other/skills")
    _seed_from(client, s1, "a1")
    _seed_from(client, s2, "b1")

    body = _facets(client, f"?source_id={s1}")

    assert {item["repo"] for item in body["sources"]} == {"acme/skills", "other/skills"}


def test_search_narrows_both_facets(client: TestClient) -> None:
    _seed(client, _skill("pdf-tools"))
    _seed(client, _skill("seo-audit"))

    body = _facets(client, "?q=seo")

    assert body["total"] == 1 and _status(body) == {"imported": 1}


def test_only_the_callers_own_skills_are_counted(client: TestClient) -> None:
    _seed(client, _skill("mine"))
    _seed(client, _skill("theirs"), owner="someone-else")

    assert _facets(client)["total"] == 1


def test_a_source_with_no_skills_is_still_listed_with_zero(client: TestClient) -> None:
    s1 = _add_source(client, "acme/skills")
    _add_source(client, "empty/repo")
    _seed_from(client, s1, "a1")

    body = _facets(client)

    assert {item["repo"]: item["count"] for item in body["sources"]} == {
        "acme/skills": 1,
        "empty/repo": 0,
    }


def test_the_response_never_carries_skill_text(client: TestClient) -> None:
    _seed(client, _skill("alpha", body="# SECRET-BODY-TEXT\n"))

    assert "SECRET-BODY-TEXT" not in client.get(f"{BASE}/facets").text


def test_an_unknown_status_value_is_refused(client: TestClient) -> None:
    assert client.get(f"{BASE}/facets?status=bogus").status_code == 422


def test_picking_a_source_does_not_hide_the_counts_of_the_other_sources_even_when_a_status_is_picked_too(
    client: TestClient,
) -> None:
    s1 = _add_source(client, "acme/skills")
    s2 = _add_source(client, "other/skills")
    a = _seed_from(client, s1, "a1")
    b = _seed_from(client, s2, "b1")
    client.post(f"{BASE}/catalog/{a}/scan")
    client.post(f"{BASE}/catalog/{b}/scan")

    body = _facets(client, f"?source_id={s1}&status=verified")

    # the other source keeps its own count (1), it is not forced to 0 by the source filter
    assert {item["repo"]: item["count"] for item in body["sources"]} == {
        "acme/skills": 1,
        "other/skills": 1,
    }
    assert body["total"] == 1


def test_statuses_come_back_in_the_order_a_skill_moves_through_them(client: TestClient) -> None:
    a = _seed(client, _skill("alpha"))
    b = _seed(client, _skill("beta"))
    _seed(client, _skill("gamma"))
    client.post(f"{BASE}/catalog/{a}/scan")
    client.post(f"{BASE}/catalog/{b}/scan")
    client.post(f"{BASE}/catalog/{b}/promote", json={"reason": "ok"})

    values = [item["value"] for item in _facets(client)["status"]]

    assert values == ["imported", "verified", "installed"]
