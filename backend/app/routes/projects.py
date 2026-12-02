# ruff: noqa: B008
"""Projects API: list and create the owner's projects."""

from __future__ import annotations

from typing import Any, cast

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, ConfigDict, field_validator

from app.security.auth import get_current_user
from app.security.dependencies import enforce_rate_limit
from app.services.projects import ProjectInfo, ProjectRepository, validate_project_id

router = APIRouter(prefix="/api/projects", tags=["projects"])


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ProjectCreate(_Strict):
    project_id: str

    @field_validator("project_id", mode="after")
    @classmethod
    def _valid(cls, value: str) -> str:
        return validate_project_id(value)


def _repo(request: Request) -> ProjectRepository:
    return cast(ProjectRepository, request.app.state.project_repository)


def _view(info: ProjectInfo) -> dict[str, Any]:
    return {
        "project_id": info.project_id,
        "is_default": info.is_default,
        "enabled_skills": info.enabled_skills,
        "created_at": info.created_at.isoformat() if info.created_at else None,
    }


@router.get("")
async def list_projects(
    request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    """The owner's projects: ``default`` first, then the rest by name."""
    await enforce_rate_limit(request, user, "projects_read")
    items = await _repo(request).list(owner_id=user["user_id"])
    return {"items": [_view(item) for item in items]}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_project(
    body: ProjectCreate,
    request: Request,
    response: Response,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Create a project. Creating one that already exists is not an error (``created: false``)."""
    await enforce_rate_limit(request, user, "projects_write")
    info, created = await _repo(request).create(
        owner_id=user["user_id"], project_id=body.project_id
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    else:
        await request.app.state.audit_logger.log(
            agent_id=str(user.get("username") or user["user_id"]),
            action="project.create",
            resource=info.project_id,
            parameters={},
            result="success",
            security_level="info",
        )
    return {**_view(info), "created": created}
