<script lang="ts">
  import { AlertTriangle, Loader2, Search, Sparkles, X } from 'lucide-svelte';
  import { searchProjectSkills, type SkillSearchItem } from '$lib/skills';

  const MAX_CHOSEN = 10; // the server accepts at most this many forced skills per message

  let {
    projectId,
    selected = [],
    onApply,
    onClose,
  }: {
    projectId: string;
    selected?: string[];
    onApply: (capabilityIds: string[]) => void;
    onClose: () => void;
  } = $props();

  let query = $state('');
  let results = $state<SkillSearchItem[]>([]);
  let degraded = $state(false);
  let searched = $state(false);
  let loading = $state(false);
  let error = $state('');
  // Choices live in their own set, so a later search that no longer returns a skill does not
  // silently un-choose it.
  // svelte-ignore state_referenced_locally -- the starting choices are a one-time snapshot on purpose
  let chosen = $state<string[]>([...selected]);
  let atLimit = $state(false);
  let inputEl: HTMLInputElement | undefined = $state();
  let dialogEl: HTMLElement | undefined = $state();
  let generation = 0;

  // A new search may start while one is running (the user corrected a typo); the newer one wins.
  const canSearch = $derived(query.trim() !== '');
  let inFlight = '';
  const resultIds = $derived(new Set(results.map((r) => r.capability_id)));
  // chosen skills that the current results do not show are listed separately
  const hiddenChosen = $derived(chosen.filter((id) => !resultIds.has(id)));

  async function runSearch() {
    if (!canSearch) return;
    const text = query.trim();
    if (loading && text === inFlight) return; // the same search is already running
    inFlight = text;
    const mine = ++generation;
    loading = true;
    error = '';
    try {
      const found = await searchProjectSkills(projectId, query, 12);
      if (mine !== generation) return; // a newer search is already running or has finished
      results = found.items;
      degraded = found.degraded;
      searched = true;
    } catch (cause) {
      if (mine !== generation) return;
      error = cause instanceof Error ? cause.message : 'Search failed';
    } finally {
      if (mine === generation) {
        loading = false;
        inFlight = '';
      }
    }
  }

  function toggle(id: string) {
    atLimit = false;
    if (chosen.includes(id)) {
      chosen = chosen.filter((c) => c !== id);
      return;
    }
    if (chosen.length >= MAX_CHOSEN) {
      atLimit = true;
      return;
    }
    chosen = [...chosen, id];
  }

  function onSearchKey(event: KeyboardEvent) {
    if (event.key === 'Enter') {
      event.preventDefault();
      void runSearch();
    }
  }

  function onDialogKey(event: KeyboardEvent) {
    if (event.key === 'Escape') {
      event.preventDefault();
      onClose();
      return;
    }
    if (event.key !== 'Tab' || !dialogEl) return;
    const focusable = Array.from(
      dialogEl.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), [tabindex="0"]'),
    );
    if (focusable.length === 0) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  const percent = (value: number | null) => (value === null ? '' : `${Math.round(value * 100)}%`);

  /** "trigger:code review" -> "matched “code review”"; the vector reason is shown as a percentage. */
  function humanReason(item: SkillSearchItem): string {
    const parts = item.reason
      .split(',')
      .filter((part) => !part.startsWith('vector:') && !part.startsWith('metadata_overlap:'))
      .map((part) => {
        if (part.startsWith('trigger:')) return `matched “${part.slice('trigger:'.length)}”`;
        if (part === 'project_pin') return 'pinned for this project';
        if (part === 'user_selected') return 'chosen by you';
        return part;
      });
    if (item.similarity !== null) parts.push(`${percent(item.similarity)} similar`);
    return parts.length ? parts.join(' · ') : 'related by words';
  }

  // Focus the search box as soon as the dialog is in the document, so a user can type at once.
  $effect(() => {
    inputEl?.focus();
  });
</script>

<div
  class="backdrop"
  data-testid="skill-picker-backdrop"
  role="presentation"
  onclick={(event) => {
    if (event.target === event.currentTarget) onClose();
  }}
