"""Durable, admin-editable runtime settings.

Two settings today, each an integer in the ``runtime_settings`` table so it survives restarts and is
shared by every backend instance:

* ``max_output_tokens``: the per-call output cap sent to the model provider;
* ``max_response_chars``: the final-answer character cap enforced by the compliance step.

If a row is absent the code default applies, so behaviour is unchanged until an administrator acts.
Bounds are enforced three times on purpose: by the API model, by this repository, and by a
database CHECK constraint, so no caller can store a value outside its range.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Protocol

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.runtime.output_limit import (
    DEFAULT_OUTPUT_TOKENS,
    DEFAULT_RESPONSE_CHARS,
    MAX_OUTPUT_TOKENS,
    MAX_RESPONSE_CHARS,
    MIN_OUTPUT_TOKENS,
    MIN_RESPONSE_CHARS,
)
from app.services.db_store import RuntimeSettingRow

logger = structlog.get_logger()

SETTING_KEY_OUTPUT_TOKENS = "max_output_tokens"
SETTING_KEY_RESPONSE_CHARS = "max_response_chars"


def _validated(name: str, value: object, low: int, high: int) -> int:
    """Return ``value`` as an int in ``[low, high]`` or raise ``ValueError``.

    Booleans and floats are rejected: ``True`` is an ``int`` in Python and must not become 1.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


def validate_output_tokens(value: object) -> int:
    return _validated("max_output_tokens", value, MIN_OUTPUT_TOKENS, MAX_OUTPUT_TOKENS)


def validate_response_chars(value: object) -> int:
    return _validated("max_response_chars", value, MIN_RESPONSE_CHARS, MAX_RESPONSE_CHARS)


class OutputLimitReader(Protocol):
    async def get_max_output_tokens(self) -> int | None: ...


class ResponseLimitReader(Protocol):
    async def get_max_response_chars(self) -> int | None: ...


class RuntimeSettingsRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def _get_row(self, key: str) -> RuntimeSettingRow | None:
        async with self._sessions() as session:
            return await session.get(RuntimeSettingRow, key)

    async def _set(self, key: str, value: int, updated_by: str) -> dict[str, Any]:
        now = datetime.now(UTC)
        async with self._sessions() as session:
            row = await session.get(RuntimeSettingRow, key)
            old = None if row is None else row.int_value
            if row is None:
                session.add(
                    RuntimeSettingRow(
                        key=key, int_value=value, updated_by=updated_by, updated_at=now
                    )
                )
            else:
                row.int_value = value
                row.updated_by = updated_by
                row.updated_at = now
            await session.commit()
        return {"old": old, "new": value, "updated_by": updated_by, "updated_at": now}

    # -- max_output_tokens (kept: the original API) ------------------------------------------

    async def get_row(self) -> RuntimeSettingRow | None:
        return await self._get_row(SETTING_KEY_OUTPUT_TOKENS)

    async def get_max_output_tokens(self) -> int | None:
        row = await self.get_row()
        return None if row is None else row.int_value

    async def set_max_output_tokens(self, value: int, *, updated_by: str) -> dict[str, Any]:
        """Store the limit and return ``{old, new, updated_by, updated_at}``."""
        return await self._set(SETTING_KEY_OUTPUT_TOKENS, validate_output_tokens(value), updated_by)

    # -- max_response_chars ---------------------------------------------------------------------

    async def get_response_row(self) -> RuntimeSettingRow | None:
        return await self._get_row(SETTING_KEY_RESPONSE_CHARS)

    async def get_max_response_chars(self) -> int | None:
        row = await self.get_response_row()
        return None if row is None else row.int_value

    async def set_max_response_chars(self, value: int, *, updated_by: str) -> dict[str, Any]:
        """Store the cap and return ``{old, new, updated_by, updated_at}``."""
        return await self._set(
            SETTING_KEY_RESPONSE_CHARS, validate_response_chars(value), updated_by
        )


async def effective_output_limit(reader: OutputLimitReader, settings: Any) -> int:
    """The per-call output cap to use right now.

    Order: the database value, then the code default. A failing or out-of-range read degrades to the
    default and is logged; it must never fail a chat request.
    """
    del settings
    try:
        stored = await reader.get_max_output_tokens()
    except Exception as exc:
        logger.warning(
            "runtime_settings_read_failed", key="max_output_tokens", error_type=type(exc).__name__
        )
        return DEFAULT_OUTPUT_TOKENS
    if stored is None:
        return DEFAULT_OUTPUT_TOKENS
    try:
        return validate_output_tokens(stored)
    except ValueError:
        logger.warning("runtime_settings_value_out_of_range", key="max_output_tokens")
        return DEFAULT_OUTPUT_TOKENS


async def effective_response_limit(reader: ResponseLimitReader) -> int:
    """The final-answer character cap to use right now. Same degrade-to-default rule."""
    try:
        stored = await reader.get_max_response_chars()
    except Exception as exc:
        logger.warning(
            "runtime_settings_read_failed", key="max_response_chars", error_type=type(exc).__name__
        )
        return DEFAULT_RESPONSE_CHARS
    if stored is None:
        return DEFAULT_RESPONSE_CHARS
    try:
        return validate_response_chars(stored)
    except ValueError:
        logger.warning("runtime_settings_value_out_of_range", key="max_response_chars")
        return DEFAULT_RESPONSE_CHARS
