"""Turn a third-party ``SKILL.md`` into a Cogentrex catalog entry.

Tests: ``tests/unit/skills_mgmt/test_normalize.py``. The contract in one breath: the body is never
changed; the header is translated (standard fields kept as data, unknown fields recorded as inert
metadata and never sent to the model); the produced skill always parses with the strict Cogentrex
parser; provenance is certain and ``unknown`` is a legal value; tags are deterministic; needs are
described, never granted; anything that cannot be imported is skipped WITH A REASON and never
repaired silently.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Any

import yaml

from app.skills._log import logger as _logger
from app.skills.parser import MAX_REFERENCES, MAX_SKILL_BYTES, SkillParseError, parse_skill_markdown

logger = _logger

MAX_REFERENCE_FILE_BYTES = 65_536
MAX_TAGS = 32
MAX_TAG_LENGTH = 64
MAX_EXTRA_FIELDS = 32
MAX_EXTRA_VALUE = 500
TEXT_SUFFIXES = {".md", ".txt"}

_COGENTREX_KEYS = {"name", "description", "version", "tags", "triggers", "negative_triggers"}
_STANDARD_KEYS = {"license", "compatibility", "allowed-tools"}
_NAME_OK = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
_SLUG = re.compile(r"[^a-z0-9._]+")
_MCP_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_KNOWN_LICENSES = re.compile(
    r"^(mit|apache|bsd|isc|mpl|gpl|lgpl|agpl|unlicense|cc0|cc-by|0bsd)", re.I
)


class SkipReason(StrEnum):
    NOT_UTF8 = "not_utf8"
    TOO_LARGE = "too_large"
    NO_FRONTMATTER = "no_frontmatter"
    INVALID_YAML = "invalid_yaml"
    MISSING_DESCRIPTION = "missing_description"
    INVALID_NAME = "invalid_name"
    EMPTY_BODY = "empty_body"
    REJECTED_BY_PARSER = "rejected_by_parser"


@dataclass(frozen=True, slots=True)
class Skipped:
    reason: SkipReason
    path: str
    detail: str = ""


@dataclass(frozen=True, slots=True)
class Provenance:
    repo: str
    commit: str
    path: str
    file_sha256: str
    url: str
    declared_author: str | None
    declared_license: str | None
    license_warning: bool
    quality: str  # "credited" | "declared" | "unknown"


@dataclass(frozen=True, slots=True)
class Needs:
    mcp_servers: tuple[str, ...] = ()
    tools: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ImportedSkill:
    catalog_id: str
    display_name: str
    skill_md: str
    description: str
    provenance: Provenance
    tags: dict[str, tuple[str, ...]]
    needs: Needs
    extra_fields: dict[str, str]
    references: dict[str, str]
    attachments_skipped: dict[str, int] = field(default_factory=dict)
    dropped_references: tuple[str, ...] = ()


def _slug(value: str, limit: int = 64) -> str:
    cleaned = _SLUG.sub("-", str(value).strip().lower().replace("_", "-"))
    return cleaned.strip("-._")[:limit].strip("-._")


def _short(value: Any) -> str:
    if isinstance(value, (dict, list, tuple)):
        text = yaml.safe_dump(value, default_flow_style=True, allow_unicode=True).strip()
    else:
        text = str(value)
    return " ".join(text.split())[:MAX_EXTRA_VALUE]


def _split(text: str) -> tuple[str | None, str]:
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not match:
        return None, text
    return match.group(1), match.group(2)


def _declared(meta: dict[str, Any], key: str) -> str | None:
    value = meta.get(key)
    if value is None and isinstance(meta.get("metadata"), dict):
        value = meta["metadata"].get(key)
    if value is None:
        return None
    text = _short(value)
    return text or None


def _tag_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = [raw.lstrip("- ").strip()]
    if not isinstance(raw, (list, tuple)):
        return []
    return [t for t in (_slug(str(x), MAX_TAG_LENGTH) for x in raw) if t]


def _derived_tags(
    name: str, path: str, needs: Needs, has_refs: bool, has_attachments: bool
) -> tuple[str, ...]:
    derived: set[str] = set()
    parts = PurePosixPath(path).parts
    derived.add("lifecycle" if parts and parts[0] == "skills" else "domain")
    if name.endswith("-automation"):
        derived.add("automation")
    if needs.mcp_servers:
        derived.add("needs-mcp")
    if needs.tools:
        derived.add("declares-tools")
    if has_refs:
        derived.add("has-references")
    if has_attachments:
        derived.add("has-attachments")
    return tuple(sorted(derived))


def _collection(path: str) -> tuple[str, ...]:
    parts = PurePosixPath(path).parts
    if len(parts) >= 4 and parts[0] == "organized-skills":
        slug = _slug(parts[1])
        return (slug,) if slug else ()
    return ()


def _needs(meta: dict[str, Any]) -> Needs:
    servers: set[str] = set()
    requires = meta.get("requires")
    if isinstance(requires, dict):
        raw = requires.get("mcp")
        for item in raw if isinstance(raw, list) else [raw] if isinstance(raw, str) else []:
            name = str(item).strip().lower()
            if _MCP_NAME.fullmatch(name):
                servers.add(name)
    tools: set[str] = set()
    allowed = meta.get("allowed-tools")
    items = (
        allowed
        if isinstance(allowed, list)
        else str(allowed).replace(",", " ").split()
        if allowed
        else []
    )
    for item in items:
        name = re.split(r"[(\s]", str(item).strip(), maxsplit=1)[0]
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", name):
            tools.add(name)
    return Needs(mcp_servers=tuple(sorted(servers)), tools=tuple(sorted(tools)))


def _version(meta: dict[str, Any], commit: str) -> str:
    raw = meta.get("version")
    if raw is None and isinstance(meta.get("metadata"), dict):
        raw = meta["metadata"].get("version")
    text = str(raw).strip()[:128] if raw is not None else ""
    return text or f"0.0.0+agm.{commit[:7]}"


def _safe_reference(path: str) -> bool:
    p = path.replace("\\", "/")
    if p != path or not p or p.startswith(("/", "~")) or "\x00" in p or len(p.encode()) > 1024:
        return False
    return not any(part in {"", ".", ".."} for part in p.split("/")) and ":" not in p.split("/")[0]


def _sort_references(
    references: dict[str, str],
) -> tuple[dict[str, str], dict[str, int], tuple[str, ...]]:
    kept: dict[str, str] = {}
    skipped: dict[str, int] = {}
    dropped: list[str] = []
    for path in sorted(references):
        if not _safe_reference(path):
            dropped.append(path)
            continue
        suffix = PurePosixPath(path).suffix.lower()
        if suffix not in TEXT_SUFFIXES:
            key = suffix.lstrip(".") or "none"
            skipped[key] = skipped.get(key, 0) + 1
            continue
        content = references[path]
        if len(content.encode("utf-8", "replace")) > MAX_REFERENCE_FILE_BYTES or "\x00" in content:
            dropped.append(path)
            continue
        if len(kept) >= MAX_REFERENCES:
            dropped.append(path)
            continue
        kept[path] = content
    return kept, skipped, tuple(dropped)


def _log(outcome: str, path: str, **fields: Any) -> None:
    logger.info("skill_normalised", outcome=outcome, path=path, **fields)


def normalise_skill(
    *, raw: bytes, repo: str, commit: str, path: str, references: dict[str, str]
) -> ImportedSkill | Skipped:
    """Translate one third-party SKILL.md. Pure: no I/O and no network."""

    def skip(reason: SkipReason, detail: str = "") -> Skipped:
        _log("skipped", path, reason=reason.value)
        return Skipped(reason, path, detail[:200])

    if len(raw) > MAX_SKILL_BYTES:
        return skip(SkipReason.TOO_LARGE)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return skip(SkipReason.NOT_UTF8)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    header, body = _split(text)
    if header is None:
        return skip(SkipReason.NO_FRONTMATTER)
    try:
        meta = yaml.safe_load(header)
    except yaml.YAMLError as exc:
        return skip(SkipReason.INVALID_YAML, str(exc).splitlines()[0] if str(exc) else "yaml error")
    if not isinstance(meta, dict):
        return skip(SkipReason.INVALID_YAML, "the header is not a mapping")
    description = " ".join(str(meta.get("description") or "").split())[:2000]
    if not description:
        return skip(SkipReason.MISSING_DESCRIPTION)
    if not body.strip():
        return skip(SkipReason.EMPTY_BODY)

    raw_name = meta.get("name")
    if raw_name is None:
        raw_name = PurePosixPath(path).parent.name
    name = _slug(str(raw_name))
    if not name or not _NAME_OK.fullmatch(name):
        return skip(SkipReason.INVALID_NAME)

    kept, attachments, dropped = _sort_references(references)
    needs = _needs(meta)
    declared_tags = tuple(sorted(set(_tag_list(meta.get("tags")))))
    collection = _collection(path)
    derived = _derived_tags(name, path, needs, bool(kept), bool(attachments))
    budget = MAX_TAGS
    tags: dict[str, tuple[str, ...]] = {}
    for key, values in (
        ("declared", declared_tags),
        ("collection", collection),
        ("derived", derived),
    ):
        tags[key] = tuple(values[: max(budget, 0)])
        budget -= len(tags[key])

    manifest: dict[str, Any] = {
        "name": name,
        "description": description,
        "version": _version(meta, commit),
    }
    if tags["declared"]:
        manifest["tags"] = list(tags["declared"])
    if kept:
        manifest["references"] = list(kept)
    skill_md = (
        "---\n"
        + yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True, width=10_000)
        + "---\n"
        + body
    )
    try:
        parse_skill_markdown(skill_md.encode("utf-8"))
    except SkillParseError as exc:
        return skip(SkipReason.REJECTED_BY_PARSER, str(exc))

    extra: dict[str, str] = {}
    for key in sorted(meta):
        if key in _COGENTREX_KEYS or key == "requires" or len(extra) >= MAX_EXTRA_FIELDS:
            continue
        extra[str(key)[:64]] = _short(meta[key])

    file_hash = hashlib.sha256(raw).hexdigest()
    author = _declared(meta, "author")
    license_text = _declared(meta, "license")
    provenance = Provenance(
        repo=repo,
        commit=commit,
        path=path,
        file_sha256=file_hash,
        url=f"https://github.com/{repo}/blob/{commit}/{path}",
        declared_author=author,
        declared_license=license_text,
        license_warning=license_text is None or not _KNOWN_LICENSES.match(license_text),
        quality="declared" if author or license_text else "unknown",
    )
    catalog_id = hashlib.sha256(f"{repo}\0{path}".encode()).hexdigest()[:24]
    _log(
        "imported",
        path,
        name=name,
        tags=sum(len(v) for v in tags.values()),
        references=len(kept),
        extra_fields=len(extra),
        needs_mcp=len(needs.mcp_servers),
        needs_tools=len(needs.tools),
    )
    return ImportedSkill(
        catalog_id=catalog_id,
        display_name=name,
        skill_md=skill_md,
        description=description,
        provenance=provenance,
        tags=tags,
        needs=needs,
        extra_fields=extra,
        references=kept,
        attachments_skipped=attachments,
        dropped_references=dropped,
    )
