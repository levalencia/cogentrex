# ruff: noqa: E501  # request bodies and expectations are kept on one line so each case reads as one fact
"""Sources and sync over HTTP (``/api/skills-admin/sources``) plus the source filter and sort on the catalog.

Rules, written before the code:

* EVERY route is administrator-only (a 403 test per route), like the rest of ``/api/skills-admin``;
* everything is owner-scoped: another admin's source is a 404, never a leak and never a 403 that confirms it exists;
* the request body is a repository and a ref, nothing else (``extra="forbid"``); the host is never a parameter;
* the server NEVER fetches anything except through the safe fetcher; the route tests inject a fake and prove that a
  hostile name is refused BEFORE the fetcher is touched;
* a sync is a POST that returns what happened (counts, skip reasons, the commit); a failure is 200 with ``ok: false`` and
  a short code (the sync itself ran and recorded it), a busy source is 409, an unknown source is 404, an invalid
  repository is 422;
* sync NEVER scans, installs or promotes; the catalog afterwards shows the new entries as "Imported, not scanned";
* every state change is audited by who and which source, never with repository content; every route logs ids and counts.

Deterministic: in-process app, SQLite, a fake fetcher, no network.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

from app.config import Settings
from app.main import create_app
from app.skills.github_fetch import FetchError

pytestmark = pytest.mark.unit

BASE = "/api/skills-admin"
SHA = "a" * 40
GOOD = "---\nname: {name}\ndescription: Does {name}\nlicense: MIT\n---\n# {name}\n{body}\n"


class FakeFetcher:
    def __init__(self) -> None:
        self.files: dict[str, bytes | None] = {
            f"skills/{n}/SKILL.md": GOOD.format(name=n, body="b").encode()
            for n in ("alpha", "bravo")
        }
        self.commit = SHA
        self.error: FetchError | None = None
        self.calls: list[str] = []
        self.gate: asyncio.Event | None = None

    async def resolve(self, repo: str, ref: str) -> str:
        self.calls.append(f"resolve {repo}@{ref}")
        if self.error:
            raise self.error
        return self.commit

    async def download(self, repo: str, commit: str) -> bytes:
        self.calls.append(f"download {repo}@{commit[:7]}")
        if self.gate is not None:
            await self.gate.wait()
        return b"x"

    def extract(self, data: bytes, *, commit: str):
        return self.files


def _app(tmp_path: Path, name: str = "sources-api.db"):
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
    with TestClient(_app(tmp_path)) as c:
        fetcher = FakeFetcher()
        c.app.state.skill_sync.fetcher_override(fetcher)
        c.headers.update(_register(c, "root", admin=True))
        c.fetcher = fetcher  # type: ignore[attr-defined]
        yield c


def _add(client: TestClient, repo: str = "o/r", ref: str = "main") -> dict[str, Any]:
    response = client.post(f"{BASE}/sources", json={"repo": repo, "ref": ref})
    assert response.status_code in {200, 201}, response.text
    return response.json()


# ---- access control -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", "/sources", None),
        ("POST", "/sources", {"repo": "o/r", "ref": "main"}),
        ("GET", "/sources/abc", None),
        ("POST", "/sources/abc/sync", {}),
        ("DELETE", "/sources/abc", None),
    ],
)
def test_an_ordinary_user_gets_403_on_every_sources_route(
    tmp_path: Path, method: str, path: str, body: Any
) -> None:
    with TestClient(_app(tmp_path, "acl.db")) as c:
        _register(c, "root", admin=True)
        ordinary = _register(c, "bob")

        response = c.request(method, BASE + path, headers=ordinary, json=body)

        assert response.status_code == 403, (method, path, response.text)


@pytest.mark.parametrize(
    ("method", "path"),
    [("GET", "/sources"), ("POST", "/sources/abc/sync"), ("DELETE", "/sources/abc")],
)
def test_an_anonymous_caller_is_refused(tmp_path: Path, method: str, path: str) -> None:
    with TestClient(_app(tmp_path, "anon.db")) as c:
        assert c.request(
            method, BASE + path, json={} if method == "POST" else None
        ).status_code in {401, 403}


def test_a_refused_caller_never_reaches_the_fetcher(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, "nofetch.db")) as c:
        fetcher = FakeFetcher()
        c.app.state.skill_sync.fetcher_override(fetcher)
        _register(c, "root", admin=True)
        ordinary = _register(c, "bob")

        c.post(f"{BASE}/sources/abc/sync", headers=ordinary, json={})

        assert fetcher.calls == []


# ---- register ---------------------------------------------------------------------------------------------------


def test_an_empty_list_of_sources(client: TestClient) -> None:
    assert client.get(f"{BASE}/sources").json() == {
        "items": [],
        "total": 0,
        "limit": 100,
        "offset": 0,
    }


def test_a_source_is_registered_with_its_state(client: TestClient) -> None:
    body = client.post(f"{BASE}/sources", json={"repo": "levalencia/agent-god-mode", "ref": "main"})

    assert body.status_code == 201
    s = body.json()
    assert (
        s["repo"] == "levalencia/agent-god-mode"
        and s["ref"] == "main"
        and s["host"] == "github.com"
    )
    assert s["last_status"] == "never" and s["last_commit"] is None and s["entries"] == 0
    assert s["created_by"] == "root" and s["url"] == "https://github.com/levalencia/agent-god-mode"


def test_registering_it_again_returns_the_same_source_with_200(client: TestClient) -> None:
    first = client.post(f"{BASE}/sources", json={"repo": "o/r", "ref": "main"})
    again = client.post(f"{BASE}/sources", json={"repo": "o/r", "ref": "main"})

    assert first.status_code == 201 and again.status_code == 200
    assert (
        again.json()["id"] == first.json()["id"]
        and client.get(f"{BASE}/sources").json()["total"] == 1
    )


def test_the_ref_defaults_to_main(client: TestClient) -> None:
    assert client.post(f"{BASE}/sources", json={"repo": "o/r"}).json()["ref"] == "main"


@pytest.mark.parametrize(
    "repo",
    [
        "",
        "noslash",
        "a/b/c",
        "evil.com/x/y",
        "https://github.com/o/r",
        "o/r?x=1",
        "o/..",
        "a.b/c",
        "o/r.git",
        "o/r\n",
        "x" * 300,
    ],
)
def test_a_hostile_repository_is_a_422_and_the_fetcher_is_never_touched(
    client: TestClient, repo: str
) -> None:
    response = client.post(f"{BASE}/sources", json={"repo": repo, "ref": "main"})

    assert response.status_code == 422
    assert client.fetcher.calls == [] and client.get(f"{BASE}/sources").json()["total"] == 0  # type: ignore[attr-defined]


@pytest.mark.parametrize("ref", ["", "a b", "..", "-rf", "x" * 201, "a?b"])
def test_a_hostile_ref_is_a_422(client: TestClient, ref: str) -> None:
    assert client.post(f"{BASE}/sources", json={"repo": "o/r", "ref": ref}).status_code == 422


@pytest.mark.parametrize(
    "extra",
    [
        {"host": "evil.example"},
        {"url": "https://evil.example"},
        {"token": "x"},
        {"owner_id": "someone"},
    ],
)
def test_the_host_and_anything_else_is_never_a_parameter(
    client: TestClient, extra: dict[str, str]
) -> None:
    assert (
        client.post(f"{BASE}/sources", json={"repo": "o/r", "ref": "main", **extra}).status_code
        == 422
    )


def test_a_source_cap_is_a_clear_409(client: TestClient) -> None:
    for i in range(50):
        _add(client, repo=f"o/r{i:02}")

    response = client.post(f"{BASE}/sources", json={"repo": "o/one-too-many"})

    assert response.status_code == 409 and "at most 50" in response.json()["detail"]["message"]


# ---- read / owner isolation ---------------------------------------------------------------------------------------


def test_one_admin_never_sees_another_owners_source(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, "owners.db")) as c:
        c.app.state.skill_sync.fetcher_override(FakeFetcher())
        c.headers.update(_register(c, "root", admin=True))
        theirs = c.portal.call(
            lambda: c.app.state.skill_sources.add(
                "someone-else", repo="secret/repo", ref="main", created_by="x"
            )
        )

        assert "secret/repo" not in c.get(f"{BASE}/sources").text
        assert c.get(f"{BASE}/sources/{theirs.id}").status_code == 404
        assert c.post(f"{BASE}/sources/{theirs.id}/sync", json={}).status_code == 404
        assert c.delete(f"{BASE}/sources/{theirs.id}").status_code == 404


def test_an_unknown_source_is_a_404(client: TestClient) -> None:
    for call in (client.get, client.delete):
        assert call(f"{BASE}/sources/nope").status_code == 404
    assert client.post(f"{BASE}/sources/nope/sync", json={}).status_code == 404


def test_the_list_is_paginated(client: TestClient) -> None:
    for i in range(5):
        _add(client, repo=f"o/r{i}")

    page = client.get(f"{BASE}/sources?limit=2&offset=2").json()

    assert page["total"] == 5 and len(page["items"]) == 2 and page["offset"] == 2


@pytest.mark.parametrize("query", ["limit=0", "limit=501", "offset=-1", "limit=abc"])
def test_invalid_paging_is_a_422(client: TestClient, query: str) -> None:
    assert client.get(f"{BASE}/sources?{query}").status_code == 422


# ---- sync ---------------------------------------------------------------------------------------------------------


def test_a_sync_fills_the_catalog_and_reports_exactly_what_happened(client: TestClient) -> None:
    client.fetcher.files["skills/nofront/SKILL.md"] = b"# none"  # type: ignore[attr-defined]
    sid = _add(client)["id"]

    result = client.post(f"{BASE}/sources/{sid}/sync", json={}).json()

    assert result["ok"] is True and result["commit"] == SHA
    assert (result["total"], result["created"], result["already_present"], result["skipped"]) == (
        3,
        2,
        0,
        1,
    )
    assert result["skip_reasons"] == {"no_frontmatter": 1}
    source = client.get(f"{BASE}/sources/{sid}").json()
    assert (
        source["last_status"] == "ok"
        and source["last_commit"] == SHA
        and source["entries"] == 2
        and source["importable"] == 2
    )


def test_the_synced_entries_show_up_in_the_catalog_with_their_source_and_are_not_scanned(
    client: TestClient,
) -> None:
    sid = _add(client)["id"]
    client.post(f"{BASE}/sources/{sid}/sync", json={})

    page = client.get(f"{BASE}/catalog").json()

    assert page["total"] == 2
    for item in page["items"]:
        assert (
            item["status"] == "imported"
            and item["source_id"] == sid
            and item["source_repo"] == "o/r"
        )
        assert item["repo"] == "o/r"
    first = page["items"][0]["catalog_id"]
    assert client.get(f"{BASE}/catalog/{first}").json()["scans"] == []


def test_the_fetcher_is_asked_for_the_source_and_then_the_commit_it_resolved(
    client: TestClient,
) -> None:
    sid = _add(client, repo="o/r", ref="dev")["id"]

    client.post(f"{BASE}/sources/{sid}/sync", json={})

    assert client.fetcher.calls == ["resolve o/r@dev", "download o/r@aaaaaaa"]  # type: ignore[attr-defined]


def test_syncing_twice_adds_nothing_the_second_time(client: TestClient) -> None:
    sid = _add(client)["id"]
    client.post(f"{BASE}/sources/{sid}/sync", json={})

    again = client.post(f"{BASE}/sources/{sid}/sync", json={}).json()

    assert (again["created"], again["already_present"]) == (0, 2) and client.get(
        f"{BASE}/catalog"
    ).json()["total"] == 2


def test_a_failed_sync_is_200_with_ok_false_and_a_short_code_and_no_upstream_text(
    client: TestClient,
) -> None:
    client.fetcher.error = FetchError("SECRET-UPSTREAM-TEXT", "rate_limit")  # type: ignore[attr-defined]
    sid = _add(client)["id"]

    response = client.post(f"{BASE}/sources/{sid}/sync", json={})

    assert response.status_code == 200
    assert response.json()["ok"] is False and response.json()["error_code"] == "rate_limit"
    assert "SECRET-UPSTREAM-TEXT" not in response.text
    assert client.get(f"{BASE}/sources/{sid}").json()["last_status"] == "failed"


def test_a_second_sync_while_one_is_running_is_a_409_over_http(client: TestClient) -> None:
    """A real overlap: the first sync is held inside the fetcher while a second HTTP request arrives."""
    sid = _add(client)["id"]
    owner = client.get("/api/auth/me").json()[
        "user_id"
    ]  # an HTTP call: it must happen OUTSIDE the coroutine
    gate = asyncio.Event()
    client.fetcher.gate = gate  # type: ignore[attr-defined]

    with client.portal.wrap_async_context_manager(
        _Overlap(client.app.state.skill_sync, owner, sid, gate)
    ):
        second = client.post(f"{BASE}/sources/{sid}/sync", json={})

    assert second.status_code == 409 and second.json()["detail"]["code"] == "sync_running"


class _Overlap:
    """Holds one sync open for the duration of the ``with`` block, on the app's own event loop."""

    def __init__(self, sync, owner, sid, gate) -> None:
        self._args = (sync, owner, sid, gate)
        self._task: asyncio.Task | None = None

    async def __aenter__(self) -> None:
        sync, owner, sid, _ = self._args
        self._task = asyncio.create_task(sync.sync(owner, sid))
        await asyncio.sleep(0.1)  # let it reach the fetcher and take the lock

    async def __aexit__(self, *exc) -> None:
        self._args[3].set()
        if self._task is not None:
            await self._task


