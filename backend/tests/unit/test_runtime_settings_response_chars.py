"""The ``max_response_chars`` runtime setting: repository, effective value, admin API, and a real
end-to-end chat. Deterministic. SQLite in-process, scripted provider, no network.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.runtime import ModelResponse, TokenUsage
from app.runtime.output_limit import (
    DEFAULT_OUTPUT_TOKENS,
    DEFAULT_RESPONSE_CHARS,
    MAX_RESPONSE_CHARS,
    MIN_RESPONSE_CHARS,
)

URL = "/api/admin/runtime-settings"


class _LongReplyProvider:
    """Always answers with one long, complete HTML page (30,000+ characters)."""

    capabilities = None

    def __init__(self) -> None:
        from app.runtime.capabilities import ProviderCapabilities

        # The chat route registers tools, so a real provider must declare native tool support.
        self.capabilities = ProviderCapabilities(native_tools=True, usage=True, stop_reason=True)
        rows = "".join(f"<tr><td>row {i}</td></tr>" for i in range(1500))
        self.page = f"<!DOCTYPE html><html><body><table>{rows}</table></body></html>"

    async def complete(self, messages, tools=(), *, max_tokens: int = 4096, **_):
        return ModelResponse(self.page, usage=TokenUsage(10, 50), provider_stop_reason="end_turn")


def _admin_app(tmp_path, provider=None) -> TestClient:
    kwargs = {}
    if provider is not None:
        kwargs["model_provider_factory"] = lambda _s: provider
    app = create_app(
        settings=Settings(
            llm_provider="mock",
            debug=True,
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'rs.db'}",
        ),
        **kwargs,
    )
    return TestClient(app)


@pytest.fixture
def admin(tmp_path):
    with _admin_app(tmp_path) as c:
        r = c.post(
            "/api/auth/register",
            json={"username": "admin", "password": "secret123", "email": "admin@example.com"},
        )
        c.portal.call(c.app.state.auth.store.promote_sole_admin, "admin@example.com")
        c.headers.update({"Authorization": f"Bearer {r.json()['access_token']}"})
        yield c


@pytest.fixture
async def store(tmp_path):
    from app.services.db_store import DatabaseStore

    db = DatabaseStore(f"sqlite+aiosqlite:///{tmp_path / 'repo.db'}")
    await db.initialize()
    yield db
    await db.close()


# ---- repository ------------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_repository_stores_the_two_settings_independently(store) -> None:
    from app.services.runtime_settings import RuntimeSettingsRepository

    repo = RuntimeSettingsRepository(store.session_factory)
    assert await repo.get_max_response_chars() is None

    await repo.set_max_response_chars(80_000, updated_by="u1")
    await repo.set_max_output_tokens(9000, updated_by="u2")

    assert await repo.get_max_response_chars() == 80_000
    assert await repo.get_max_output_tokens() == 9000

    changed = await repo.set_max_response_chars(90_000, updated_by="u3")
    assert changed["old"] == 80_000 and changed["new"] == 90_000
    assert await repo.get_max_output_tokens() == 9000, (
        "changing one setting must not touch the other"
    )


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad", [0, -5, MIN_RESPONSE_CHARS - 1, MAX_RESPONSE_CHARS + 1, True, 20_000.5, "20000"]
)
async def test_repository_refuses_invalid_response_cap(store, bad: object) -> None:
    from app.services.runtime_settings import RuntimeSettingsRepository

    repo = RuntimeSettingsRepository(store.session_factory)
    with pytest.raises(ValueError, match="max_response_chars"):
        await repo.set_max_response_chars(bad, updated_by="u")  # type: ignore[arg-type]
    assert await repo.get_max_response_chars() is None


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [MIN_RESPONSE_CHARS - 1, MAX_RESPONSE_CHARS + 1])
async def test_database_constraint_guards_the_response_cap(store, bad: int) -> None:
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        async with store.session_factory() as session:
            await session.execute(
                text(
                    "INSERT INTO runtime_settings (key, int_value, updated_by, updated_at) "
                    f"VALUES ('max_response_chars', {bad}, 'x', CURRENT_TIMESTAMP)"
                )
            )
            await session.commit()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_each_key_is_checked_against_its_own_range(store) -> None:
    """25,000 is a legal response cap but would be a legal token cap too; 500 is neither a legal
    response cap nor... a legal token cap. The point: ranges must not leak between keys."""
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    async def insert(key: str, value: int) -> None:
        async with store.session_factory() as session:
            await session.execute(
                text(
                    "INSERT INTO runtime_settings (key, int_value, updated_by, updated_at) "
                    f"VALUES ('{key}', {value}, 'x', CURRENT_TIMESTAMP)"
                )
            )
            await session.commit()

    await insert("max_response_chars", 500_000)  # fine as characters
    with pytest.raises(IntegrityError):
        await insert("max_output_tokens", 500_000)  # far above the token ceiling


# ---- effective value -------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_effective_response_limit_prefers_the_database(store) -> None:
    from app.services.runtime_settings import RuntimeSettingsRepository, effective_response_limit

    repo = RuntimeSettingsRepository(store.session_factory)
    assert await effective_response_limit(repo) == DEFAULT_RESPONSE_CHARS
    await repo.set_max_response_chars(70_000, updated_by="admin")
    assert await effective_response_limit(repo) == 70_000


@pytest.mark.unit
@pytest.mark.asyncio
async def test_effective_response_limit_survives_a_broken_or_corrupt_read() -> None:
    from app.services.runtime_settings import effective_response_limit

    class Broken:
        async def get_max_response_chars(self) -> int | None:
            raise RuntimeError("db down")

    class Corrupt:
        async def get_max_response_chars(self) -> int | None:
            return 10**12

    assert await effective_response_limit(Broken()) == DEFAULT_RESPONSE_CHARS
    assert await effective_response_limit(Corrupt()) == DEFAULT_RESPONSE_CHARS


# ---- admin API -------------------------------------------------------------------------------


@pytest.mark.unit
def test_get_reports_both_settings_and_keeps_the_original_fields(admin: TestClient) -> None:
    body = admin.get(URL).json()

    assert body["max_output_tokens"] == DEFAULT_OUTPUT_TOKENS  # unchanged, backward compatible
    assert body["source"] == "default"
    chars = body["max_response_chars"]
    assert chars["value"] == DEFAULT_RESPONSE_CHARS
    assert chars["source"] == "default"
    assert chars["default"] == DEFAULT_RESPONSE_CHARS
    assert chars["bounds"] == {"min": MIN_RESPONSE_CHARS, "max": MAX_RESPONSE_CHARS}


@pytest.mark.unit
def test_put_only_the_response_cap_leaves_the_token_cap_alone(admin: TestClient) -> None:
    put = admin.put(URL, json={"max_response_chars": 60_000})

    assert put.status_code == 200
    body = admin.get(URL).json()
    assert body["max_response_chars"]["value"] == 60_000
    assert body["max_response_chars"]["source"] == "database"
    assert body["max_response_chars"]["updated_by"] == "admin"
    assert body["source"] == "default", "the token cap was not part of this change"


@pytest.mark.unit
def test_put_only_the_token_cap_still_works_as_before(admin: TestClient) -> None:
    assert admin.put(URL, json={"max_output_tokens": 8000}).status_code == 200

    body = admin.get(URL).json()
    assert body["max_output_tokens"] == 8000
    assert body["max_response_chars"]["source"] == "default"


@pytest.mark.unit
def test_put_both_in_one_request(admin: TestClient) -> None:
    put = admin.put(URL, json={"max_output_tokens": 12_000, "max_response_chars": 90_000})

    assert put.status_code == 200
    body = admin.get(URL).json()
    assert body["max_output_tokens"] == 12_000
    assert body["max_response_chars"]["value"] == 90_000


@pytest.mark.unit
def test_put_with_no_known_field_is_rejected(admin: TestClient) -> None:
    assert admin.put(URL, json={}).status_code == 422


@pytest.mark.unit
@pytest.mark.parametrize("bad", [0, 999, MAX_RESPONSE_CHARS + 1, -1, "lots", None, 20_000.5])
def test_put_rejects_invalid_response_values_and_stores_nothing(
    admin: TestClient, bad: object
) -> None:
    assert admin.put(URL, json={"max_response_chars": bad}).status_code == 422
    assert admin.get(URL).json()["max_response_chars"]["source"] == "default"


@pytest.mark.unit
def test_an_invalid_field_blocks_the_whole_request(admin: TestClient) -> None:
    """All-or-nothing: a good token cap must not be saved next to a bad response cap."""
    response = admin.put(URL, json={"max_output_tokens": 8000, "max_response_chars": 5})

    assert response.status_code == 422
    assert admin.get(URL).json()["source"] == "default"


@pytest.mark.unit
def test_put_rejects_an_explicit_null_for_either_field(admin: TestClient) -> None:
    assert (
        admin.put(URL, json={"max_output_tokens": None, "max_response_chars": 20_000}).status_code
        == 422
    )


@pytest.mark.unit
def test_put_rejects_unknown_fields(admin: TestClient) -> None:
    assert admin.put(URL, json={"max_response_chars": 20_000, "extra": 1}).status_code == 422


@pytest.mark.unit
def test_each_changed_field_is_audited_with_old_and_new_value(admin: TestClient) -> None:
    admin.put(URL, json={"max_response_chars": 30_000})
    admin.put(URL, json={"max_response_chars": 40_000, "max_output_tokens": 6000})

    text = str(admin.get("/api/admin/audit?limit=50").json())
    assert "max_response_chars" in text
    assert "30000" in text and "40000" in text
    assert "6000" in text


@pytest.mark.unit
def test_non_admin_cannot_change_the_response_cap(tmp_path) -> None:
    with _admin_app(tmp_path) as c:
        c.post(
            "/api/auth/register",
            json={"username": "root", "password": "secret123", "email": "root@example.com"},
        )
        c.portal.call(c.app.state.auth.store.promote_sole_admin, "root@example.com")
        r = c.post(
            "/api/auth/register",
            json={"username": "bob", "password": "secret123", "email": "bob@example.com"},
        )
        c.headers.update({"Authorization": f"Bearer {r.json()['access_token']}"})

        assert c.put(URL, json={"max_response_chars": 90_000}).status_code in {401, 403}


# ---- end to end: the reported artifact case, through the real chat route --------------------


@pytest.mark.unit
def test_a_long_page_is_cut_by_default_and_whole_after_the_admin_raises_the_cap(tmp_path) -> None:
    provider = _LongReplyProvider()
    with _admin_app(tmp_path, provider) as c:
        r = c.post(
            "/api/auth/register",
            json={"username": "admin", "password": "secret123", "email": "admin@example.com"},
        )
        c.portal.call(c.app.state.auth.store.promote_sole_admin, "admin@example.com")
        c.headers.update({"Authorization": f"Bearer {r.json()['access_token']}"})
        assert len(provider.page) > 20_000

        before = c.post("/api/chat", json={"message": "make me a table"}).json()
        assert len(before["response"]) == DEFAULT_RESPONSE_CHARS
        assert "</html>" not in before["response"]

        assert c.put(URL, json={"max_response_chars": 200_000}).status_code == 200

        after = c.post("/api/chat", json={"message": "make me a table again"}).json()
        assert after["response"] == provider.page
        assert after["response"].endswith("</html>")
