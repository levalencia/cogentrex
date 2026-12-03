<script lang="ts">
  import { onMount } from 'svelte';
  import { goto } from '$app/navigation';
  import { page } from '$app/stores';
  import { isAdmin } from '$lib/auth';
  import { listProjects, type Project } from '$lib/projects';
  import {
    NEED_STATE_LABEL,
    STATUS_LABEL,
    SkillsAdminError,
    acceptWarning,
    canPromote,
    getEntry,
    getRequirements,
    listCatalog,
    listTags,
    promoteEntry,
    provenanceLine,
    scanEntry,
    type CatalogItem,
    type EntryDetail,
    type Requirements,
    type Status,
    type TagCount,
  } from '$lib/skills-admin';
  import { AlertTriangle, CheckCircle2, Library, RefreshCw, ShieldAlert, ShieldCheck } from 'lucide-svelte';

  const PAGE_SIZE = 24;
  const STATUSES: Status[] = ['imported', 'needs_review', 'blocked', 'verified', 'installed'];

  let items = $state<CatalogItem[]>([]);
  let total = $state(0);
  let offset = $state(0);
  let tags = $state<TagCount[]>([]);
  let loading = $state(true);
  let error = $state('');

  let q = $state('');
  let tag = $state('');
  let status = $state<Status | ''>('');

  let projects = $state<Project[]>([]);
  let projectId = $state('default');

  let selectedId = $state<string | null>(null);
  let detail = $state<EntryDetail | null>(null);
  let requirements = $state<Requirements | null>(null);
  let detailError = $state('');
  let busy = $state(false);
  let notice = $state('');
  let noticeTone = $state<'ok' | 'warn' | 'bad'>('ok');
  let reason = $state('');
  let showBody = $state(false);

  const pages = $derived(Math.max(1, Math.ceil(total / PAGE_SIZE)));
  const pageNumber = $derived(Math.floor(offset / PAGE_SIZE) + 1);
  const promotable = $derived(detail ? canPromote(detail.status, detail.scans) : false);
  const newestScan = $derived(detail?.scans[0] ?? null);
  const needsAcceptance = $derived(
    Boolean(newestScan && newestScan.verdict === 'warn' && !newestScan.accepted_by),
  );

  async function loadList() {
    loading = true;
    error = '';
    try {
      const result = await listCatalog({ limit: PAGE_SIZE, offset, q, tag, status });
      items = result.items;
      total = result.total;
    } catch (e) {
      error = e instanceof Error ? e.message : 'Could not load the catalog';
      items = [];
      total = 0;
    }
    loading = false;
  }

  async function loadTags() {
    try {
      tags = (await listTags()).slice(0, 18);
    } catch {
      tags = [];
    }
  }

  /** `keepFeedback` is true when reloading AFTER an action, so its message is not erased at once. */
  async function loadDetail(id: string, keepFeedback = false) {
    detailError = '';
    if (!keepFeedback) {
      notice = '';
      reason = '';
      showBody = false;
    }
    try {
      detail = await getEntry(id);
      await loadRequirements(id);
    } catch (e) {
      detail = null;
      requirements = null;
      detailError = e instanceof Error ? e.message : 'Could not load the skill';
    }
  }

  async function loadRequirements(id: string) {
    try {
      requirements = await getRequirements(id, projectId);
    } catch (e) {
      requirements = null;
      detailError = e instanceof Error ? e.message : 'Could not check requirements';
    }
  }

  function select(id: string) {
    selectedId = id;
    void loadDetail(id);
  }

  function applyFilters() {
    offset = 0;
    void loadList();
  }

  function pick(next: string) {
    tag = tag === next ? '' : next;
    applyFilters();
  }

  async function run(action: () => Promise<string>) {
    if (!selectedId || busy) return;
    busy = true;
    detailError = '';
    notice = '';
    try {
      notice = await action();
      await Promise.all([loadDetail(selectedId, true), loadList(), loadTags()]);
    } catch (e) {
      detailError =
        e instanceof SkillsAdminError || e instanceof Error ? e.message : 'The action failed';
    }
    busy = false;
  }

  const doScan = () =>
    run(async () => {
      const result = await scanEntry(selectedId!);
      noticeTone = result.verdict === 'pass' ? 'ok' : result.verdict === 'warn' ? 'warn' : 'bad';
      return result.verdict === 'pass'
        ? 'Scan passed. This is a check for known risky patterns, not a guarantee.'
        : result.verdict === 'warn'
          ? 'Scan found warnings. Read them before deciding.'
          : 'Scan found a dangerous pattern. This skill is blocked and cannot be installed.';
    });

  const doAccept = () =>
    run(async () => {
      await acceptWarning(selectedId!, reason);
      noticeTone = 'ok';
      reason = '';
      return 'Warning accepted, with your name and reason recorded.';
    });

  const doPromote = () =>
    run(async () => {
      await promoteEntry(selectedId!, reason);
      noticeTone = 'ok';
      reason = '';
      return 'Installed. It is NOT enabled in any project yet.';
    });

  onMount(async () => {
    if (!isAdmin()) {
      await goto('/');
      return;
    }
    try {
      projects = await listProjects();
      projectId = projects[0]?.project_id ?? 'default';
    } catch {
      projects = [];
    }
    const wanted = $page.url.searchParams.get('skill');
    await Promise.all([loadList(), loadTags()]);
    if (wanted) select(wanted);
  });
