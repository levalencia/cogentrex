"""Migrations must run on PostgreSQL as well as SQLite.

The suite's migration tests run on SQLite, which accepts functions PostgreSQL does not. Migration 32
shipped a CHECK using ``instr(repo, char(10))``: valid SQLite, a syntax error on Postgres. It was
caught only by running the candidate image against a throwaway Postgres, which is slow and manual.
This test catches the same class of bug in milliseconds.

It scans the SQL text a migration or an ORM model hands to the database for functions that exist in
only one engine. It cannot prove portability (only a real Postgres can), so it is a guard, not a
substitute for the preflight.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

BACKEND = Path(__file__).parents[2]
# (pattern, why it is a problem). Word-boundary matched so prose does not trigger.
SQLITE_ONLY = [
    (r"\binstr\s*\(", "instr() exists in SQLite only; PostgreSQL has position()/strpos()"),
    (r"\bchar\s*\(\s*\d+\s*\)", "char(N) is a SQLite function; in PostgreSQL char(N) is a TYPE"),
    (r"\biif\s*\(", "iif() is SQLite only; use CASE WHEN"),
    (r"\bglob\b", "GLOB is SQLite only; use LIKE"),
    (r"\bifnull\s*\(", "ifnull() is SQLite/MySQL only; use COALESCE"),
    (r"\bdatetime\s*\(\s*'now'", "datetime('now') is SQLite only; use CURRENT_TIMESTAMP"),
    (r"\bAUTOINCREMENT\b", "AUTOINCREMENT is SQLite only"),
]
POSTGRES_ONLY = [
    (
        r"\bchr\s*\(",
        "chr() is PostgreSQL only here; a literal newline inside the quotes works in both",
    ),
    (r"\bposition\s*\(.*\bin\b", "position(x in y) is PostgreSQL only here"),
    (r"::\w+", "a ::cast is PostgreSQL only; use CAST(x AS type)"),
    (r"\bILIKE\b", "ILIKE is PostgreSQL only"),
]


def _migration_files() -> list[Path]:
    return sorted((BACKEND / "alembic" / "versions").glob("20260930_3*.py"))


def _check_constraint_texts(source: str) -> list[str]:
    """The string literals that follow CheckConstraint( or server_default= / text( in the file."""
    texts: list[str] = []
    for match in re.finditer(r"CheckConstraint\(\s*((?:\"[^\"]*\"\s*)+|(?:'[^']*'\s*)+)", source):
        texts.append(
            " ".join(
                re.findall(r"\"([^\"]*)\"|'([^']*)'", match.group(1))
                and re.findall(r"\"([^\"]*)\"", match.group(1))
            )
        )
    return texts


@pytest.mark.parametrize("path", _migration_files(), ids=lambda p: p.name)
def test_migration_check_constraints_use_no_engine_specific_functions(path: Path) -> None:
    texts = _check_constraint_texts(path.read_text(encoding="utf-8"))

    for text in texts:
        for pattern, why in SQLITE_ONLY + POSTGRES_ONLY:
            assert not re.search(pattern, text, re.I), f"{path.name}: {why}\n  in: {text[:140]}"


def test_the_orm_model_checks_for_skill_tables_use_no_engine_specific_functions() -> None:
    source = (BACKEND / "app" / "services" / "db_store.py").read_text(encoding="utf-8")
    start = source.index("class SkillCatalogRow")
    end = source.index("class ProjectSkillPinRow")
    texts = _check_constraint_texts(source[start:end])

    assert texts, "the guard found no CHECK constraints: its pattern no longer matches the code"
    for text in texts:
        for pattern, why in SQLITE_ONLY + POSTGRES_ONLY:
            assert not re.search(pattern, text, re.I), f"db_store.py: {why}\n  in: {text[:140]}"


def test_the_guard_itself_catches_the_bug_it_was_written_for() -> None:
    bad = 'CheckConstraint("length(repo) > 3 AND instr(repo, char(10)) = 0", name="x")'

    texts = _check_constraint_texts(bad)

    assert texts and any(re.search(p, texts[0], re.I) for p, _ in SQLITE_ONLY)


def test_the_guard_does_not_flag_the_portable_form() -> None:
    good = 'CheckConstraint("repo NOT LIKE \'%\n%\'", name="x")'

    texts = _check_constraint_texts(good)

    assert not any(re.search(p, t, re.I) for t in texts for p, _ in SQLITE_ONLY + POSTGRES_ONLY)
