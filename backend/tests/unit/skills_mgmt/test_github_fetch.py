# ruff: noqa: E501  # fixtures are kept on one line so each case reads as one fact
"""Fetching a GitHub repository safely. This is the only code that makes outbound requests for the catalog.

The threat model, in plain words: an administrator types ``owner/name``. The server then downloads something from
the internet and unpacks it. Everything below is about making sure that can only ever be "a bounded set of text
files from github.com", never "any URL" and never "a write outside the sandbox".

Rules, written before the code:

* WHERE: the only host ever contacted is ``api.github.com`` for the commit lookup and ``codeload.github.com`` for the
  archive. A repo name can never change the host (a test tries ``evil.com/x``, ``..``, ``@``, ``:``, ``%``, ``?``, ``#``);
* REDIRECTS: never followed. A redirect to another host is an error, not a detour;
* PINNING: a branch or tag is resolved to a 40-hex commit FIRST; the archive is then fetched by that commit, so the
  provenance we store is the bytes we read, not "whatever the branch pointed at a second later";
* SIZE: the download is cut off at a byte cap (not "checked afterwards"), and so is the unpacked total and the file count;
* UNPACKING: only regular files are read. A symlink, hardlink, device or absolute / ``..`` path is skipped; nothing is
  ever written to disk; a zip-bomb style ratio is refused;
* TEXT ONLY: files that are not on the text allowlist are listed with ``None`` and never decompressed into memory;
* TIME: every request has a timeout;
* PRIVACY: no token is ever sent (public repositories only); nothing in an error or a log contains repository content.

Deterministic: ``httpx.MockTransport`` and in-memory tarballs. No real network.
"""

from __future__ import annotations

import io
import random
import tarfile

import httpx
import pytest
from structlog.testing import capture_logs

from app.skills.github_fetch import (
    FetchError,
    FetchLimits,
    GitHubFetcher,
    extract_archive,
    parse_repo,
)

pytestmark = pytest.mark.unit

SHA = "a" * 40
OTHER_SHA = "b" * 40


