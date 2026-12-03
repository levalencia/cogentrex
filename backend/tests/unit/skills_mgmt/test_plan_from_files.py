# ruff: noqa: E501  # fixtures are kept on one line so each case reads as one fact
"""The planner shared by the CLI and by GitHub sync: files in, an ImportPlan out.

Rules, written before the code:

* it works on an in-memory ``{path: bytes}`` map, so a GitHub archive never has to touch the disk;
* it must give EXACTLY the same plan as the CLI does for the same files (a test builds a real git repo and
  compares both), so the two ways in can never disagree about what a skill is;
* only SKILL.md files with content become entries; a non-text file (marker ``None``) is listed, never read;
* references are the files under the skill's folder, at most 80, in a stable order;
* it never raises on one bad skill: that skill is skipped with a reason and the rest go on;
* it logs one summary event with counts and never any skill text.

Deterministic: no network, no database.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from app.cli.import_skills import build_plan
from app.skills.importer.plan import ImportPlan, plan_from_files

pytestmark = pytest.mark.unit

GOOD = "---\nname: {name}\ndescription: Does {name}\nlicense: MIT\n---\n# {name}\nbody\n"
COMMIT = "a" * 40


def files(**named: str | bytes | None) -> dict[str, bytes | None]:
    return {
        path.replace("__", "/"): (v.encode() if isinstance(v, str) else v)
        for path, v in named.items()
    }


def test_it_returns_an_import_plan_with_the_repo_and_commit() -> None:
    plan = plan_from_files(
        {"a/SKILL.md": GOOD.format(name="a").encode()}, repo_name="o/r", commit=COMMIT
    )

    assert isinstance(plan, ImportPlan)
    assert plan.repo_name == "o/r" and plan.commit == COMMIT
    assert [i.display_name for i in plan.importable] == ["a"]


def test_importable_and_skipped_are_separated_with_reasons() -> None:
    plan = plan_from_files(
        {
            "good/SKILL.md": GOOD.format(name="good").encode(),
            "nofront/SKILL.md": b"# just markdown\n",
            "badyaml/SKILL.md": b"---\nname: [unclosed\n---\nbody\n",
            "nodesc/SKILL.md": b"---\nname: nodesc\n---\nbody\n",
            "binary/SKILL.md": b"\xff\xfe\x00\x01",
        },
        repo_name="o/r",
        commit=COMMIT,
    )

    assert [i.display_name for i in plan.importable] == ["good"]
    assert {s.path.split("/")[0]: s.reason.value for s in plan.skipped} == {
        "nofront": "no_frontmatter",
        "badyaml": "invalid_yaml",
        "nodesc": "missing_description",
        "binary": "not_utf8",
    }


def test_a_root_level_skill_md_is_found() -> None:
    plan = plan_from_files(
        {"SKILL.md": GOOD.format(name="root").encode()}, repo_name="o/r", commit=COMMIT
    )

    assert [i.display_name for i in plan.importable] == ["root"]
    assert plan.importable[0].provenance.path == "SKILL.md"


def test_only_files_under_the_skill_folder_are_its_references() -> None:
    plan = plan_from_files(
        {
            "a/SKILL.md": GOOD.format(name="a").encode(),
            "a/references/guide.md": b"GUIDE",
            "a/notes.txt": b"NOTES",
            "ab/other.md": b"NOT-MINE",  # a sibling folder whose name merely STARTS with 'a'
            "b/SKILL.md": GOOD.format(name="b").encode(),
            "b/references/b.md": b"B",
        },
        repo_name="o/r",
        commit=COMMIT,
    )

    by_name = {i.display_name: i for i in plan.importable}
    assert set(by_name["a"].references) == {"references/guide.md", "notes.txt"}
    assert set(by_name["b"].references) == {"references/b.md"}
    assert "NOT-MINE" not in repr(plan.importable)


def test_non_text_files_are_listed_as_attachments_and_never_read() -> None:
    plan = plan_from_files(
        {
            "a/SKILL.md": GOOD.format(name="a").encode(),
            "a/scripts/run.sh": None,
            "a/data.csv": None,
            "a/x.py": None,
        },
        repo_name="o/r",
        commit=COMMIT,
    )

    assert plan.importable[0].attachments_skipped == {"sh": 1, "csv": 1, "py": 1}
    assert plan.importable[0].references == {}


def test_references_are_capped_at_eighty_per_skill() -> None:
    many = {f"a/references/r{i:03}.md": b"x" for i in range(120)}
    plan = plan_from_files(
        {"a/SKILL.md": GOOD.format(name="a").encode(), **many}, repo_name="o/r", commit=COMMIT
    )

    # The importer keeps at most 32 text references; the planner must not hand it more than 80 candidates.
    assert len(plan.importable[0].references) <= 32


def test_the_planner_hands_the_importer_at_most_eighty_candidate_references(monkeypatch) -> None:
    """The importer would also cap at 32, so only the argument the importer RECEIVES proves the planner's own cap."""
    seen: list[int] = []
    from app.skills.importer import plan as plan_module

    real = plan_module.normalise_skill

    def spy(**kwargs):
        seen.append(len(kwargs["references"]))
        return real(**kwargs)

    monkeypatch.setattr(plan_module, "normalise_skill", spy)
    many = {f"a/references/r{i:03}.md": b"x" for i in range(300)}

    plan_from_files(
        {"a/SKILL.md": GOOD.format(name="a").encode(), **many}, repo_name="o/r", commit=COMMIT
    )

    assert seen == [80]


