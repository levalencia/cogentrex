# ruff: noqa: E501  # skill text and expectations are kept on one line so each case reads as one fact
"""Importer: turn a third-party SKILL.md (any header shape) into a Cogentrex catalog entry.

Contract, written before the code:

* the BODY is never changed (the instructions are what the model reads);
* the header is translated: standard-spec fields are kept as data, Cogentrex's own fields are used when
  present, unknown fields are RECORDED as inert metadata (never rejected, never sent to the model);
* the produced ``SKILL.md`` always parses with the real strict ``parse_skill_markdown``;
* provenance is certain (repo, commit, path, hash); declared author/licence are copied verbatim and only
  when present; ``unknown`` is a legal value and is never filled in;
* tags are deterministic: declared, collection, derived. No model, no randomness;
* needs are described, never granted: an MCP server name, or tool names from ``allowed-tools``;
* a file that cannot be imported is SKIPPED WITH A REASON, never repaired silently;
* every import writes a structured log event and never logs the skill text.
"""

from __future__ import annotations

import pytest
from structlog.testing import capture_logs

from app.skills.importer.normalize import (
    ImportedSkill,
    Skipped,
    SkipReason,
    normalise_skill,
)
from app.skills.parser import parse_skill_markdown

pytestmark = pytest.mark.unit

REPO = "levalencia/agent-god-mode"
COMMIT = "a" * 40


def run(
    text: str, path: str = "organized-skills/demo/SKILL.md", refs: dict[str, str] | None = None
):
    return normalise_skill(
        raw=text.encode("utf-8"),
        repo=REPO,
        commit=COMMIT,
        path=path,
        references=refs or {},
    )


def ok(text: str, **kw) -> ImportedSkill:
    result = run(text, **kw)
    assert isinstance(result, ImportedSkill), result
    return result


def skipped(text: str, **kw) -> Skipped:
    result = run(text, **kw)
    assert isinstance(result, Skipped), result
    return result


STANDARD = "---\nname: pdf-tools\ndescription: Extract PDF text. Use when handling PDFs.\n---\n# PDF\nDo the thing.\n"


# ---- the header is translated; the body is not ------------------------------------------------------


def test_a_standard_skill_is_imported_and_the_result_parses_with_the_strict_parser() -> None:
    skill = ok(STANDARD)

    parsed = parse_skill_markdown(skill.skill_md.encode("utf-8"))
    assert parsed.name == "pdf-tools"
    assert parsed.description.startswith("Extract PDF text")


def test_the_instruction_body_is_byte_for_byte_unchanged() -> None:
    body = "# PDF\n\nStep 1: read.\n\n```py\nprint('x')\n```\n\nTrailing  spaces   kept.\n"
    skill = ok(f"---\nname: pdf-tools\ndescription: d\n---\n{body}")

    assert skill.skill_md.endswith(body)


def test_a_missing_version_gets_a_derived_one_tied_to_the_commit() -> None:
    parsed = parse_skill_markdown(ok(STANDARD).skill_md.encode("utf-8"))

    assert parsed.version == f"0.0.0+agm.{COMMIT[:7]}"


def test_a_declared_version_is_kept() -> None:
    skill = ok("---\nname: x\ndescription: d\nversion: 2.1.0\n---\nbody\n")

    assert parse_skill_markdown(skill.skill_md.encode("utf-8")).version == "2.1.0"


def test_a_version_inside_metadata_is_used() -> None:
    skill = ok('---\nname: x\ndescription: d\nmetadata:\n  version: "3.0"\n---\nbody\n')

    assert parse_skill_markdown(skill.skill_md.encode("utf-8")).version == "3.0"


# ---- unknown / extra fields are data, never an error and never sent to the model ---------------------


def test_unknown_header_fields_are_recorded_not_rejected() -> None:
    skill = ok(
        "---\nname: x\ndescription: d\nlicense: MIT\ndomain: backend\ntype: guide\nintent: build\n---\nbody\n"
    )

    assert skill.extra_fields["domain"] == "backend"
    assert skill.extra_fields["type"] == "guide"
    assert skill.extra_fields["intent"] == "build"
    parse_skill_markdown(skill.skill_md.encode("utf-8"))  # still valid


def test_extra_fields_never_reach_the_skill_text_the_model_reads() -> None:
    skill = ok("---\nname: x\ndescription: d\ndomain: SECRET-INSTRUCTION-DO-EVIL\n---\nbody\n")

    assert "SECRET-INSTRUCTION-DO-EVIL" not in skill.skill_md


def test_extra_field_values_are_bounded() -> None:
    skill = ok("---\nname: x\ndescription: d\nnotes: " + "z" * 5000 + "\n---\nbody\n")

    assert len(skill.extra_fields["notes"]) <= 500


