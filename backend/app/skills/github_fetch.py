"""Fetch a GitHub repository safely: the only catalog code that makes outbound requests.

Tests: ``tests/unit/skills_mgmt/test_github_fetch.py``.

An administrator types ``owner/name`` and the server downloads and unpacks something from the
internet. The design makes that mean exactly "a bounded set of text files from github.com":

* only ``api.github.com`` (commit lookup) and ``codeload.github.com`` (archive) are ever
  contacted, over https, and a repository name can never change the host;
* redirects are never followed; a branch or tag is resolved to a 40-hex commit FIRST and the
  archive is fetched by that commit, so what we record is what we read;
* the download is cut off at a byte cap while streaming; the unpacked total, the file count, a
  per-file size and the compression ratio are capped too;
* unpacking happens in memory; only regular text files are read; links, devices and escaping
  paths are skipped;
* no credential is ever sent (public repositories only); errors and logs carry no repository
  content.
"""

from __future__ import annotations

import io
import re
import tarfile
from dataclasses import dataclass
from pathlib import PurePosixPath

import httpx

from app.skills._log import logger

API_HOST = "api.github.com"
ARCHIVE_HOST = "codeload.github.com"
TEXT_SUFFIXES = {".md", ".markdown", ".txt"}
_SHA = re.compile(r"^[0-9a-f]{40}$")
_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,98}[A-Za-z0-9])?$|^[A-Za-z0-9]$")
_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$")
_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
SKIP_DIRS = {".git", ".github", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"}


class FetchError(ValueError):
    """A fetch was refused or failed. The message never contains repository content."""

    def __init__(self, message: str, code: str = "error") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class FetchLimits:
    # agent-god-mode measures 30.1 MB (gz) and 8,945 files; the defaults leave room, not a
    # blank cheque.
    max_download_bytes: int = 60_000_000
    max_unpacked_bytes: int = 300_000_000
    max_files: int = 20_000
    max_text_file_bytes: int = 262_144
    max_ratio: int = 100

    def __post_init__(self) -> None:
        for name in (
            "max_download_bytes",
            "max_unpacked_bytes",
            "max_files",
            "max_text_file_bytes",
            "max_ratio",
        ):
            if getattr(self, name) <= 0:
                raise ValueError(f"{name} must be positive")


def parse_repo(name: str) -> tuple[str, str]:
    """``owner/name`` and nothing else: a name can never change the host or the path."""
    if not isinstance(name, str) or name != name.strip() or "\n" in name or "\x00" in name:
        raise FetchError("repository must look like owner/name", "repository")
    owner, sep, repo = name.partition("/")
    if (
        not sep
        or "/" in repo
        or not _OWNER.fullmatch(owner)
        or not _NAME.fullmatch(repo)
        or repo in {".", ".."}
        or repo.endswith(".git")
    ):
        raise FetchError("repository must look like owner/name", "repository")
    return owner, repo


def _check_ref(ref: str) -> str:
    if (
        not isinstance(ref, str)
        or not _REF.fullmatch(ref)
        or ".." in ref
        or ref.startswith(("-", "/"))
        or ref.endswith(("/", "."))
        or "//" in ref
    ):
        raise FetchError("ref must be a branch, tag or commit name", "ref")
    return ref


def _refuse(code: str, message: str, **fields: object) -> FetchError:
    logger.warning("github_fetch_refused", code=code, **fields)
    return FetchError(message, code)


class GitHubFetcher:
    """Resolve a ref to a commit and download that commit's archive. Public repositories only."""

    timeout_seconds = 20.0

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        limits: FetchLimits | None = None,
    ) -> None:
        self._transport = transport
        self.limits = limits or FetchLimits()

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=self._transport,
            follow_redirects=False,
            timeout=self.timeout_seconds,
            headers={"User-Agent": "cogentrex-skill-sync", "X-GitHub-Api-Version": "2022-11-28"},
        )

    def _status(self, response: httpx.Response, repo: str) -> None:
        status = response.status_code
        if 300 <= status < 400:
            raise _refuse(
                "redirect", "GitHub tried to redirect the request; redirects are refused", repo=repo
            )
        if status == 403 and response.headers.get("x-ratelimit-remaining") == "0":
            raise _refuse("rate_limit", "GitHub rate limit reached; try again later", repo=repo)
        if status >= 400:
            raise _refuse("http", f"GitHub answered {status}", repo=repo, status=status)

    async def resolve(self, repo_name: str, ref: str) -> str:
        owner, repo = parse_repo(repo_name)
        ref = _check_ref(ref)
        url = f"https://{API_HOST}/repos/{owner}/{repo}/commits/{ref}"
        async with self._client() as client:
            try:
                response = await client.get(url, headers={"Accept": "application/vnd.github.sha"})
            except httpx.HTTPError as exc:
                raise _refuse(
                    "network", "could not reach GitHub", repo=repo_name, error=type(exc).__name__
                ) from None
        self._status(response, repo_name)
        sha = response.text.strip()
        if not _SHA.fullmatch(sha):
            raise _refuse("commit", "GitHub did not return a valid commit", repo=repo_name)
        logger.info("github_ref_resolved", repo=repo_name, ref=ref[:60], commit=sha[:12])
        return sha

    def extract(self, data: bytes, *, commit: str) -> dict[str, bytes | None]:
        """Unpack an archive this fetcher downloaded, with this fetcher's limits."""
        return extract_archive(data, self.limits, commit=commit)

    async def download(self, repo_name: str, commit: str) -> bytes:
        owner, repo = parse_repo(repo_name)
        if not _SHA.fullmatch(commit or ""):
            raise FetchError("download needs a resolved commit, not a branch", "commit")
        url = f"https://{ARCHIVE_HOST}/{owner}/{repo}/tar.gz/{commit}"
        cap = self.limits.max_download_bytes
        chunks: list[bytes] = []
        size = 0
        async with self._client() as client:
            try:
                async with client.stream("GET", url) as response:
                    self._status(response, repo_name)
                    advertised = response.headers.get("content-length")
                    if advertised and advertised.isdigit() and int(advertised) > cap:
                        raise _refuse(
                            "too_large", "download would exceed the size limit", repo=repo_name
                        )
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        if size > cap:
                            raise _refuse(
                                "too_large", "download exceeds the size limit", repo=repo_name
                            )
                        chunks.append(chunk)
            except httpx.HTTPError as exc:
                raise _refuse(
                    "network", "could not reach GitHub", repo=repo_name, error=type(exc).__name__
                ) from None
        data = b"".join(chunks)
        if data[:2] != b"\x1f\x8b":
            raise _refuse("archive", "GitHub did not return an archive", repo=repo_name)
        logger.info(
            "github_archive_downloaded", repo=repo_name, commit=commit[:12], bytes=len(data)
        )
        return data


