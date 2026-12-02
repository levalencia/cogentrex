<script lang="ts">
  import { AlertTriangle, CheckCircle2, ChevronDown, ChevronRight, Clock, XCircle, Ban, Search } from 'lucide-svelte';
  import { tick } from 'svelte';
  import { formatDuration, type TimelineEvent } from '$lib/run-timeline';
  import {
    axisTicks,
    buildSpanTree,
    filterSpans,
    flattenSpans,
    type FlatSpan,
    type SpanKind,
    type SpanNode,
  } from '$lib/run-spans';

  let {
    events,
    isAdmin = false,
    partial = false,
  }: { events: TimelineEvent[]; isAdmin?: boolean; partial?: boolean } = $props();

  let query = $state('');
  let minDuration = $state(0);
  let hiddenKinds = $state<Set<string>>(new Set());
  let collapsed = $state<Set<string>>(new Set());
  let selectedId = $state<string | null>(null);
  let focusId = $state<string | null>(null);
  let listEl: HTMLElement | undefined = $state();

  const tree = $derived(buildSpanTree(events));
  const visible = $derived(
    filterSpans(tree.roots, { query, minDurationMs: minDuration, hiddenKinds }),
  );
  const flat = $derived(flattenSpans(visible, collapsed));
  const ticks = $derived(axisTicks(tree.totalMs));
  const scale = $derived(Math.max(tree.totalMs, 1));
  const selected = $derived(flat.find((f) => f.node.id === selectedId)?.node ?? null);

  const BADGE: Record<SpanKind, string> = {
    run: 'Run',
    iteration: 'Step',
    model: 'LLM',
    tool: 'Tool',
    policy: 'Policy',
    approval: 'Approval',
    evidence: 'Evidence',
    agents: 'Agent',
    reflection: 'Reflect',
    problem: 'Problem',
    other: 'Event',
  };

  const KINDS: { id: SpanKind; label: string }[] = [
    { id: 'model', label: 'LLM' },
    { id: 'tool', label: 'Tool' },
    { id: 'policy', label: 'Policy' },
    { id: 'approval', label: 'Approval' },
    { id: 'evidence', label: 'Evidence' },
    { id: 'agents', label: 'Agent' },
    { id: 'reflection', label: 'Reflect' },
    { id: 'problem', label: 'Problem' },
  ];

  const DURATIONS = [
    { value: 0, label: 'Any' },
    { value: 100, label: '≥ 100ms' },
    { value: 500, label: '≥ 500ms' },
    { value: 1000, label: '≥ 1s' },
    { value: 5000, label: '≥ 5s' },
  ];

  // The row that is in the tab order. Falls back to the first row if the focused one is filtered out.
  const tabbableId = $derived(
    flat.some((f) => f.node.id === focusId) ? focusId : (flat[0]?.node.id ?? null),
  );

  function toggleKind(id: string) {
    const next = new Set(hiddenKinds);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    hiddenKinds = next;
  }

  function setCollapsed(id: string, value: boolean) {
    const next = new Set(collapsed);
    if (value) next.add(id);
    else next.delete(id);
    collapsed = next;
  }

  async function focusRow(id: string) {
    focusId = id;
    await tick();
    // Find the row by comparing the attribute, not by building a selector: ids are generated here
    // and safe, but a selector needs escaping and `CSS.escape` is missing in some environments.
    const el = listEl
      ? Array.from(listEl.querySelectorAll<HTMLElement>('[data-id]')).find(
          (candidate) => candidate.dataset.id === id,
        )
      : undefined;
    el?.focus();
  }

  function onKey(event: KeyboardEvent, row: FlatSpan) {
    const index = flat.findIndex((f) => f.node.id === row.node.id);
    switch (event.key) {
      case 'ArrowDown':
        event.preventDefault();
        if (flat[index + 1]) void focusRow(flat[index + 1].node.id);
        break;
      case 'ArrowUp':
        event.preventDefault();
        if (flat[index - 1]) void focusRow(flat[index - 1].node.id);
        break;
      case 'ArrowLeft':
        event.preventDefault();
        if (row.hasChildren && !row.collapsed) setCollapsed(row.node.id, true);
        break;
      case 'ArrowRight':
        event.preventDefault();
        if (row.hasChildren && row.collapsed) setCollapsed(row.node.id, false);
        break;
      case 'Enter':
      case ' ':
        event.preventDefault();
        selectedId = selectedId === row.node.id ? null : row.node.id;
        break;
      case 'Home':
        event.preventDefault();
        if (flat[0]) void focusRow(flat[0].node.id);
        break;
      case 'End':
        event.preventDefault();
        if (flat.length) void focusRow(flat[flat.length - 1].node.id);
        break;
    }
  }

  const pct = (ms: number) => `${Math.min(100, Math.max(0, (ms / scale) * 100))}%`;
  // A span much shorter than a pixel would vanish; give every bar a small visible floor.
  const barWidth = (n: SpanNode) => `${Math.max(0.6, Math.min(100, (n.durationMs / scale) * 100))}%`;
  // A decision or a retrieval has one timestamp, not a span: it is a moment, drawn as a marker.
  const isInstant = (n: SpanNode) => n.durationMs <= 0 && n.children.length === 0;
  const hasDuration = (n: SpanNode) => !isInstant(n) && n.durationMs > 0;
  const kindLabel = (n: SpanNode) => BADGE[n.kind];
