<script lang="ts">
  import { AlertTriangle, CheckCircle2, Loader2, Maximize2 } from 'lucide-svelte';
  import {
    buildTimeline,
    describeStop,
    formatDuration,
    formatOffset,
    type TimelineEvent,
    type TimelineRow,
  } from '$lib/run-timeline';

  type RunLike = {
    status: string;
    stop_reason: string | null;
    iterations: number;
    total_tokens: number;
    cost_usd: number | null;
    latency_ms: number | null;
  };

  let {
    run,
    events,
    isAdmin = false,
    partial = false,
    onExpand,
  }: {
    run: RunLike;
    events: TimelineEvent[];
    isAdmin?: boolean;
    /** True when the run had more events than were loaded. */
    partial?: boolean;
    onExpand?: () => void;
  } = $props();

  let showProgress = $state(false);
  let selected = $state<number | null>(null);

  const timeline = $derived(buildTimeline(events, { showProgress }));
  const stop = $derived(describeStop(run));



  function select(row: TimelineRow) {
    if (!isAdmin) return; // non-admins get the summary only, never the payload
    selected = selected === row.sequence ? null : row.sequence;
  }

  // A tool block is already named after the tool. Any other row reads "<kind> · <detail>" so that a
  // model response, a policy decision and a stop are told apart at a glance.
  function rowLabel(row: TimelineRow): string {
    if (row.kind === 'tool_call') return row.title;
    const kind = row.kind.replaceAll('_', ' ');
    return row.title && row.title !== kind ? `${kind} · ${row.title}` : kind;
  }

  const fmtTokens = (n: number) => n.toLocaleString('en-US');
  const detailOf = (sequence: number) =>
    timeline.iterations.flatMap((i) => i.rows).find((r) => r.sequence === sequence);
</script>

