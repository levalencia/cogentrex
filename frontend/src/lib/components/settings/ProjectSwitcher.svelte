<script lang="ts">
  import { onMount } from 'svelte';
  import { AlertTriangle, CheckCircle2, FolderKey, Loader2, Plus } from 'lucide-svelte';
  import {
    PROJECT_ID_HELP,
    createProject,
    isValidProjectId,
    listProjects,
    normalizeProjectId,
    type Project,
  } from '$lib/projects';

  let { value, onChange }: { value: string; onChange: (projectId: string) => void } = $props();

  let projects = $state<Project[]>([]);
  let loaded = $state(false);
  let loadError = $state('');
  let creating = $state(false); // the form is open
  let name = $state('');
  let busy = $state(false);
  let createError = $state('');
  let notice = $state('');
  let inputEl: HTMLInputElement | undefined = $state();
  let destroyed = false;

  // The stored project may not be in the list (deleted elsewhere, typed before this existed). Show
  // it anyway so the select never silently jumps to a different project than the one in use.
  const options = $derived.by(() => {
    // Until the list arrives, show only the project in use (no counts), so a half-loaded list is
    // never mistaken for the real one. After a failed load that single option is all there is.
    if (!loaded) {
      return value
        ? [{ project_id: value, is_default: value === 'default', enabled_skills: 0, created_at: null }]
        : [];
    }
    const known = projects.map((p) => p.project_id);
    return known.includes(value) || !value
      ? projects
      : [...projects, { project_id: value, is_default: false, enabled_skills: 0, created_at: null }];
  });

  const candidate = $derived(normalizeProjectId(name));
  const invalid = $derived(candidate !== '' && !isValidProjectId(candidate));
  const canCreate = $derived(!busy && candidate !== '' && !invalid);

  async function load() {
    loadError = '';
    try {
      const result = await listProjects();
      if (!destroyed) {
        projects = result;
        loaded = true;
      }
    } catch (cause) {
      if (!destroyed) loadError = cause instanceof Error ? cause.message : 'Could not load projects';
    }
  }

  function open() {
    creating = true;
    notice = '';
    createError = '';
    // focus after the input exists
    queueMicrotask(() => inputEl?.focus());
  }

  function close() {
    creating = false;
    name = '';
    createError = '';
  }

  async function submit() {
    if (!canCreate) {
      if (invalid) createError = PROJECT_ID_HELP;
      return;
    }
    busy = true;
    createError = '';
    try {
      const { project, created } = await createProject(name);
      if (destroyed) return;
      notice = created
        ? `Project "${project.project_id}" created.`
        : `Project "${project.project_id}" already existed. Switched to it.`;
      close();
      await load();
      onChange(project.project_id);
    } catch (cause) {
      if (!destroyed) createError = cause instanceof Error ? cause.message : 'Could not create the project';
    } finally {
      if (!destroyed) busy = false;
    }
  }

  function onKey(event: KeyboardEvent) {
    if (event.key === 'Enter') {
      event.preventDefault();
      void submit();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      close();
    }
  }

  onMount(() => {
    destroyed = false;
    void load();
    return () => {
      destroyed = true;
    };
  });
</script>

<section class="switcher" aria-label="Active project">
  <div class="row">
    <span class="label"><FolderKey size={16} aria-hidden="true" /> Project</span>
    <label class="sr-only" for="project-select">Project</label>
    <select
      id="project-select"
      aria-label="Project"
      value={value}
      onchange={(event) => onChange((event.currentTarget as HTMLSelectElement).value)}
    >
      {#each options as p (p.project_id)}
        <option value={p.project_id}>
          {p.project_id}{p.is_default ? ' (default)' : ''}{p.enabled_skills > 0
            ? ` · ${p.enabled_skills} skill${p.enabled_skills === 1 ? '' : 's'}`
            : ''}
        </option>
      {/each}
    </select>
    {#if !creating}
      <button type="button" class="ghost" onclick={open} aria-label="New project">
        <Plus size={14} /> New project
      </button>
    {/if}
  </div>

  {#if creating}
    <div class="create">
      <label class="sr-only" for="new-project-name">New project name</label>
      <input
        id="new-project-name"
        bind:this={inputEl}
        bind:value={name}
        type="text"
        autocomplete="off"
        spellcheck="false"
        placeholder="e.g. skill-test"
        aria-label="New project name"
        aria-invalid={invalid ? 'true' : 'false'}
        aria-describedby="new-project-help"
        disabled={busy}
        onkeydown={onKey}
      />
      <button type="button" class="primary" disabled={!canCreate} onclick={submit}>
        {#if busy}<Loader2 size={14} class="spin" /> Creating…{:else}Create{/if}
      </button>
      <button type="button" class="ghost" onclick={close} disabled={busy}>Cancel</button>
      <p id="new-project-help" class="help">{PROJECT_ID_HELP} Press Enter to create.</p>
    </div>
  {/if}

  {#if createError || (invalid && creating)}
    <div class="state error" role="alert">
      <AlertTriangle size={15} /><span>{createError || PROJECT_ID_HELP}</span>
    </div>
  {:else if loadError}
    <div class="state error" role="alert"><AlertTriangle size={15} /><span>{loadError}</span></div>
  {:else if notice}
    <div class="state ok" role="status"><CheckCircle2 size={15} /><span>{notice}</span></div>
  {/if}
</section>

<style>
  .switcher{display:grid;gap:8px}
  .row,.create{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
  .label{display:inline-flex;align-items:center;gap:.4rem;font-size:.8rem;font-weight:600;color:var(--secondary)}
  select,input{min-height:40px;padding:.4rem .65rem;border-radius:.5rem;border:1px solid var(--border);background:var(--bg);color:inherit;font:inherit;font-family:ui-monospace,monospace;font-size:.85rem}
  select{min-width:14rem;max-width:100%}
  input{flex:1 1 14rem;min-width:0}
  input[aria-invalid='true']{border-color:#e5534b}
  button{display:inline-flex;align-items:center;gap:.35rem;min-height:44px;padding:.4rem .8rem;border-radius:.5rem;border:1px solid var(--border);background:transparent;color:inherit;font:inherit;cursor:pointer}
  button:disabled{opacity:.45;cursor:not-allowed}
  button.primary{background:var(--accent,#ff8a1f);border-color:var(--accent,#ff8a1f);color:#0d1117;font-weight:600}
  .help{flex-basis:100%;margin:0;font-size:.76rem;color:var(--muted)}
  .state{display:flex;align-items:center;gap:.45rem;font-size:.82rem}
  .state.error{color:#ff7b72}
  .state.ok{color:#3fb950}
  .sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
  :global(.spin){animation:ps-spin 1s linear infinite}
  @keyframes ps-spin{to{transform:rotate(360deg)}}
</style>
