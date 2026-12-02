"""Build a validated skill package from a structured request.

The structured API takes fields, not a hand-written ``SKILL.md``. This module turns those fields
into the canonical file and parses it back with the same strict parser every other skill goes
through, so a skill created here is held to exactly the same rules as one installed from GitHub.

The frontmatter is produced by a YAML serializer, never by string formatting: a newline or a
colon inside a field cannot add or alter a manifest key.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

import yaml

from app.skills.parser import (
    MAX_REFERENCES,
    MAX_SKILL_BYTES,
    ParsedSkill,
    SkillParseError,
    parse_skill_markdown,
)

MAX_REFERENCE_FILE_BYTES = 65_536  # the database check constraint on skill_references
MAX_TOTAL_REFERENCE_BYTES = 512 * 1024


class SkillBuildError(ValueError):
    """The request cannot be turned into a valid skill package."""


@dataclass(frozen=True, slots=True)
class ReferenceFile:
    path: str
    content: str


@dataclass(frozen=True, slots=True)
class BuiltSkill:
    parsed: ParsedSkill
    references: dict[str, str] = field(default_factory=dict)


def build_skill(
    *,
    name: str,
    description: str,
    content: str,
    tags: list[str] | None = None,
    triggers: list[str] | None = None,
    negative_triggers: list[str] | None = None,
    references: list[ReferenceFile] | None = None,
    version: str = "1",
) -> BuiltSkill:
    """Return the parsed skill and its reference contents, or raise ``SkillBuildError``."""
    files = list(references or [])
    if len(files) > MAX_REFERENCES:
        raise SkillBuildError(f"at most {MAX_REFERENCES} reference files are allowed")
    contents: dict[str, str] = {}
    total = 0
    for item in files:
        if item.path in contents:
            raise SkillBuildError(f"duplicate reference path: {item.path}")
        if "\x00" in item.content:
            raise SkillBuildError(f"reference {item.path} looks binary (contains a NUL byte)")
        size = len(item.content.encode("utf-8"))
        if size > MAX_REFERENCE_FILE_BYTES:
            raise SkillBuildError(f"reference {item.path} exceeds {MAX_REFERENCE_FILE_BYTES} bytes")
        total += size
        contents[item.path] = item.content
    if total > MAX_TOTAL_REFERENCE_BYTES:
        raise SkillBuildError(f"reference files exceed {MAX_TOTAL_REFERENCE_BYTES} bytes in total")

    manifest: dict[str, object] = {
        "name": name,
        "description": description,
        "version": version,
        "tags": list(tags or []),
    }
    if triggers:
        manifest["triggers"] = list(triggers)
    if negative_triggers:
        manifest["negative_triggers"] = list(negative_triggers)
    if contents:
        manifest["references"] = sorted(contents)

    frontmatter = yaml.safe_dump(
        manifest, sort_keys=False, allow_unicode=True, default_flow_style=False, width=10_000
    )
    body = content if content.endswith("\n") else content + "\n"
    document = f"---\n{frontmatter}---\n{body}".replace("\r\n", "\n").replace("\r", "\n")
    data = document.encode("utf-8")
    if len(data) > MAX_SKILL_BYTES:
        raise SkillBuildError(f"SKILL.md exceeds {MAX_SKILL_BYTES} bytes")
    try:
        parsed = parse_skill_markdown(data)
    except SkillParseError as exc:
        raise SkillBuildError(str(exc)) from exc
    # The parser is the authority: a field that did not survive the round trip means injection.
    if (
        parsed.name != name
        or parsed.triggers != tuple(triggers or ())
        or parsed.negative_triggers != tuple(negative_triggers or ())
    ):
        raise SkillBuildError("skill fields did not round-trip through the manifest")
    return BuiltSkill(parsed=parsed, references=contents)


def reference_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()
