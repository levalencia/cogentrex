"""The planner shared by the CLI and GitHub sync: files in, an ``ImportPlan`` out.

Tests: ``tests/unit/skills_mgmt/test_plan_from_files.py``. It works on an in-memory
``{path: bytes}`` map, so a GitHub archive never has to touch the disk. A file whose value is
``None`` is listed (as an attachment) and never read. One test builds a real git checkout and
compares the CLI's plan with this one, so the two ways in cannot disagree about what a skill is.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from app.skills._log import logger
from app.skills.importer.normalize import ImportedSkill, Skipped, SkipReason, normalise_skill

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"}
MAX_FILES = 10_000
MAX_REFERENCE_FILES = 80
BINARY_MARKER = "\x00binary"  # the importer lists it as an attachment and does not import it


@dataclass(slots=True)
class ImportPlan:
    repo_name: str
    commit: str
    importable: list[ImportedSkill] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)
    duplicate_names: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return len(self.importable) + len(self.skipped)

    def report(self, *, applied: bool = False) -> str:
        """A human summary: counts, reasons and paths. Never skill text."""
        mode = "APPLIED" if applied else "DRY RUN (no changes were made)"
        reasons = Counter(s.reason.value for s in self.skipped)
        lines = [
            f"{mode}: {self.repo_name} @ {self.commit[:12]}",
            f"  files considered : {self.total}",
            f"  importable       : {len(self.importable)}",
            f"  skipped          : {len(self.skipped)}",
        ]
        for reason, count in sorted(reasons.items()):
            lines.append(f"    - {reason}: {count}")
        if self.duplicate_names:
            lines.append(
                f"  names shared by several files: {len(self.duplicate_names)}"
                " (only one of each can be installed)"
            )
        return "\n".join(lines)


def _walk_key(relative: tuple[str, ...]) -> tuple[tuple[int, str], ...]:
    """The order ``os.walk`` (sorted) yields: a folder's own files, then its sub-folders."""
    return tuple((1, part) for part in relative[:-1]) + ((0, relative[-1]),)


def _decode(data: bytes | None) -> str:
    if data is None:
        return BINARY_MARKER
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return BINARY_MARKER


def plan_from_files(
    files: Mapping[str, bytes | None],
    *,
    repo_name: str,
    commit: str,
    limit: int = MAX_FILES,
) -> ImportPlan:
    """Decide what WOULD be imported from an in-memory file map. Pure: no I/O, no network."""
    parts_of = {path: PurePosixPath(path).parts for path in files}
    usable = {
        path: parts
        for path, parts in parts_of.items()
        if parts and not any(p in SKIP_DIRS for p in parts[:-1])
    }
    ordered = sorted(usable.values())
    skill_parts = [p for p in ordered if p[-1] == "SKILL.md"][:limit]
    by_parts = {parts: path for path, parts in usable.items()}

    plan = ImportPlan(repo_name=repo_name, commit=commit)
    for parts in skill_parts:
        path = by_parts[parts]
        folder = parts[:-1]
        start = bisect_left(ordered, folder)
        candidates: list[tuple[str, ...]] = []
        for other in ordered[start:]:
            if other[: len(folder)] != folder:
                break
            relative = other[len(folder) :]
            # dependency folders were already removed from `usable`, so no check is needed here
            if other == parts or not relative:
                continue
            candidates.append(relative)
        candidates.sort(key=_walk_key)
        references = {
            "/".join(relative): _decode(files[by_parts[folder + relative]])
            for relative in candidates[:MAX_REFERENCE_FILES]
        }
        raw = files[path]
        if raw is None:
            plan.skipped.append(Skipped(SkipReason.NOT_UTF8, path))
            continue
        result = normalise_skill(
            raw=raw, repo=repo_name, commit=commit, path=path, references=references
        )
        if isinstance(result, Skipped):
            plan.skipped.append(result)
        else:
            plan.importable.append(result)
    names = Counter(s.display_name for s in plan.importable)
    plan.duplicate_names = {n: c for n, c in names.items() if c > 1}
    logger.info(
        "skill_import_planned",
        repo=repo_name,
        commit=commit[:12],
        total=plan.total,
        importable=len(plan.importable),
        skipped=len(plan.skipped),
        duplicate_names=len(plan.duplicate_names),
    )
    return plan
