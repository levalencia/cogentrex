/**
 * A run as a span tree on one shared time axis, the shape of a trace waterfall.
 *
 * Pure functions: no UI, no network. Input is the run's persisted events (already whitelisted and
 * redacted by the backend); output is a tree of spans with a start and an end in milliseconds from
 * the start of the run, ready to draw as bars.
 *
 * Exactness: a model call and a tool call are timed by the harness, which records `duration_ms` on
 * the event that ends them. A span built from that number is `exact`. Runs recorded before that
 * existed have no duration, so the span falls back to the gap to its start event and is marked
 * `exact: false`. The UI labels the difference; it never presents a gap as a measurement.
 */
import { categoryOf, summarizeEvent, type Category, type TimelineEvent } from './run-timeline';

export type SpanKind =
  | 'run'
  | 'iteration'
  | 'model'
  | 'tool'
  | 'policy'
  | 'approval'
  | 'evidence'
  | 'agents'
  | 'reflection'
  | 'problem'
  | 'other';

export type SpanStatus = 'ok' | 'error' | 'denied' | 'incomplete' | 'running' | '';

export type SpanNode = {
  id: string;
  kind: SpanKind;
  title: string;
  subtitle: string;
  startMs: number;
  endMs: number;
  durationMs: number;
  /** True when the length comes from a recorded duration, false when it is a gap between events. */
  exact: boolean;
  status: SpanStatus;
  children: SpanNode[];
  /** The persisted events behind this span, for the detail view. */
  events: TimelineEvent[];
};

export type SpanTree = { roots: SpanNode[]; totalMs: number; exact: boolean };

const text = (v: unknown): string => (typeof v === 'string' ? v : '');
const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const payloadOf = (e: TimelineEvent): Record<string, unknown> =>
  e.payload && typeof e.payload === 'object' ? e.payload : {};

const FAILED_STOPS = new Set([
  'provider_error',
  'provider_length_limit',
  'monetary_budget_exhausted',
  'token_budget_exhausted',
  'deadline_exceeded',
  'max_iterations',
  'max_tool_calls',
]);

const kindOfCategory = (category: Category): SpanKind => {
  switch (category) {
    case 'model':
    case 'run':
      return category === 'model' ? 'model' : 'other';
    default:
      return category;
  }
};

/**
 * Build the tree. Event order is the persisted `sequence`; times are relative to the earliest
 * parseable timestamp, so a run with no usable timestamps still yields a tree (all at zero).
 */