def test_a_busy_source_is_reported_as_409_over_http(client: TestClient, monkeypatch) -> None:
    sid = _add(client)["id"]
    from app.skills.sync import SyncBusyError

    async def busy(*_a, **_k):
        raise SyncBusyError("a sync of this source is already running")

    monkeypatch.setattr(client.app.state.skill_sync, "sync", busy)

    response = client.post(f"{BASE}/sources/{sid}/sync", json={})

    assert response.status_code == 409 and response.json()["detail"]["code"] == "sync_running"


def test_sync_takes_no_parameters_the_caller_could_abuse(client: TestClient) -> None:
    sid = _add(client)["id"]

    assert (
        client.post(f"{BASE}/sources/{sid}/sync", json={"url": "https://evil.example"}).status_code
        == 422
    )
    assert client.post(f"{BASE}/sources/{sid}/sync", json={"ref": "other"}).status_code == 422


# ---- delete -------------------------------------------------------------------------------------------------------


def test_deleting_a_source_keeps_every_skill_it_brought(client: TestClient) -> None:
    sid = _add(client)["id"]
    client.post(f"{BASE}/sources/{sid}/sync", json={})

    response = client.delete(f"{BASE}/sources/{sid}")

    assert response.status_code == 200 and response.json()["entries_detached"] == 2
    assert client.get(f"{BASE}/sources").json()["total"] == 0
    kept = client.get(f"{BASE}/catalog").json()
    assert kept["total"] == 2 and all(i["source_id"] is None for i in kept["items"])