def test_a_none_value_is_never_turned_into_text_for_the_importer(monkeypatch) -> None:
    received: dict[str, str] = {}
    from app.skills.importer import plan as plan_module

    real = plan_module.normalise_skill

    def spy(**kwargs):
        received.update(kwargs["references"])
        return real(**kwargs)

    monkeypatch.setattr(plan_module, "normalise_skill", spy)

    plan_from_files(
        {
            "a/SKILL.md": GOOD.format(name="a").encode(),
            "a/scripts/x.sh": None,
            "a/notes.md": b"NOTES",
        },
        repo_name="o/r",
        commit=COMMIT,
    )

    assert received["scripts/x.sh"] == "\x00binary"  # the importer's marker: listed, never read
    assert received["notes.md"] == "NOTES"


def test_skills_inside_dependency_folders_are_not_planned() -> None:
    plan = plan_from_files(
        {
            "a/SKILL.md": GOOD.format(name="a").encode(),
            "node_modules/x/SKILL.md": GOOD.format(name="x").encode(),
            "a/.venv/y/SKILL.md": GOOD.format(name="y").encode(),
            "dist/z/SKILL.md": GOOD.format(name="z").encode(),
        },
        repo_name="o/r",
        commit=COMMIT,
    )

    assert [i.display_name for i in plan.importable] == ["a"] and plan.total == 1


def test_a_reference_inside_a_dependency_folder_is_not_read() -> None:
    plan = plan_from_files(
        {
            "a/SKILL.md": GOOD.format(name="a").encode(),
            "a/node_modules/lib/readme.md": b"VENDORED",
            "a/references/ok.md": b"OK",
        },
        repo_name="o/r",
        commit=COMMIT,
    )

    assert list(plan.importable[0].references) == ["references/ok.md"]


def test_a_name_shared_by_two_files_is_reported() -> None:
    plan = plan_from_files(
        {
            "x/dup/SKILL.md": GOOD.format(name="dup").encode(),
            "y/dup/SKILL.md": GOOD.format(name="dup").encode(),
            "z/solo/SKILL.md": GOOD.format(name="solo").encode(),
        },
        repo_name="o/r",
        commit=COMMIT,
    )

    assert plan.duplicate_names == {"dup": 2} and len(plan.importable) == 3


