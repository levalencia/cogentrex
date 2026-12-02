<script lang="ts">
  import type { LogEntry } from '$lib/types';
  import { formatLogLine, logCopyText } from '$lib/log-format';

  let { logs = [], onClear = () => {} }: { logs?: LogEntry[]; onClear?: () => void } = $props();

  let latestOnly = $state(false);

  // The newest entry names the newest run; entries without a run id (older or other loggers) are
  // kept so nothing silently disappears.
  const latestRun = $derived([...logs].reverse().find((l) => l.run_id)?.run_id);
  const shown = $derived(
    latestOnly && latestRun ? logs.filter((l) => !l.run_id || l.run_id === latestRun) : logs,
  );
</script>

<div class="log-toolbar">
  <span>{shown.length} events</span>
  <label class="only"><input type="checkbox" bind:checked={latestOnly} /> Latest run only</label>
  <button type="button" onclick={onClear}>Clear</button>
  <button type="button" onclick={() => navigator.clipboard?.writeText(logCopyText(shown))}>Copy</button>
</div>
<div class="log-list">
  {#if shown.length === 0}<div class="empty-detail">Waiting for backend events…</div>{/if}
  {#each shown as log, i (i)}
    {@const line = formatLogLine(log)}
    <div data-testid="log-row" data-tone={line.tone}>
      <time>{log.ts}</time>
      <strong class:error-text={line.tone === 'error'} class:warn-text={line.tone === 'warn'}>{log.level}</strong>
      <span>{line.text}</span>
    </div>
  {/each}
</div>

<style>
  .only{display:inline-flex;align-items:center;gap:.3rem;font-size:.78rem;color:var(--muted)}
  .warn-text{color:#d29922}
</style>