</script>

<svelte:head><title>Skill intake · Cogentrex</title></svelte:head>

<div class="page" data-testid="skills-page">
  <header class="head">
    <div class="title">
      <Library size={22} strokeWidth={2} />
      <h1>Skill intake</h1>
    </div>
    <button class="ghost" onclick={() => { void loadList(); void loadTags(); }} aria-label="Refresh the catalog">
      <RefreshCw size={14} /> Refresh
    </button>
  </header>

  <p class="lede">
    Skills imported from pinned repositories. Importing does not trust anything: scan a skill, read what
    it needs, then install it with a reason. Installing does not enable it in any project: that happens
    per project in <a href="/settings">Project settings</a>.
  </p>

  <section class="filters" aria-label="Filters">
    <input
      type="search"
      placeholder="Search name or description"
      bind:value={q}
      onkeydown={(e) => e.key === 'Enter' && applyFilters()}
      aria-label="Search skills"
      data-testid="skills-search"
    />
    <select bind:value={status} onchange={applyFilters} aria-label="Filter by status" data-testid="skills-status">
      <option value="">Any status</option>
      {#each STATUSES as s (s)}<option value={s}>{STATUS_LABEL[s]}</option>{/each}
    </select>
    <button class="primary" onclick={applyFilters}>Search</button>
    <div class="chips" aria-label="Popular tags">
      {#each tags as t (t.tag)}
        <button class="chip" class:on={tag === t.tag} onclick={() => pick(t.tag)} aria-pressed={tag === t.tag}>
          {t.tag} <span>{t.count}</span>
        </button>
      {/each}
    </div>
  </section>

  {#if error}
    <div class="notice bad" role="alert"><AlertTriangle size={16} /> {error}</div>
  {/if}

  <div class="layout">
    <section class="list" aria-label="Skills">
      <p class="count" data-testid="skills-count">
        {#if loading}Loading…{:else}{total} skill{total === 1 ? '' : 's'}{tag ? ` tagged “${tag}”` : ''}{/if}
      </p>

      {#if !loading && !error && items.length === 0}
        <div class="empty" data-testid="skills-empty">
          <p><strong>Nothing here yet.</strong></p>
          <p>Skills enter the catalog from the command line, never by upload:</p>
          <pre>uv run python -m app.cli.import_skills --source &lt;checkout&gt; --repo owner/name</pre>
          <p>That command is a dry run until you add <code>--apply</code>.</p>
        </div>
      {/if}

      <div class="grid">
        {#each items as item (item.catalog_id)}
          <button
            class="card"
            class:selected={selectedId === item.catalog_id}
            onclick={() => select(item.catalog_id)}
            data-testid="skill-card"
            data-status={item.status}
          >
            <div class="card-top">
              <strong>{item.display_name}</strong>
              <span class="pill s-{item.status}">{STATUS_LABEL[item.status]}</span>
            </div>
            <p class="desc">{item.description}</p>
            <p class="meta">{provenanceLine(item)}</p>
            {#if item.needs_mcp.length || item.needs_tools.length}
              <p class="meta needs">
                Needs: {[...item.needs_mcp.map((m) => `MCP ${m}`), ...item.needs_tools].join(', ')}
              </p>
            {/if}
          </button>
        {/each}
      </div>

      {#if total > PAGE_SIZE}
        <nav class="pager" aria-label="Pages">
          <button class="ghost" disabled={offset === 0} onclick={() => { offset = Math.max(0, offset - PAGE_SIZE); void loadList(); }}>Previous</button>
          <span>Page {pageNumber} of {pages}</span>
          <button class="ghost" disabled={offset + PAGE_SIZE >= total} onclick={() => { offset += PAGE_SIZE; void loadList(); }}>Next</button>
        </nav>
      {/if}
    </section>

    <aside class="detail" aria-label="Skill detail" data-testid="skill-detail">
      {#if !selectedId}
        <p class="hint">Select a skill to see where it came from, what it needs and what the scan found.</p>
      {:else if detailError && !detail}
        <div class="notice bad" role="alert"><AlertTriangle size={16} /> {detailError}</div>
      {:else if detail}
        <div class="card-top">
          <h2>{detail.display_name}</h2>
          <span class="pill s-{detail.status}" data-testid="detail-status">{STATUS_LABEL[detail.status]}</span>
        </div>
        <p class="desc">{detail.description}</p>
        {#if notice}<p class="notice {noticeTone}" role={noticeTone === 'bad' ? 'alert' : 'status'} data-testid="notice" data-tone={noticeTone}>{notice}</p>{/if}
        {#if detailError}<p class="notice bad" role="alert" data-testid="detail-error"><AlertTriangle size={14} /> {detailError}</p>{/if}

        <h3>Where it came from</h3>
        <dl class="facts">
          <dt>Repository</dt><dd>{detail.provenance.repo}</dd>
          <dt>Commit</dt><dd><code>{detail.provenance.commit.slice(0, 12)}</code></dd>
          <dt>File</dt><dd><a href={detail.provenance.url} target="_blank" rel="noreferrer noopener">{detail.provenance.path}</a></dd>
          <dt>Author</dt><dd>{detail.provenance.declared_author ?? 'Unknown (not declared)'}</dd>
          <dt>Licence</dt><dd>{detail.provenance.declared_license ?? 'Not declared'}</dd>
        </dl>
        {#if detail.provenance.license_warning}
          <p class="notice warn"><AlertTriangle size={14} /> No recognised open licence is declared. Check before relying on it.</p>
        {/if}

        <h3>What it needs, in project
          <select bind:value={projectId} onchange={() => selectedId && loadRequirements(selectedId)} aria-label="Project" data-testid="req-project">
            {#each projects as p (p.project_id)}<option value={p.project_id}>{p.project_id}</option>{/each}
          </select>
        </h3>
        {#if requirements}
          {#if requirements.needs.length === 0}
            <p class="ok" data-testid="req-none"><CheckCircle2 size={14} /> Nothing required. It is ready anywhere.</p>
          {:else}
            <ul class="needs-list" data-testid="req-list">
              {#each requirements.needs as n (n.kind + n.label)}
                <li class="n-{n.state}" data-testid="req-need" data-state={n.state}>
                  <strong>{n.label}</strong>
                  <span class="pill">{NEED_STATE_LABEL[n.state]}</span>
                  <small>{n.reason}</small>
                  {#if n.fix}<small>Fix it in Settings → {n.fix.replace('settings/', '')}.</small>{/if}
                </li>
              {/each}
            </ul>
            <p class="verdict-line" class:not-ready={!requirements.ready} data-testid="req-verdict">
              {requirements.ready
                ? 'Ready: it can be enabled in this project.'
                : 'Not ready: it can be tried, but not enabled in this project until the above is fixed.'}
            </p>
          {/if}
          <p class="meta">A skill describes what it needs; it never grants a tool. Your tool policy still decides.</p>
        {/if}

        <h3>Safety scan</h3>
        {#if detail.scans.length === 0}
          <p class="meta">Not scanned yet.</p>
        {:else if newestScan}
          <p class="verdict v-{newestScan.verdict}" data-testid="scan-verdict">
            {#if newestScan.verdict === 'pass'}<ShieldCheck size={16} /> Passed
            {:else if newestScan.verdict === 'warn'}<ShieldAlert size={16} /> Warnings
            {:else}<ShieldAlert size={16} /> Dangerous (final: this cannot be accepted or installed){/if}
            <small>scanner {newestScan.scanner_version}</small>
          </p>
          {#if newestScan.findings.length}
            <ul class="findings" data-testid="scan-findings">
              {#each newestScan.findings.slice(0, 12) as f, i (i)}
                <li>
                  <strong>{f.kind}</strong> in {f.file}:{f.line}
                  {#if f.documentation}<em>(inside documentation)</em>{/if}
                  <code>{f.excerpt}</code>
                </li>
              {/each}
            </ul>
          {/if}
          {#if newestScan.accepted_by}
            <p class="meta">Warning accepted by {newestScan.accepted_by}: “{newestScan.accepted_reason}”</p>
          {/if}
        {/if}

        {#if detail.status === 'installed'}
          <p class="ok" data-testid="installed-note"><CheckCircle2 size={14} /> Installed by {detail.promoted_by ?? 'an administrator'}. Enable it per project in Settings.</p>
        {:else}
          <div class="actions">
            <button class="primary" onclick={doScan} disabled={busy} data-testid="scan-btn">
              {detail.scans.length ? 'Scan again' : 'Scan'}
            </button>
          </div>

          {#if detail.status !== 'blocked' && detail.scans.length}
            <label class="reason">
              Reason (recorded with your name)
              <textarea rows="2" maxlength="1000" bind:value={reason} data-testid="reason"></textarea>
            </label>
            <div class="actions">
              {#if needsAcceptance}
                <button class="ghost" onclick={doAccept} disabled={busy || !reason.trim()} data-testid="accept-btn">Accept the warning</button>
              {/if}
              <button class="primary" onclick={doPromote} disabled={busy || !promotable || !reason.trim()} data-testid="promote-btn">
                Install
              </button>
            </div>
            {#if needsAcceptance}
              <p class="meta">A warning must be accepted, with a reason, before installing.</p>
            {/if}
          {/if}
        {/if}

        <button class="link" onclick={() => (showBody = !showBody)} aria-expanded={showBody}>
          {showBody ? 'Hide' : 'Read'} the skill text
        </button>
        {#if showBody}<pre class="body" data-testid="skill-body">{detail.skill_md}</pre>{/if}
      {/if}
    </aside>
  </div>
</div>

<style>
  .page { max-width: 80rem; margin: 0 auto; padding: 1.5rem; display: flex; flex-direction: column; gap: 1rem; }
  .head { display: flex; align-items: center; justify-content: space-between; }
  .title { display: flex; align-items: center; gap: 0.5rem; color: var(--accent); }
  h1 { font-size: 1.25rem; font-weight: 600; color: var(--text-primary, #f3f7fb); }
  h2 { font-size: 1.05rem; margin: 0; color: var(--text-primary, #f3f7fb); }
  h3 { font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.06em; color: var(--accent); margin: 1.1rem 0 0.4rem; display: flex; gap: 0.5rem; align-items: center; flex-wrap: wrap; }
  .lede { color: var(--text-secondary, #aab4c3); font-size: 0.85rem; max-width: 60rem; }
  .filters { display: flex; flex-wrap: wrap; gap: 0.6rem; align-items: center; }
  input[type='search'], select, textarea { background: var(--bg-tertiary, #151c26); color: var(--text-primary, #f3f7fb); border: 1px solid var(--border); border-radius: 0.5rem; padding: 0.4rem 0.6rem; font-size: 0.8rem; }
  input[type='search'] { min-width: 16rem; }
  textarea { width: 100%; resize: vertical; }
  .chips { display: flex; flex-wrap: wrap; gap: 0.4rem; width: 100%; }
  .chip { background: var(--bg-tertiary, #151c26); border: 1px solid var(--border); color: var(--text-secondary, #aab4c3); border-radius: 999px; padding: 0.15rem 0.6rem; font-size: 0.72rem; cursor: pointer; }
  .chip span { color: var(--text-muted, #7f8b9b); margin-left: 0.25rem; }
  .chip.on, .chip:hover { border-color: var(--accent); color: var(--text-primary, #f3f7fb); }
  .layout { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr); gap: 1.25rem; align-items: start; }
  @media (max-width: 62rem) { .layout { grid-template-columns: 1fr; } }
  .count { font-size: 0.78rem; color: var(--text-muted, #7f8b9b); margin-bottom: 0.6rem; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(16rem, 1fr)); gap: 0.8rem; }
  .card { text-align: left; background: var(--bg-secondary, #10161f); border: 1px solid var(--border); border-radius: 0.75rem; padding: 0.85rem; cursor: pointer; color: inherit; display: flex; flex-direction: column; gap: 0.35rem; }
  .card:hover, .card.selected { border-color: var(--accent); }
  .card-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 0.5rem; }
  .desc { font-size: 0.78rem; color: var(--text-secondary, #aab4c3); display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .detail .desc { display: block; }
  .meta { font-size: 0.72rem; color: var(--text-muted, #7f8b9b); }
  .needs { color: var(--accent); }
  .verdict-line { font-size: 0.8rem; color: var(--success); font-weight: 600; margin-top: 0.4rem; }
  .verdict-line.not-ready { color: var(--warning); }
  .pill { font-size: 0.66rem; padding: 0.1rem 0.5rem; border-radius: 999px; border: 1px solid var(--border); white-space: nowrap; color: var(--text-secondary, #aab4c3); }
  .s-verified { border-color: var(--success); color: var(--success); }
  .s-installed { border-color: var(--accent); color: var(--accent); }
  .s-blocked { border-color: var(--error); color: var(--error); }
  .s-needs_review { border-color: var(--warning); color: var(--warning); }
  .detail { position: sticky; top: 1rem; background: var(--bg-secondary, #10161f); border: 1px solid var(--border); border-radius: 0.75rem; padding: 1rem; display: flex; flex-direction: column; gap: 0.35rem; max-height: calc(100vh - 2rem); overflow-y: auto; }
  .hint { color: var(--text-muted, #7f8b9b); font-size: 0.82rem; }
  .facts { display: grid; grid-template-columns: 6rem 1fr; gap: 0.25rem 0.6rem; font-size: 0.78rem; }
  .facts dt { color: var(--text-muted, #7f8b9b); }
  .facts dd { margin: 0; overflow-wrap: anywhere; }
  .needs-list, .findings { list-style: none; padding: 0; margin: 0; display: flex; flex-direction: column; gap: 0.4rem; }
  .needs-list li, .findings li { border: 1px solid var(--border); border-radius: 0.5rem; padding: 0.45rem 0.6rem; font-size: 0.76rem; display: flex; flex-wrap: wrap; gap: 0.4rem; align-items: center; }
  .needs-list small { flex-basis: 100%; color: var(--text-muted, #7f8b9b); }
  .n-ready { border-color: var(--success); }
  .n-missing, .n-blocked { border-color: var(--warning); }
  .n-unavailable { border-color: var(--error); }
  .findings code, .body, pre { font-size: 0.7rem; background: var(--bg, #0a0f16); border-radius: 0.4rem; padding: 0.3rem 0.5rem; overflow-x: auto; flex-basis: 100%; }
  .body { white-space: pre-wrap; max-height: 20rem; overflow: auto; }
  .verdict { display: flex; align-items: center; gap: 0.4rem; font-weight: 600; font-size: 0.85rem; }
  .v-pass { color: var(--success); } .v-warn { color: var(--warning); } .v-dangerous { color: var(--error); }
  .verdict small { font-weight: 400; color: var(--text-muted, #7f8b9b); }
  .actions { display: flex; gap: 0.5rem; flex-wrap: wrap; margin-top: 0.5rem; }
  .reason { font-size: 0.75rem; color: var(--text-secondary, #aab4c3); display: flex; flex-direction: column; gap: 0.25rem; margin-top: 0.6rem; }
  button.primary { background: var(--accent); color: #12161c; border: 0; border-radius: 0.5rem; padding: 0.4rem 0.9rem; font-size: 0.8rem; font-weight: 600; cursor: pointer; }
  button.primary:disabled, button.ghost:disabled { opacity: 0.45; cursor: not-allowed; }
  button.ghost { background: var(--bg-tertiary, #151c26); border: 1px solid var(--border); color: var(--text-secondary, #aab4c3); border-radius: 0.5rem; padding: 0.35rem 0.75rem; font-size: 0.78rem; cursor: pointer; display: inline-flex; gap: 0.35rem; align-items: center; }
  button.ghost:hover:not(:disabled) { border-color: var(--accent); color: var(--text-primary, #f3f7fb); }
  button.link { background: none; border: 0; color: var(--accent); cursor: pointer; font-size: 0.78rem; text-align: left; padding: 0; margin-top: 0.8rem; }
  .notice { display: flex; gap: 0.4rem; align-items: center; font-size: 0.78rem; border-radius: 0.5rem; padding: 0.45rem 0.6rem; border: 1px solid var(--border); }
  .notice.bad { border-color: var(--error); color: var(--error); }
  .notice.warn { border-color: var(--warning); color: var(--warning); }
  .notice.ok, .ok { color: var(--success); display: flex; gap: 0.35rem; align-items: center; font-size: 0.78rem; }
  .empty { border: 1px dashed var(--border); border-radius: 0.75rem; padding: 1.2rem; color: var(--text-secondary, #aab4c3); font-size: 0.82rem; }
  .pager { display: flex; gap: 0.8rem; align-items: center; justify-content: center; margin-top: 1rem; font-size: 0.78rem; color: var(--text-muted, #7f8b9b); }
</style>
