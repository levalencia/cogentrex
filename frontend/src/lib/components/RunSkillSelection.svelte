<script lang="ts">
  import { Sparkles } from 'lucide-svelte';
  import { getRunSkillSelection, type RunSkillSelection } from '$lib/skills';

  let { runId }: { runId: string } = $props();

  let selection = $state<RunSkillSelection | null>(null);
  // The lists are read through these, never directly: the server's answer is not trusted to have
  // them (an older backend, a partial answer, a test double). A missing list means "none".
  const selected = $derived(Array.isArray(selection?.selected) ? selection.selected : []);
  const rejected = $derived(Array.isArray(selection?.rejected) ? selection.rejected : []);
  let loading = $state(false);
  let failed = $state(false);
  let generation = 0;

  const HOW: Record<string, string> = {
    matched: 'matched your message',
    pinned: 'pinned for the project',
    chosen: 'you chose it',
  };

  /** "vector:0.81" -> "81% similar"; other reasons are shown as the harness recorded them. */
  function explain(reason: string): string {
    return reason
      .split(',')
      .map((part) => {
        const vector = /^vector:([0-9.]+)$/.exec(part);
        return vector ? `${Math.round(Number(vector[1]) * 100)}% similar` : part;
      })
      .join(' · ');
  }

  async function load(id: string) {
    const mine = ++generation;
    selection = null;
    failed = false;
    if (!id) {
      loading = false;
      return;
    }
    loading = true;
    try {
      const result = await getRunSkillSelection(id);
      if (mine === generation) selection = result;
    } catch {
      if (mine === generation) failed = true;
    } finally {
      if (mine === generation) loading = false;
    }
  }

  $effect(() => {
    void load(runId);
  });
</script>

{#if loading}
  <p class="muted">Loading skills…</p>
{:else if failed}
  <p class="muted" role="status">Could not load which skills were used.</p>
{:else if selection && (selection.summary || selected.length > 0 || rejected.length > 0)}
  <section class="skills" aria-label="Skills used">
    <header><Sparkles size={14} aria-hidden="true" /><strong>Skills</strong></header>
    {#if selection.summary}<p class="summary">{selection.summary}</p>{/if}

    {#if selected.length > 0}
      <ul>
        {#each selected as s (s.name)}
          <li>
            <span class="name">{s.name}</span>
            <span class="how" data-how={s.how}>{HOW[s.how] ?? s.how}</span>
            <span class="why">{explain(s.reason)}</span>
          </li>
        {/each}
      </ul>
    {/if}

    {#if rejected.length > 0}
      <details>
        <summary>Considered, not used ({rejected.length})</summary>
        <ul class="rejected">
          {#each rejected as r (r.name)}<li>{r.name}</li>{/each}
        </ul>
      </details>
    {/if}
  </section>
{/if}

<style>
  .skills{display:grid;gap:.5rem;padding:.7rem;border:1px solid var(--border);border-radius:.6rem;font-size:.82rem}
  header{display:flex;align-items:center;gap:.4rem}
  .summary,.muted{margin:0;color:var(--muted);line-height:1.45;font-size:.8rem}
  ul{list-style:none;margin:0;padding:0;display:grid;gap:.35rem}
  li{display:grid;gap:.1rem}
  .name{font-weight:600;word-break:break-all}
  .how{width:fit-content;padding:0 .45rem;border-radius:999px;border:1px solid var(--border);font-size:.7rem;color:var(--muted)}
  .how[data-how='pinned']{color:#d29922;border-color:#d29922}
  .how[data-how='chosen']{color:var(--accent);border-color:var(--accent)}
  .how[data-how='matched']{color:#3fb950;border-color:#3fb950}
  .why{font-size:.74rem;color:var(--muted);font-variant-numeric:tabular-nums}
  details summary{cursor:pointer;color:var(--muted);font-size:.78rem}
  .rejected{margin-top:.35rem;color:var(--muted);font-size:.76rem}
</style>
