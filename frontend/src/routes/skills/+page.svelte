<script lang="ts">
  import { onMount } from 'svelte';
  import { goto } from '$app/navigation';
  import { page } from '$app/stores';
  import { isAdmin } from '$lib/auth';
  import { listProjects, type Project } from '$lib/projects';
  import {
    NEED_STATE_LABEL,
    SORT_OPTIONS,
    SOURCE_ERROR_LABEL,
    STATUS_LABEL,
    SkillsAdminError,
    acceptWarning,
    addSource,
    STATUS_CHIP_ORDER,
    TRIAL_MAX_PROMPT,
    addSuggestedSources,
    getSuggestedSources,
    type SuggestedSource,
    TRIAL_SCOPE_LABEL,
    canPromote,
    canTrial,
    deleteSource,
    describeSync,
    getEntry,
    describeSearch,
    getFacets,
    getIndexStatus,
    getRequirements,
    indexBatch,
    isValidRepo,
    listCatalog,
    listSources,
    listTags,
    promoteEntry,
    provenanceLine,
    runTrial,
    scanEntry,
    sharedNames,
    shortPath,
    syncSource,
    type CatalogItem,
    type EntryDetail,
    type CatalogPage,
    type FacetCounts,
    type IndexStatus,
    type SearchMode,
    type Requirements,
    type SortName,
    type Source,
    type Status,
    type TagCount,
    type TrialResult,
  } from '$lib/skills-admin';
  import { AlertTriangle, CheckCircle2, FlaskConical, GitBranch, Library, RefreshCw, ShieldAlert, ShieldCheck } from 'lucide-svelte';

  const PAGE_SIZE = 24;
  const STATUSES: Status[] = ['imported', 'needs_review', 'blocked', 'verified', 'installed'];

  let facets = $state<FacetCounts | null>(null); // counts on the chips; absent if they cannot load
  let items = $state<CatalogItem[]>([]);
  let total = $state(0);
  let offset = $state(0);
  let tags = $state<TagCount[]>([]);
  let loading = $state(true);
  let error = $state('');

  let q = $state('');
  let tag = $state('');
  let status = $state<Status | ''>('');
  let sourceFilter = $state('');
  // `relevance` without a text query is the name order, so it is a safe default.
  let sort = $state<SortName>('relevance');
  let mode = $state<SearchMode>('words');
  let searched = $state<CatalogPage | null>(null); // how the server read the last text query
  let searchedText = $state('');

  // Meaning index: embedding thousands of skills spends provider budget, so it is a deliberate,
  // confirmed, batch-by-batch action with the cost shown first.
  const INDEX_BATCH = 100;
  let indexOpen = $state(false);
  let indexInfo = $state<IndexStatus | null>(null);
  let indexStep = $state<'idle' | 'confirm' | 'running' | 'done'>('idle');
  let indexRemaining = $state(0);
  let indexEmbedded = $state(0);
  let indexError = $state('');

  // Registered sources (GitHub repositories). Failing to load them must never break the catalog below.
  let suggested = $state<SuggestedSource[]>([]); // only the ones not registered yet
  let sources = $state<Source[]>([]);
  let sourcesError = $state('');
  let newRepo = $state('');
  let newRef = $state('main');
  let sourceBusy = $state<string | null>(null); // the id being synced/removed, or 'add'
  let sourceNotice = $state('');
  let sourceTone = $state<'ok' | 'warn' | 'bad'>('ok');
  let confirmRemove = $state<Source | null>(null);
  let cardBusy = $state<string | null>(null); // catalog id of the card whose action is running
  let cardError = $state('');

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

  // The playground: one prompt, answered with and without the skill. Never persisted.
  let trialPrompt = $state('');
  let trialBusy = $state(false);
  let trialResult = $state<TrialResult | null>(null);
  let trialError = $state('');

  const twins = $derived(sharedNames(items));
  const repoOk = $derived(isValidRepo(newRepo));
  const repoHelp = $derived(
    newRepo.trim() && !repoOk ? 'Use the form owner/name, for example levalencia/agent-god-mode.' : '',
  );
  const pages = $derived(Math.max(1, Math.ceil(total / PAGE_SIZE)));
  const pageNumber = $derived(Math.floor(offset / PAGE_SIZE) + 1);
  const promotable = $derived(detail ? canPromote(detail.status, detail.scans) : false);
  const newestScan = $derived(detail?.scans[0] ?? null);
  const trialable = $derived(detail ? canTrial(detail.status, detail.scans) : false);
  const needsAcceptance = $derived(
    Boolean(newestScan && newestScan.verdict === 'warn' && !newestScan.accepted_by),
  );

  async function loadList() {
    loading = true;
    error = '';
    try {
      const result = await listCatalog({
        limit: PAGE_SIZE,
        offset,
        q,
        tag,
        status,
        sourceId: sourceFilter,
        sort,
        mode,
      });
      items = result.items;
      total = result.total;
      searched = result;
      searchedText = q;
    } catch (e) {
      error = e instanceof Error ? e.message : 'Could not load the catalog';
      items = [];
      total = 0;
      searched = null;
    }
    loading = false;
    void loadFacets();
  }

  // The chips are a convenience: if their counts cannot load, the list and the dropdowns still work.
  async function loadFacets() {
    try {
      facets = await getFacets({ q, tag, status, sourceId: sourceFilter });
    } catch {
      facets = null;
    }
  }

  function chooseStatus(next: Status | '') {
    status = status === next ? '' : next;
    applyFilters();
  }

  function chooseSource(next: string) {
    sourceFilter = sourceFilter === next ? '' : next;
    applyFilters();
  }

  async function loadSuggested() {
    try {
      const all = await getSuggestedSources();
      suggested = all.items.filter((i) => !i.registered);
    } catch {
      suggested = []; // a convenience: the page works without it
    }
  }

  async function doAddSuggested(repo?: string) {
    if (sourceBusy) return;
    sourceBusy = 'suggested';
    sourceNotice = '';
    try {
      const r = repo ? await addSuggestedSources(repo) : await addSuggestedSources();
      say(
        r.added
          ? `${r.added} ${r.added === 1 ? 'source' : 'sources'} added. Nothing was downloaded: sync a source to see what it holds.`
          : 'Nothing new to add: they were already registered.',
        r.failed ? 'warn' : 'ok',
      );
      await Promise.all([loadSources(), loadSuggested()]);
    } catch (e) {
      say(e instanceof Error ? e.message : 'Could not add the suggested sources', 'bad');
    }
    sourceBusy = null;
  }

  async function loadSources() {
    sourcesError = '';
    try {
      sources = (await listSources()).items;
    } catch (e) {
      sources = [];
      sourcesError = e instanceof Error ? e.message : 'Could not load the sources';
    }
  }

  function say(message: string, tone: 'ok' | 'warn' | 'bad') {
    sourceNotice = message;
    sourceTone = tone;
  }

  async function doAddSource() {
    if (!repoOk || sourceBusy) return;
    sourceBusy = 'add';
    sourceNotice = '';
    try {
      const { created } = await addSource(newRepo, newRef);
      say(created ? `Source ${newRepo.trim()} added. Sync it to see what it holds.` : `${newRepo.trim()} was already registered.`, 'ok');
      newRepo = '';
      await loadSources();
    } catch (e) {
      say(e instanceof Error ? e.message : 'Could not add the source', 'bad');
    }
    sourceBusy = null;
  }

  async function doSync(source: Source) {
    if (sourceBusy) return;
    sourceBusy = source.id;
    sourceNotice = '';
    try {
      const r = await syncSource(source.id);
      if (r.ok) {
        const reasons = Object.entries(r.skip_reasons).map(([k, n]) => `${n} ${k.replaceAll('_', ' ')}`).join(', ');
        say(
          `Synced ${source.repo} at ${(r.commit ?? '').slice(0, 7)}: ${r.created} new, ${r.already_present} already there, ${r.skipped} skipped${reasons ? ` (${reasons})` : ''}. Nothing was scanned or installed.`,
          'ok',
        );
      } else {
        say(`Sync failed: ${SOURCE_ERROR_LABEL[r.error_code ?? ''] ?? 'the sync failed'}.`, 'bad');
      }
      await Promise.all([loadSources(), loadList(), loadTags()]);
    } catch (e) {
      say(e instanceof Error ? e.message : 'Could not sync the source', 'bad');
    }
    sourceBusy = null;
  }

  async function doRemove(source: Source) {
    if (sourceBusy) return;
    sourceBusy = source.id;
    confirmRemove = null;
    try {
      const r = await deleteSource(source.id);
      if (sourceFilter === source.id) sourceFilter = '';
      say(`Source removed. ${r.entries_detached} skills were kept.`, 'ok');
      await Promise.all([loadSources(), loadList()]);
    } catch (e) {
      say(e instanceof Error ? e.message : 'Could not remove the source', 'bad');
    }
    sourceBusy = null;
  }

  const syncLabel = (s: Source) =>
    sourceBusy === s.id ? 'Syncing…' : s.last_status === 'never' ? 'Sync' : 'Sync again';

  function showSkillsOf(source: Source) {
    sourceFilter = source.id;
    applyFilters();
  }

  /** Verify straight from a card. It runs the same scan; it never installs. */
  async function verifyFromCard(item: CatalogItem) {
    if (cardBusy) return;
    cardBusy = item.catalog_id;
    cardError = '';
    try {
      await scanEntry(item.catalog_id);
      await Promise.all([loadList(), loadTags(), loadSources()]);
      if (selectedId === item.catalog_id) await loadDetail(item.catalog_id, true);
    } catch (e) {
      cardError = e instanceof Error ? e.message : 'Could not scan the skill';
    }
    cardBusy = null;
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
      trialResult = null;
      trialError = '';
      trialPrompt = '';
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

  const explain = $derived(searched && searchedText.trim() ? describeSearch(searched, searchedText) : '');
  const grouped = (n: number) => n.toLocaleString('en-US');

  async function toggleIndex() {
    indexOpen = !indexOpen;
    if (!indexOpen) return;
    indexError = '';
    try {
      indexInfo = await getIndexStatus();
    } catch (e) {
      indexInfo = null;
      indexError = e instanceof Error ? e.message : 'Could not read the meaning index';
    }
  }

  async function runIndex() {
    indexStep = 'running';
    indexError = '';
    indexEmbedded = 0;
    try {
      for (;;) {
        const r = await indexBatch(INDEX_BATCH);
        indexEmbedded += r.embedded;
        indexRemaining = r.remaining;
        if (r.failed > 0) {
          indexError = `${r.failed} entries failed to embed. Stopped; nothing was lost, run it again to resume.`;
          indexStep = 'idle';
          break;
        }
        if (r.remaining === 0 || r.embedded === 0) {
          indexStep = 'done';
          break;
        }
      }
    } catch (e) {
      indexError = e instanceof Error ? e.message : 'Indexing failed';
      indexStep = 'idle';
    }
    try {
      indexInfo = await getIndexStatus();
    } catch {
      /* the numbers are a convenience */
    }
  }

  function applyFilters() {
    offset = 0;
    void loadList();
  }

  function pick(next: string) {
    tag = tag === next ? '' : next;
    applyFilters();
  }

  async function doTrial() {
    if (!selectedId || trialBusy || !trialPrompt.trim()) return;
    trialBusy = true;
    trialError = '';
    trialResult = null;
    try {
      trialResult = await runTrial(selectedId, trialPrompt);
    } catch (e) {
      trialError = e instanceof Error ? e.message : 'Could not run the trial';
    } finally {
      trialBusy = false;
    }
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
    await Promise.all([loadList(), loadTags(), loadSources(), loadSuggested()]);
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
    <button class="ghost" onclick={() => { void loadList(); void loadTags(); void loadSources(); }} aria-label="Refresh the catalog">
      <RefreshCw size={14} /> Refresh
    </button>
  </header>

  <p class="lede">
    Skills come from GitHub repositories you register as <strong>sources</strong>. Syncing a source lists
    what it holds; it does not trust anything. Verify a skill, read what it needs, then install it with
    a reason. Installing does not enable it in any project: that happens per project in
    <a href="/settings">Project settings</a>.
  </p>

  <section class="sources" aria-label="Sources" data-testid="sources-panel">
    <h2><GitBranch size={15} /> Sources</h2>

    {#if sourcesError}
      <p class="notice bad" role="alert" data-testid="sources-error"><AlertTriangle size={14} /> {sourcesError}</p>
    {/if}

    {#if !sourcesError && sources.length === 0}
      <p class="hint" data-testid="sources-empty">
        <strong>No sources yet.</strong> Add a public GitHub repository as <code>owner/name</code>, for example
        <code>levalencia/agent-god-mode</code>. Only github.com is ever contacted, and only that repository's text files are read.
      </p>
    {/if}


    {#if suggested.length}
      <div class="suggested" data-testid="suggested-panel">
        <div class="suggested-head">
          <strong>Well-known sources</strong>
          <span class="meta">{suggested.length} not added yet. Adding only records where to look: nothing is downloaded, scanned or installed until you sync and review.</span>
          <button class="ghost" onclick={() => doAddSuggested()} disabled={sourceBusy !== null} data-testid="suggested-add-all">
            Add all {suggested.length}
          </button>
        </div>
        <ul class="suggested-list">
          {#each suggested as item (item.repo)}
            <li>
              <span class="suggested-repo">{item.repo}</span>
              <span class="meta">{item.why}</span>
              <button class="ghost" onclick={() => doAddSuggested(item.repo)} disabled={sourceBusy !== null} data-testid="suggested-add-{item.repo}" aria-label={`Add ${item.repo}`}>Add</button>
            </li>
          {/each}
        </ul>
      </div>
    {/if}

    <ul class="source-grid" data-testid="source-grid">
      {#each sources as s (s.id)}
        <li class="source-tile" data-testid="source-row" data-status={s.last_status}>
          <div class="tile-head">
            <a href={s.url} target="_blank" rel="noreferrer noopener" class="tile-repo" title={s.repo}><strong>{s.repo}</strong></a>
            <span class="pill">{s.ref}</span>
          </div>
          <p class="meta tile-counts">{s.entries} in the catalog · {s.installed} installed</p>
          <p class="meta sync-line {s.last_status}">{describeSync(s)}</p>
          {#if confirmRemove && confirmRemove.id === s.id}
            <div class="confirm" role="alertdialog" aria-label="Confirm removing the source" data-testid="source-confirm">
              <p>
                Remove <strong>{s.repo}</strong>? Its {s.entries} skills are kept in the catalog
                (installed ones stay installed); only the link to this source goes.
              </p>
              <div class="actions">
                <button class="primary" onclick={() => doRemove(s)}>Yes, remove</button>
                <button class="ghost" onclick={() => (confirmRemove = null)}>Cancel</button>
              </div>
            </div>
          {:else}
            <div class="source-actions">
              <!-- The accessible name STARTS with the visible text ("label in name"), then says which repo. -->
              <button class="primary" onclick={() => doSync(s)} disabled={sourceBusy !== null} aria-label={`${syncLabel(s)} ${s.repo}`}>
                {syncLabel(s)}
              </button>
              <button class="ghost" onclick={() => showSkillsOf(s)} aria-label={`Show skills of ${s.repo}`}>Show skills</button>
              <button class="ghost" onclick={() => (confirmRemove = s)} disabled={sourceBusy !== null} aria-label={`Remove ${s.repo}`}>Remove</button>
            </div>
          {/if}
        </li>
      {/each}
    </ul>

    <form
      class="add-source"
      onsubmit={(e) => {
        e.preventDefault();
        void doAddSource();
      }}
    >
      <input
        placeholder="owner/name"
        bind:value={newRepo}
        aria-label="GitHub repository"
        autocomplete="off"
        spellcheck="false"
        data-testid="source-repo-input"
      />
      <input placeholder="branch or tag" bind:value={newRef} aria-label="Branch or tag" spellcheck="false" class="ref" />
      <button class="primary" type="submit" disabled={!repoOk || sourceBusy !== null} data-testid="source-add">
        {sourceBusy === 'add' ? 'Adding…' : 'Add source'}
      </button>
    </form>
    {#if repoHelp}<p class="meta warn" data-testid="source-repo-help">{repoHelp}</p>{/if}
    {#if sourceNotice}<p class="notice {sourceTone}" role={sourceTone === 'bad' ? 'alert' : 'status'} data-testid="source-notice" data-tone={sourceTone}>{sourceNotice}</p>{/if}
  </section>

  {#if facets}
    <section class="facets" aria-label="Quick filters" data-testid="facet-bar">
      <div class="facet-row" role="group" aria-label="Filter by status">
        <span class="facet-label">Status</span>
        <button class="fchip" class:on={status === ''} aria-pressed={status === ''} onclick={() => chooseStatus('')} data-testid="chip-status-all">
          All <span>{facets.total}</span>
        </button>
        {#each STATUS_CHIP_ORDER as s (s)}
          {@const n = facets.status.find((f) => f.value === s)?.count ?? 0}
          {#if n > 0 || status === s}
            <button class="fchip s-{s}" class:on={status === s} aria-pressed={status === s} onclick={() => chooseStatus(s)} data-testid="chip-status-{s}">
              {STATUS_LABEL[s]} <span>{n}</span>
            </button>
          {/if}
        {/each}
      </div>
      <div class="facet-row" role="group" aria-label="Filter by source">
        <span class="facet-label">Source</span>
        {#each facets.sources as src (src.id)}
          <button class="fchip" class:on={sourceFilter === src.id} aria-pressed={sourceFilter === src.id} onclick={() => chooseSource(src.id)} data-testid="chip-source-{src.id}">
            {src.ref === 'main' ? src.repo : `${src.repo}@${src.ref}`} <span>{src.count}</span>
          </button>
        {/each}
        {#if facets.no_source > 0 || sourceFilter === 'none'}
          <button class="fchip" class:on={sourceFilter === 'none'} aria-pressed={sourceFilter === 'none'} onclick={() => chooseSource('none')} data-testid="chip-source-none">
            Command line <span>{facets.no_source}</span>
          </button>
        {/if}
      </div>
    </section>
  {/if}

  <section class="filters" aria-label="Filters">
    <input
      type="search"
      placeholder={mode === 'semantic' ? 'Describe what you want to do' : 'Search name, description or tags'}
      bind:value={q}
      onkeydown={(e) => e.key === 'Enter' && applyFilters()}
      aria-label="Search skills"
      data-testid="skills-search"
    />
    <select bind:value={status} onchange={applyFilters} aria-label="Filter by status" data-testid="skills-status">
      <option value="">Any status</option>
      {#each STATUSES as s (s)}<option value={s}>{STATUS_LABEL[s]}</option>{/each}
    </select>
    <select bind:value={sourceFilter} onchange={applyFilters} aria-label="Filter by source" data-testid="skills-source">
      <option value="">Any source</option>
      {#each sources as s (s.id)}<option value={s.id}>{s.ref === 'main' ? s.repo : `${s.repo}@${s.ref}`}</option>{/each}
      <option value="none">Command line imports</option>
    </select>
    <select bind:value={sort} onchange={applyFilters} aria-label="Sort skills" data-testid="skills-sort">
      {#each SORT_OPTIONS as o (o.value)}<option value={o.value}>{o.label}</option>{/each}
    </select>
    <div class="modes" role="group" aria-label="Search mode">
      <button class="chip" class:on={mode === 'words'} aria-pressed={mode === 'words'} onclick={() => { mode = 'words'; if (q.trim()) applyFilters(); }} data-testid="mode-words">By words</button>
      <button class="chip" class:on={mode === 'semantic'} aria-pressed={mode === 'semantic'} onclick={() => { mode = 'semantic'; if (q.trim()) applyFilters(); }} data-testid="mode-semantic">By meaning</button>
    </div>
    <button class="primary" onclick={applyFilters}>Search</button>
    <button class="ghost" onclick={toggleIndex} aria-expanded={indexOpen} data-testid="index-open">Meaning index</button>
    <div class="chips" aria-label="Popular tags">
      {#each tags as t (t.tag)}
        <button class="chip" class:on={tag === t.tag} onclick={() => pick(t.tag)} aria-pressed={tag === t.tag}>
          {t.tag} <span>{t.count}</span>
        </button>
      {/each}
    </div>
  </section>

  {#if indexOpen}
    <section class="index-panel" data-testid="index-panel" aria-label="Meaning index">
      <h3>Meaning index</h3>
      {#if indexInfo}
        <p>
          {grouped(indexInfo.indexed)} of {grouped(indexInfo.total)} skills are indexed with <code>{indexInfo.model}</code>.
        </p>
        {#if !indexInfo.usable}
          <p class="notice bad">Meaning search needs a real embedding provider. This stack uses a mock, so nothing can be indexed.</p>
        {:else if indexInfo.pending === 0}
          <p class="notice ok">Everything is indexed and up to date. Nothing to spend.</p>
        {:else if indexStep === 'running'}
          <p data-testid="index-progress">Indexing… {grouped(indexEmbedded)} done, {grouped(indexRemaining)} left.</p>
        {:else if indexStep === 'done'}
          <p class="notice ok" data-testid="index-done">Done: {grouped(indexEmbedded)} skills indexed.</p>
        {:else if indexStep === 'confirm'}
          <p class="notice warn" data-testid="index-cost">
            This will embed {grouped(indexInfo.pending)} skills, about {grouped(indexInfo.approxTokens)} tokens at most
            ({grouped(indexInfo.characters)} characters). It calls the embedding provider and may cost money.
            It runs in batches of {INDEX_BATCH} and can be stopped by closing the page; finished batches are kept.
          </p>
          <div class="row">
            <button class="primary" onclick={runIndex} data-testid="index-confirm">Yes, spend it</button>
            <button class="ghost" onclick={() => (indexStep = 'idle')} data-testid="index-cancel">Cancel</button>
          </div>
        {:else}
          <p>
            {grouped(indexInfo.pending)} skills are not indexed. Reading this cost nothing; indexing them is
            up to {grouped(indexInfo.approxTokens)} tokens.
          </p>
          <button class="primary" onclick={() => (indexStep = 'confirm')} data-testid="index-start">Index {grouped(indexInfo.pending)} skills</button>
        {/if}
      {/if}
      {#if indexError}<p class="notice bad" role="alert" data-testid="index-error"><AlertTriangle size={14} /> {indexError}</p>{/if}
    </section>
  {/if}

  {#if error}
    <div class="notice bad" role="alert"><AlertTriangle size={16} /> {error}</div>
  {/if}

  <div class="layout">
    <section class="list" aria-label="Skills">
      <p class="count" data-testid="skills-count">
        {#if loading}Loading…{:else}{total} skill{total === 1 ? '' : 's'}{tag ? ` tagged “${tag}”` : ''}{/if}
      </p>
      {#if explain && !loading}<p class="explain" data-testid="search-explain">{explain}</p>{/if}

      {#if !loading && !error && items.length === 0}
        <div class="empty" data-testid="skills-empty">
          <p><strong>Nothing here yet.</strong></p>
          <p>Add a GitHub source above and press <strong>Sync</strong>: its skills appear here as “Imported, not scanned”.</p>
          <p>Or from the command line, with a local checkout:</p>
          <pre>uv run python -m app.cli.import_skills --source &lt;checkout&gt; --repo owner/name</pre>
          <p>That command is a dry run until you add <code>--apply</code>.</p>
        </div>
      {/if}

      {#if cardError}<p class="notice bad" role="alert" data-testid="card-error"><AlertTriangle size={14} /> {cardError}</p>{/if}

      <div class="grid">
        {#each items as item (item.catalog_id)}
          <!-- The whole card selects on click. The skill NAME is a real button, so the keyboard has its own path. -->
          <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
          <article
            class="card"
            class:selected={selectedId === item.catalog_id}
            onclick={() => select(item.catalog_id)}
            data-testid="skill-card"
            data-status={item.status}
          >
            <div class="card-top">
              <button class="card-title" onclick={(e) => { e.stopPropagation(); select(item.catalog_id); }}>{item.display_name}</button>
              <span class="pill s-{item.status}">{STATUS_LABEL[item.status]}</span>
            </div>
            {#if item.similarity !== undefined}
              <p class="meta sim" data-testid="similarity">Closeness: {Math.round(item.similarity * 100)}%</p>
            {/if}
            <p class="desc">{item.description}</p>
            <p class="meta" data-testid="card-source">Source: {item.source_repo ?? 'command line'}</p>
            <p class="meta" data-testid="card-path">Folder: {shortPath(item.path)}</p>
            {#if twins.has(item.display_name.toLowerCase())}
              <p class="meta warn" data-testid="card-twin">Same name as another skill here. Check the folder and description before you install.</p>
            {/if}
            <p class="meta">{provenanceLine(item)}</p>
            {#if item.needs_mcp.length || item.needs_tools.length}
              <p class="meta needs">
                Needs: {[...item.needs_mcp.map((m) => `MCP ${m}`), ...item.needs_tools].join(', ')}
              </p>
            {/if}
            {#if item.status === 'imported'}
              <div class="card-actions">
                <button class="primary small" disabled={cardBusy !== null} onclick={(e) => { e.stopPropagation(); void verifyFromCard(item); }}>
                  {cardBusy === item.catalog_id ? 'Verifying…' : 'Verify'}
                </button>
              </div>
            {:else if item.status === 'needs_review'}
              <div class="card-actions">
                <button class="ghost small" onclick={(e) => { e.stopPropagation(); select(item.catalog_id); }}>Read the warnings</button>
              </div>
            {:else if item.status === 'verified'}
              <div class="card-actions">
                <button class="primary small" onclick={(e) => { e.stopPropagation(); select(item.catalog_id); }}>Review and install</button>
              </div>
            {/if}
          </article>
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

        {#if trialable}
          <section class="trial" aria-label="Try this skill" data-testid="trial-panel">
            <h3><FlaskConical size={14} /> Try it before you enable it</h3>
            <p class="meta">Runs one prompt twice on the same model: with this skill, then without it. It does not enable the skill anywhere.</p>
            <label class="reason">
              Prompt
              <textarea rows="3" maxlength={TRIAL_MAX_PROMPT} bind:value={trialPrompt} data-testid="trial-prompt" placeholder="Ask something this skill should help with"></textarea>
            </label>
            <div class="actions">
              <button class="primary" onclick={doTrial} disabled={trialBusy || !trialPrompt.trim()} data-testid="trial-run">
                {trialBusy ? 'Running both…' : 'Run with and without'}
              </button>
            </div>
            {#if trialError}<p class="notice bad" role="alert" data-testid="trial-error">{trialError}</p>{/if}
            {#if trialResult}
              <div class="trial-grid">
                <div class="trial-col" data-testid="trial-with">
                  <h4>With the skill</h4>
                  <p class="meta">{trialResult.with_skill.input_tokens} in · {trialResult.with_skill.output_tokens} out · {trialResult.with_skill.elapsed_ms} ms</p>
                  <pre class="body">{trialResult.with_skill.output}</pre>
                </div>
                <div class="trial-col" data-testid="trial-without">
                  <h4>Without it</h4>
                  <p class="meta">{trialResult.without_skill.input_tokens} in · {trialResult.without_skill.output_tokens} out · {trialResult.without_skill.elapsed_ms} ms</p>
                  <pre class="body">{trialResult.without_skill.output}</pre>
                </div>
              </div>
              <p class="meta" data-testid="trial-hash">Revision {trialResult.skill.content_hash.slice(0, 12)} · instructions {trialResult.skill.instruction_bytes} bytes</p>
              <p class="meta" data-testid="trial-scope">{TRIAL_SCOPE_LABEL}</p>
            {/if}
          </section>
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
  .facets { display: flex; flex-direction: column; gap: 0.5rem; background: var(--bg-secondary, #10161f); border: 1px solid var(--border); border-radius: 0.75rem; padding: 0.7rem 0.8rem; }
  .facet-row { display: flex; flex-wrap: wrap; gap: 0.4rem; align-items: center; }
  .facet-label { font-size: 0.7rem; text-transform: uppercase; letter-spacing: 0.06em; color: var(--accent); width: 4.2rem; flex-shrink: 0; }
  .fchip { background: var(--bg-tertiary, #151c26); border: 1px solid var(--border); color: var(--text-secondary, #aab4c3); border-radius: 999px; padding: 0.2rem 0.7rem; font-size: 0.76rem; cursor: pointer; min-height: 1.9rem; }
  .fchip { display: inline-flex; align-items: center; gap: 0.45rem; line-height: 1.2; }
  .fchip span { background: rgba(255,255,255,0.09); color: var(--text-secondary, #aab4c3); border-radius: 999px; padding: 0.02rem 0.45rem; font-size: 0.7rem; font-variant-numeric: tabular-nums; }
  .fchip:hover { border-color: var(--accent); color: var(--text-primary, #f3f7fb); }
  .fchip.on { background: var(--accent); border-color: var(--accent); color: #12161c; font-weight: 700; }
  .fchip.on span { background: rgba(18,22,28,0.18); color: #12161c; }
  .fchip.s-blocked:not(.on) { border-color: var(--error); }
  .fchip.s-needs_review:not(.on) { border-color: var(--warning); }
  .fchip.s-installed:not(.on) { border-color: var(--success); }
  @media (max-width: 40rem) { .facet-label { width: 100%; } }
  .chips { display: flex; flex-wrap: wrap; gap: 0.4rem; width: 100%; }
  .chip { background: var(--bg-tertiary, #151c26); border: 1px solid var(--border); color: var(--text-secondary, #aab4c3); border-radius: 999px; padding: 0.15rem 0.6rem; font-size: 0.72rem; cursor: pointer; }
  .chip span { color: var(--text-muted, #7f8b9b); margin-left: 0.25rem; }
  .chip.on, .chip:hover { border-color: var(--accent); color: var(--text-primary, #f3f7fb); }
  .layout { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr); gap: 1.25rem; align-items: start; }
  @media (max-width: 62rem) { .layout { grid-template-columns: 1fr; } }
  .modes { display: inline-flex; gap: 0.3rem; }
  .explain { font-size: 0.8rem; color: var(--text-secondary, #b6c2d1); margin: -0.3rem 0 0.7rem; border-left: 2px solid var(--accent, #ff8a3d); padding-left: 0.6rem; }
  .index-panel { background: var(--bg-secondary, #10161f); border: 1px solid var(--border); border-radius: 0.75rem; padding: 0.8rem 1rem; margin-bottom: 0.8rem; display: flex; flex-direction: column; gap: 0.5rem; }
  .index-panel h3 { margin: 0; font-size: 0.9rem; }
  .index-panel .row { display: flex; gap: 0.5rem; }
  .sim { color: var(--accent, #ff8a3d); }
  .count { font-size: 0.78rem; color: var(--text-muted, #7f8b9b); margin-bottom: 0.6rem; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(16rem, 1fr)); gap: 0.8rem; }
  .card { text-align: left; background: var(--bg-secondary, #10161f); border: 1px solid var(--border); border-radius: 0.75rem; padding: 0.85rem; cursor: pointer; color: inherit; display: flex; flex-direction: column; gap: 0.35rem; }
  .card-title { background: none; border: 0; padding: 0; color: inherit; font: inherit; font-weight: 700; cursor: pointer; text-align: left; overflow-wrap: anywhere; }
  .card-actions { margin-top: 0.4rem; display: flex; gap: 0.4rem; }
  button.small { padding: 0.25rem 0.7rem; font-size: 0.74rem; }
  .sources { background: var(--bg-secondary, #10161f); border: 1px solid var(--border); border-radius: 0.75rem; padding: 0.9rem 1rem; display: flex; flex-direction: column; gap: 0.6rem; }
  .sources h2 { font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.06em; color: var(--accent); margin: 0; display: flex; gap: 0.4rem; align-items: center; }
  .hint code { background: var(--bg, #0a0f16); padding: 0.05rem 0.35rem; border-radius: 0.3rem; font-size: 0.75rem; }
  .source-grid { list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(auto-fill, minmax(17rem, 1fr)); gap: 0.6rem; }
  .suggested { border: 1px dashed var(--border); border-radius: 0.6rem; padding: 0.6rem 0.75rem; display: grid; gap: 0.5rem; }
  .suggested-head { display: flex; flex-wrap: wrap; gap: 0.6rem; align-items: center; }
  .suggested-head .meta { flex: 1; min-width: 14rem; }
  .suggested-list { list-style: none; margin: 0; padding: 0; display: grid; gap: 0.3rem; max-height: 14rem; overflow: auto; }
  .suggested-list li { display: flex; gap: 0.6rem; align-items: center; }
  .suggested-repo { font-weight: 600; font-size: 0.8rem; min-width: 15rem; }
  .suggested-list .meta { flex: 1; }
  .source-tile { border: 1px solid var(--border); border-radius: 0.6rem; padding: 0.7rem 0.8rem; display: flex; flex-direction: column; gap: 0.35rem; background: var(--bg-tertiary, #151c26); }
  .source-tile[data-status='failed'] { border-color: var(--error); }
  .source-tile[data-status='ok'] { border-color: var(--success); }
  .tile-head { display: flex; gap: 0.5rem; align-items: center; justify-content: space-between; }
  .tile-repo { color: var(--text-primary, #f3f7fb); text-decoration: none; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
  .tile-repo:hover { color: var(--accent); }
  .tile-counts { margin: 0; }
  .source-tile .sync-line { margin: 0; flex: 1; font-size: 0.75rem; }
  .source-tile .source-actions { margin-top: auto; }
  .sync-line.ok { color: var(--success); }
  .sync-line.failed { color: var(--error); }
  .source-actions { display: flex; gap: 0.4rem; flex-wrap: wrap; }
  .add-source { display: flex; gap: 0.5rem; flex-wrap: wrap; align-items: center; }
  .add-source input { background: var(--bg-tertiary, #151c26); color: var(--text-primary, #f3f7fb); border: 1px solid var(--border); border-radius: 0.5rem; padding: 0.4rem 0.6rem; font-size: 0.8rem; min-width: 15rem; }
  .add-source input.ref { min-width: 8rem; max-width: 10rem; }
  .confirm { border: 1px solid var(--warning); border-radius: 0.6rem; padding: 0.7rem 0.85rem; font-size: 0.8rem; }
  .meta.warn { color: var(--warning); }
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
  .body { white-space: pre-wrap; max-height: 20rem; min-height: 8rem; flex-shrink: 0; overflow: auto; }
  .verdict { display: flex; align-items: center; gap: 0.4rem; font-weight: 600; font-size: 0.85rem; }
  .v-pass { color: var(--success); } .v-warn { color: var(--warning); } .v-dangerous { color: var(--error); }
  .verdict small { font-weight: 400; color: var(--text-muted, #7f8b9b); }
  .trial { border-top: 1px solid var(--border); margin-top: 1rem; padding-top: 0.2rem; }
  .trial-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0.6rem; margin-top: 0.6rem; }
  .trial-col { min-width: 0; }
  .trial-col h4 { font-size: 0.75rem; margin: 0 0 0.2rem; color: var(--accent); }
  .trial-col .body { max-height: 14rem; }
  @media (max-width: 40rem) { .trial-grid { grid-template-columns: 1fr; } }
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