export function buildSpanTree(input: TimelineEvent[]): SpanTree {
  if (input.length === 0) return { roots: [], totalMs: 0, exact: true };
  const events = [...input].sort((a, b) => a.sequence - b.sequence);

  const parsed = events.map((e) => Date.parse(e.event_at)).filter((t) => !Number.isNaN(t));
  const t0 = parsed.length ? Math.min(...parsed) : 0;
  const at = (e: TimelineEvent): number => {
    const t = Date.parse(e.event_at);
    return Number.isNaN(t) ? 0 : Math.max(0, t - t0);
  };
  const totalMs = parsed.length ? Math.max(...parsed) - t0 : 0;

  const stopped = events.find((e) => e.kind === 'run_stopped');
  const runEnd = Math.max(totalMs, stopped ? at(stopped) : 0);
  const stopReason = text(stopped ? payloadOf(stopped).reason : '');
  const stopFailed = !!stopped && (!!payloadOf(stopped).error || FAILED_STOPS.has(stopReason));

  // Iterations in which the model wrote answer text. A model call in such an iteration produced the
  // final answer, and its recorded duration includes the time spent streaming it.
  const wroteText = new Set(events.filter((e) => e.kind === 'text_delta').map((e) => e.iteration));

  let counter = 0;
  const id = (prefix: string): string => `${prefix}-${(counter += 1)}`;
  const node = (n: Omit<SpanNode, 'id' | 'children' | 'durationMs'> & { children?: SpanNode[] }): SpanNode => ({
    id: id(n.kind),
    children: [],
    durationMs: Math.max(0, n.endMs - n.startMs),
    ...n,
  });

  const run = node({
    kind: 'run',
    title: 'Run',
    subtitle: stopReason || (stopped ? 'stopped' : 'running'),
    startMs: 0,
    endMs: runEnd,
    exact: true,
    status: stopped ? (stopFailed ? 'error' : 'ok') : 'running',
    events: stopped ? [stopped] : [],
  });

  const iterations = new Map<number, SpanNode>();
  const iterationEvents = new Map<number, TimelineEvent[]>();
  const iterationOf = (e: TimelineEvent): SpanNode => {
    let it = iterations.get(e.iteration);
    if (!it) {
      it = node({
        kind: 'iteration',
        title: `Iteration ${e.iteration}`,
        subtitle: '',
        startMs: at(e),
        endMs: at(e),
        exact: true,
        status: '',
        events: [],
      });
      iterations.set(e.iteration, it);
      iterationEvents.set(e.iteration, []);
    }
    return it;
  };

  const openTools = new Map<string, SpanNode>();
  const openModelStart = new Map<number, number>();
  let allExact = true;

  for (const event of events) {
    const p = payloadOf(event);
    const start = at(event);
    const call = text(p.id);

    switch (event.kind) {
      case 'run_started':
      case 'run_stopped':
      case 'tool_progress':
      case 'text_delta':
      case 'model_progress':
        break;

      case 'iteration_started': {
        const it = iterationOf(event);
        it.startMs = Math.min(it.startMs, start);
        openModelStart.set(event.iteration, start);
        it.events.push(event);
        break;
      }

      case 'model_response': {
        const it = iterationOf(event);
        const recorded = num(p.duration_ms);
        const opened = openModelStart.get(event.iteration);
        const exact = recorded !== null;
        // Anchor the bar at the real start: the end is when the response arrived.
        const begin = exact ? Math.max(0, start - recorded) : (opened ?? it.startMs);
        if (!exact) allExact = false;
        const reason = text(p.provider_stop_reason);
        const answered = wroteText.has(event.iteration) && reason !== 'max_tokens' && reason !== 'tool_use';
        it.children.push(
          node({
            kind: 'model',
            title: 'Model call',
            subtitle: answered ? 'final answer · duration includes streaming it' : reason ? `stopped: ${reason}` : '',
            startMs: begin,
            endMs: Math.max(start, begin),
            exact,
            status: reason === 'max_tokens' ? 'error' : 'ok',
            events: [event],
          }),
        );
        it.endMs = Math.max(it.endMs, start);
        break;
      }

      case 'tool_call_requested': {
        const it = iterationOf(event);
        const tool = node({
          kind: 'tool',
          title: text(p.name) || 'tool call',
          subtitle: '',
          startMs: start,
          endMs: start,
          exact: false,
          status: 'incomplete',
          events: [event],
        });
        it.children.push(tool);
        if (call) openTools.set(`${event.iteration}:${call}`, tool);
        break;
      }

      case 'policy_decided':
      case 'approval_required':
      case 'approval_decided':
      case 'tool_denied': {
        const it = iterationOf(event);
        const owner = call ? openTools.get(`${event.iteration}:${call}`) : undefined;
        const kind: SpanKind = event.kind === 'policy_decided' || event.kind === 'tool_denied' ? 'policy' : 'approval';
        const verdict = text(p.action) || (p.approved === true ? 'approved' : p.approved === false ? 'denied' : '');
        const child = node({
          kind,
          title: event.kind === 'tool_denied' ? 'denied' : verdict || event.kind.replaceAll('_', ' '),
          subtitle: text(p.reason_code),
          startMs: start,
          endMs: start,
          exact: true,
          status: verdict === 'deny' || verdict === 'denied' || event.kind === 'tool_denied' ? 'denied' : '',
          events: [event],
        });
        (owner ?? it).children.push(child);
        if (owner) {
          owner.events.push(event);
          if (child.status === 'denied') owner.status = 'denied';
        }
        break;
      }

      case 'tool_call_completed': {
        const it = iterationOf(event);
        const key = `${event.iteration}:${call}`;
        const tool = call ? openTools.get(key) : undefined;
        const recorded = num(p.duration_ms);
        const raw = text(p.status);
        const status: SpanStatus = raw && !['ok', 'success', 'completed'].includes(raw) ? 'error' : 'ok';
        if (tool) {
          tool.endMs = Math.max(start, tool.startMs);
          tool.durationMs = tool.endMs - tool.startMs;
          tool.exact = recorded !== null;
          if (!tool.exact) allExact = false;
          if (tool.status !== 'denied') tool.status = status;
          tool.events.push(event);
          openTools.delete(key);
        } else {
          // A completion with no request in this run: show it, anchored on its own end.
          const begin = recorded !== null ? Math.max(0, start - recorded) : start;
          it.children.push(
            node({
              kind: 'tool',
              title: text(p.name) || 'tool call',
              subtitle: '',
              startMs: begin,
              endMs: start,
              exact: recorded !== null,
              status,
              events: [event],
            }),
          );
          if (recorded === null) allExact = false;
        }
        it.endMs = Math.max(it.endMs, start);
        break;
      }

      default: {
        const it = iterationOf(event);
        const kind = kindOfCategory(categoryOf(event.kind));
        it.children.push(
          node({
            kind,
            title: summarizeEvent(event),
            subtitle: event.kind.replaceAll('_', ' '),
            startMs: start,
            endMs: start,
            exact: true,
            status: kind === 'problem' ? 'error' : '',
            events: [event],
          }),
        );
        it.endMs = Math.max(it.endMs, start);
      }
    }
  }

  // A tool that never reported back was still running when the run ended.
  for (const tool of openTools.values()) {
    tool.endMs = runEnd;
    tool.durationMs = Math.max(0, runEnd - tool.startMs);
    tool.exact = false;
    allExact = false;
  }

  for (const [number_, it] of [...iterations.entries()].sort(([a], [b]) => a - b)) {
    // An iteration spans from its first thing to the last thing in it, children included.
    for (const child of it.children) {
      it.startMs = Math.min(it.startMs, child.startMs);
      it.endMs = Math.max(it.endMs, child.endMs);
    }
    it.durationMs = Math.max(0, it.endMs - it.startMs);
    it.status = it.children.some((c) => c.status === 'error' || c.status === 'denied') ? 'error' : 'ok';
    void iterationEvents.get(number_);
    // Iteration 0 only ever holds run-level bookkeeping events, so its rows join the run directly.
    if (number_ === 0) run.children.push(...it.children);
    else run.children.push(it);
  }

  run.durationMs = run.endMs - run.startMs;
  return { roots: [run], totalMs: runEnd, exact: allExact };
}

