"""Skill playground core: run one prompt with and without a skill, on the same model.

Tests: ``tests/unit/skills_mgmt/test_trial_api.py``. Deliberately small and honest about scope:
one model turn, no tools, no reference files. It shows what a skill's INSTRUCTIONS do to an
answer. It does not prove the skill works inside the full agent loop. Nothing here writes to the
database or to a project.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from app.runtime.models import Message, Role
from app.skills._log import logger

SCOPE = "single_turn_no_tools_no_references"
MAX_PROMPT_CHARS = 4000
MAX_OUTPUT_TOKENS = 1024
BASE_SYSTEM = "You are a helpful assistant. Answer the user's request."
_SKILL_HEADER = (
    "\n\nYou have been given the following skill. Follow its instructions where they apply.\n\n"
)


@dataclass(frozen=True, slots=True)
class TrialSide:
    output: str
    input_tokens: int
    output_tokens: int
    elapsed_ms: int


@dataclass(frozen=True, slots=True)
class TrialResult:
    with_skill: TrialSide
    without_skill: TrialSide


class TrialModelError(RuntimeError):
    """The model could not answer. Never carries the provider's message (it may hold secrets)."""


def build_messages(prompt: str, instructions: str | None) -> list[Message]:
    system = BASE_SYSTEM if instructions is None else BASE_SYSTEM + _SKILL_HEADER + instructions
    return [Message(Role.SYSTEM, system), Message(Role.USER, prompt)]


async def _ask(provider: Any, prompt: str, instructions: str | None) -> TrialSide:
    started = time.perf_counter()
    try:
        response = await provider.complete(
            build_messages(prompt, instructions), max_tokens=MAX_OUTPUT_TOKENS
        )
    except Exception as exc:
        logger.warning("skill_trial_model_error", error_type=type(exc).__name__)
        raise TrialModelError("the model did not answer") from None
    elapsed = int((time.perf_counter() - started) * 1000)
    usage = response.usage
    return TrialSide(response.content or "", usage.input_tokens, usage.output_tokens, elapsed)


async def run_trial(provider: Any, *, prompt: str, instructions: str) -> TrialResult:
    """Same prompt, same model: with the skill first, then without it."""
    with_skill = await _ask(provider, prompt, instructions)
    without_skill = await _ask(provider, prompt, None)
    return TrialResult(with_skill, without_skill)