def _safe_parts(name: str) -> tuple[str, ...] | None:
    # A regular file never ends in "/": tarfile cuts a NUL-injected name ("a/\x00x.md") down to
    # "a/", so a trailing slash on a FILE is the fingerprint of a tampered name. Refuse it.
    if not name or "\x00" in name or "\\" in name or name.startswith("/") or name.endswith("/"):
        return None
    parts = PurePosixPath(name).parts
    if any(p in {"..", ".", ""} for p in parts):
        return None
    return parts


def _is_wrapper(top: str, commit: str | None) -> bool:
    """GitHub wraps an archive in ``<owner>-<repo>-<short sha>``. Only that folder is removed."""
    if not commit:
        return False
    head, sep, short = top.rpartition("-")
    return bool(sep and head and len(short) >= 7 and commit.startswith(short))


def extract_archive(
    data: bytes, limits: FetchLimits, *, commit: str | None = None
) -> dict[str, bytes | None]:
    """Unpack in memory. Text files get their bytes; everything else is listed with ``None``."""
    files: dict[str, bytes | None] = {}
    unpacked = 0
    skipped_links = skipped_paths = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            members = []
            for member in tar:
                if len(members) >= limits.max_files * 4:
                    raise _refuse("files", "the archive holds too many files")
                members.append(member)
                if member.isdir():
                    continue
                if not member.isreg():
                    skipped_links += 1
                    continue
                if member.size < 0:
                    raise _refuse("archive", "the archive is malformed")
                unpacked += member.size
                if unpacked > limits.max_unpacked_bytes:
                    raise _refuse("unpacked", "the archive unpacks beyond the size limit")
                if len(data) > 0 and unpacked > len(data) * limits.max_ratio:
                    raise _refuse("ratio", "the archive expands far beyond its compressed size")
            tops = {m.name.split("/", 1)[0] for m in members if m.name}
            strip = len(tops) == 1 and _is_wrapper(next(iter(tops)), commit)
            for member in members:
                if not member.isreg():
                    continue
                parts = _safe_parts(member.name)
                if parts is None:
                    skipped_paths += 1
                    continue
                if strip:
                    parts = parts[1:]
                if not parts:
                    continue
                if any(p in SKIP_DIRS for p in parts[:-1]):
                    continue
                if len(files) >= limits.max_files:
                    raise _refuse("files", "the archive holds too many files")
                path = "/".join(parts)
                is_text = PurePosixPath(path).suffix.lower() in TEXT_SUFFIXES
                if is_text and member.size <= limits.max_text_file_bytes:
                    handle = tar.extractfile(member)
                    files[path] = handle.read(limits.max_text_file_bytes + 1) if handle else None
                else:
                    files[path] = None
    except (tarfile.TarError, EOFError, OSError, ValueError) as exc:
        if isinstance(exc, FetchError):
            raise
        raise _refuse(
            "archive", "the archive could not be read", error=type(exc).__name__
        ) from None
    logger.info(
        "github_archive_extracted",
        files=len(files),
        text_files=sum(1 for v in files.values() if v is not None),
        unpacked_bytes=unpacked,
        skipped_links=skipped_links,
        skipped_paths=skipped_paths,
    )
    return files