def test_an_installed_skill_survives_deleting_its_source(client: TestClient) -> None:
    sid = _add(client)["id"]
    client.post(f"{BASE}/sources/{sid}/sync", json={})
    cid = client.get(f"{BASE}/catalog?q=alpha").json()["items"][0]["catalog_id"]
    client.post(f"{BASE}/catalog/{cid}/scan")
    client.post(f"{BASE}/catalog/{cid}/promote", json={"reason": "ok"})

    client.delete(f"{BASE}/sources/{sid}")

    assert client.get(f"{BASE}/catalog/{cid}").json()["status"] == "installed"


# ---- catalog: filter by source, sort ---------------------------------------------------------------------------


def test_the_catalog_filters_by_source_and_by_no_source(client: TestClient) -> None:
    a = _add(client, repo="o/one")["id"]
    client.post(f"{BASE}/sources/{a}/sync", json={})

    assert client.get(f"{BASE}/catalog?source_id={a}").json()["total"] == 2
    assert client.get(f"{BASE}/catalog?source_id=none").json()["total"] == 0
    assert client.get(f"{BASE}/catalog?source_id=nope").json()["total"] == 0


def test_the_catalog_can_be_sorted(client: TestClient) -> None:
    sid = _add(client)["id"]
    client.post(f"{BASE}/sources/{sid}/sync", json={})

    asc = [i["display_name"] for i in client.get(f"{BASE}/catalog?sort=name").json()["items"]]
    desc = [i["display_name"] for i in client.get(f"{BASE}/catalog?sort=-name").json()["items"]]

    assert asc == ["alpha", "bravo"] and desc == ["bravo", "alpha"]


