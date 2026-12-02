<script lang="ts">
  import { onMount } from 'svelte';
  import { FolderKey } from 'lucide-svelte';
  import { listProjects, type Project } from '$lib/projects';

  let {
    value,
    onChange,
    disabled = false,
  }: { value: string; onChange: (projectId: string) => void; disabled?: boolean } = $props();

  let projects = $state<Project[]>([]);
  let loaded = $state(false);
  let failed = $state(false);
  let generation = 0;
  let destroyed = false;

  // The active project is always an option, so the select can never show a different project than
  // the one in use: before the list arrives, after a failed load, or if the stored project was
  // never created on the server.
  const options = $derived.by(() => {
    const known = loaded ? projects : [];
    if (!value || known.some((p) => p.project_id === value)) return known.length ? known : [];
    return [
      ...known,
      { project_id: value, is_default: value === 'default', enabled_skills: 0, created_at: null },
    ];
  });

  // The default project is literally named "default", so it needs no "(default)" suffix.
  const label = (p: Project) =>
    `${p.project_id}${
      p.enabled_skills > 0 ? ` · ${p.enabled_skills} skill${p.enabled_skills === 1 ? '' : 's'}` : ''
    }`;

  async function load() {
    const mine = ++generation;
    failed = false;
    try {
      const result = await listProjects();
      if (mine !== generation || destroyed) return; // a newer load is the one that counts
      projects = result;
      loaded = true;
    } catch {
      if (mine === generation && !destroyed) failed = true;
    }
  }

  // Reload when the active project changes: it may have just been created in Settings.
  $effect(() => {
    void value;
    void load();
  });

  onMount(() => () => {
    destroyed = true;
  });
</script>

<span class="chip" class:locked={disabled}>
  <FolderKey size={14} aria-hidden="true" />
  <label class="sr-only" for="chat-project">Project for this chat</label>
  <select
    id="chat-project"
    aria-label="Project for this chat"
    title="Project for this chat: it decides which skills are available"
    {disabled}
    value={value}
    onchange={(event) => {
      const next = (event.currentTarget as HTMLSelectElement).value;
      if (next !== value) onChange(next);
    }}
  >
    {#if options.length === 0}
      <option value={value}>{value}</option>
    {/if}
    {#each options as p (p.project_id)}
      <option value={p.project_id}>{label(p)}</option>
    {/each}
  </select>
  <a href="/settings" class="manage" aria-label="Manage projects">Manage</a>
</span>
{#if failed}
  <span class="note" role="status">Could not load projects.</span>
{/if}

<style>
  .chip{display:inline-flex;align-items:center;gap:.35rem;min-height:40px;padding:0 .5rem 0 .65rem;border:1px solid var(--border);border-radius:999px;background:var(--panel-2);color:var(--muted);font-size:.76rem;font-weight:700}
  .chip.locked{opacity:.55}
  select{min-height:36px;max-width:11rem;border:0;background:transparent;color:inherit;font:inherit;font-family:ui-monospace,monospace;font-size:.74rem;cursor:pointer;text-overflow:ellipsis}
  select:disabled{cursor:not-allowed}
  select:focus-visible,.manage:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:.4rem}
  .manage{padding:.15rem .4rem;border-radius:.4rem;color:var(--accent);text-decoration:none;font-weight:600}
  .manage:hover{text-decoration:underline}
  .note{font-size:.72rem;color:#ff7b72}
  .sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
</style>
