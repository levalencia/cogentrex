"""Durable runtime settings: repository, bounds, audit, and the admin API.

Deterministic. SQLite in-process, no network.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def admin_client() -> TestClient:
    app = create_app(settings=Settings(llm_provider="mock", debug=True))
    with TestClient(app) as c:
        response = c.post(
            "/api/auth/register",
            json={"username": "admin", "password": "secret123", "email": "admin@example.com"},
        )
        c.portal.call(c.app.state.auth.store.promote_sole_admin, "admin@example.com")
        c.headers.update({"Authorization": f"Bearer {response.json()['access_token']}"})
        yield c


@pytest.fixture
def user_client() -> TestClient:
    app = create_app(settings=Settings(llm_provider="mock", debug=True))
    with TestClient(app) as c:
        # first user becomes nothing special: register admin first, then a normal user
        c.post(
            "/api/auth/register",
            json={"username": "root", "password": "secret123", "email": "root@example.com"},
        )
        c.portal.call(c.app.state.auth.store.promote_sole_admin, "root@example.com")
        response = c.post(
            "/api/auth/register",
            json={"username": "bob", "password": "secret123", "email": "bob@example.com"},
        )
        c.headers.update({"Authorization": f"Bearer {response.json()['access_token']}"})
        yield c


URL = "/api/admin/runtime-settings"


@pytest.fixture
async def store(tmp_path):
    from app.services.db_store import DatabaseStore

    db = DatabaseStore(f"sqlite+aiosqlite:///{tmp_path / 'settings.db'}")
    await db.initialize()
    yield db
    await db.close()


# --- API ---------------------------------------------------------------------------------


@pytest.mark.unit
def test_get_returns_code_default_when_nothing_stored(admin_client: TestClient) -> None:
    body = admin_client.get(URL).json()
    assert body["max_output_tokens"] == 4096
    assert body["source"] == "default"
    assert body["bounds"] == {"min": 256, "max": 128000}


@pytest.mark.unit
def test_put_persists_and_get_reflects_it(admin_client: TestClient) -> None:
    put = admin_client.put(URL, json={"max_output_tokens": 8000})
    assert put.status_code == 200
    assert put.json()["max_output_tokens"] == 8000

    body = admin_client.get(URL).json()
    assert body["max_output_tokens"] == 8000
    assert body["source"] == "database"
    assert body["updated_by"] == "admin"
    assert body["updated_at"]


@pytest.mark.unit
@pytest.mark.parametrize("bad", [0, 100, 255, 128001, -1, "lots", None, 4096.5])
def test_put_rejects_invalid_values(admin_client: TestClient, bad: object) -> None:
    response = admin_client.put(URL, json={"max_output_tokens": bad})
    assert response.status_code == 422
    assert admin_client.get(URL).json()["source"] == "default"  # nothing was stored


@pytest.mark.unit
def test_put_rejects_unknown_fields(admin_client: TestClient) -> None:
    response = admin_client.put(URL, json={"max_output_tokens": 4096, "extra": 1})
    assert response.status_code == 422


@pytest.mark.unit
def test_boundary_values_are_accepted(admin_client: TestClient) -> None:
    for value in (256, 32000, 128000):
        assert admin_client.put(URL, json={"max_output_tokens": value}).status_code == 200


@pytest.mark.unit
def test_non_admin_cannot_read_or_write(user_client: TestClient) -> None:
    assert user_client.get(URL).status_code in {401, 403}
    assert user_client.put(URL, json={"max_output_tokens": 8000}).status_code in {401, 403}


@pytest.mark.unit
def test_unauthenticated_is_rejected() -> None:
    app = create_app(settings=Settings(llm_provider="mock", debug=True))
    with TestClient(app) as c:
        assert c.get(URL).status_code in {401, 403}
        assert c.put(URL, json={"max_output_tokens": 8000}).status_code in {401, 403}


@pytest.mark.unit
def test_change_is_audited_with_old_and_new_value(admin_client: TestClient) -> None:
    admin_client.put(URL, json={"max_output_tokens": 6000})
    admin_client.put(URL, json={"max_output_tokens": 7000})

    entries = admin_client.get("/api/admin/audit?limit=50").json()
    text = str(entries)
    assert "runtime_settings.update" in text
    assert "6000" in text and "7000" in text


# --- repository --------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_repository_roundtrip_and_overwrite(store) -> None:
    from app.services.runtime_settings import RuntimeSettingsRepository

    repo = RuntimeSettingsRepository(store.session_factory)
    assert await repo.get_max_output_tokens() is None
    await repo.set_max_output_tokens(5000, updated_by="u1")
    assert await repo.get_max_output_tokens() == 5000
    changed = await repo.set_max_output_tokens(6000, updated_by="u2")
    assert await repo.get_max_output_tokens() == 6000
    assert changed["old"] == 5000 and changed["new"] == 6000 and changed["updated_by"] == "u2"


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [0, 255, 128001, -10, True, 4096.5])
async def test_repository_refuses_invalid_values(store, bad: object) -> None:
    from app.services.runtime_settings import RuntimeSettingsRepository

    repo = RuntimeSettingsRepository(store.session_factory)
    with pytest.raises(ValueError, match="max_output_tokens"):
        await repo.set_max_output_tokens(bad, updated_by="u1")  # type: ignore[arg-type]
    assert await repo.get_max_output_tokens() is None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_database_check_constraint_blocks_direct_bad_writes(store) -> None:
    """Even a caller that bypasses the repository cannot store an out-of-range value."""
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        async with store.session_factory() as session:
            await session.execute(
                text(
                    "INSERT INTO runtime_settings (key, int_value, updated_by, updated_at) "
                    "VALUES ('max_output_tokens', 99999999, 'x', CURRENT_TIMESTAMP)"
                )
            )
            await session.commit()


# --- the runtime actually uses the stored value ------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_effective_limit_prefers_database_over_config_default(store) -> None:
    from app.services.runtime_settings import RuntimeSettingsRepository, effective_output_limit

    settings = Settings(llm_provider="mock", debug=True)
    repo = RuntimeSettingsRepository(store.session_factory)
    assert await effective_output_limit(repo, settings) == 4096
    await repo.set_max_output_tokens(9000, updated_by="admin")
    assert await effective_output_limit(repo, settings) == 9000


@pytest.mark.unit
@pytest.mark.asyncio
async def test_effective_limit_survives_a_broken_database_read() -> None:
    """A failing settings read must degrade to the safe default, never fail the chat request."""
    from app.services.runtime_settings import effective_output_limit

    class Broken:
        async def get_max_output_tokens(self) -> int | None:
            raise RuntimeError("db down")

    assert await effective_output_limit(Broken(), Settings(llm_provider="mock")) == 4096


@pytest.mark.unit
@pytest.mark.asyncio
async def test_effective_limit_ignores_a_corrupt_stored_value() -> None:
    """If something bypassed validation and stored garbage, fall back rather than use it."""
    from app.services.runtime_settings import effective_output_limit

    class Corrupt:
        async def get_max_output_tokens(self) -> int | None:
            return 10**9

    assert await effective_output_limit(Corrupt(), Settings(llm_provider="mock")) == 4096