@pytest.mark.parametrize("sort", ["colour", "name;drop table", "--name", "NAME", "-"])
def test_an_unknown_sort_is_a_422_never_interpolated(client: TestClient, sort: str) -> None:
    assert client.get(f"{BASE}/catalog?sort={sort}").status_code == 422


def test_the_default_sort_is_unchanged(client: TestClient) -> None:
    sid = _add(client)["id"]
    client.post(f"{BASE}/sources/{sid}/sync", json={})

    assert [i["display_name"] for i in client.get(f"{BASE}/catalog").json()["items"]] == [
        "alpha",
        "bravo",
    ]


# ---- audit and logging ----------------------------------------------------------------------------------------------


def test_every_state_change_is_audited_by_who_and_which_source(client: TestClient) -> None:
    sid = _add(client)["id"]
    client.post(f"{BASE}/sources/{sid}/sync", json={})
    client.delete(f"{BASE}/sources/{sid}")

    entries = client.portal.call(client.app.state.audit_logger.get_recent, 50)
    actions = {e["action"] for e in entries}

    assert {"skill_source_add", "skill_source_sync", "skill_source_delete"} <= actions
    assert all("root" in repr(e) for e in entries if e["action"].startswith("skill_source_"))


def test_the_audit_trail_never_contains_repository_content(client: TestClient) -> None:
    client.fetcher.files = {"s/SKILL.md": GOOD.format(name="s", body="SECRET-BODY-TEXT").encode()}  # type: ignore[attr-defined]
    sid = _add(client)["id"]
    client.post(f"{BASE}/sources/{sid}/sync", json={})

    assert "SECRET-BODY-TEXT" not in repr(
        client.portal.call(client.app.state.audit_logger.get_recent, 50)
    )


