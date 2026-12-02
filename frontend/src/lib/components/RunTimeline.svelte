<script lang="ts">
 import { compareRuns, getRun, getRunEventsPaged, listRuns, rootRunId, type ComparedRun, type Run, type RunEvent } from '$lib/runs';
 import RunSummary from './RunSummary.svelte';
 import RunExportPanel from './RunExportPanel.svelte';
 import EffectiveContext from './EffectiveContext.svelte';
 import RunTimelineView from './RunTimelineView.svelte';
 import RunWaterfall from './RunWaterfall.svelte';
 import RunSkillSelection from './RunSkillSelection.svelte';
 import { isAdmin as currentUserIsAdmin } from '$lib/auth';
 let { conversationId, refreshKey = '', onFork = (_id: string) => {} }: { conversationId: string; refreshKey?: string; onFork?: (id: string) => void } = $props();
 let expanded = $state(false);
 let partial = $state(false);
 const admin = currentUserIsAdmin();
 let runs: Run[] = $state([]); let selected: Run | null = $state(null); let events: RunEvent[] = $state([]);
 let compareId = $state(''); let comparison: {a: ComparedRun;b: ComparedRun}|null = $state(null); let loading=$state(false); let error=$state('');
 async function select(id: string) { loading=true; error=''; try { const [run, paged] = await Promise.all([getRun(id), getRunEventsPaged(id)]); selected=run; events=paged.items; partial=!paged.complete; comparison=null; } catch(e){error=e instanceof Error?e.message:'Run unavailable'} finally{loading=false} }
 async function refresh() { if(!conversationId){runs=[];selected=null;return} loading=true; try { const listedRuns=await listRuns({conversationId}); const latestRootId=listedRuns[0]?rootRunId(listedRuns[0]):''; runs=listedRuns.filter(run=>!run.parent_run_id); if(latestRootId&&!runs.some(run=>run.run_id===latestRootId)) runs=[await getRun(latestRootId),...runs]; if(latestRootId) await select(latestRootId); else selected=null; } catch(e){error=e instanceof Error?e.message:'Runs unavailable'} finally{loading=false} }
 async function compare(){if(!selected||!compareId)return;try{comparison=await compareRuns(selected.run_id,compareId)}catch(e){error=e instanceof Error?e.message:'Comparison failed'}}
 // A run is read when the chat changes AND whenever the chat says the run changed (`refreshKey`),
 // so a run that finishes while this tab is open is re-read and no longer shows "Running".
 $effect(()=>{conversationId; refreshKey; void refresh()});
 // Safety net for a change the chat did not announce (another tab, a reload mid-run): while the
 // run is still running, check again every few seconds, and give up after a bounded time.
 const POLL_MS = 3000;
 const POLL_LIMIT_MS = 10 * 60_000;
 // Depend on the boolean, not on `selected`: every poll replaces `selected` with a new object,
 // and re-running this effect each time would restart the clock and defeat the time limit.
 const isRunning = $derived((selected as Run | null)?.status === 'running');
 $effect(()=>{
  if (!isRunning) return;
  const startedPolling = Date.now();
  const timer = setInterval(() => {
   if (Date.now() - startedPolling > POLL_LIMIT_MS) { clearInterval(timer); return; }
   if (!loading) void refresh();
  }, POLL_MS);
  return () => clearInterval(timer);
 });
</script>
<div class="timeline">
 <div class="toolbar"><strong>Run timeline</strong><button onclick={refresh} disabled={loading}>Reload</button></div>
 {#if error}<p role="alert">{error}</p>{/if}
 {#if runs.length}
  <label>Run <select value={selected?.run_id || ''} onchange={(e)=>select(e.currentTarget.value)}>{#each runs as run}<option value={run.run_id}>{new Date(run.started_at).toLocaleString()} · {run.status}</option>{/each}</select></label>
  {#if selected}<RunTimelineView run={selected} {events} isAdmin={admin} {partial} onExpand={() => (expanded = true)} />
  <RunSkillSelection runId={selected.run_id} />
  <RunSummary run={selected} {events} {onFork}/><RunExportPanel runId={selected.run_id}/><details class="effective-ledger"><summary>Effective context</summary><EffectiveContext runId={selected.run_id}/></details>{/if}
  {#if runs.length > 1}<div class="compare"><select bind:value={compareId}><option value="">Compare with…</option>{#each runs.filter(r=>r.run_id!==selected?.run_id) as run}<option value={run.run_id}>{new Date(run.started_at).toLocaleString()}</option>{/each}</select><button disabled={!compareId} onclick={compare}>Compare</button></div>{/if}
  {#if comparison}<div class="comparison"><h3>Stored run comparison</h3><table><thead><tr><th>Metric</th><th>A</th><th>B</th></tr></thead><tbody>{#each [['Model',comparison.a.model,comparison.b.model],['Tokens',comparison.a.tokens.total,comparison.b.tokens.total],['Latency',comparison.a.latency_ms??'Not recorded',comparison.b.latency_ms??'Not recorded'],['Iterations',comparison.a.iterations,comparison.b.iterations],['Stop',comparison.a.stop_reason??'Not recorded',comparison.b.stop_reason??'Not recorded']] as row}<tr><th>{row[0]}</th><td>{row[1]}</td><td>{row[2]}</td></tr>{/each}</tbody></table></div>{/if}
 {:else if !loading}<p class="empty">No persisted runs for this conversation.</p>{/if}
</div>
{#if expanded && selected}
 <div class="overlay-scrim" role="presentation" onclick={() => (expanded = false)}></div>
 <div class="overlay" role="dialog" aria-modal="true" aria-label="Run timeline, expanded">
  <header class="overlay-head">
   <strong>Run timeline</strong>
   <button type="button" onclick={() => (expanded = false)} aria-label="Close expanded timeline">Close</button>
  </header>
  <div class="overlay-body"><RunWaterfall {events} isAdmin={admin} {partial} /></div>
 </div>
{/if}
<style>
.timeline{display:grid;gap:12px}.effective-ledger{border:1px solid var(--border);border-radius:8px;padding:0 8px}.effective-ledger>summary{min-height:44px;display:flex;align-items:center;cursor:pointer;color:var(--accent);font-size:12px;font-weight:700}.toolbar,.compare{display:flex;gap:8px;justify-content:space-between;align-items:center}button,select{border:1px solid var(--border);background:var(--surface);color:var(--text);border-radius:6px;padding:6px;max-width:100%}label{display:grid;gap:4px;font-size:11px;color:var(--muted)}table{width:100%;font-size:10px;border-collapse:collapse}td,th{text-align:left;padding:5px;border-bottom:1px solid var(--border);overflow-wrap:anywhere}.empty,[role=alert]{font-size:11px;color:var(--muted)}@media(max-width:720px){.compare{align-items:stretch;flex-direction:column}}
.overlay-scrim{position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:60}
.overlay{position:fixed;z-index:61;top:4vh;bottom:4vh;left:50%;transform:translateX(-50%);width:min(1100px,96vw);display:grid;grid-template-rows:auto 1fr;background:var(--bg,#0d1117);border:1px solid var(--border);border-radius:.75rem;box-shadow:0 20px 60px rgba(0,0,0,.6)}
.overlay-head{display:flex;justify-content:space-between;align-items:center;padding:.75rem 1rem;border-bottom:1px solid var(--border)}
.overlay-head button{min-height:36px;padding:.35rem .8rem;border-radius:.45rem;border:1px solid var(--border);background:transparent;color:inherit;font:inherit;cursor:pointer}
.overlay-body{overflow:auto;padding:1rem}
</style>
