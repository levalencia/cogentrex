# Project workspace: design proposal (NOT BUILT)

Status: proposal for Luis's decision. Nothing here is implemented. Facts marked VERIFIED were read from
the code or the live database on 2026-12-05; everything else is a design choice or an unknown.

## 1. The goal

Let the model create and edit real project files (HTML, CSS, Python...) inside a Cogentrex project, let
the user see and download them, and let skills that expect files and a shell work.

## 2. What exists today (VERIFIED)

- Native tools: calculator, datetime, list_directory, read_file, web_search, write_file. Registered in
  `app/tools/builtin.py` and, when a workspace is configured, in `app/routes/chat.py`.
- A per-user, per-project workspace scope already exists: `tenant_workspace(root, owner, project)` in
  `app/routes/chat.py`. It is driven by `Settings.project_workspace_root`.
- In the running local stack that setting is EMPTY. So read_file / list_directory / write_file are not
  registered with a workspace there. (`docker exec ... echo $COGENTREX_PROJECT_WORKSPACE_ROOT` printed empty;
  `docker-compose.local.yml` has no workspace mount.)
- `terminal` and `code_execute` run in a separate sandbox runner: no network, read-only root, 128 MB,
  64 processes, `/work` is a 16 MB tmpfs wiped per run, and the runner README says "without Docker socket
  or project mounts". They require approval on every call.
- Skills: of 5,670 catalog skills, 328 declare a tool Cogentrex lacks (312 shell, 235 file search/edit).
  File tools alone unblock 5; file tools plus shell unblock 262; 66 stay blocked.

## 3. Correction to what I said earlier

I said the project would have to be copied into the sandbox from the database. That was premature. A
workspace scope and file tools already exist in the backend. What is missing is (a) turning it on in the
stack, (b) a place where the files persist, and (c) a way for the user to see them. The sandbox question
(running commands over those files) is a separate, later step.

## 4. Proposed phases, each shippable and testable alone

```
 PHASE 1  Persistent files + viewer        (no shell, lowest risk)
 PHASE 2  Search tools: glob, grep         (read-only)
 PHASE 3  edit (unique-match replace)      (write, bounded)
 PHASE 4  Run code over the workspace      (the risky one)
```

### Phase 1: persistent files and a viewer

Pieces:
1. Configure `project_workspace_root` in the local stack onto a named Docker volume, read-write for the
   backend only. The sandbox runner does NOT get it.
2. Enforce quotas: files per project, bytes per file, bytes per project.
3. API: list, read and download for the current project, behind the same auth as the rest.
4. UI: a Files page with a tree, a text preview, an HTML preview in a sandboxed iframe, and Download.

ASCII mockup:

```
+------------------------------------------------------------------+
| Project: default                                  [ Download zip ] |
+----------------------+-------------------------------------------+
| FILES                | index.html                       [Preview] |
|  v site/             |-------------------------------------------|
|    index.html   *    | <!doctype html>                           |
|    style.css         | <html> ...                                |
|  v scripts/          |                                           |
|    report.py         |                                           |
|                      |                                           |
| 3 files · 11 KB      | modified by the assistant · 2 min ago     |
| of 5 MB quota        |                                           |
+----------------------+-------------------------------------------+
```

Preview safety: `<iframe sandbox>` with no `allow-same-origin` and a strict CSP, so generated HTML cannot
read the app's cookies or call the API. Generated HTML can load nothing from the internet inside the
preview unless the policy allows it. UNKNOWN: how the gateway serves preview content safely.

### Phase 2 and 3: glob, grep, edit

- `glob` and `grep` are read-only and bounded by result count and bytes.
- `edit` replaces one exact, unique string and fails otherwise, to avoid silent damage.
- Same path resolver as today (no `..`, no symlinks, no absolute paths).
- Mapping in `TOOL_MAP` is added only when the tool is registered; `test_facts.py` already compares the
  list with the real registry, so a "Ready" can never point to a missing tool.

### Phase 4: running code over the workspace (needs its own review)

This is the only phase that needs the sandbox to see project files. Options, none chosen:
- A. Copy the workspace INTO the sandbox's `/work` per run, run, and copy changed files back. Keeps the
  runner free of mounts. Cost: size limit (today 16 MB), copy time, a diff step.
- B. Mount the project read-only into the runner. Simpler, but breaks the runner's "no project mounts"
  rule and needs a threat review.
- C. Do not do it. Skills that need a shell stay "advice only".

Recommendation: stop after Phase 3 and decide on Phase 4 with evidence from using Phases 1-3.

## 5. Security tests that must exist BEFORE each phase ships

1. A path with `..`, an absolute path, or a symlink cannot read or write outside the workspace.
2. User A cannot see or modify user B's project files, and project X cannot see project Y.
3. Quotas hold: an oversized file or too many files is refused with a clear error.
4. The sandbox still has no network and no project mount (Phases 1-3).
5. Previewed HTML cannot read the app's cookies or call authenticated endpoints.
6. Every file write is audited (who, project, path, size) without storing the content in the log.

## 6. Open decisions for Luis

1. Where files live: Docker volume on disk (simple) or database rows (portable, easier to back up).
2. Quotas: suggested starting point 200 files, 1 MB per file, 20 MB per project. Not measured.
3. Do you want Phase 4 at all, given it unlocks about 262 skills (4.6 percent of the catalog)?
4. Does a skill with missing tools stay "advice only" or become non-enableable? (Option 1 vs 2 earlier.)

## 7. What this does NOT claim

No phase is built. Cost and effort are not estimated. The 5,670 and 328 counts come from the
local catalog and the skills' declared headers, not from observing how skills behave.
