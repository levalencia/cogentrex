# ruff: noqa: E501  # fixtures are kept on one line so each case reads as one fact
"""CLI import: the only way skills enter the catalog (the API has no upload route, by design).

Rules, written before the code:

* DRY-RUN IS THE DEFAULT. Nothing is written unless ``--apply`` is passed; a dry run prints exactly what
  WOULD happen (imported / skipped with the reason / already present) and changes nothing;
* the source is a LOCAL CHECKOUT pinned by commit: the CLI reads the commit from git and refuses a dirty or
  non-git directory, so provenance (repo, commit, path, sha256) is always true;
* it imports every ``SKILL.md`` it can and SKIPS the rest with a reason; one bad file never stops the run;
* nothing the CLI prints contains skill text;
* the import is idempotent: running it twice adds nothing;
* it only ever imports for the named owner (the sole admin), never for "everyone";
* it never scans or promotes: importing makes an entry ``imported``; a person decides the rest in the UI.

Deterministic: a temporary git repository and SQLite; no network, no model.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from app.cli.import_skills import (
    SourceError,
    apply_plan,
    build_plan,
    discover_skill_files,
    read_git_commit,
)
from app.services.db_store import DatabaseStore
from app.skills.catalog_repository import CatalogRepository
from app.skills.persistence import SkillRepository

pytestmark = pytest.mark.unit

GOOD = "---\nname: {name}\ndescription: Does {name}\nlicense: MIT\n---\n# {name}\nbody\n"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def make_repo(tmp_path: Path, files: dict[str, str | bytes], commit: bool = True) -> Path:
    repo = tmp_path / "src"
    repo.mkdir()
    git(repo, "init", "-q")
    for rel, content in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
    if commit:
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "init")
    return repo


@pytest.fixture
async def catalog(tmp_path: Path):
    store = DatabaseStore(f"sqlite+aiosqlite:///{tmp_path / 'cli.db'}")
    await store.initialize()
    repo = CatalogRepository(store.session_factory, SkillRepository(store.session_factory))
    yield repo
    await store.close()


# ---- the source must be a clean, pinned git checkout ------------------------------------------------------


def test_the_commit_is_read_from_git(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a")})

    assert read_git_commit(repo) == git(repo, "rev-parse", "HEAD")
    assert len(read_git_commit(repo)) == 40


def test_a_directory_that_is_not_a_git_checkout_is_refused(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()

    with pytest.raises(SourceError, match="git"):
        read_git_commit(plain)


def test_a_dirty_checkout_is_refused_because_the_commit_would_not_describe_the_files(
    tmp_path: Path,
) -> None:
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a")})
    (repo / "a" / "SKILL.md").write_text("changed after the commit", encoding="utf-8")

    with pytest.raises(SourceError, match="uncommitted"):
        read_git_commit(repo)


def test_a_missing_directory_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SourceError):
        read_git_commit(tmp_path / "does-not-exist")


def test_a_repository_with_no_commits_is_refused(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a")}, commit=False)

    with pytest.raises(SourceError):
        read_git_commit(repo)


# ---- discovery ---------------------------------------------------------------------------------------------


def test_every_skill_md_is_found_in_a_stable_order(tmp_path: Path) -> None:
    repo = make_repo(
        tmp_path,
        {
            "b/SKILL.md": GOOD.format(name="b"),
            "a/SKILL.md": GOOD.format(name="a"),
            "a/readme.md": "x",
        },
    )

    assert [p.relative_to(repo).as_posix() for p in discover_skill_files(repo)] == [
        "a/SKILL.md",
        "b/SKILL.md",
    ]


def test_the_git_directory_and_dependency_folders_are_not_searched(tmp_path: Path) -> None:
    repo = make_repo(
        tmp_path,
        {
            "a/SKILL.md": GOOD.format(name="a"),
            "node_modules/x/SKILL.md": GOOD.format(name="x"),
            ".venv/y/SKILL.md": GOOD.format(name="y"),
        },
    )

    assert [p.relative_to(repo).as_posix() for p in discover_skill_files(repo)] == ["a/SKILL.md"]


def test_a_symlink_that_escapes_the_checkout_is_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text(GOOD.format(name="evil"), encoding="utf-8")
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a")})
    (repo / "link").symlink_to(outside)

    assert [p.relative_to(repo).as_posix() for p in discover_skill_files(repo)] == ["a/SKILL.md"]


def test_a_skill_md_that_is_itself_a_symlink_to_a_file_outside_is_not_imported(
    tmp_path: Path,
) -> None:
    """The directory walk does not follow symlinked directories; a symlinked FILE needs its own check."""
    outside = tmp_path / "outside.md"
    outside.write_text(GOOD.format(name="evil"), encoding="utf-8")
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a")})
    (repo / "b").mkdir()
    (repo / "b" / "SKILL.md").symlink_to(outside)

    assert [p.relative_to(repo).as_posix() for p in discover_skill_files(repo)] == ["a/SKILL.md"]
    assert [i.display_name for i in build_plan(repo, repo_name="o/r").importable] == ["a"]


def test_a_symlinked_reference_file_is_not_read_into_the_skill(tmp_path: Path) -> None:
    secret = tmp_path / "secret.md"
    secret.write_text("TOP-SECRET-CONTENT", encoding="utf-8")
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a"), "a/references/ok.md": "fine"})
    (repo / "a" / "references" / "leak.md").symlink_to(secret)

    plan = build_plan(repo, repo_name="o/r")

    assert plan.importable[0].references == {"references/ok.md": "fine"}
    assert "TOP-SECRET-CONTENT" not in repr(plan.importable[0])


def test_the_walk_stops_early_once_the_limit_is_reached(tmp_path: Path, monkeypatch) -> None:
    """The limit is also a COST bound: on a huge tree the walk must not visit every directory."""
    import os as real_os

    repo = make_repo(
        tmp_path, {f"s{i:02}/SKILL.md": GOOD.format(name=f"s{i:02}") for i in range(30)}
    )
    visited = {"dirs": 0}
    real_walk = real_os.walk

    def counting_walk(*args, **kwargs):
        for entry in real_walk(*args, **kwargs):
            visited["dirs"] += 1
            yield entry

    monkeypatch.setattr("app.cli.import_skills.os.walk", counting_walk)

    found = discover_skill_files(repo, limit=3)

    assert len(found) == 3
    assert visited["dirs"] < 15  # 31 directories exist; stopping early visits a handful


def test_a_limit_bounds_how_many_files_are_considered(tmp_path: Path) -> None:
    repo = make_repo(
        tmp_path, {f"s{i:02}/SKILL.md": GOOD.format(name=f"s{i:02}") for i in range(10)}
    )

    assert len(discover_skill_files(repo, limit=4)) == 4


# ---- the plan: what WOULD happen -------------------------------------------------------------------------


def test_the_plan_separates_importable_from_skipped_with_reasons(tmp_path: Path) -> None:
    repo = make_repo(
        tmp_path,
        {
            "good/SKILL.md": GOOD.format(name="good"),
            "nofront/SKILL.md": "# just markdown\n",
            "badyaml/SKILL.md": "---\nname: [unclosed\n---\nbody\n",
            "nodesc/SKILL.md": "---\nname: nodesc\n---\nbody\n",
            "binary/SKILL.md": b"\xff\xfe\x00\x01",
        },
    )

    plan = build_plan(repo, repo_name="o/r")

    assert [i.display_name for i in plan.importable] == ["good"]
    assert {s.path.split("/")[0]: s.reason.value for s in plan.skipped} == {
        "nofront": "no_frontmatter",
        "badyaml": "invalid_yaml",
        "nodesc": "missing_description",
        "binary": "not_utf8",
    }


def test_the_plan_pins_the_commit_and_the_repo_name(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a")})

    plan = build_plan(repo, repo_name="levalencia/agent-god-mode")

    assert (
        plan.commit == git(repo, "rev-parse", "HEAD")
        and plan.repo_name == "levalencia/agent-god-mode"
    )
    assert plan.importable[0].provenance.url.startswith(
        "https://github.com/levalencia/agent-god-mode/blob/" + plan.commit
    )


def test_references_next_to_a_skill_travel_with_it(tmp_path: Path) -> None:
    repo = make_repo(
        tmp_path,
        {
            "a/SKILL.md": GOOD.format(name="a"),
            "a/references/guide.md": "GUIDE",
            "a/scripts/run.sh": "echo hi",
        },
    )

    plan = build_plan(repo, repo_name="o/r")

    assert plan.importable[0].references == {"references/guide.md": "GUIDE"}
    assert plan.importable[0].attachments_skipped == {"sh": 1}


def test_a_name_shared_by_two_files_is_reported_so_the_admin_knows_only_one_can_be_installed(
    tmp_path: Path,
) -> None:
    repo = make_repo(
        tmp_path,
        {
            "x/dup/SKILL.md": GOOD.format(name="dup"),
            "y/dup/SKILL.md": GOOD.format(name="dup"),
            "z/solo/SKILL.md": GOOD.format(name="solo"),
        },
    )

    plan = build_plan(repo, repo_name="o/r")

    assert plan.duplicate_names == {"dup": 2}
    assert len(plan.importable) == 3  # both are importable; the install step refuses the second


def test_the_plan_summary_adds_up(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a"), "b/SKILL.md": "# none\n"})

    plan = build_plan(repo, repo_name="o/r")

    assert plan.total == 2 and len(plan.importable) + len(plan.skipped) == plan.total


def test_the_plan_is_deterministic(tmp_path: Path) -> None:
    repo = make_repo(tmp_path, {f"s{i}/SKILL.md": GOOD.format(name=f"s{i}") for i in range(5)})

    a, b = build_plan(repo, repo_name="o/r"), build_plan(repo, repo_name="o/r")

    assert [i.catalog_id for i in a.importable] == [i.catalog_id for i in b.importable]


def test_the_report_never_contains_skill_text(tmp_path: Path) -> None:
    repo = make_repo(
        tmp_path, {"a/SKILL.md": GOOD.format(name="a").replace("body", "SECRET-BODY-TEXT")}
    )

    assert "SECRET-BODY-TEXT" not in build_plan(repo, repo_name="o/r").report()


def test_the_report_names_the_mode_so_nobody_mistakes_a_dry_run_for_an_import(
    tmp_path: Path,
) -> None:
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a")})
    plan = build_plan(repo, repo_name="o/r")

    assert (
        "DRY RUN" in plan.report(applied=False)
        and "no changes were made" in plan.report(applied=False).lower()
    )
    assert "APPLIED" in plan.report(applied=True)


# ---- apply: writes only when asked, only for the named owner, idempotently ---------------------------------


async def test_a_dry_run_writes_nothing(tmp_path: Path, catalog: CatalogRepository) -> None:
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a")})
    plan = build_plan(repo, repo_name="o/r")

    # building the plan and reporting it must not touch the catalog
    plan.report(applied=False)

    assert (await catalog.list("owner1")).total == 0


async def test_apply_imports_every_importable_skill_as_status_imported(
    tmp_path: Path, catalog: CatalogRepository
) -> None:
    repo = make_repo(
        tmp_path,
        {
            "a/SKILL.md": GOOD.format(name="a"),
            "b/SKILL.md": GOOD.format(name="b"),
            "c/SKILL.md": "# nope\n",
        },
    )
    plan = build_plan(repo, repo_name="o/r")

    result = await apply_plan(plan, catalog, owner_id="owner1")

    assert result.created == 2 and result.already_present == 0
    page = await catalog.list("owner1")
    assert page.total == 2 and {i.status for i in page.items} == {"imported"}


async def test_apply_is_idempotent(tmp_path: Path, catalog: CatalogRepository) -> None:
    repo = make_repo(
        tmp_path, {"a/SKILL.md": GOOD.format(name="a"), "b/SKILL.md": GOOD.format(name="b")}
    )
    plan = build_plan(repo, repo_name="o/r")
    await apply_plan(plan, catalog, owner_id="owner1")

    again = await apply_plan(plan, catalog, owner_id="owner1")

    assert again.created == 0 and again.already_present == 2
    assert (await catalog.list("owner1")).total == 2


async def test_apply_imports_only_for_the_named_owner(
    tmp_path: Path, catalog: CatalogRepository
) -> None:
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a")})
    await apply_plan(build_plan(repo, repo_name="o/r"), catalog, owner_id="owner1")

    assert (await catalog.list("owner1")).total == 1 and (await catalog.list("owner2")).total == 0


async def test_apply_never_scans_or_promotes(tmp_path: Path, catalog: CatalogRepository) -> None:
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a")})
    await apply_plan(build_plan(repo, repo_name="o/r"), catalog, owner_id="owner1")

    entry = (await catalog.list("owner1")).items[0]

    assert entry.status == "imported"
    assert await catalog.scans("owner1", entry.catalog_id) == []


async def test_a_changed_file_in_a_later_commit_becomes_a_new_entry(
    tmp_path: Path, catalog: CatalogRepository
) -> None:
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a")})
    await apply_plan(build_plan(repo, repo_name="o/r"), catalog, owner_id="owner1")
    (repo / "a" / "SKILL.md").write_text(
        GOOD.format(name="a").replace("body", "new body"), encoding="utf-8"
    )
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")

    result = await apply_plan(build_plan(repo, repo_name="o/r"), catalog, owner_id="owner1")

    assert result.created == 1 and (await catalog.list("owner1")).total == 2


async def test_one_failing_entry_does_not_stop_the_rest(
    tmp_path: Path, catalog: CatalogRepository, monkeypatch
) -> None:
    repo = make_repo(
        tmp_path, {"a/SKILL.md": GOOD.format(name="a"), "b/SKILL.md": GOOD.format(name="b")}
    )
    plan = build_plan(repo, repo_name="o/r")
    real_add = catalog.add
    calls = {"n": 0}

    async def flaky(owner, skill):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return await real_add(owner, skill)

    monkeypatch.setattr(catalog, "add", flaky)

    result = await apply_plan(plan, catalog, owner_id="owner1")

    assert result.created == 1 and result.failed == 1


# ---- logging (Luis asked for logging in the tests) ---------------------------------------------------------


def test_building_a_plan_logs_one_summary_event_without_skill_text(tmp_path: Path) -> None:
    repo = make_repo(
        tmp_path,
        {
            "a/SKILL.md": GOOD.format(name="a").replace("body", "SECRET-BODY-TEXT"),
            "b/SKILL.md": "# none\n",
        },
    )
    with capture_logs() as logs:
        build_plan(repo, repo_name="o/r")

    e = next(e for e in logs if e["event"] == "skill_import_planned")
    assert e["total"] == 2 and e["importable"] == 1 and e["skipped"] == 1
    assert "SECRET-BODY-TEXT" not in repr(logs)


async def test_apply_logs_the_outcome(tmp_path: Path, catalog: CatalogRepository) -> None:
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a")})
    with capture_logs() as logs:
        await apply_plan(build_plan(repo, repo_name="o/r"), catalog, owner_id="owner1")

    e = next(e for e in logs if e["event"] == "skill_import_applied")
    assert e["created"] == 1 and e["owner"] == "owner1"


def test_a_refused_source_is_logged_with_the_reason(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    with capture_logs() as logs, pytest.raises(SourceError):
        read_git_commit(plain)

    assert any(
        e["event"] == "skill_import_source_refused" and e["log_level"] == "warning" for e in logs
    )


# ---- the command line --------------------------------------------------------------------------------------


def test_the_cli_defaults_to_a_dry_run_and_requires_an_owner_to_apply() -> None:
    from app.cli.import_skills import parse_args

    args = parse_args(["--source", "/x", "--repo", "o/r"])

    assert args.apply is False and args.owner_email is None


def test_apply_without_an_owner_is_refused() -> None:
    from app.cli.import_skills import parse_args

    with pytest.raises(SystemExit):
        parse_args(["--source", "/x", "--repo", "o/r", "--apply"])


@pytest.mark.parametrize("repo", ["", "noslash", "a/b/c", "a b/c", "../x"])
def test_the_repo_name_must_look_like_owner_slash_name(repo: str) -> None:
    from app.cli.import_skills import parse_args

    with pytest.raises(SystemExit):
        parse_args(["--source", "/x", "--repo", repo])


# ---- the whole command, end to end (the --apply path) -----------------------------------------------------


async def test_the_user_lookup_by_email_is_exact_and_case_insensitive(tmp_path: Path) -> None:
    store = DatabaseStore(f"sqlite+aiosqlite:///{tmp_path / 'u.db'}")
    await store.initialize()
    try:
        created = await store.create_user("levm38", "hash", email="Me@Example.com")

        found = await store.get_user_by_email("  me@example.COM ")
        missing = await store.get_user_by_email("nobody@example.com")

        assert found is not None and found["user_id"] == created["user_id"]
        assert missing is None
    finally:
        await store.close()


async def test_apply_through_the_real_command_imports_for_the_named_user(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from app.cli.import_skills import _run, parse_args

    db = tmp_path / "e2e.db"
    monkeypatch.setenv("COGENTREX_DATABASE_URL", f"sqlite+aiosqlite:///{db}")
    store = DatabaseStore(f"sqlite+aiosqlite:///{db}")
    await store.initialize()
    user = await store.create_user("levm38", "hash", email="me@example.com")
    await store.close()
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a"), "b/SKILL.md": "# none\n"})

    code = await _run(
        parse_args(
            ["--source", str(repo), "--repo", "o/r", "--apply", "--owner-email", "me@example.com"]
        )
    )

    out = capsys.readouterr().out
    assert code == 0 and "APPLIED" in out and "created: 1" in out
    check = DatabaseStore(f"sqlite+aiosqlite:///{db}")
    await check.initialize()
    try:
        catalog = CatalogRepository(check.session_factory, SkillRepository(check.session_factory))
        assert (await catalog.list(user["user_id"])).total == 1
    finally:
        await check.close()


async def test_apply_for_an_unknown_email_is_refused_and_writes_nothing(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from app.cli.import_skills import _run, parse_args

    monkeypatch.setenv("COGENTREX_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'e2e.db'}")
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a")})

    code = await _run(
        parse_args(
            [
                "--source",
                str(repo),
                "--repo",
                "o/r",
                "--apply",
                "--owner-email",
                "ghost@example.com",
            ]
        )
    )

    assert code == 2 and "no user with that email" in capsys.readouterr().out


async def test_a_dry_run_through_the_real_command_never_opens_the_database(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    from app.cli.import_skills import _run, parse_args

    monkeypatch.setenv("COGENTREX_DATABASE_URL", "sqlite+aiosqlite:////nonexistent/dir/never.db")
    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a")})

    code = await _run(parse_args(["--source", str(repo), "--repo", "o/r"]))

    assert code == 0 and "DRY RUN" in capsys.readouterr().out


async def test_a_dirty_source_is_refused_by_the_command_with_exit_code_2(
    tmp_path: Path, capsys
) -> None:
    from app.cli.import_skills import _run, parse_args

    repo = make_repo(tmp_path, {"a/SKILL.md": GOOD.format(name="a")})
    (repo / "a" / "SKILL.md").write_text("edited", encoding="utf-8")

    code = await _run(parse_args(["--source", str(repo), "--repo", "o/r"]))

    assert code == 2 and "REFUSED" in capsys.readouterr().out
