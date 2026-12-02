"""The ``skill_ids`` field of a chat request, validated once for both chat routes."""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import AfterValidator, Field

MAX_FORCED_SKILLS = 10
_CAPABILITY_ID = re.compile(r"^(cogentrex|owner)\.[a-z0-9][a-z0-9._-]{0,127}$")


def _valid(ids: list[str]) -> list[str]:
    for item in ids:
        if not _CAPABILITY_ID.fullmatch(item):
            raise ValueError("skill_ids must be capability ids like 'cogentrex.code-review'")
    # drop duplicates, keep the caller's order
    return list(dict.fromkeys(ids))


SkillIds = Annotated[
    list[str],
    Field(default_factory=list, max_length=MAX_FORCED_SKILLS),
    AfterValidator(_valid),
]