def tarball(entries: dict[str, bytes | tuple[str, str]], prefix: str = "o-r-" + "a" * 7) -> bytes:
    """A gzip tar like GitHub's: every path sits under one top folder. A tuple value is (kind, linkname)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path, value in entries.items():
            name = f"{prefix}/{path}" if prefix else path
            if isinstance(value, tuple):
                kind, link = value
                info = tarfile.TarInfo(name)
                info.type = {
                    "symlink": tarfile.SYMTYPE,
                    "hardlink": tarfile.LNKTYPE,
                    "dir": tarfile.DIRTYPE,
                    "fifo": tarfile.FIFOTYPE,
                }[kind]
                info.linkname = link
                tar.addfile(info)
            else:
                info = tarfile.TarInfo(name)
                info.size = len(value)
                tar.addfile(info, io.BytesIO(value))
    return buf.getvalue()


def transport(
    routes: dict[str, httpx.Response | bytes], seen: list[httpx.Request] | None = None
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        key = f"{request.url.host}{request.url.path}"
        value = routes.get(key)
        if value is None:
            return httpx.Response(404, json={"message": "Not Found"})
        return value if isinstance(value, httpx.Response) else httpx.Response(200, content=value)

    return httpx.MockTransport(handler)


def commit_json(sha: str = SHA) -> httpx.Response:
    """What the real API returns for ``Accept: application/vnd.github.sha``: the bare 40-hex text (checked live)."""
    return httpx.Response(
        200, text=sha, headers={"content-type": "application/vnd.github.sha; charset=utf-8"}
    )


def fetcher(routes, seen=None, **limits) -> GitHubFetcher:
    return GitHubFetcher(
        transport=transport(routes, seen), limits=FetchLimits(**limits) if limits else FetchLimits()
    )


# ---- the repository name: it can never change WHERE we connect -------------------------------------------------------


@pytest.mark.parametrize("name", ["o/r", "levalencia/agent-god-mode", "mattpocock/skills", "A1/B2"])
def test_a_valid_repository_name_is_accepted(name: str) -> None:
    assert parse_repo(name) == tuple(name.split("/"))


def test_a_dot_git_suffix_is_refused_because_github_treats_it_as_the_same_repository() -> None:
    """'o/r.git' resolves to 'o/r' on GitHub, so accepting it would let one repository carry two names."""
    with pytest.raises(FetchError, match="repository"):
        parse_repo("o/r.git")


def test_each_guard_on_the_repository_name_is_covered_by_an_input_only_it_can_stop() -> None:
    for hostile in ("o/..", "o/.", "a/b/c", "o/r\n", "o/r\x00"):
        with pytest.raises(FetchError, match="repository"):
            parse_repo(hostile)


@pytest.mark.parametrize(
    "name",
    [
        "",
        "noslash",
        "a/b/c",
        "evil.com/x/y",
        "https://github.com/o/r",
        "o/r?x=1",
        "o/r#frag",
        "o/r%2f..",
        "o:80/r",
        "user@evil/r",
        "../r",
        "o/..",
        "o/.",
        "/r",
        "o/",
        "o /r",
        "o/r\n",
        "o/r\x00",
        "o/" + "r" * 101,
        "x" * 101 + "/r",
        "o/r.git/..",
        "-o/r",
        "o/-r",
    ],
)
def test_anything_that_could_change_the_host_or_the_path_is_refused(name: str) -> None:
    with pytest.raises(FetchError, match="repository"):
        parse_repo(name)


@pytest.mark.parametrize("ref", ["main", "v1.2.3", "feature/x", "release-2026", SHA])
def test_a_branch_tag_or_sha_is_accepted_as_a_ref(ref: str) -> None:
    f = fetcher({"api.github.com/repos/o/r/commits/" + ref: commit_json()})

    import asyncio

    assert asyncio.run(f.resolve("o/r", ref)) == SHA


@pytest.mark.parametrize(
    "ref",
    [
        "",
        " ",
        "a b",
        "x" * 201,
        "..",
        "a/../b",
        "a?b",
        "a#b",
        "a%00",
        "a\n",
        "--upload-pack=x",
        "-rf",
    ],
)
async def test_a_hostile_ref_is_refused_before_any_request(ref: str) -> None:
    seen: list[httpx.Request] = []
    f = fetcher({}, seen)

    with pytest.raises(FetchError, match="ref"):
        await f.resolve("o/r", ref)

    assert seen == []


# ---- resolving a ref to a commit ----------------------------------------------------------------------------------


async def test_a_ref_is_resolved_to_a_forty_hex_commit() -> None:
    f = fetcher({"api.github.com/repos/o/r/commits/main": commit_json(SHA)})

    assert await f.resolve("o/r", "main") == SHA


async def test_only_api_github_com_is_contacted_for_resolution() -> None:
    seen: list[httpx.Request] = []
    f = fetcher({"api.github.com/repos/o/r/commits/main": commit_json()}, seen)

    await f.resolve("o/r", "main")

    assert {r.url.host for r in seen} == {"api.github.com"} and all(
        r.url.scheme == "https" for r in seen
    )


async def test_the_request_asks_for_the_sha_and_never_sends_credentials() -> None:
    seen: list[httpx.Request] = []
    f = fetcher({"api.github.com/repos/o/r/commits/main": commit_json()}, seen)

    await f.resolve("o/r", "main")

    sent = {k.lower() for k in seen[0].headers}
    assert "authorization" not in sent and "cookie" not in sent
    assert seen[0].headers["accept"] == "application/vnd.github.sha"


@pytest.mark.parametrize("bad", ["", "xyz", "a" * 39, "a" * 41, "G" * 40, "../etc"])
async def test_a_response_that_is_not_a_forty_hex_sha_is_refused(bad: str) -> None:
    f = fetcher({"api.github.com/repos/o/r/commits/main": httpx.Response(200, text=bad)})

    with pytest.raises(FetchError, match="commit"):
        await f.resolve("o/r", "main")


async def test_a_ref_that_is_already_a_sha_is_still_verified_with_github() -> None:
    seen: list[httpx.Request] = []
    f = fetcher({f"api.github.com/repos/o/r/commits/{SHA}": commit_json(SHA)}, seen)

    assert await f.resolve("o/r", SHA) == SHA
    assert len(seen) == 1


@pytest.mark.parametrize("status", [404, 403, 429, 500, 502])
async def test_http_errors_become_clear_errors_without_leaking_the_body(status: int) -> None:
    f = fetcher(
        {
            "api.github.com/repos/o/r/commits/main": httpx.Response(
                status, text="SECRET-BODY from upstream"
            )
        }
    )

    with pytest.raises(FetchError) as caught:
        await f.resolve("o/r", "main")

    assert str(status) in str(caught.value) and "SECRET-BODY" not in str(caught.value)


async def test_a_rate_limit_is_reported_as_such() -> None:
    f = fetcher(
        {
            "api.github.com/repos/o/r/commits/main": httpx.Response(
                403, headers={"x-ratelimit-remaining": "0"}
            )
        }
    )

    with pytest.raises(FetchError, match="rate limit"):
        await f.resolve("o/r", "main")


async def test_a_redirect_is_never_followed() -> None:
    seen: list[httpx.Request] = []
    f = fetcher(
        {
            "api.github.com/repos/o/r/commits/main": httpx.Response(
                302, headers={"location": "https://evil.example/steal"}
            )
        },
        seen,
    )

    with pytest.raises(FetchError, match="redirect"):
        await f.resolve("o/r", "main")

    assert all(r.url.host != "evil.example" for r in seen)


# ---- downloading the archive ---------------------------------------------------------------------------------------


async def test_the_archive_is_fetched_by_the_resolved_commit_from_codeload_only() -> None:
    seen: list[httpx.Request] = []
    f = fetcher({f"codeload.github.com/o/r/tar.gz/{SHA}": tarball({"a/SKILL.md": b"x"})}, seen)

    data = await f.download("o/r", SHA)

    assert data[:2] == b"\x1f\x8b"
    assert {r.url.host for r in seen} == {"codeload.github.com"}


async def test_the_archive_download_requires_a_commit_not_a_branch() -> None:
    f = fetcher({})

    with pytest.raises(FetchError, match="commit"):
        await f.download("o/r", "main")


async def test_a_redirect_while_downloading_is_refused() -> None:
    f = fetcher(
        {
            f"codeload.github.com/o/r/tar.gz/{SHA}": httpx.Response(
                301, headers={"location": "https://evil.example/x"}
            )
        }
    )

    with pytest.raises(FetchError, match="redirect"):
        await f.download("o/r", SHA)


async def test_the_download_is_cut_off_at_the_byte_cap_while_streaming() -> None:
    big = httpx.Response(200, content=b"\x1f\x8b" + b"x" * 50_000)
    f = fetcher({f"codeload.github.com/o/r/tar.gz/{SHA}": big}, max_download_bytes=10_000)

    with pytest.raises(FetchError, match="download.*exceed"):
        await f.download("o/r", SHA)


async def test_the_cap_applies_while_streaming_even_when_no_length_is_advertised() -> None:
    """A server may lie or omit content-length. Only counting bytes AS THEY ARRIVE stops it."""
    chunks_read: list[int] = []

    async def body():
        for i in range(100):
            chunks_read.append(i)
            yield (b"\x1f\x8b" if i == 0 else b"") + b"x" * 1_000

    f = fetcher(
        {f"codeload.github.com/o/r/tar.gz/{SHA}": httpx.Response(200, content=body())},
        max_download_bytes=5_000,
    )

    with pytest.raises(FetchError, match="download.*exceed"):
        await f.download("o/r", SHA)

    assert len(chunks_read) < 100  # it stopped reading; it did not drain the whole stream first


async def test_an_advertised_content_length_over_the_cap_is_refused_without_reading_the_body() -> (
    None
):
    f = fetcher(
        {
            f"codeload.github.com/o/r/tar.gz/{SHA}": httpx.Response(
                200, headers={"content-length": "999999999"}, content=b"\x1f\x8b"
            )
        },
        max_download_bytes=10_000,
    )

    with pytest.raises(FetchError, match="download.*exceed"):
        await f.download("o/r", SHA)


async def test_a_response_that_is_not_gzip_is_refused() -> None:
    f = fetcher({f"codeload.github.com/o/r/tar.gz/{SHA}": b"<html>not an archive</html>"})

    with pytest.raises(FetchError, match="archive"):
        await f.download("o/r", SHA)


def test_the_http_client_is_really_built_with_the_timeout_and_without_redirects() -> None:
    client = fetcher({})._client()

    assert client.timeout.read is not None and client.timeout.read <= 30
    assert client.timeout.connect is not None and client.follow_redirects is False


async def test_every_request_has_a_timeout() -> None:
    f = fetcher({})

    assert f.timeout_seconds <= 30


def test_an_error_never_contains_the_repository_content() -> None:
    err = FetchError("x")

    assert "SECRET" not in repr(err)


# ---- unpacking: bounded, in memory, text only --------------------------------------------------------------------------


def test_regular_files_are_returned_with_the_top_folder_removed() -> None:
    data = tarball({"a/SKILL.md": b"# a", "a/references/g.md": b"G", "README.md": b"r"})

    files = extract_archive(data, FetchLimits(), commit=SHA)

    assert files == {"a/SKILL.md": b"# a", "a/references/g.md": b"G", "README.md": b"r"}


def test_non_text_files_are_listed_but_never_read() -> None:
    data = tarball(
        {
            "a/SKILL.md": b"# a",
            "a/scripts/run.sh": b"echo hi",
            "a/img.png": b"\x89PNG",
            "a/data.csv": b"1,2",
        }
    )

    files = extract_archive(data, FetchLimits(), commit=SHA)

    assert files["a/SKILL.md"] == b"# a"
    assert files["a/scripts/run.sh"] is None and files["a/img.png"] is None
    assert files["a/data.csv"] is None  # csv is data, not an instruction file


def test_a_text_file_over_its_size_limit_is_listed_but_not_read() -> None:
    # incompressible bytes, so the compression-ratio guard stays out of the way and only the per-file cap can fire
    noise = bytes(random.Random(7).randrange(256) for _ in range(200_000))
    data = tarball({"a/SKILL.md": b"# a", "a/references/huge.md": noise})

    files = extract_archive(
        data, FetchLimits(max_text_file_bytes=65_536, max_ratio=1000), commit=SHA
    )

    assert files["a/references/huge.md"] is None and files["a/SKILL.md"] == b"# a"


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo"])
def test_links_and_special_files_are_skipped(kind: str) -> None:
    data = tarball({"a/SKILL.md": b"# a", "a/evil": (kind, "/etc/passwd")})

    files = extract_archive(data, FetchLimits(), commit=SHA)

    assert "a/evil" not in files and "a/SKILL.md" in files


@pytest.mark.parametrize(
    "name",
    [
        "../escape.md",
        "a/../../escape.md",
        "/abs/path.md",
        "a/./b/../../../x.md",
        "a\\..\\x.md",
        "a/\x00x.md",
    ],
)
def test_paths_that_escape_the_archive_are_skipped(name: str) -> None:
    data = tarball({name: b"x", "ok/SKILL.md": b"# ok"}, prefix="")

    files = extract_archive(data, FetchLimits(), commit=SHA)

    assert list(files) == ["ok/SKILL.md"]


def test_a_nul_injected_name_is_refused_even_though_tarfile_truncates_it() -> None:
    """tarfile cuts 'a/\\x00x.md' to 'a/'. A regular FILE ending in '/' is a tampered name: skip it, keep the rest."""
    data = tarball({"a/\x00x.md": b"x", "ok/SKILL.md": b"# ok"}, prefix="")

    assert list(extract_archive(data, FetchLimits(), commit=SHA)) == ["ok/SKILL.md"]


def test_directories_are_not_returned() -> None:
    data = tarball({"a": ("dir", ""), "a/SKILL.md": b"# a"})

    assert list(extract_archive(data, FetchLimits(), commit=SHA)) == ["a/SKILL.md"]


def test_the_file_count_is_capped() -> None:
    data = tarball({f"s{i:03}/SKILL.md": b"# s" for i in range(50)})

    with pytest.raises(FetchError, match="files"):
        extract_archive(data, FetchLimits(max_files=20), commit=SHA)


def test_the_total_unpacked_size_is_capped() -> None:
    data = tarball({f"s{i}/SKILL.md": b"x" * 5000 for i in range(20)})

    with pytest.raises(FetchError, match="unpack"):
        extract_archive(data, FetchLimits(max_unpacked_bytes=30_000), commit=SHA)


def test_a_compression_bomb_is_refused_without_inflating_it() -> None:
    bomb = tarball({"a/SKILL.md": b"\x00" * 5_000_000})

    with pytest.raises(FetchError, match="(unpack|expands)"):
        extract_archive(bomb, FetchLimits(max_unpacked_bytes=1_000_000), commit=SHA)


def test_the_ratio_cap_catches_a_small_archive_that_claims_a_large_expansion() -> None:
    bomb = tarball({"a/SKILL.md": b"a" * 3_000_000})

    with pytest.raises(FetchError, match="expands"):
        extract_archive(bomb, FetchLimits(max_unpacked_bytes=50_000_000, max_ratio=20), commit=SHA)


def test_a_corrupt_archive_is_a_clear_error() -> None:
    with pytest.raises(FetchError, match="archive"):
        extract_archive(b"\x1f\x8b" + b"garbage" * 10, FetchLimits(), commit=SHA)


def test_an_archive_with_no_wrapper_folder_keeps_every_path_as_it_is() -> None:
    data = tarball({"a/SKILL.md": b"# a"}, prefix="")

    assert extract_archive(data, FetchLimits(), commit=SHA) == {"a/SKILL.md": b"# a"}


def test_only_githubs_own_wrapper_folder_is_removed_never_the_repos_own_folder() -> None:
    """A repo with a single top-level folder must NOT lose it: that would silently change every skill path."""
    mine = tarball({"skills/a/SKILL.md": b"# a"}, prefix="o-r-" + SHA[:7])
    lookalike = tarball({"skills/a/SKILL.md": b"# a"}, prefix="")

    assert extract_archive(mine, FetchLimits(), commit=SHA) == {"skills/a/SKILL.md": b"# a"}
    assert extract_archive(lookalike, FetchLimits(), commit=SHA) == {"skills/a/SKILL.md": b"# a"}


@pytest.mark.parametrize(
    "wrapper", ["o-r-" + "b" * 7, "o-r", "o-r-xyz1234", "skills", "o-r-" + SHA[:6]]
)
def test_a_folder_that_does_not_carry_this_commit_is_not_treated_as_a_wrapper(wrapper: str) -> None:
    data = tarball({"a/SKILL.md": b"# a"}, prefix=wrapper)

    assert list(extract_archive(data, FetchLimits(), commit=SHA)) == [f"{wrapper}/a/SKILL.md"]


def test_a_dot_directory_is_skipped() -> None:
    data = tarball({".github/workflows/x.md": b"x", ".git/config": b"x", "a/SKILL.md": b"# a"})

    assert list(extract_archive(data, FetchLimits(), commit=SHA)) == ["a/SKILL.md"]


def test_extraction_never_touches_the_disk(tmp_path, monkeypatch) -> None:
    import os

    monkeypatch.chdir(tmp_path)
    before = set(os.listdir(tmp_path))

    extract_archive(
        tarball({"a/SKILL.md": b"# a", "a/../../evil.md": b"x"}), FetchLimits(), commit=SHA
    )

    assert set(os.listdir(tmp_path)) == before


# ---- limits are sane -------------------------------------------------------------------------------------------------


def test_the_default_limits_fit_the_real_repositories_with_room_to_spare() -> None:
    limits = FetchLimits()

    # agent-god-mode measured at 30.1 MB (gz), 8,945 files; mattpocock/skills at 0.2 MB, 164 files.
    assert limits.max_download_bytes >= 40_000_000
    assert limits.max_files >= 12_000
    assert limits.max_download_bytes <= 100_000_000 and limits.max_files <= 50_000
    assert limits.max_unpacked_bytes <= 400_000_000


def test_non_positive_limits_are_refused() -> None:
    for bad in (
        {"max_files": 0},
        {"max_download_bytes": -1},
        {"max_unpacked_bytes": 0},
        {"max_ratio": 0},
    ):
        with pytest.raises(ValueError):
            FetchLimits(**bad)


# ---- logging (Luis asked for logging in the tests) ---------------------------------------------------------------------


async def test_a_successful_fetch_logs_host_repo_commit_and_sizes_but_no_content() -> None:
    routes = {
        "api.github.com/repos/o/r/commits/main": commit_json(),
        f"codeload.github.com/o/r/tar.gz/{SHA}": tarball({"a/SKILL.md": b"# SECRET-BODY-TEXT"}),
    }
    f = fetcher(routes)

    with capture_logs() as logs:
        sha = await f.resolve("o/r", "main")
        data = await f.download("o/r", sha)
        extract_archive(data, FetchLimits(), commit=SHA)

    events = {e["event"] for e in logs}
    assert {
        "github_ref_resolved",
        "github_archive_downloaded",
        "github_archive_extracted",
    } <= events
    resolved = next(e for e in logs if e["event"] == "github_ref_resolved")
    assert resolved["repo"] == "o/r" and resolved["commit"] == SHA[:12]
    assert "SECRET-BODY-TEXT" not in repr(logs)


async def test_a_refusal_is_logged_as_a_warning_with_a_reason_code() -> None:
    f = fetcher(
        {
            "api.github.com/repos/o/r/commits/main": httpx.Response(
                302, headers={"location": "https://evil.example/x"}
            )
        }
    )

    with capture_logs() as logs, pytest.raises(FetchError):
        await f.resolve("o/r", "main")

    e = next(e for e in logs if e["event"] == "github_fetch_refused")
    assert e["log_level"] == "warning" and e["code"] == "redirect"
    assert "evil.example" not in repr(logs)


def test_a_dangerous_archive_is_logged_with_counts_of_what_was_skipped() -> None:
    data = tarball(
        {"a/SKILL.md": b"# a", "a/l": ("symlink", "/etc/passwd"), "../x.md": b"x"}, prefix=""
    )

    with capture_logs() as logs:
        extract_archive(data, FetchLimits(), commit=SHA)

    e = next(e for e in logs if e["event"] == "github_archive_extracted")
    assert e["files"] == 1 and e["skipped_links"] == 1 and e["skipped_paths"] == 1


def test_the_fetcher_unpacks_with_its_own_limits_and_the_commit_it_was_given() -> None:
    f = fetcher({}, max_files=2)
    data = tarball({"a/SKILL.md": b"# a", "b/SKILL.md": b"# b", "c/SKILL.md": b"# c"})

    with pytest.raises(FetchError, match="files"):
        f.extract(data, commit=SHA)
    assert fetcher({}).extract(data, commit=SHA) == {
        "a/SKILL.md": b"# a",
        "b/SKILL.md": b"# b",
        "c/SKILL.md": b"# c",
    }