<section class="tl" aria-label="Run timeline">
  <section class="why" data-tone={stop.tone} aria-label="Why the run stopped">
    <div class="why-head">
      {#if stop.tone === 'ok'}<CheckCircle2 size={16} />
      {:else if stop.tone === 'running'}<Loader2 size={16} class="spin" />
      {:else}<AlertTriangle size={16} />{/if}
      <strong>{stop.label}</strong>
      {#if onExpand}
        <button type="button" class="expand" onclick={onExpand} aria-label="Expand timeline">
          <Maximize2 size={14} /> Expand
        </button>
      {/if}
    </div>
    <p>{stop.sentence}</p>
    <p class="facts">
      {run.iterations} iteration{run.iterations === 1 ? '' : 's'} · {fmtTokens(run.total_tokens)} tokens
      {#if run.cost_usd != null}· ${run.cost_usd.toFixed(4)}{/if}
      {#if run.latency_ms != null}· {formatDuration(run.latency_ms)}{/if}
    </p>
  </section>

  {#if partial}
    <p class="partial" role="status" aria-label="Partial timeline">
      <AlertTriangle size={14} /> This run has more events than could be loaded. Only the first
      {events.length.toLocaleString('en-US')} are shown, so the end of the run may be missing.
    </p>
  {/if}

  <div class="controls">
    <label class="check">
      <input type="checkbox" bind:checked={showProgress} /> Show tool progress
    </label>
    {#if timeline.hidden > 0}
      <span class="muted">{timeline.hidden} progress event{timeline.hidden === 1 ? '' : 's'} hidden</span>
    {/if}
    <span class="muted">Durations are approximate: the gap between two events.</span>
  </div>


  {#if timeline.iterations.length === 0}
    <p class="empty">No events were recorded for this run.</p>
  {:else}
    <ol class="iterations">
      {#each timeline.iterations as it (it.iteration)}
        {@const rows = it.rows}
        {#if rows.length > 0}
          <li class="iteration" class:problem={it.hasProblem}>
            <header>
              <h4>{it.iteration === 0 ? 'Run' : `Iteration ${it.iteration}`}</h4>
              {#if it.hasProblem}<AlertTriangle size={13} />{/if}
              <span class="muted">{formatOffset(it.startMs)}</span>
            </header>
            <ul>
              {#each rows as row (row.sequence)}
                <li>
                  <button
                    type="button"
                    class="row"
                    data-testid="timeline-row"
                    data-cat={row.category}
                    data-status={row.status ?? ''}
                    class:selected={selected === row.sequence}
                    class:inert={!isAdmin}
                    onclick={() => select(row)}
                    aria-expanded={isAdmin ? selected === row.sequence : undefined}
                  >
                    <span class="dot" aria-hidden="true"></span>
                    <time>{formatOffset(row.offsetMs)}</time>
                    <span class="title">{rowLabel(row)}</span>
                    {#if row.status}<span class="status">{row.status}</span>{/if}
                    {#if row.durationMs != null}<span class="dur">{formatDuration(row.durationMs)}</span>{/if}
                  </button>
                  {#if isAdmin && selected === row.sequence}
                    {@const detail = detailOf(row.sequence)}
                    {#if detail}
                      <pre class="detail" data-testid="row-detail"><span class="note">Redacted persisted payload (admin only)</span>
{JSON.stringify(
                          detail.events.map((e) => ({
                            sequence: e.sequence,
                            kind: e.kind,
                            iteration: e.iteration,
                            at: e.event_at,
                            payload: e.payload,
                          })),
                          null,
                          2,
                        )}</pre>
                    {/if}
                  {/if}
                </li>
              {/each}
            </ul>
          </li>
        {/if}
      {/each}
    </ol>
  {/if}
</section>

<style>
  .tl{display:grid;gap:12px;font-size:.85rem}
  .why{display:grid;gap:6px;padding:.75rem;border-radius:.6rem;border:1px solid var(--border);background:var(--panel,transparent)}
  .why[data-tone='ok']{border-color:color-mix(in srgb,var(--success) 45%,var(--border))}
  .why[data-tone='problem']{border-color:color-mix(in srgb,var(--danger) 55%,var(--border))}
  .why-head{display:flex;align-items:center;gap:.4rem}
  .why[data-tone='ok'] .why-head{color:var(--success)}
  .why[data-tone='problem'] .why-head{color:var(--danger)}
  .why p{margin:0;line-height:1.45}
  .facts,.muted{color:var(--muted);font-size:.78rem}
  .expand{margin-left:auto;display:inline-flex;align-items:center;gap:.3rem;padding:.3rem .55rem;border-radius:.45rem;border:1px solid var(--border);background:transparent;color:inherit;font:inherit;font-size:.78rem;cursor:pointer;min-height:32px}
  .expand:hover{border-color:var(--accent)}
  .partial{display:flex;align-items:flex-start;gap:.4rem;margin:0;padding:.5rem .65rem;border-radius:.5rem;border:1px solid color-mix(in srgb,#d29922 60%,var(--border));color:#d29922;font-size:.78rem;line-height:1.4}
  .controls{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center}
  .check{display:inline-flex;align-items:center;gap:.35rem;font-size:.8rem}
  .iterations{list-style:none;margin:0;padding:0;display:grid;gap:10px}
  .iteration{border-left:2px solid var(--border);padding-left:10px;display:grid;gap:6px}
  .iteration.problem{border-left-color:var(--danger)}
  .iteration header{display:flex;align-items:center;gap:.4rem}
  h4{margin:0;font-size:.82rem}
  ul{list-style:none;margin:0;padding:0;display:grid;gap:2px}
  .row{all:unset;box-sizing:border-box;display:grid;grid-template-columns:10px 3.6rem minmax(0,1fr) auto auto;gap:6px 8px;align-items:start;width:100%;padding:.35rem .4rem;border-radius:.4rem;cursor:pointer;min-height:32px}
  .row.inert{cursor:default}
  .row:hover:not(.inert),.row:focus-visible{background:color-mix(in srgb,var(--accent) 10%,transparent);outline:none}
  .row.selected{background:color-mix(in srgb,var(--accent) 16%,transparent);box-shadow:inset 2px 0 0 var(--accent)}
  .dot{width:8px;height:8px;border-radius:50%;background:var(--muted);margin-top:.35em}
  .row[data-cat='model'] .dot{background:#58a6ff}
  .row[data-cat='tool'] .dot{background:var(--success)}
  .row[data-cat='policy'] .dot,.row[data-cat='approval'] .dot{background:#d29922}
  .row[data-cat='evidence'] .dot{background:#a371f7}
  .row[data-cat='agents'] .dot,.row[data-cat='reflection'] .dot{background:#39c5cf}
  .row[data-cat='problem'] .dot,.row[data-status='error'] .dot,.row[data-status='denied'] .dot{background:var(--danger)}
  time{color:var(--muted);font-variant-numeric:tabular-nums;font-size:.76rem}
  .title{min-width:0;overflow-wrap:anywhere;line-height:1.35}
  .status{font-size:.7rem;padding:.05rem .4rem;border-radius:999px;border:1px solid var(--border);color:var(--muted)}
  .row[data-status='ok'] .status{color:var(--success);border-color:var(--success)}
  .row[data-status='error'] .status,.row[data-status='denied'] .status{color:var(--danger);border-color:var(--danger)}
  .dur{color:var(--muted);font-size:.74rem;font-variant-numeric:tabular-nums}
  .detail{margin:2px 0 6px 18px;padding:.6rem;border-radius:.45rem;border:1px solid var(--border);background:color-mix(in srgb,var(--bg) 70%,black);font-size:.72rem;line-height:1.45;overflow:auto;white-space:pre-wrap;word-break:break-word;max-height:16rem}
  .detail .note{display:block;color:var(--muted);margin-bottom:4px}
  .empty{color:var(--muted);margin:0}
  :global(.spin){animation:tl-spin 1s linear infinite}
  @keyframes tl-spin{to{transform:rotate(360deg)}}
</style>