def test_the_plan_is_deterministic_whatever_the_input_order() -> None:
    items = {f"s{i}/SKILL.md": GOOD.format(name=f"s{i}").encode() for i in range(6)}

    a = plan_from_files(items, repo_name="o/r", commit=COMMIT)
    b = plan_from_files(dict(reversed(list(items.items()))), repo_name="o/r", commit=COMMIT)

    assert [i.catalog_id for i in a.importable] == [i.catalog_id for i in b.importable]


def test_an_empty_input_gives_an_empty_plan() -> None:
    plan = plan_from_files({}, repo_name="o/r", commit=COMMIT)

    assert plan.total == 0 and plan.importable == [] and plan.skipped == []


def test_a_directory_marker_or_a_file_that_is_not_a_skill_is_ignored() -> None:
    plan = plan_from_files(
        {"README.md": b"hello", "docs/SKILL.md.bak": b"x", "a/skill.md": b"lowercase"},
        repo_name="o/r",
        commit=COMMIT,
    )

    assert plan.total == 0


def test_the_report_never_contains_skill_text() -> None:
    plan = plan_from_files(
        {"a/SKILL.md": GOOD.format(name="a").replace("body", "SECRET-BODY-TEXT").encode()},
        repo_name="o/r",
        commit=COMMIT,
    )

    assert "SECRET-BODY-TEXT" not in plan.report()


def test_one_summary_event_is_logged_without_text() -> None:
    with capture_logs() as logs:
        plan_from_files(
            {
                "a/SKILL.md": GOOD.format(name="a").replace("body", "SECRET-BODY-TEXT").encode(),
                "b/SKILL.md": b"# none",
            },
            repo_name="o/r",
            commit=COMMIT,
        )

    events = [e for e in logs if e["event"] == "skill_import_planned"]
    assert len(events) == 1 and events[0]["total"] == 2 and events[0]["importable"] == 1
    assert "SECRET-BODY-TEXT" not in repr(logs)


# ---- the strongest check: the CLI and the planner agree on a REAL git checkout ---------------------------------------


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def test_the_planner_and_the_cli_give_the_same_plan_for_the_same_files(tmp_path: Path) -> None:
    layout: dict[str, str | bytes] = {
        "organized-skills/marketing-skill/seo/SKILL.md": GOOD.format(name="seo"),
        "organized-skills/marketing-skill/seo/references/guide.md": "GUIDE",
        "organized-skills/marketing-skill/seo/scripts/run.sh": "echo hi",
        "organized-skills/plain/SKILL.md": GOOD.format(name="plain") + "x" * 50,
        "organized-skills/nofront/SKILL.md": "# none\n",
        "organized-skills/badyaml/SKILL.md": "---\nname: [oops\n---\nb\n",
        "organized-skills/dup/a/SKILL.md": GOOD.format(name="dup"),
        "organized-skills/dup/b/SKILL.md": GOOD.format(name="dup").replace("body", "other"),
        "README.md": "readme",
    }
    repo = tmp_path / "src"
    repo.mkdir()
    _git(repo, "init", "-q")
    for rel, content in layout.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            content if isinstance(content, str) else content.decode(), encoding="utf-8"
        )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    commit = _git(repo, "rev-parse", "HEAD")

    cli = build_plan(repo, repo_name="o/r")
    in_memory: dict[str, bytes | None] = {}
    for rel, content in layout.items():
        text = rel.endswith((".md", ".txt"))
        in_memory[rel] = content.encode() if text else None
    # the SKILL.md files carry real bytes in both
    planned = plan_from_files(in_memory, repo_name="o/r", commit=commit)

    assert [i.catalog_id for i in planned.importable] == [i.catalog_id for i in cli.importable]
    assert [i.provenance.file_sha256 for i in planned.importable] == [
        i.provenance.file_sha256 for i in cli.importable
    ]
    assert [i.references for i in planned.importable] == [i.references for i in cli.importable]
    assert [i.attachments_skipped for i in planned.importable] == [
        i.attachments_skipped for i in cli.importable
    ]
    assert [(s.path, s.reason.value) for s in planned.skipped] == [
        (s.path, s.reason.value) for s in cli.skipped
    ]
    assert planned.duplicate_names == cli.duplicate_names