</script>

<section class="wf" aria-label="Run waterfall">
  {#if partial}
    <p class="partial" role="status" aria-label="Partial timeline">
      <AlertTriangle size={14} /> This run has more events than could be loaded, so the end of the
      run may be missing.
    </p>
  {/if}

  <div class="toolbar">
    <label class="search">
      <Search size={14} aria-hidden="true" />
      <input
        type="search"
        placeholder="Find in trace"
        aria-label="Find in trace"
        bind:value={query}
      />
    </label>
    <label class="dur">
      <span class="sr-only">Minimum duration</span>
      <select aria-label="Minimum duration" bind:value={minDuration} onchange={() => (minDuration = Number(minDuration))}>
        {#each DURATIONS as d (d.value)}<option value={d.value}>{d.label}</option>{/each}
      </select>
    </label>
    <p class="exactness" data-testid="exactness" data-exact={tree.exact}>
      <Clock size={13} aria-hidden="true" />
      {#if tree.exact}
        Timings are measured by the harness.
      {:else}
        Some timings are approximate: where no duration was recorded, a bar is the gap between two events.
      {/if}
    </p>
  </div>

  <fieldset class="kinds">
    <legend>Show</legend>
    {#each KINDS as k (k.id)}
      <label class="chip" data-kind={k.id}>
        <input
          type="checkbox"
          checked={!hiddenKinds.has(k.id)}
          onchange={() => toggleKind(k.id)}
          aria-label={k.label}
        />
        {k.label}
      </label>
    {/each}
  </fieldset>

  {#if events.length === 0}
    <p class="empty">No events were recorded for this run.</p>
  {:else}
    <div class="grid" role="tree" aria-label="Spans" bind:this={listEl}>
      <div class="head">
        <span class="name-col">Span</span>
        <div class="axis" data-testid="time-axis" aria-hidden="true">
          {#each ticks as t (t.ms)}
            <span class="tick" style:left={pct(t.ms)}>{t.label}</span>
          {/each}
        </div>
      </div>

      {#each flat as row (row.node.id)}
        {@const n = row.node}
        <div
          class="row"
          role="treeitem"
          aria-level={row.depth + 1}
          aria-expanded={row.hasChildren ? !row.collapsed : undefined}
          aria-selected={selectedId === n.id}
          tabindex={tabbableId === n.id ? 0 : -1}
          data-testid="span-row"
          data-id={n.id}
          data-kind={n.kind}
          data-depth={row.depth}
          data-status={n.status}
          class:selected={selectedId === n.id}
          onclick={() => (selectedId = selectedId === n.id ? null : n.id)}
          onkeydown={(e) => onKey(e, row)}
          onfocus={() => (focusId = n.id)}
        >
          <div class="name-col" style:padding-left={`${row.depth * 14}px`}>
            {#if row.hasChildren}
              <button
                type="button"
                class="twisty"
                tabindex="-1"
                aria-label={row.collapsed ? `Expand ${n.title}` : `Collapse ${n.title}`}
                onclick={(e) => {
                  e.stopPropagation();
                  setCollapsed(n.id, !row.collapsed);
                }}
              >
                {#if row.collapsed}<ChevronRight size={14} />{:else}<ChevronDown size={14} />{/if}
              </button>
            {:else}
              <span class="twisty spacer"></span>
            {/if}
            <span class="badge" data-kind={n.kind}>{kindLabel(n)}</span>
            <span class="title">{n.title}</span>
            {#if n.subtitle}<span class="sub">{n.subtitle}</span>{/if}
            <span class="mark" aria-label={n.status || 'no status'}>
              {#if n.status === 'ok'}<CheckCircle2 size={14} />
              {:else if n.status === 'error'}<XCircle size={14} />
              {:else if n.status === 'denied'}<Ban size={14} />
              {:else if n.status === 'incomplete' || n.status === 'running'}<Clock size={14} />{/if}
            </span>
          </div>
          <div class="lane">
            <div
              class="bar"
              data-testid="span-bar"
              data-kind={n.kind}
              data-exact={n.exact}
              data-instant={isInstant(n)}
              style:left={pct(n.startMs)}
              style:width={isInstant(n) ? undefined : barWidth(n)}
            ></div>
            {#if hasDuration(n)}
              <span class="dur-label" style:left={`min(${pct(n.endMs)}, calc(100% - 3.5rem))`}>
                {formatDuration(n.durationMs)}
                {#if !n.exact}<i class="approx" data-testid="approx-mark" title="Approximate: the gap between two events, not a measured duration">~</i>{/if}
              </span>
            {/if}
          </div>
        </div>
      {:else}
        <p class="empty">No spans match.</p>
      {/each}
    </div>
  {/if}

  {#if selected}
    <aside class="detail" data-testid="span-detail" aria-label="Span details">
      <header>
        <strong>{selected.title}</strong>
        <span class="muted">{BADGE[selected.kind]}</span>
        <button type="button" onclick={() => (selectedId = null)} aria-label="Close details">Close</button>
      </header>
      <dl>
        <div><dt>Starts</dt><dd>+{formatDuration(selected.startMs)}</dd></div>
        <div>
          <dt>Duration</dt>
          <dd>{formatDuration(selected.durationMs)} {selected.exact ? '(measured)' : '(approximate)'}</dd>
        </div>
        {#if selected.status}<div><dt>Status</dt><dd>{selected.status}</dd></div>{/if}
        {#if selected.subtitle}<div><dt>Detail</dt><dd>{selected.subtitle}</dd></div>{/if}
        <div><dt>Events</dt><dd>{selected.events.length}</dd></div>
      </dl>
      {#if isAdmin}
        <pre class="payload" data-testid="span-payload"><span class="note">Redacted persisted payload (admin only)</span>
{JSON.stringify(
            selected.events.map((e) => ({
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
    </aside>
  {/if}
</section>

<style>
  .wf{display:grid;gap:10px;font-size:.84rem}
  .sr-only{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
  .partial{display:flex;align-items:flex-start;gap:.4rem;margin:0;padding:.5rem .65rem;border-radius:.5rem;border:1px solid color-mix(in srgb,#d29922 60%,var(--border));color:#d29922;font-size:.78rem}
  .toolbar{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
  .search{display:inline-flex;align-items:center;gap:.4rem;flex:1 1 200px;min-width:160px;padding:.35rem .6rem;border-radius:.5rem;border:1px solid var(--border);background:color-mix(in srgb,var(--bg) 85%,white)}
  .search input{all:unset;flex:1;min-width:0;font:inherit}
  .dur select{padding:.35rem .5rem;border-radius:.5rem;border:1px solid var(--border);background:transparent;color:inherit;font:inherit}
  .exactness{display:inline-flex;align-items:center;gap:.35rem;margin:0;font-size:.74rem;color:var(--muted)}
  .exactness[data-exact='false']{color:#d29922}
  .kinds{display:flex;flex-wrap:wrap;gap:6px;border:none;padding:0;margin:0}
  .kinds legend{font-size:.72rem;color:var(--muted);margin-bottom:4px}
  .chip{display:inline-flex;align-items:center;gap:.3rem;padding:.2rem .55rem;border-radius:999px;border:1px solid var(--border);font-size:.76rem;cursor:pointer}
  .grid{display:grid;border:1px solid var(--border);border-radius:.6rem;overflow:hidden}
  .head,.row{display:grid;grid-template-columns:minmax(14rem,30%) 1fr;align-items:center}
  .head{background:color-mix(in srgb,var(--bg) 80%,white);border-bottom:1px solid var(--border);font-size:.72rem;color:var(--muted)}
  .head .name-col{padding:.4rem .6rem}
  .axis{position:relative;height:1.6rem;margin:0 .6rem;border-left:1px solid var(--border)}
  .tick{position:absolute;top:50%;transform:translate(-50%,-50%);padding:0 .2rem;white-space:nowrap}
  .tick:first-child{transform:translate(0,-50%)}
  .row{min-height:34px;border-bottom:1px solid color-mix(in srgb,var(--border) 55%,transparent);cursor:pointer;outline:none}
  .row:last-child{border-bottom:none}
  .row:hover{background:color-mix(in srgb,var(--accent) 7%,transparent)}
  .row:focus-visible{box-shadow:inset 0 0 0 2px var(--accent)}
  .row.selected{background:color-mix(in srgb,var(--accent) 14%,transparent)}
  .name-col{display:flex;align-items:center;gap:.4rem;min-width:0;padding:.25rem .6rem}
  .twisty{all:unset;display:inline-flex;width:18px;height:18px;align-items:center;justify-content:center;cursor:pointer;border-radius:4px;flex:none}
  .twisty:hover{background:color-mix(in srgb,var(--text) 12%,transparent)}
  .twisty.spacer{cursor:default}
  .badge{flex:none;padding:.05rem .45rem;border-radius:.35rem;font-size:.68rem;font-weight:600;background:color-mix(in srgb,var(--muted) 22%,transparent);color:var(--text)}
  .badge[data-kind='model']{background:color-mix(in srgb,#58a6ff 24%,transparent);color:#8cc2ff}
  .badge[data-kind='tool']{background:color-mix(in srgb,#3fb950 22%,transparent);color:#6fdd86}
  .badge[data-kind='policy'],.badge[data-kind='approval']{background:color-mix(in srgb,#d29922 24%,transparent);color:#e3b341}
  .badge[data-kind='evidence']{background:color-mix(in srgb,#a371f7 24%,transparent);color:#c3a1ff}
  .badge[data-kind='agents'],.badge[data-kind='reflection']{background:color-mix(in srgb,#39c5cf 22%,transparent);color:#6fdce4}
  .badge[data-kind='problem']{background:color-mix(in srgb,var(--danger) 26%,transparent);color:#ff9b94}
  .title{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:500}
  .sub{color:var(--muted);font-size:.74rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .mark{margin-left:auto;display:inline-flex;flex:none}
  .row[data-status='ok'] .mark{color:var(--success)}
  .row[data-status='error'] .mark,.row[data-status='denied'] .mark{color:var(--danger)}
  .row[data-status='incomplete'] .mark,.row[data-status='running'] .mark{color:#d29922}
  .lane{position:relative;height:100%;min-height:34px;margin:0 .6rem}
  .bar{position:absolute;top:50%;height:16px;transform:translateY(-50%);border-radius:4px;background:var(--muted);opacity:.85}
  .bar[data-kind='run']{background:color-mix(in srgb,var(--accent) 55%,transparent);height:10px}
  .bar[data-kind='iteration']{background:color-mix(in srgb,var(--accent) 70%,transparent);height:12px}
  .bar[data-kind='model']{background:#58a6ff}
  .bar[data-kind='tool']{background:#3fb950}
  .bar[data-kind='policy'],.bar[data-kind='approval']{background:#d29922;height:10px}
  .bar[data-kind='evidence']{background:#a371f7}
  .bar[data-kind='agents'],.bar[data-kind='reflection']{background:#39c5cf}
  .bar[data-kind='problem']{background:var(--danger)}
  .bar[data-instant='true']{width:10px;height:10px;margin-left:-5px;border-radius:2px;transform:translateY(-50%) rotate(45deg)}
  .bar[data-exact='false']{background-image:repeating-linear-gradient(135deg,transparent 0 5px,rgba(255,255,255,.28) 5px 8px)}
  .row[data-status='error'] .bar,.row[data-status='denied'] .bar{box-shadow:0 0 0 1px var(--danger)}
  .dur-label{position:absolute;top:50%;transform:translateY(-50%);margin-left:6px;font-size:.72rem;color:var(--muted);white-space:nowrap;font-variant-numeric:tabular-nums}
  .approx{font-style:normal;color:#d29922;margin-left:2px;cursor:help}
  .empty{margin:0;padding:.75rem;color:var(--muted)}
  .detail{display:grid;gap:8px;padding:.75rem;border:1px solid var(--border);border-radius:.6rem;background:color-mix(in srgb,var(--bg) 85%,white)}
  .detail header{display:flex;align-items:center;gap:.5rem}
  .detail header button{margin-left:auto;min-height:30px;padding:.2rem .7rem;border-radius:.45rem;border:1px solid var(--border);background:transparent;color:inherit;font:inherit;cursor:pointer}
  .muted{color:var(--muted);font-size:.76rem}
  dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(9rem,1fr));gap:8px;margin:0}
  dl div{display:grid}
  dt{color:var(--muted);font-size:.72rem}
  dd{margin:0}
  .payload{margin:0;padding:.6rem;border-radius:.45rem;border:1px solid var(--border);background:color-mix(in srgb,var(--bg) 70%,black);font-size:.72rem;line-height:1.45;overflow:auto;white-space:pre-wrap;word-break:break-word;max-height:16rem}
  .payload .note{display:block;color:var(--muted);margin-bottom:4px}
</style>