def test_nested_extra_fields_are_flattened_to_short_text() -> None:
    skill = ok("---\nname: x\ndescription: d\nmetadata:\n  hermes:\n    tags: [a, b]\n---\nbody\n")

    assert isinstance(skill.extra_fields["metadata"], str)
    assert len(skill.extra_fields["metadata"]) <= 500


def test_at_most_32_extra_fields_are_kept() -> None:
    header = "".join(f"k{i}: v\n" for i in range(60))
    skill = ok(f"---\nname: x\ndescription: d\n{header}---\nbody\n")

    assert len(skill.extra_fields) <= 32


# ---- names --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("PDF Tools", "pdf-tools"),
        ("pdf_tools", "pdf-tools"),
        ("  Spaces  ", "spaces"),
        ("Already-Good", "already-good"),
        ("a" * 90, "a" * 64),
        ("UPPER", "upper"),
        ("with.dots", "with.dots"),
    ],
)
def test_names_become_valid_lowercase_identifiers(raw: str, expected: str) -> None:
    skill = ok(f"---\nname: {raw!r}\ndescription: d\n---\nbody\n")

    assert parse_skill_markdown(skill.skill_md.encode("utf-8")).name == expected


def test_a_name_that_is_all_symbols_is_skipped_with_a_reason() -> None:
    assert (
        skipped("---\nname: '!!!'\ndescription: d\n---\nbody\n").reason is SkipReason.INVALID_NAME
    )


def test_a_missing_name_falls_back_to_the_folder_name() -> None:
    skill = ok("---\ndescription: d\n---\nbody\n", path="organized-skills/my-folder/SKILL.md")

    assert parse_skill_markdown(skill.skill_md.encode("utf-8")).name == "my-folder"


def test_a_prefixed_folder_name_is_not_used_when_the_header_has_a_name() -> None:
    skill = ok(
        "---\nname: tdd\ndescription: d\n---\nbody\n",
        path="organized-skills/02-development-tdd/SKILL.md",
    )

    assert parse_skill_markdown(skill.skill_md.encode("utf-8")).name == "tdd"


def test_the_catalog_id_is_unique_per_path_even_when_names_collide() -> None:
    a = ok(STANDARD, path="organized-skills/a/review/SKILL.md")
    b = ok(STANDARD, path="organized-skills/b/review/SKILL.md")

    assert a.catalog_id != b.catalog_id
    assert a.display_name == b.display_name == "pdf-tools"


def test_the_same_path_and_content_always_gives_the_same_catalog_id() -> None:
    assert ok(STANDARD).catalog_id == ok(STANDARD).catalog_id


# ---- files that cannot be imported are skipped with a reason, never repaired ---------------------------


def test_no_frontmatter_is_skipped_with_that_reason() -> None:
    assert skipped("# Just markdown\n\nNo header.\n").reason is SkipReason.NO_FRONTMATTER


def test_broken_yaml_is_skipped_with_that_reason() -> None:
    result = skipped("---\nname: x\ndescription: a: b: c\n bad: [\n---\nbody\n")

    assert result.reason is SkipReason.INVALID_YAML
    assert result.detail  # says what the parser complained about, briefly


def test_a_missing_description_is_skipped() -> None:
    assert skipped("---\nname: x\n---\nbody\n").reason is SkipReason.MISSING_DESCRIPTION


def test_an_empty_body_is_skipped() -> None:
    assert skipped("---\nname: x\ndescription: d\n---\n\n   \n").reason is SkipReason.EMPTY_BODY


def test_invalid_utf8_is_skipped() -> None:
    result = normalise_skill(
        raw=b"---\nname: x\ndescription: d\n---\n\xff\xfe\xfa body\n",
        repo=REPO,
        commit=COMMIT,
        path="x/SKILL.md",
        references={},
    )

    assert isinstance(result, Skipped) and result.reason is SkipReason.NOT_UTF8


def test_a_file_over_the_size_limit_is_skipped() -> None:
    assert (
        skipped("---\nname: x\ndescription: d\n---\n" + "a" * 300_000).reason
        is SkipReason.TOO_LARGE
    )


def test_crlf_line_endings_are_normalised_not_skipped() -> None:
    skill = ok("---\r\nname: x\r\ndescription: d\r\n---\r\nbody line\r\n")

    assert "\r" not in skill.skill_md


def test_a_description_over_2000_chars_is_truncated_not_skipped() -> None:
    skill = ok("---\nname: x\ndescription: " + "d" * 3000 + "\n---\nbody\n")

    assert len(parse_skill_markdown(skill.skill_md.encode("utf-8")).description) <= 2000


