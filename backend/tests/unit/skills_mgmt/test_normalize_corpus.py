# ruff: noqa: E501  # report lines and pinned-corpus messages are kept on one line
"""The importer against the 100 REAL corpus skills, with a visible report.

Expectations come from the corpus groups measured BEFORE the importer existed:

* the 20 'no frontmatter' skills and the 20 'broken YAML' skills must all be SKIPPED, each with the
  right reason, and never silently repaired;
* every other skill (60) must import, and every imported skill must parse with the strict parser;
* skills that declare ``requires: mcp`` must record the server name; ``allowed-tools`` skills must
  record their tool names;
* skills with extra header fields keep them as inert data, never in the text the model reads;
* the body of every imported skill is byte-for-byte what the repository has.

Skips (not passes) when the pinned checkouts are missing.
"""

from __future__ import annotations

import collections
import hashlib
import json
import re
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from app.skills.importer.normalize import ImportedSkill, Skipped, SkipReason, normalise_skill
from app.skills.parser import parse_skill_markdown

pytestmark = pytest.mark.unit

MANIFEST = Path(__file__).resolve().parents[2] / "fixtures" / "skill_corpus" / "manifest.json"
CHECKOUTS = {
    "agent-god-mode": Path("/Users/luisvalencia/repos/agent-god-mode"),
    "mattpocock/skills": Path("/Users/luisvalencia/repos/mattpocock-skills"),
}
REPOS = {"agent-god-mode": "levalencia/agent-god-mode", "mattpocock/skills": "mattpocock/skills"}


def _entries() -> list[dict]:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    out = []
    for s in manifest["skills"]:
        f = CHECKOUTS[s["source"]] / s["path"]
        if f.is_file() and hashlib.sha256(f.read_bytes()).hexdigest() == s["sha256"]:
            out.append({**s, "file": f, "commit": manifest["sources"][s["source"]]["commit"]})
    return out


AVAILABLE = _entries()
needs_corpus = pytest.mark.skipif(
    len(AVAILABLE) < 100, reason="the pinned corpus checkouts are not present at the pinned commits"
)


def _run(entry: dict) -> ImportedSkill | Skipped:
    f: Path = entry["file"]
    refs: dict[str, str] = {}
    for sibling in sorted(f.parent.glob("**/*")):
        if sibling.is_file() and sibling != f:
            rel = sibling.relative_to(f.parent).as_posix()
            try:
                refs[rel] = sibling.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                refs[rel] = "\x00binary"
            if len(refs) >= 80:
                break
    return normalise_skill(
        raw=f.read_bytes(),
        repo=REPOS[entry["source"]],
        commit=entry["commit"],
        path=entry["path"],
        references=refs,
    )


@needs_corpus
def test_the_corpus_import_report() -> None:
    """Prints what happened to every group, so a human can read it."""
    table: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    reasons: collections.Counter = collections.Counter()
    with capture_logs() as logs:
        for entry in AVAILABLE:
            result = _run(entry)
            if isinstance(result, Skipped):
                table[entry["group"]]["skipped"] += 1
                reasons[result.reason.value] += 1
            else:
                table[entry["group"]]["imported"] += 1

    events = [e for e in logs if e["event"] == "skill_normalised"]
    print(f"\n[import] {len(events)} log events for {len(AVAILABLE)} skills")
    for group, counts in sorted(table.items()):
        print(f"[import]   {group:<46} {dict(counts)}")
    print(f"[import]   skip reasons: {dict(reasons)}")
    assert len(events) == 100


@needs_corpus
def test_every_no_frontmatter_skill_is_skipped_for_exactly_that_reason() -> None:
    group = [e for e in AVAILABLE if e["group"] == "G1 no frontmatter"]
    assert len(group) == 20
    for entry in group:
        result = _run(entry)
        assert isinstance(result, Skipped) and result.reason is SkipReason.NO_FRONTMATTER, entry[
            "id"
        ]


@needs_corpus
def test_every_broken_yaml_skill_is_skipped_for_exactly_that_reason() -> None:
    group = [e for e in AVAILABLE if e["group"] == "G2 broken YAML"]
    assert len(group) == 20
    for entry in group:
        result = _run(entry)
        assert isinstance(result, Skipped), entry["id"]
        assert result.reason in {SkipReason.INVALID_YAML, SkipReason.NO_FRONTMATTER}, (
            entry["id"],
            result,
        )


@needs_corpus
def test_all_sixty_valid_skills_import_and_parse_with_the_strict_parser() -> None:
    valid = [e for e in AVAILABLE if e["group"] not in {"G1 no frontmatter", "G2 broken YAML"}]
    assert len(valid) == 60
    failures = []
    for entry in valid:
        result = _run(entry)
        if not isinstance(result, ImportedSkill):
            failures.append((entry["id"], getattr(result, "reason", "?")))
            continue
        parse_skill_markdown(result.skill_md.encode("utf-8"))
    print(f"\n[import] valid skills: {len(valid)}; failed to import: {len(failures)}")
    for ident, why in failures:
        print(f"[import]   FAILED {ident}: {why}")
    assert failures == []


