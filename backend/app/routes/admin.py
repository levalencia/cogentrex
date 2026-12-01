"""Admin API routes for observability dashboard.

GET /api/admin/health      — Detailed health with service status
GET /api/admin/audit       — Recent audit entries
GET /api/admin/audit/stats — Audit action counts
GET /api/admin/metrics     — System metrics (circuit breaker, rate limiter, agents)
"""

from __future__ import annotations

import time
from typing import Any

import structlog
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.runtime.output_limit import (
    DEFAULT_OUTPUT_TOKENS,
    DEFAULT_RESPONSE_CHARS,
    MAX_OUTPUT_TOKENS,
    MAX_RESPONSE_CHARS,
    MIN_OUTPUT_TOKENS,
    MIN_RESPONSE_CHARS,
)
from app.security.auth import require_admin

logger = structlog.get_logger()

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])

_start_time = time.time()


@router.get("/health")
async def detailed_health(request: Request) -> dict:
    """Detailed health check with service status."""
    uptime = time.time() - _start_time
    worker = getattr(request.app.state, "job_worker_task", None)
    worker_status = "up" if worker is not None and not worker.done() else "down"
    return {
        "status": "healthy" if worker_status == "up" else "degraded",
        "llm_model": request.app.state.settings.llm_model,
        "llm_provider": request.app.state.settings.llm_provider,
        "uptime_seconds": round(uptime, 2),
        "services": {
            "api": "up",
            "audit_logger": "up",
            "background_job_worker": worker_status,
            "circuit_breakers": 1,
        },
    }


@router.get("/audit")
async def get_audit_log(request: Request, limit: int = 50) -> dict:
    """Get recent audit entries."""
    entries = await request.app.state.audit_logger.get_recent(limit=limit)
    return {
        "entries": entries,
        "count": len(entries),
        "limit": limit,
    }


@router.get("/audit/stats")
async def get_audit_stats(request: Request) -> dict:
    """Get audit action counts."""
    counts = await request.app.state.audit_logger.count_by_action()
    return {
        "action_counts": counts,
        "total": sum(counts.values()),
    }


@router.get("/audit/search")
async def search_audit(
    request: Request,
    correlation_id: str | None = None,
    agent_id: str | None = None,
    action: str | None = None,
    security_level: str | None = None,
) -> dict:
    """Search audit entries by filters."""
    entries = await request.app.state.audit_logger.search(
        correlation_id=correlation_id,
        agent_id=agent_id,
        action=action,
        security_level=security_level,
    )
    return {"entries": entries, "count": len(entries)}


@router.get("/metrics")
async def get_metrics(request: Request) -> dict:
    """System metrics for monitoring dashboard."""
    breaker = request.app.state.provider_breaker
    cb_stats = {breaker.name: breaker.get_stats()}

    return {
        "uptime_seconds": round(time.time() - _start_time, 2),
        "circuit_breakers": cb_stats,
        "circuit_breaker_count": 1,
    }


@router.get("/circuit-breakers")
async def get_circuit_breakers(request: Request) -> dict:
    """Get all circuit breaker states."""
    breaker = request.app.state.provider_breaker
    return {breaker.name: breaker.get_stats()}


@router.post(
    "/circuit-breakers/{name}/reset", status_code=200, dependencies=[Depends(require_admin)]
)
async def reset_circuit_breaker(name: str, request: Request) -> dict:
    """Manually reset a circuit breaker."""
    breaker = request.app.state.provider_breaker
    if name != breaker.name:
        return {"error": f"Circuit breaker '{name}' not found"}

    breaker.reset()
    logger.info("circuit_breaker_manual_reset", name=name)
    return {"status": "reset", "name": name}


# --- Durable runtime settings ---