def test_a_multiline_folded_description_becomes_one_line() -> None:
    skill = ok("---\nname: x\ndescription: >\n  First part\n  second part\n---\nbody\n")

    assert (
        parse_skill_markdown(skill.skill_md.encode("utf-8")).description == "First part second part"
    )


def test_a_skipped_file_names_its_path_for_the_report() -> None:
    result = skipped("no header", path="organized-skills/x/SKILL.md")

    assert result.path == "organized-skills/x/SKILL.md"


# ---- provenance: certain, declared, credited -----------------------------------------------------------


def test_import_provenance_is_always_recorded() -> None:
    skill = ok(STANDARD)

    assert skill.provenance.repo == REPO
    assert skill.provenance.commit == COMMIT
    assert skill.provenance.path == "organized-skills/demo/SKILL.md"
    assert len(skill.provenance.file_sha256) == 64
    assert (
        skill.provenance.url
        == f"https://github.com/{REPO}/blob/{COMMIT}/organized-skills/demo/SKILL.md"
    )


def test_declared_author_and_license_are_copied_verbatim() -> None:
    skill = ok(
        "---\nname: x\ndescription: d\nauthor: Ada Lovelace\nlicense: Apache-2.0\n---\nbody\n"
    )

    assert skill.provenance.declared_author == "Ada Lovelace"
    assert skill.provenance.declared_license == "Apache-2.0"


def test_an_author_nested_in_metadata_is_found() -> None:
    skill = ok("---\nname: x\ndescription: d\nmetadata:\n  author: example-org\n---\nbody\n")

    assert skill.provenance.declared_author == "example-org"


def test_missing_author_and_license_stay_unknown_never_invented() -> None:
    skill = ok(STANDARD)

    assert skill.provenance.declared_author is None
    assert skill.provenance.declared_license is None
    assert skill.provenance.quality == "unknown"


def test_the_literal_license_unknown_is_kept_as_declared_and_flagged() -> None:
    skill = ok("---\nname: x\ndescription: d\nlicense: Unknown\n---\nbody\n")

    assert skill.provenance.declared_license == "Unknown"
    assert skill.provenance.license_warning is True


def test_a_known_license_has_no_warning() -> None:
    assert (
        ok("---\nname: x\ndescription: d\nlicense: MIT\n---\nbody\n").provenance.license_warning
        is False
    )


def test_no_license_at_all_is_also_a_warning() -> None:
    assert ok(STANDARD).provenance.license_warning is True


def test_a_declared_author_makes_the_quality_declared_not_credited() -> None:
    assert (
        ok("---\nname: x\ndescription: d\nauthor: A\n---\nbody\n").provenance.quality == "declared"
    )


def test_the_content_hash_changes_when_the_file_changes() -> None:
    assert ok(STANDARD).provenance.file_sha256 != ok(STANDARD + "more\n").provenance.file_sha256


# ---- tags: deterministic ----------------------------------------------------------------------------------


def test_declared_tags_are_normalised_and_deduplicated() -> None:
    skill = ok("---\nname: x\ndescription: d\ntags: [SEO, Lead Generation, seo]\n---\nbody\n")

    assert skill.tags["declared"] == ("lead-generation", "seo")


def test_a_scalar_dash_tag_is_understood() -> None:
    skill = ok("---\nname: x\ndescription: d\ntags: '- azure-devops'\n---\nbody\n")

    assert "azure-devops" in skill.tags["declared"]


def test_the_collection_is_a_tag() -> None:
    skill = ok(STANDARD, path="organized-skills/marketing-skill/seo-audit/SKILL.md")

    assert "marketing-skill" in skill.tags["collection"]


def test_a_flat_skill_has_no_collection_tag() -> None:
    assert ok(STANDARD, path="organized-skills/demo/SKILL.md").tags["collection"] == ()


def test_the_lifecycle_tier_is_a_tag() -> None:
    skill = ok(STANDARD, path="skills/test-driven-development/SKILL.md")

    assert "lifecycle" in skill.tags["derived"]


def test_a_domain_skill_is_tagged_domain() -> None:
    assert "domain" in ok(STANDARD, path="organized-skills/demo/SKILL.md").tags["derived"]


def test_the_automation_suffix_derives_a_tag() -> None:
    skill = ok("---\nname: slack-automation\ndescription: d\n---\nbody\n")

    assert "automation" in skill.tags["derived"]


def test_a_skill_with_attachments_is_tagged() -> None:
    skill = ok(STANDARD, refs={"references/a.md": "A"})

    assert "has-references" in skill.tags["derived"]


def test_tags_are_bounded_to_32_of_64_characters() -> None:
    many = ", ".join(f"tag{i}" for i in range(80))
    skill = ok(f"---\nname: x\ndescription: d\ntags: [{many}, {'t' * 200}]\n---\nbody\n")

    flat = [t for group in skill.tags.values() for t in group]
    assert len(flat) <= 32 + 8
    assert all(len(t) <= 64 for t in flat)


