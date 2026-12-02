"""Durable project registry: list and create the projects an owner works in.

A project has always been a free string. A ``project_workspaces`` row appeared lazily the first
time a skill or instruction was bound to it, so there was no way to see, pick or create one. This
repository reads and writes those same rows; no new table is needed.

``default`` always exists and is never stored: it is the implicit project every request falls back
to, so it is listed first with no row behind it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.db_store import (
    ProjectSkillBindingRow,
    ProjectSkillPinRow,
    ProjectWorkspaceRow,
)

DEFAULT_PROJECT_ID: Final = "default"
# The strictest of the patterns already in use: the chat request allows `A-Za-z0-9._-` (<=100) and
# the skills routes require an alphanumeric first character. A name that passes this passes both.
PROJECT_ID_PATTERN: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


def validate_project_id(value: object) -> str:
    """Return the trimmed name or raise ``ValueError``."""
    if not isinstance(value, str):
        raise ValueError("project_id must be a string")
    name = value.strip()
    if not PROJECT_ID_PATTERN.fullmatch(name):
        raise ValueError(
            "project_id must start with a letter or digit and use only letters, digits, "
            "'.', '_' or '-' (at most 100 characters)"
        )
    return name


@dataclass(frozen=True, slots=True)
class ProjectInfo:
    project_id: str
    is_default: bool
    enabled_skills: int
    created_at: datetime | None


class ProjectRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def _enabled_counts(self, session: AsyncSession, owner_id: str) -> dict[str, int]:
        counts: dict[str, int] = {}
        for model in (ProjectSkillBindingRow, ProjectSkillPinRow):
            rows = await session.execute(
                select(model.project_id, func.count())
                .where(model.owner_id == owner_id, model.enabled.is_(True))
                .group_by(model.project_id)
            )
            for project_id, count in rows.all():
                counts[project_id] = counts.get(project_id, 0) + int(count)
        return counts

    async def list(self, *, owner_id: str) -> list[ProjectInfo]:
        """``default`` first, then every other project the owner has, by name."""
        async with self._sessions() as session:
            rows = (
                await session.execute(
                    select(ProjectWorkspaceRow.project_id, ProjectWorkspaceRow.created_at).where(
                        ProjectWorkspaceRow.owner_id == owner_id
                    )
                )
            ).all()
            counts = await self._enabled_counts(session, owner_id)
        created = {project_id: created_at for project_id, created_at in rows}
        others = sorted(project_id for project_id in created if project_id != DEFAULT_PROJECT_ID)
        default_row = created.get(DEFAULT_PROJECT_ID)
        result = [
            ProjectInfo(DEFAULT_PROJECT_ID, True, counts.get(DEFAULT_PROJECT_ID, 0), default_row)
        ]
        result.extend(
            ProjectInfo(project_id, False, counts.get(project_id, 0), created[project_id])
            for project_id in others
        )
        return result

    async def create(self, *, owner_id: str, project_id: str) -> tuple[ProjectInfo, bool]:
        """Create the project if it does not exist. Returns ``(info, created)``; idempotent."""
        name = validate_project_id(project_id)
        if name == DEFAULT_PROJECT_ID:
            return ProjectInfo(DEFAULT_PROJECT_ID, True, 0, None), False
        now = datetime.now(tz=UTC)
        created = False
        try:
            async with self._sessions() as session, session.begin():
                if await session.get(ProjectWorkspaceRow, (owner_id, name)) is None:
                    session.add(
                        ProjectWorkspaceRow(
                            owner_id=owner_id, project_id=name, created_at=now, updated_at=now
                        )
                    )
                    created = True
        except IntegrityError:
            # A concurrent request created it first: the outcome is the same project.
            created = False
        async with self._sessions() as session:
            counts = await self._enabled_counts(session, owner_id)
            row = await session.get(ProjectWorkspaceRow, (owner_id, name))
        return (
            ProjectInfo(name, False, counts.get(name, 0), row.created_at if row else now),
            created,
        )