export type FlatSpan = { node: SpanNode; depth: number; hasChildren: boolean; collapsed: boolean };

/** The tree as visible rows, depth first. A collapsed node shows itself but not its children. */
export function flattenSpans(roots: SpanNode[], collapsed: ReadonlySet<string> = new Set()): FlatSpan[] {
  const out: FlatSpan[] = [];
  const walk = (n: SpanNode, depth: number) => {
    const isCollapsed = collapsed.has(n.id);
    out.push({ node: n, depth, hasChildren: n.children.length > 0, collapsed: isCollapsed });
    if (!isCollapsed) for (const c of n.children) walk(c, depth + 1);
  };
  for (const r of roots) walk(r, 0);
  return out;
}

export type SpanFilter = {
  query?: string;
  minDurationMs?: number;
  hiddenKinds?: ReadonlySet<string>;
};

/**
 * Keep spans that match every active filter, plus the ancestors needed to show where each match
 * sits. Returns new nodes; the input tree is never changed.
 */
export function filterSpans(roots: SpanNode[], filter: SpanFilter): SpanNode[] {
  const query = (filter.query ?? '').trim().toLowerCase();
  const min = filter.minDurationMs ?? 0;
  const hidden = filter.hiddenKinds ?? new Set<string>();
  const active = query !== '' || min > 0 || hidden.size > 0;
  if (!active) return roots;

  const matches = (n: SpanNode): boolean => {
    if (hidden.has(n.kind)) return false;
    if (min > 0 && n.durationMs < min) return false;
    if (query && !`${n.title} ${n.subtitle} ${n.kind}`.toLowerCase().includes(query)) return false;
    return true;
  };

  const prune = (n: SpanNode): SpanNode | null => {
    const kept = n.children.map(prune).filter((c): c is SpanNode => c !== null);
    const structural = n.kind === 'run' || n.kind === 'iteration';
    // A container stays only to give a surviving descendant its place; a leaf must match itself.
    if (structural) return kept.length > 0 ? { ...n, children: kept } : null;
    if (matches(n)) return { ...n, children: kept };
    return kept.length > 0 ? { ...n, children: kept } : null;
  };

  const result = roots.map(prune).filter((r): r is SpanNode => r !== null);
  return result;
}

export type Tick = { ms: number; label: string };

const STEPS = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10_000, 20_000, 30_000, 60_000, 120_000, 300_000, 600_000];

function tickLabel(ms: number): string {
  if (ms === 0) return '0';
  if (ms < 1000) return `${ms}ms`;
  if (ms < 60_000) return `${ms / 1000}s`;
  const minutes = Math.floor(ms / 60_000);
  const seconds = (ms % 60_000) / 1000;
  return seconds ? `${minutes}m ${seconds}s` : `${minutes}m`;
}

/** Round, evenly spaced ticks for a time axis from 0 to `totalMs` (at most about eight). */
export function axisTicks(totalMs: number): Tick[] {
  if (!Number.isFinite(totalMs) || totalMs <= 0) return [{ ms: 0, label: '0' }];
  const step = STEPS.find((s) => totalMs / s <= 8) ?? STEPS[STEPS.length - 1];
  const ticks: Tick[] = [];
  for (let ms = 0; ms <= totalMs; ms += step) ticks.push({ ms, label: tickLabel(ms) });
  return ticks;
}