def test_a_failed_sync_is_audited_as_a_failure(client: TestClient) -> None:
    client.fetcher.error = FetchError("x", "network")  # type: ignore[attr-defined]
    sid = _add(client)["id"]
    client.post(f"{BASE}/sources/{sid}/sync", json={})

    entries = client.portal.call(client.app.state.audit_logger.get_recent, 50)

    assert any(e["action"] == "skill_source_sync" and "failed" in repr(e) for e in entries)


def test_the_routes_log_without_repository_content(client: TestClient) -> None:
    client.fetcher.files = {"s/SKILL.md": GOOD.format(name="s", body="SECRET-BODY-TEXT").encode()}  # type: ignore[attr-defined]
    with capture_logs() as logs:
        sid = _add(client)["id"]
        client.post(f"{BASE}/sources/{sid}/sync", json={})
        client.get(f"{BASE}/sources")

    assert any(e["event"] == "skill_sync_finished" and e["ok"] is True for e in logs)
    assert "SECRET-BODY-TEXT" not in repr(logs)


def test_a_403_on_sync_is_never_followed_by_a_sync_log(tmp_path: Path) -> None:
    with TestClient(_app(tmp_path, "deniedlog.db")) as c:
        c.app.state.skill_sync.fetcher_override(FakeFetcher())
        _register(c, "root", admin=True)
        ordinary = _register(c, "bob")
        with capture_logs() as logs:
            c.post(f"{BASE}/sources/abc/sync", headers=ordinary, json={})

        assert not any(e["event"].startswith("skill_sync_") for e in logs)
