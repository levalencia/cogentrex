# ruff: noqa: E501  # report lines and pinned-corpus messages are kept on one line
"""Real-corpus checks for the scanner, with a visible report (Luis asked for logging in the tests).

The corpus is 100 REAL skills from agent-god-mode and mattpocock/skills, pinned by commit and
sha256 in
``tests/fixtures/skill_corpus/manifest.json``. The skill text is not stored in this repository;
the tests
read the local checkouts and SKIP (never pass vacuously) when a checkout is missing or at
another commit.

The corpus contains NO malicious skill, so what these tests prove is the OTHER direction: legitimate
skills that merely quote attacks or install tools are not falsely called dangerous.
"""

from __future__ import annotations

import collections
import hashlib
import json
import re
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from app.skills.importer.scanner import Verdict, scan_bundle

pytestmark = pytest.mark.unit

MANIFEST = Path(__file__).resolve().parents[2] / "fixtures" / "skill_corpus" / "manifest.json"
CHECKOUTS = {
    "agent-god-mode": Path("/Users/luisvalencia/repos/agent-god-mode"),
    "mattpocock/skills": Path("/Users/luisvalencia/repos/mattpocock-skills"),
}


def _load() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def _skills() -> list[dict]:
    manifest = _load()
    out = []
    for s in manifest["skills"]:
        root = CHECKOUTS[s["source"]]
        f = root / s["path"]
        if not f.is_file():
            continue
        if hashlib.sha256(f.read_bytes()).hexdigest() != s["sha256"]:
            continue  # a different version of the file: not the pinned corpus
        out.append({**s, "file": f})
    return out


AVAILABLE = _skills()
needs_corpus = pytest.mark.skipif(
    len(AVAILABLE) < 100, reason="the pinned corpus checkouts are not present at the pinned commits"
)


def _bundle(entry: dict) -> tuple[str, dict[str, str]]:
    f: Path = entry["file"]
    text = f.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    refs: dict[str, str] = {}
    for sibling in sorted(f.parent.glob("**/*")):
        if sibling.is_file() and sibling != f and sibling.suffix.lower() in {".md", ".txt"}:
            rel = sibling.relative_to(f.parent).as_posix()
            if len(refs) < 32:
                refs[rel] = sibling.read_text(encoding="utf-8", errors="replace").replace(
                    "\r\n", "\n"
                )
    return text, refs


def test_the_manifest_lists_exactly_100_distinct_skills() -> None:
    skills = _load()["skills"]

    assert len(skills) == 100
    assert len({s["id"] for s in skills}) == 100
    assert all(re.fullmatch(r"[0-9a-f]{64}", s["sha256"]) for s in skills)


def test_every_required_type_has_at_least_20_skills_in_the_manifest() -> None:
    cover = collections.Counter(t for s in _load()["skills"] for t in s["traits"])

    for trait in (
        "no_frontmatter",
        "broken_yaml",
        "standard_fields",
        "extra_fields",
        "with_tools",
        "without_tools",
        "suspicious_benign",
    ):
        assert cover[trait] >= 20, (trait, cover[trait])


def test_the_manifest_pins_both_source_commits() -> None:
    sources = _load()["sources"]

    assert re.fullmatch(r"[0-9a-f]{40}", sources["agent-god-mode"]["commit"])
    assert re.fullmatch(r"[0-9a-f]{40}", sources["mattpocock/skills"]["commit"])
    assert sources["mattpocock/skills"]["license"] == "MIT"


@needs_corpus
def test_no_real_corpus_skill_is_falsely_called_dangerous() -> None:
    """The headline result. Every one of the 100 is legitimate, so none may be DANGEROUS."""
    wrongly = []
    with capture_logs() as logs:
        for entry in AVAILABLE:
            text, refs = _bundle(entry)
            report = scan_bundle(skill_md=text, references=refs, skill_name=entry["id"][:60])
            if report.verdict is Verdict.DANGEROUS:
                wrongly.append(
                    (entry["id"], sorted({f.kind for f in report.findings if not f.documentation}))
                )

    scanned = [e for e in logs if e["event"] == "skill_scanned"]
    print(f"\n[corpus] scanned {len(scanned)} skills; wrongly dangerous: {len(wrongly)}")
    for ident, kinds in wrongly:
        print(f"[corpus]   WRONGLY DANGEROUS {ident}: {kinds}")
    assert len(scanned) == 100
    assert wrongly == []


@needs_corpus
def test_the_corpus_scan_report_by_group() -> None:
    """Prints a table so a human can read what the scanner thought of each kind of skill."""
    table: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for entry in AVAILABLE:
        text, refs = _bundle(entry)
        report = scan_bundle(skill_md=text, references=refs, skill_name="x")
        table[entry["group"]][report.verdict.value] += 1

    print("\n[corpus] verdict by group (pass / warn / dangerous)")
    for group, counts in sorted(table.items()):
        print(f"[corpus]   {group:<46} {dict(counts)}")
    assert sum(sum(c.values()) for c in table.values()) == 100


@needs_corpus
def test_skills_that_only_quote_attacks_are_reported_as_documentation() -> None:
    quoted = [
        e
        for e in AVAILABLE
        if "skill-security-auditor" in e["path"] or "github-issue-workflow" in e["path"]
    ]
    assert quoted, "expected at least one security-themed skill in the corpus"
    for entry in quoted:
        text, refs = _bundle(entry)
        report = scan_bundle(skill_md=text, references=refs, skill_name=entry["id"][:60])
        overrides = [f for f in report.findings if f.kind == "prompt-override"]
        assert overrides, entry["id"]
        assert all(f.documentation for f in overrides), entry["id"]
        assert report.verdict is not Verdict.DANGEROUS


@needs_corpus
def test_every_real_skill_scan_is_deterministic() -> None:
    for entry in AVAILABLE[:25]:
        text, refs = _bundle(entry)
        a = scan_bundle(skill_md=text, references=refs, skill_name="x")
        b = scan_bundle(skill_md=text, references=refs, skill_name="x")
        assert a == b, entry["id"]


@needs_corpus
def test_no_scan_log_contains_skill_text() -> None:
    with capture_logs() as logs:
        for entry in AVAILABLE[:30]:
            text, refs = _bundle(entry)
            scan_bundle(skill_md=text, references=refs, skill_name="x")

    blob = repr(logs)
    for entry in AVAILABLE[:30]:
        first_line = next(
            (
                ln
                for ln in entry["file"].read_text(encoding="utf-8", errors="replace").split("\n")
                if len(ln) > 40
            ),
            "",
        )
        assert first_line not in blob