def test_tags_are_identical_on_every_run() -> None:
    assert ok(STANDARD).tags == ok(STANDARD).tags


# ---- needs: described, never granted ------------------------------------------------------------------


def test_an_mcp_requirement_is_recorded_by_server_name() -> None:
    skill = ok("---\nname: x\ndescription: d\nrequires:\n  mcp: [rube]\n---\nbody\n")

    assert skill.needs.mcp_servers == ("rube",)
    assert "needs-mcp" in skill.tags["derived"]


def test_allowed_tools_as_a_list_are_recorded() -> None:
    skill = ok("---\nname: x\ndescription: d\nallowed-tools:\n  - Read\n  - Grep\n---\nbody\n")

    assert skill.needs.tools == ("Grep", "Read")


def test_allowed_tools_as_a_string_are_recorded() -> None:
    skill = ok("---\nname: x\ndescription: d\nallowed-tools: Read Bash(git *) Grep\n---\nbody\n")

    assert skill.needs.tools == ("Bash", "Grep", "Read")


def test_a_skill_with_no_requirements_has_empty_needs() -> None:
    skill = ok(STANDARD)

    assert skill.needs.mcp_servers == () and skill.needs.tools == ()


def test_needs_never_grant_a_tool() -> None:
    skill = ok("---\nname: x\ndescription: d\nallowed-tools: Bash\n---\nbody\n")

    assert parse_skill_markdown(skill.skill_md.encode("utf-8")).required_capability_ids == ()


def test_an_mcp_server_name_is_validated() -> None:
    skill = ok(
        "---\nname: x\ndescription: d\nrequires:\n  mcp: ['rube', '../evil', 'ok-server']\n---\nbody\n"
    )

    assert skill.needs.mcp_servers == ("ok-server", "rube")


# ---- references: text only; scripts and binaries are listed, not imported -------------------------------


def test_text_references_are_imported() -> None:
    skill = ok(STANDARD, refs={"references/a.md": "A", "notes.txt": "N"})

    assert skill.references == {"notes.txt": "N", "references/a.md": "A"}


def test_scripts_and_binaries_are_not_imported_but_are_listed() -> None:
    skill = ok(
        STANDARD, refs={"scripts/run.py": "print(1)", "bin/tool.sh": "echo", "font.ttf": "x"}
    )

    assert skill.references == {}
    assert skill.attachments_skipped == {"py": 1, "sh": 1, "ttf": 1}


def test_a_reference_with_a_path_escape_is_dropped() -> None:
    skill = ok(STANDARD, refs={"../../etc/passwd": "x", "ok.md": "fine"})

    assert skill.references == {"ok.md": "fine"}
    assert skill.dropped_references == ("../../etc/passwd",)


def test_references_are_capped_at_32_and_64kb() -> None:
    refs = {f"r{i:02}.md": "x" for i in range(40)}
    refs["big.md"] = "a" * 70_000
    skill = ok(STANDARD, refs=refs)

    assert len(skill.references) <= 32
    assert "big.md" not in skill.references


def test_the_references_header_lists_exactly_what_was_imported() -> None:
    skill = ok(STANDARD, refs={"references/a.md": "A", "scripts/x.py": "y"})

    parsed = parse_skill_markdown(skill.skill_md.encode("utf-8"))
    assert parsed.references == ("references/a.md",)


# ---- idempotence and logging ---------------------------------------------------------------------------


def test_normalising_twice_gives_identical_results() -> None:
    assert ok(STANDARD) == ok(STANDARD)


def test_an_imported_skill_normalises_to_itself() -> None:
    first = ok(STANDARD)
    second = ok(first.skill_md)

    assert second.skill_md == first.skill_md


def test_an_import_logs_one_event_with_counts_and_no_skill_text() -> None:
    with capture_logs() as logs:
        ok("---\nname: x\ndescription: SECRET-DESCRIPTION-TEXT\n---\nSECRET-BODY-TEXT\n")

    events = [e for e in logs if e["event"] == "skill_normalised"]
    assert len(events) == 1
    assert events[0]["outcome"] == "imported"
    assert events[0]["path"] == "organized-skills/demo/SKILL.md"
    assert "SECRET-BODY-TEXT" not in repr(logs) and "SECRET-DESCRIPTION-TEXT" not in repr(logs)


def test_a_skip_logs_the_reason_at_info_level() -> None:
    with capture_logs() as logs:
        run("no header at all")

    e = next(e for e in logs if e["event"] == "skill_normalised")
    assert e["outcome"] == "skipped" and e["reason"] == "no_frontmatter"
    assert e["log_level"] == "info"
