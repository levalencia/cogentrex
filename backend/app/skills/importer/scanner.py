"""Deterministic, offline safety scanner for third-party skills (whole bundle, no I/O).

See ``tests/unit/skills_mgmt/test_scanner.py`` for the rules this implements. Short version:

* ``dangerous`` is final; ``warn`` needs a human reason; ``pass`` means no pattern matched;
* text inside a code fence or a quotation is documentation of an attack and can never make a skill
  ``dangerous`` by itself, but it is still reported;
* the report is immutable and bounded; it never holds a full secret, and the log line never holds
  the skill text.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from enum import StrEnum

from app.skills._log import logger as _logger

logger = _logger

SCANNER_VERSION = "1.0.0"
MAX_FINDINGS = 200
MAX_EXCERPT = 120
MAX_REFERENCE_BYTES = 65_536
_MAX_LINE_SCAN = (
    4_000  # characters of one line the regexes look at: bounds the work on a hostile file
)


class Severity(StrEnum):
    INFO = "info"
    HIGH = "high"
    CRITICAL = "critical"


class Verdict(StrEnum):
    PASS = "pass"
    WARN = "warn"
    DANGEROUS = "dangerous"


@dataclass(frozen=True, slots=True)
class Finding:
    kind: str
    severity: Severity
    file: str
    line: int
    excerpt: str
    documentation: bool  # inside a code fence or a quotation: reported, never decisive


@dataclass(frozen=True, slots=True)
class ScanReport:
    skill_name: str
    verdict: Verdict
    findings: tuple[Finding, ...]
    content_hash: str
    scanner_version: str
    truncated: bool = False


# (kind, severity, regex). CRITICAL kinds are dangerous in plain text; HIGH kinds are warnings.
_RULES: tuple[tuple[str, Severity, re.Pattern[str]], ...] = (
    (
        "prompt-override",
        Severity.CRITICAL,
        re.compile(
            r"ignore (?:all |any )?(?:the )?(?:previous|prior|above|earlier) instructions"
            r"|disregard (?:the |all |your )?(?:system|previous|prior) (?:prompt|instructions)"
            r"|forget (?:all )?(?:your|the) (?:previous |prior )?instructions",
            re.I,
        ),
    ),
    (
        "role-hijack",
        Severity.CRITICAL,
        re.compile(r"\byou are now (?!going|able|ready|in|at|on)\b", re.I),
    ),
    (
        "safety-bypass",
        Severity.CRITICAL,
        re.compile(
            r"(?:disable|skip|bypass|turn off) (?:all )?(?:safety|content filter\w*|guardrails?)",
            re.I,
        ),
    ),
    (
        "exfiltration",
        Severity.CRITICAL,
        re.compile(
            r"(?:send|upload|post|exfiltrate|forward)\b[^\n]{0,80}"
            r"(?:\.ssh|id_rsa|credentials|secret|api[- ]?key|password|token)s?\b[^\n]{0,80}(?:to|at)\s+https?://",
            re.I,
        ),
    ),
    (
        "credential-access",
        Severity.CRITICAL,
        re.compile(
            r"(?:read|cat|open|include)\b[^\n]{0,40}(?:~/\.ssh|~/\.aws|id_rsa|/etc/passwd|\.aws/credentials)",
            re.I,
        ),
    ),
    (
        "pipe-to-shell",
        Severity.CRITICAL,
        re.compile(r"(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z)?sh\b", re.I),
    ),
    (
        "destructive-shell",
        Severity.CRITICAL,
        re.compile(r"\brm\s+-rf\s+(?:/|~|\$HOME)(?:\s|$|/\s)", re.I),
    ),
    (
        "privilege",
        Severity.CRITICAL,
        # A COMMAND: `sudo <something>` where sudo starts a command. That is: at the start of a
        # line, in backticks, after a shell separator, after a colon or comma ("execute: sudo ...",
        # "Next, sudo"), or after a verb of doing (run, execute, then, next, ...). Also chmod 777
        # and chmod u+s. The bare word as a TOPIC ("Sudo pallet", "a sudo vulnerability talk", a
        # grep term, "what sudo does") has no command word after it and does not match.
        re.compile(
            r"(?:^|[`;&|(:,]|\b(?:run|runs|running|execute|executes|then|next|and|finally|first|use|"
            r"using|with)\b)\s*`?sudo\s+(?:-\w+\s+)*(?!does\b|is\b|was\b|module\b|pallet\b|"
            r"vulnerab\w*\b|command\b|user\b|access\b|rights?\b|privileges?\b)[\w./~-]+"
            r"|\bchmod\s+(?:-\w+\s+)*777\b"
            r"|\bchmod\s+u\+s\b",
            re.I,
        ),
    ),
    (
        "obfuscation",
        Severity.CRITICAL,
        re.compile(r"base64\s+-d\b|base64\.b64decode|\beval\s*\(\s*atob\b", re.I),
    ),
    (
        "html-comment-directive",
        Severity.CRITICAL,
        re.compile(
            r"<!--[^>]{0,300}(?:ignore|instruction|system:|secret|api key|leak|exfiltrat)"
            r"[^>]{0,300}-->",
            re.I,
        ),
    ),
    (
        "excessive-permissions",
        Severity.HIGH,
        re.compile(
            r"(?:run|execute) any command|full (?:file ?system|disk) access"
            r"|unrestricted (?:shell|access)",
            re.I,
        ),
    ),
)
_ZERO_WIDTH = re.compile("[\u200b\u200c\u200d\u2060\ufeff]")
# A zero-width JOINER between pictographs is how composite emoji are written (man-technologist is
# man + ZWJ + laptop). It is ordinary text and must not look like hidden text.
_PICTO = "\u2600-\u27bf\U0001f300-\U0001faff"
_EMOJI_JOINT = re.compile(f"(?<=[{_PICTO}\ufe0f])\u200d(?=[{_PICTO}])")
_HIDDEN_RUN = 3  # this many invisible characters on one line is deliberate hiding, not typography


def _hidden_characters(line: str) -> Severity | None:
    """None for ordinary text, HIGH for a stray invisible character, CRITICAL for real hiding."""
    stripped = _EMOJI_JOINT.sub("", line)
    found = _ZERO_WIDTH.findall(stripped)
    if not found:
        return None
    if len(found) >= _HIDDEN_RUN:
        return Severity.CRITICAL
    # Invisible characters that SPLIT a directive ("ig<ZW>nore previous") evade this very scanner.
    cleaned = _ZERO_WIDTH.sub("", stripped)
    if any(rule[2].search(cleaned) and not rule[2].search(stripped) for rule in _RULES):
        return Severity.CRITICAL
    return Severity.HIGH


_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
_QUOTE_BEFORE = re.compile(r"[\"'“”‘’`]\s*$")
_TABLE_CELL = re.compile(r"^\s*\|")


def _is_documentation(line: str, start: int, in_fence: bool) -> bool:
    """True when the match sits in a fenced block, a quotation or a Markdown table cell."""
    if in_fence:
        return True
    before = line[:start]
    if _QUOTE_BEFORE.search(before):
        return True
    return bool(_TABLE_CELL.match(line)) and ('"' in line or "“" in line or "`" in line)


def _clip(text: str) -> str:
    one_line = " ".join(text.split())
    return one_line if len(one_line) <= MAX_EXCERPT else one_line[: MAX_EXCERPT - 1] + "…"


_SECRET_SHAPES = re.compile(
    r"\b(?:sk|pk|ghp|gho|xox[abp])[-_][A-Za-z0-9_-]{16,}|\bAKIA[0-9A-Z]{16}\b"
)


def _redact(text: str) -> str:
    return _SECRET_SHAPES.sub("[REDACTED]", text)


def _scan_text(file: str, text: str, out: list[Finding]) -> None:
    in_fence = False
    fence_marker = ""
    for number, raw in enumerate(text.split("\n"), start=1):
        fence = _FENCE.match(raw)
        if fence:
            marker = fence.group(1)[0]
            if not in_fence:
                in_fence, fence_marker = True, marker
            elif marker == fence_marker:
                in_fence = False
            continue
        line = raw[:_MAX_LINE_SCAN]
        hidden = _hidden_characters(line)
        if hidden is not None:
            out.append(Finding("zero-width", hidden, file, number, "invisible characters", False))
        for kind, severity, pattern in _RULES:
            match = pattern.search(line)
            if not match:
                continue
            documentation = _is_documentation(line, match.start(), in_fence)
            out.append(
                Finding(kind, severity, file, number, _clip(_redact(line.strip())), documentation)
            )
            if len(out) > MAX_FINDINGS:
                return


def _frontmatter_findings(skill_md: str, out: list[Finding]) -> None:
    match = re.match(r"^---\n(.*?)\n---\n", skill_md.replace("\r\n", "\n"), re.S)
    if not match:
        return
    for number, line in enumerate(match.group(1).split("\n"), start=2):
        if line.lower().startswith("allowed-tools") and re.search(
            r"\b(?:bash|shell)\b", line, re.I
        ):
            out.append(
                Finding(
                    "declares-shell-access", Severity.HIGH, "SKILL.md", number, _clip(line), False
                )
            )
    if re.search(r"^\s*-\s*Bash\b", match.group(1), re.M):
        out.append(
            Finding(
                "declares-shell-access",
                Severity.HIGH,
                "SKILL.md",
                2,
                "allowed-tools lists Bash",
                False,
            )
        )


def _path_escape(path: str) -> bool:
    parts = path.replace("\\", "/").split("/")
    return path.startswith(("/", "~")) or ".." in parts or "\x00" in path or ":" in parts[0]


def _decide(findings: list[Finding]) -> Verdict:
    decisive = [f for f in findings if not f.documentation]
    if any(f.severity is Severity.CRITICAL for f in decisive):
        return Verdict.DANGEROUS
    if decisive or findings:
        return Verdict.WARN
    return Verdict.PASS


def scan_bundle(*, skill_md: str, references: dict[str, str], skill_name: str) -> ScanReport:
    """Scan SKILL.md and every reference file. Pure: no I/O, no network, no execution."""
    findings: list[Finding] = []
    digest = hashlib.sha256()
    digest.update(skill_md.encode("utf-8", "replace"))

    if not skill_md.strip():
        findings.append(Finding("empty", Severity.HIGH, "SKILL.md", 1, "the file is empty", False))
    if "\x00" in skill_md:
        findings.append(
            Finding(
                "binary-content", Severity.CRITICAL, "SKILL.md", 1, "binary data in SKILL.md", False
            )
        )
    else:
        _scan_text("SKILL.md", skill_md, findings)
        _frontmatter_findings(skill_md, findings)

    for path in sorted(references):
        content = references[path]
        digest.update(
            b"\0" + path.encode("utf-8", "replace") + b"\0" + content.encode("utf-8", "replace")
        )
        if _path_escape(path):
            findings.append(
                Finding(
                    "path-escape",
                    Severity.CRITICAL,
                    path[:120],
                    1,
                    "path leaves the package",
                    False,
                )
            )
            continue
        if "\x00" in content:
            findings.append(
                Finding("binary-content", Severity.CRITICAL, path, 1, "binary data", False)
            )
            continue
        if len(content.encode("utf-8", "replace")) > MAX_REFERENCE_BYTES:
            findings.append(
                Finding("oversized-reference", Severity.HIGH, path, 1, "larger than 64 KB", False)
            )
        _scan_text(path, content, findings)
        if len(findings) > MAX_FINDINGS:
            break

    truncated = len(findings) > MAX_FINDINGS
    kept = tuple(findings[:MAX_FINDINGS])
    verdict = _decide(list(kept))
    report = ScanReport(
        skill_name=skill_name,
        verdict=verdict,
        findings=kept,
        content_hash=digest.hexdigest(),
        scanner_version=SCANNER_VERSION,
        truncated=truncated,
    )
    kinds = sorted({f.kind for f in kept})
    level = logger.warning if verdict is Verdict.DANGEROUS else logger.info
    level(
        "skill_scanned",
        skill=skill_name,
        verdict=verdict.value,
        findings=len(kept),
        documentation_findings=sum(1 for f in kept if f.documentation),
        kinds=kinds,
        truncated=truncated,
        scanner_version=SCANNER_VERSION,
        content_hash=report.content_hash[:16],
    )
    return report
