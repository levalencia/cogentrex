"""Import SKILL.md files from a LOCAL, PINNED git checkout into the skills catalog.

Tests: ``tests/unit/skills_mgmt/test_import_cli.py``. This is the only way skills enter the
catalog (the API has no upload route, by design). Dry-run is the default; ``--apply`` writes,
and only for the named owner. The source must be a clean git checkout so the recorded commit
really describes the files. Nothing printed or logged contains skill text. The CLI never scans
or promotes: a person decides that in the admin page.

    uv run python -m app.cli.import_skills --source ~/repos/agent-god-mode \
        --repo levalencia/agent-god-mode
    uv run python -m app.cli.import_skills --source ... --repo ... --apply \
        --owner-email me@example.com
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from app.skills._log import logger
from app.skills.importer.normalize import ImportedSkill, Skipped, normalise_skill

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"}
MAX_FILES = 10_000
MAX_REFERENCE_FILES = 80
_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}/[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")


class SourceError(ValueError):
    """The source directory cannot be trusted to describe a commit."""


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


@dataclass(frozen=True, slots=True)
class ApplyResult:
    created: int
    already_present: int
    failed: int


def _git(source: Path, *args: str) -> str:
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["git", *args], cwd=source, capture_output=True, text=True, timeout=30, check=False
    )
    if result.returncode != 0:
        raise SourceError(
            result.stderr.strip().splitlines()[0] if result.stderr.strip() else "git failed"
        )
    return result.stdout.strip()


def read_git_commit(source: Path) -> str:
    """The HEAD commit of a clean git checkout. Refuses anything that cannot describe its files."""

    def refuse(message: str) -> SourceError:
        logger.warning("skill_import_source_refused", reason=message[:80])
        return SourceError(message)

    if not source.is_dir():
        raise refuse("the source is not a directory")
    try:
        _git(source, "rev-parse", "--is-inside-work-tree")
    except (SourceError, OSError):
        raise refuse("the source is not a git checkout") from None
    try:
        commit = _git(source, "rev-parse", "HEAD")
    except SourceError:
        raise refuse("the git checkout has no commits") from None
    if _git(source, "status", "--porcelain", "--untracked-files=no"):
        raise refuse(
            "the checkout has uncommitted changes, so the commit would not describe the files"
        )
    return commit


def discover_skill_files(source: Path, *, limit: int = MAX_FILES) -> list[Path]:
    """Every SKILL.md under the source, in a stable order. Symlinks are never followed."""
    root = source.resolve()
    found: list[Path] = []
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(
            d for d in dirs if d not in SKIP_DIRS and not Path(current, d).is_symlink()
        )
        if "SKILL.md" in files and not Path(current, "SKILL.md").is_symlink():
            found.append(Path(current) / "SKILL.md")
        if len(found) >= limit:
            break
    return sorted(found)[:limit]


def _references(skill_file: Path) -> dict[str, str]:
    refs: dict[str, str] = {}
    base = skill_file.parent
    for current, dirs, files in os.walk(base, followlinks=False):
        dirs[:] = sorted(
            d for d in dirs if d not in SKIP_DIRS and not Path(current, d).is_symlink()
        )
        for name in sorted(files):
            path = Path(current) / name
            if path == skill_file or path.is_symlink():
                continue
            rel = path.relative_to(base).as_posix()
            try:
                refs[rel] = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                refs[rel] = (
                    "\x00binary"  # the normaliser lists it as an attachment and does not import it
                )
            if len(refs) >= MAX_REFERENCE_FILES:
                return refs
    return refs


def build_plan(source: Path, *, repo_name: str, limit: int = MAX_FILES) -> ImportPlan:
    """Decide what WOULD be imported. Reads files; writes nothing."""
    commit = read_git_commit(source)
    root = source.resolve()
    plan = ImportPlan(repo_name=repo_name, commit=commit)
    for skill_file in discover_skill_files(source, limit=limit):
        rel = skill_file.relative_to(root).as_posix()
        result = normalise_skill(
            raw=skill_file.read_bytes(),
            repo=repo_name,
            commit=commit,
            path=rel,
            references=_references(skill_file),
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


async def apply_plan(plan: ImportPlan, catalog, *, owner_id: str) -> ApplyResult:
    """Write the importable skills for ONE owner. Idempotent; one failure never stops the rest."""
    created = already = failed = 0
    for skill in plan.importable:
        try:
            before = (await catalog.list(owner_id, limit=1)).total
            await catalog.add(owner_id, skill)
            after = (await catalog.list(owner_id, limit=1)).total
        except Exception as exc:
            failed += 1
            logger.warning(
                "skill_import_entry_failed",
                path=skill.provenance.path,
                error_type=type(exc).__name__,
            )
            continue
        if after > before:
            created += 1
        else:
            already += 1
    logger.info(
        "skill_import_applied",
        owner=owner_id,
        repo=plan.repo_name,
        created=created,
        already_present=already,
        failed=failed,
    )
    return ApplyResult(created, already, failed)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--source", required=True, type=Path, help="local git checkout to read")
    parser.add_argument(
        "--repo", required=True, help="GitHub 'owner/name' recorded as the provenance"
    )
    parser.add_argument(
        "--apply", action="store_true", help="write to the catalog (default: dry run)"
    )
    parser.add_argument(
        "--owner-email", help="email of the user who will own the entries (with --apply)"
    )
    args = parser.parse_args(argv)
    if not _REPO.fullmatch(args.repo or "") or ".." in args.repo:
        parser.error("--repo must look like owner/name")
    if args.apply and not args.owner_email:
        parser.error("--apply needs --owner-email: entries are always owned by one named user")
    return args


async def _run(args: argparse.Namespace) -> int:
    try:
        plan = build_plan(args.source, repo_name=args.repo)
    except SourceError as exc:
        print(f"SKILL_IMPORT=REFUSED reason={exc}")
        return 2
    if not args.apply:
        print(plan.report(applied=False))
        return 0
    from app.config import Settings
    from app.services.db_store import DatabaseStore
    from app.skills.catalog_repository import CatalogRepository
    from app.skills.persistence import SkillRepository

    store = DatabaseStore(Settings().database_url)
    try:
        await store.initialize()
        user = await store.get_user_by_email(args.owner_email)
        if user is None:
            print("SKILL_IMPORT=REFUSED reason=no user with that email")
            return 2
        catalog = CatalogRepository(store.session_factory, SkillRepository(store.session_factory))
        result = await apply_plan(plan, catalog, owner_id=user["user_id"])
    finally:
        await store.close()
    print(plan.report(applied=True))
    print(
        f"  created: {result.created}  already present: {result.already_present}"
        f"  failed: {result.failed}"
    )
    return 0 if result.failed == 0 else 1


def main() -> None:
    sys.exit(asyncio.run(_run(parse_args())))


if __name__ == "__main__":
    main()