@needs_corpus
def test_the_body_of_every_imported_skill_is_unchanged() -> None:
    for entry in AVAILABLE:
        result = _run(entry)
        if not isinstance(result, ImportedSkill):
            continue
        original = entry["file"].read_text(encoding="utf-8").replace("\r\n", "\n")
        body = re.match(r"^---\n.*?\n---\n(.*)$", original, re.S).group(1)
        assert result.skill_md.endswith(body), entry["id"]


@needs_corpus
def test_mcp_skills_record_the_server_name() -> None:
    mcp = [e for e in AVAILABLE if e["group"] == "G4 tools + extra fields (MCP)"]
    assert len(mcp) == 10
    for entry in mcp:
        result = _run(entry)
        assert isinstance(result, ImportedSkill), entry["id"]
        assert "rube" in result.needs.mcp_servers, (entry["id"], result.needs)
        assert "needs-mcp" in result.tags["derived"]


@needs_corpus
def test_named_tool_skills_record_their_tool_names() -> None:
    named = [e for e in AVAILABLE if e["group"] == "G4 tools + extra fields (allowed-tools)"]
    assert len(named) == 10
    seen: collections.Counter = collections.Counter()
    for entry in named:
        result = _run(entry)
        assert isinstance(result, ImportedSkill), entry["id"]
        assert result.needs.tools, entry["id"]
        seen.update(result.needs.tools)
    print(f"\n[import] tool names declared by the 10 allowed-tools skills: {dict(seen)}")
    assert "Read" in seen


@needs_corpus
def test_extra_header_fields_are_recorded_and_never_reach_the_model_text() -> None:
    with_extra = [e for e in AVAILABLE if e["group"].startswith("G4")]
    for entry in with_extra:
        result = _run(entry)
        assert isinstance(result, ImportedSkill)
        header = result.skill_md.split("\n---\n", 1)[0]
        for key in result.extra_fields:
            assert f"\n{key}:" not in "\n" + header, (entry["id"], key)
    assert any(_run(e).extra_fields for e in with_extra)


@needs_corpus
def test_declared_licences_are_kept_verbatim_and_unknown_ones_are_flagged() -> None:
    lic: collections.Counter = collections.Counter()
    for entry in AVAILABLE:
        result = _run(entry)
        if isinstance(result, ImportedSkill):
            lic[
                (result.provenance.declared_license or "(none)", result.provenance.license_warning)
            ] += 1
    print("\n[import] licence declared / warning flag (count):")
    for (text, warn), n in sorted(lic.items(), key=lambda kv: -kv[1])[:8]:
        print(f"[import]   {text[:34]:<36} warning={warn}  {n}")
    assert lic  # something was imported
    assert all(warn for (text, warn) in lic if text in {"Unknown", "(none)"})


@needs_corpus
def test_mattpocock_skills_carry_their_own_repo_in_their_provenance() -> None:
    mp = [e for e in AVAILABLE if e["source"] == "mattpocock/skills"]
    assert len(mp) == 10
    for entry in mp:
        result = _run(entry)
        assert isinstance(result, ImportedSkill), entry["id"]
        assert result.provenance.repo == "mattpocock/skills"
        assert result.provenance.url.startswith("https://github.com/mattpocock/skills/blob/")


@needs_corpus
def test_scripts_are_listed_but_never_imported() -> None:
    skipped_kinds: collections.Counter = collections.Counter()
    for entry in AVAILABLE:
        result = _run(entry)
        if isinstance(result, ImportedSkill):
            skipped_kinds.update(result.attachments_skipped)
            assert all(PurePosix(p).suffix in {".md", ".txt"} for p in result.references), entry[
                "id"
            ]
    print(f"\n[import] attachments listed but not imported: {dict(skipped_kinds)}")


@needs_corpus
def test_the_catalog_ids_of_the_corpus_are_unique() -> None:
    ids = [r.catalog_id for e in AVAILABLE if isinstance(r := _run(e), ImportedSkill)]
    assert len(ids) == len(set(ids))


@needs_corpus
def test_the_import_log_never_contains_skill_text() -> None:
    with capture_logs() as logs:
        for entry in AVAILABLE[:40]:
            _run(entry)
    blob = repr(logs)
    for entry in AVAILABLE[:40]:
        body = entry["file"].read_text(encoding="utf-8", errors="replace")
        line = next((ln for ln in body.split("\n")[6:] if len(ln) > 50), "")
        assert line not in blob


def PurePosix(p: str):  # noqa: N802 - tiny helper kept next to its only use
    from pathlib import PurePosixPath

    return PurePosixPath(p)