>
  <div
    class="dialog"
    role="dialog"
    aria-modal="true"
    aria-label="Choose skills for this message"
    tabindex="-1"
    bind:this={dialogEl}
    onkeydown={onDialogKey}
  >
    <header>
      <h2><Sparkles size={16} aria-hidden="true" /> Skills for this message</h2>
      <button type="button" class="icon" onclick={onClose} aria-label="Close"><X size={16} /></button>
    </header>

    <p class="intro">
      Search the skills enabled in project <strong>{projectId}</strong> by a word or a sentence, then
      tick the ones to use for your next message only.
    </p>

    <div class="searchrow">
      <Search size={15} aria-hidden="true" />
      <input
        bind:this={inputEl}
        bind:value={query}
        type="search"
        placeholder="e.g. code review, slow queries, release checklist"
        aria-label="Search skills"
        autocomplete="off"
        maxlength="500"
        onkeydown={onSearchKey}
      />
      <button type="button" class="primary" disabled={!canSearch} onclick={runSearch}>Search</button>
    </div>

    {#if degraded}
      <p class="mode" role="status" aria-label="Search mode">
        Vector search is unavailable, so results use word matching only.
      </p>
    {/if}

    <div class="body">
      {#if loading}
        <p class="state"><Loader2 size={15} class="spin" /> Searching…</p>
      {:else if error}
        <div class="state error" role="alert"><AlertTriangle size={15} /><span>{error}</span></div>
      {:else if searched && results.length === 0}
        <p class="state">
          No enabled skill matches that. Enable skills in Settings, or try other words.
        </p>
      {/if}

      {#if results.length > 0 && !loading}
        <ul class="results">
          {#each results as r (r.capability_id)}
            <li class:on={chosen.includes(r.capability_id)}>
              <label>
                <input
                  type="checkbox"
                  checked={chosen.includes(r.capability_id)}
                  onchange={() => toggle(r.capability_id)}
                  aria-label={`Use ${r.name}`}
                />
                <span class="text">
                  <strong>{r.name}</strong>
                  {#if r.pinned}<span class="tag">pinned</span>{/if}
                  <span class="desc">{r.description}</span>
                  <span class="why">{humanReason(r)}</span>
                </span>
              </label>
            </li>
          {/each}
        </ul>
      {/if}

      {#if hiddenChosen.length > 0}
        <div class="kept">
          <p class="kept-title">Also chosen</p>
          <ul>
            {#each hiddenChosen as id (id)}
              <li>
                <label>
                  <input type="checkbox" checked onchange={() => toggle(id)} aria-label={`Use ${id}`} />
                  <span>{id}</span>
                </label>
              </li>
            {/each}
          </ul>
        </div>
      {/if}
    </div>

    {#if atLimit}
      <p class="limit" role="status">You can use at most {MAX_CHOSEN} skills per message.</p>
    {/if}

    <footer>
      <button type="button" class="ghost" onclick={() => (chosen = [])} disabled={chosen.length === 0}>
        Clear choices
      </button>
      <span class="spacer"></span>
      <button type="button" class="ghost" onclick={onClose}>Cancel</button>
      <button type="button" class="primary" onclick={() => onApply([...chosen])} disabled={chosen.length === 0 && selected.length === 0}>
        {chosen.length === 0 ? 'Apply' : `Use ${chosen.length} skill${chosen.length === 1 ? '' : 's'}`}
      </button>
    </footer>
  </div>
</div>

<style>
  .backdrop{position:fixed;inset:0;z-index:70;display:grid;place-items:center;background:rgba(0,0,0,.6);padding:1rem}
  .dialog{width:min(640px,100%);max-height:min(80vh,720px);display:grid;grid-template-rows:auto auto auto auto 1fr auto auto;gap:.65rem;padding:1rem;border-radius:.8rem;border:1px solid var(--border);background:var(--bg,#0d1117);box-shadow:0 20px 60px rgba(0,0,0,.6)}
  header{display:flex;align-items:center;justify-content:space-between}
  h2{margin:0;display:flex;align-items:center;gap:.4rem;font-size:1rem}
  .intro{margin:0;font-size:.82rem;color:var(--muted);line-height:1.45}
  .searchrow{display:flex;align-items:center;gap:.5rem}
  .searchrow input{flex:1;min-width:0;min-height:40px;padding:.4rem .65rem;border-radius:.5rem;border:1px solid var(--border);background:var(--bg);color:inherit;font:inherit}
  .mode,.limit{margin:0;padding:.45rem .6rem;border-radius:.5rem;border:1px solid color-mix(in srgb,#d29922 60%,var(--border));color:#d29922;font-size:.78rem}
  .body{overflow:auto;min-height:6rem;display:grid;align-content:start;gap:.5rem}
  .state{display:flex;align-items:center;gap:.45rem;margin:0;font-size:.85rem;color:var(--muted)}
  .state.error{color:#ff7b72}
  .results,.kept ul{list-style:none;margin:0;padding:0;display:grid;gap:.4rem}
  .results li,.kept li{border:1px solid var(--border);border-radius:.55rem;padding:.55rem .65rem}
  .results li.on{border-color:var(--accent);background:color-mix(in srgb,var(--accent) 9%,transparent)}
  label{display:flex;gap:.6rem;align-items:flex-start;cursor:pointer}
  input[type='checkbox']{margin-top:.25rem;width:1rem;height:1rem;accent-color:var(--accent,#ff8a1f)}
  .text{display:grid;gap:.15rem;min-width:0}
  .desc{font-size:.8rem;color:var(--muted)}
  .why{font-size:.74rem;color:var(--muted);font-variant-numeric:tabular-nums}
  .tag{margin-left:.4rem;padding:0 .4rem;border-radius:999px;border:1px solid var(--border);font-size:.68rem;color:var(--muted)}
  .kept-title{margin:0 0 .3rem;font-size:.74rem;text-transform:uppercase;letter-spacing:.06em;color:var(--muted)}
  footer{display:flex;align-items:center;gap:.5rem}
  .spacer{flex:1}
  button{display:inline-flex;align-items:center;gap:.35rem;min-height:40px;padding:.4rem .85rem;border-radius:.5rem;border:1px solid var(--border);background:transparent;color:inherit;font:inherit;cursor:pointer}
  button:disabled{opacity:.45;cursor:not-allowed}
  button.primary{background:var(--accent,#ff8a1f);border-color:var(--accent,#ff8a1f);color:#0d1117;font-weight:600}
  button.icon{min-height:32px;padding:.2rem .45rem}
  :global(.spin){animation:sp-spin 1s linear infinite}
  @keyframes sp-spin{to{transform:rotate(360deg)}}
</style>