class RuntimeSettingsUpdate(BaseModel):
    """Any subset of the known settings. Unknown fields and explicit nulls are rejected, and every
    value is validated against its shared bounds before anything is stored."""

    model_config = ConfigDict(extra="forbid", strict=True)

    max_output_tokens: int | None = Field(default=None, ge=MIN_OUTPUT_TOKENS, le=MAX_OUTPUT_TOKENS)
    max_response_chars: int | None = Field(
        default=None, ge=MIN_RESPONSE_CHARS, le=MAX_RESPONSE_CHARS
    )

    @model_validator(mode="after")
    def _at_least_one_and_no_explicit_null(self) -> RuntimeSettingsUpdate:
        sent = self.model_fields_set
        if not sent:
            raise ValueError("send at least one setting")
        for name in sent:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


def _view_of(row: Any, default: int, low: int, high: int) -> dict:
    stored = row.int_value if row is not None else None
    return {
        "value": stored if stored is not None else default,
        "source": "database" if stored is not None else "default",
        "default": default,
        "bounds": {"min": low, "max": high},
        "updated_by": row.updated_by if row is not None else None,
        "updated_at": row.updated_at.isoformat() if row is not None else None,
    }


async def _runtime_settings_view(request: Request) -> dict:
    repo = request.app.state.runtime_settings
    tokens = _view_of(
        await repo.get_row(), DEFAULT_OUTPUT_TOKENS, MIN_OUTPUT_TOKENS, MAX_OUTPUT_TOKENS
    )
    chars = _view_of(
        await repo.get_response_row(),
        DEFAULT_RESPONSE_CHARS,
        MIN_RESPONSE_CHARS,
        MAX_RESPONSE_CHARS,
    )
    return {
        # The original flat shape for max_output_tokens is kept, so existing clients keep working.
        "max_output_tokens": tokens["value"],
        "source": tokens["source"],
        "default": tokens["default"],
        "bounds": tokens["bounds"],
        "updated_by": tokens["updated_by"],
        "updated_at": tokens["updated_at"],
        "max_response_chars": chars,
    }


@router.get("/runtime-settings")
async def get_runtime_settings(request: Request) -> dict:
    """Current runtime limits and where each value comes from."""
    return await _runtime_settings_view(request)


@router.put("/runtime-settings")
async def update_runtime_settings(
    body: RuntimeSettingsUpdate,
    request: Request,
    admin: dict = Depends(require_admin),  # noqa: B008
) -> dict:
    """Persist one or both runtime limits. Takes effect on the next chat request.

    All values are validated before the first write, so a bad field never leaves a good one
    half-applied.
    """
    admin_id = str(admin.get("username") or admin.get("user_id") or "admin")
    repo = request.app.state.runtime_settings
    audit = request.app.state.audit_logger
    changes: list[tuple[str, dict]] = []
    if body.max_output_tokens is not None:
        changes.append(
            (
                "max_output_tokens",
                await repo.set_max_output_tokens(body.max_output_tokens, updated_by=admin_id),
            )
        )
    if body.max_response_chars is not None:
        changes.append(
            (
                "max_response_chars",
                await repo.set_max_response_chars(body.max_response_chars, updated_by=admin_id),
            )
        )
    for name, change in changes:
        await audit.log(
            agent_id=admin_id,
            action="runtime_settings.update",
            resource=name,
            parameters={"old": change["old"], "new": change["new"]},
            result="success",
            security_level="info",
        )
        logger.info(
            "runtime_settings_updated", key=name, old=change["old"], new=change["new"], by=admin_id
        )
    return await _runtime_settings_view(request)


# --- Settings ---

_settings: dict = {
    "skills_top_k": 3,
}


class SettingsUpdate(BaseModel):
    skills_top_k: int = Field(default=3, ge=1, le=10)


@router.get("/settings")
async def get_settings() -> dict:
    """Get admin settings."""
    return {"settings": _settings}


@router.put("/settings", dependencies=[Depends(require_admin)])
async def update_settings(body: SettingsUpdate) -> dict:
    """Update admin settings (e.g., skills_top_k)."""
    _settings["skills_top_k"] = body.skills_top_k
    logger.info("settings_updated", skills_top_k=body.skills_top_k)
    return {"settings": _settings, "updated": True}


def get_skills_top_k() -> int:
    """Get current skills_top_k setting."""
    return _settings.get("skills_top_k", 3)
