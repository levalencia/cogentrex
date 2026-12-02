/**
 * Turns a run's persisted events into a timeline a developer can read.
 *
 * Pure functions, no UI and no network: everything here is deterministic and unit tested. The
 * events come from `GET /api/runs/{id}/events`; their payloads are already whitelisted and redacted
 * by the backend, and this module only ever shows a small, fixed set of fields from them.
 *
 * Durations are approximate by nature: an event has one timestamp, so a duration is the gap between
 * two events, not a measured span. Rows that carry one say so (`approximate: true`).
 */

export type TimelineEvent = {
  sequence: number;
  event_at: string;
  kind: string;
  iteration: number;
  payload: Record<string, unknown>;
};

export type Category =
  | 'run'
  | 'model'
  | 'tool'
  | 'policy'
  | 'approval'
  | 'evidence'
  | 'agents'
  | 'reflection'
  | 'problem'
  | 'other';

const CATEGORY: Record<string, Category> = {
  run_started: 'run',
  run_stopped: 'run',
  iteration_started: 'run',
  model_response: 'model',
  model_progress: 'model',
  text_delta: 'model',
  tool_call_requested: 'tool',
  tool_call_completed: 'tool',
  tool_progress: 'tool',
  policy_decided: 'policy',
  tool_denied: 'policy',
  approval_required: 'approval',
  approval_decided: 'approval',
  evidence_retrieved: 'evidence',
  claim_verified: 'evidence',
  grounded_answer: 'evidence',
  orchestration_routed: 'agents',
  delegation_requested: 'agents',
  delegation_completed: 'agents',
  reflection_started: 'reflection',
  reflection_verdict: 'reflection',
  reflection_completed: 'reflection',
  budget_blocked: 'problem',
  provider_capability_rejected: 'problem',
  structured_output_rejected: 'problem',
};

export const categoryOf = (kind: string): Category => CATEGORY[kind] ?? 'other';

/** Events that carry no information a reader needs once the tool block shows the outcome. */
const NOISY = new Set(['tool_progress']);
const PROBLEM_KINDS = new Set([
  'budget_blocked',
  'provider_capability_rejected',
  'structured_output_rejected',
  'tool_denied',
]);

export function formatOffset(ms: number): string {
  const value = Number.isFinite(ms) && ms > 0 ? ms : 0;
  if (value < 1000) return `+${Math.round(value)}ms`;
  if (value < 60_000) return `+${(value / 1000).toFixed(1)}s`;
  const minutes = Math.floor(value / 60_000);
  const seconds = Math.floor((value % 60_000) / 1000);
  return `+${minutes}m ${seconds}s`;
}

export function formatDuration(ms: number): string {
  return formatOffset(ms).slice(1);
}

const text = (value: unknown): string => (typeof value === 'string' ? value : '');
const num = (value: unknown): number | null =>
  typeof value === 'number' && Number.isFinite(value) ? value : null;
const humanize = (kind: string): string => kind.replaceAll('_', ' ');

/**
 * One short line for an event. Only a fixed set of safe fields is ever read (names, counts,
 * reason codes); hashes, ids and sizes are deliberately never shown here.
 */
export function summarizeEvent(event: TimelineEvent): string {
  const p = event.payload && typeof event.payload === 'object' ? event.payload : {};
  switch (event.kind) {
    case 'tool_call_requested':
    case 'tool_call_completed':
    case 'tool_denied':
    case 'approval_required':
      return text(p.name) || humanize(event.kind);
    case 'policy_decided':
    case 'approval_decided': {
      const name = text(p.name);
      const verdict = text(p.action) || (p.approved === true ? 'approved' : p.approved === false ? 'denied' : '');
      return name && verdict ? `${name}: ${verdict}` : name || verdict || humanize(event.kind);
    }
    case 'run_stopped':
      return text(p.reason) || 'stopped';
    case 'model_response': {
      const reason = text(p.provider_stop_reason);
      return reason ? `stopped: ${reason}` : 'model replied';
    }
    case 'iteration_started':
      return `iteration ${event.iteration}`;
    case 'evidence_retrieved': {
      const count = num(p.evidence_count);
      return count === null ? 'evidence retrieved' : `${count} evidence item${count === 1 ? '' : 's'}`;
    }
    case 'claim_verified': {
      const ok = num(p.supported_count);
      const bad = num(p.unsupported_count);
      return ok === null || bad === null ? 'claims verified' : `${ok} supported, ${bad} unsupported`;
    }
    case 'grounded_answer': {
      const ok = num(p.supported_count);
      return ok === null ? 'grounded answer' : `${ok} supported claim${ok === 1 ? '' : 's'}`;
    }
    case 'orchestration_routed': {
      const from = text(p.requested_mode);
      const to = text(p.resolved_mode);
      return from && to ? `${from} → ${to}` : humanize(event.kind);
    }
    case 'budget_blocked':
      return text(p.reason_code) || 'budget blocked';
    default:
      return humanize(event.kind);
  }
}

export type TimelinePart = { kind: string; sequence: number; offsetMs: number; summary: string };

export type TimelineRow = {
  /** The event kind, or "tool_call" for a collapsed requested/policy/completed group. */
  kind: string;
  category: Category;
  title: string;
  /** Short status word for a tool block: ok, error, denied or incomplete. */
  status?: string;
  sequence: number;
  offsetMs: number;
  durationMs: number | null;
  approximate: boolean;
  parts?: TimelinePart[];
  /** The original events behind this row, for the detail view. */
  events: TimelineEvent[];
};

export type TimelineIteration = {
  iteration: number;
  rows: TimelineRow[];
  hasProblem: boolean;
  startMs: number;
  endMs: number;
};

export type Timeline = { iterations: TimelineIteration[]; totalMs: number; hidden: number };

const ms = (event: TimelineEvent): number => {
  const value = Date.parse(event.event_at);
  return Number.isNaN(value) ? Number.NaN : value;
};

const TOOL_KINDS = new Set(['tool_call_requested', 'policy_decided', 'tool_call_completed', 'tool_denied']);

function toolStatus(parts: TimelineEvent[]): string {
  const denied = parts.some(
    (e) => e.kind === 'tool_denied' || (e.kind === 'policy_decided' && text(e.payload?.action) === 'deny'),
  );
  if (denied) return 'denied';
  const done = parts.find((e) => e.kind === 'tool_call_completed');
  if (!done) return 'incomplete';
  const status = text(done.payload?.status);
  return status && status !== 'ok' && status !== 'success' && status !== 'completed' ? 'error' : 'ok';
}

export function buildTimeline(
  input: TimelineEvent[],
  options: { showProgress?: boolean } = {},
): Timeline {
  const sorted = [...input].sort((a, b) => a.sequence - b.sequence);
  if (sorted.length === 0) return { iterations: [], totalMs: 0, hidden: 0 };

  const times = sorted.map(ms).filter((t) => !Number.isNaN(t));
  const t0 = times.length ? Math.min(...times) : 0;
  const offset = (event: TimelineEvent): number => {
    const t = ms(event);
    return Number.isNaN(t) ? 0 : Math.max(0, t - t0);
  };
  const totalMs = times.length ? Math.max(...times) - t0 : 0;

  let hidden = 0;
  const visible = sorted.filter((event) => {
    if (NOISY.has(event.kind) && !options.showProgress) {
      hidden += 1;
      return false;
    }
    return true;
  });

  // Group the events that belong to one tool call by the call id the harness stamps on them.
  const byCall = new Map<string, TimelineEvent[]>();
  for (const event of visible) {
    const id = text(event.payload?.id);
    if (TOOL_KINDS.has(event.kind) && id) {
      const key = `${event.iteration}:${id}`;
      byCall.set(key, [...(byCall.get(key) ?? []), event]);
    }
  }

  const rows = new Map<number, TimelineRow[]>();
  const emittedCalls = new Set<string>();
  const iterationStart = new Map<number, number>();

  for (const event of visible) {
    if (event.kind === 'iteration_started') iterationStart.set(event.iteration, offset(event));
    const id = text(event.payload?.id);
    const key = `${event.iteration}:${id}`;
    let row: TimelineRow;

    if (TOOL_KINDS.has(event.kind) && id && byCall.has(key)) {
      if (emittedCalls.has(key)) continue;
      emittedCalls.add(key);
      const parts = byCall.get(key)!;
      const first = parts[0];
      const done = parts.find((e) => e.kind === 'tool_call_completed');
      const start = offset(first);
      row = {
        kind: 'tool_call',
        category: 'tool',
        title: text(first.payload?.name) || 'tool call',
        status: toolStatus(parts),
        sequence: first.sequence,
        offsetMs: start,
        durationMs: done ? Math.max(0, offset(done) - start) : null,
        approximate: true,
        parts: parts.map((p) => ({
          kind: p.kind,
          sequence: p.sequence,
          offsetMs: offset(p),
          summary: summarizeEvent(p),
        })),
        events: parts,
      };
    } else {
      const start = offset(event);
      const since = iterationStart.get(event.iteration);
      row = {
        kind: event.kind,
        category: categoryOf(event.kind),
        title: summarizeEvent(event),
        sequence: event.sequence,
        offsetMs: start,
        durationMs: event.kind === 'model_response' && since !== undefined ? Math.max(0, start - since) : null,
        approximate: event.kind === 'model_response' && since !== undefined,
        events: [event],
      };
    }
    rows.set(event.iteration, [...(rows.get(event.iteration) ?? []), row]);
  }

  const iterations: TimelineIteration[] = [...rows.entries()]
    .sort(([a], [b]) => a - b)
    .map(([iteration, list]) => ({
      iteration,
      rows: list,
      hasProblem: list.some(
        (r) =>
          PROBLEM_KINDS.has(r.kind) ||
          r.category === 'problem' ||
          r.status === 'error' ||
          r.status === 'denied',
      ),
      startMs: Math.min(...list.map((r) => r.offsetMs)),
      endMs: Math.max(...list.map((r) => r.offsetMs + (r.durationMs ?? 0))),
    }));

  return { iterations, totalMs, hidden };
}

export type StopRun = { stop_reason: string | null; status: string };
export type StopSummary = { tone: 'ok' | 'problem' | 'running'; label: string; sentence: string };

const STOP_SENTENCES: Record<string, string> = {
  completed: 'The run finished normally.',
  provider_length_limit:
    'The model hit the output limit before it finished, and continuation did not complete the answer.',
  provider_error: 'The model provider returned an error, so the run could not continue.',
  monetary_budget_exhausted: 'The run stopped because its spending budget was used up.',
  token_budget_exhausted: 'The run stopped because its token budget was used up.',
  deadline_exceeded: 'The run stopped because it ran out of time.',
  max_iterations: 'The run stopped because it reached its maximum number of iterations.',
  max_tool_calls: 'The run stopped because it reached its maximum number of tool calls.',
  cancelled: 'The run was cancelled.',
};

/** "Why did it stop?" in one sentence a developer can act on. Never claims success on a failure. */
export function describeStop(run: StopRun): StopSummary {
  const reason = run.stop_reason;
  if (!reason) {
    if (run.status === 'running') {
      return { tone: 'running', label: 'Running', sentence: 'The run is still in progress.' };
    }
    return {
      tone: 'problem',
      label: 'Stopped',
      sentence: 'The run stopped and no reason was recorded.',
    };
  }
  if (reason === 'completed' && run.status !== 'failed') {
    return { tone: 'ok', label: 'Completed', sentence: STOP_SENTENCES.completed };
  }
  const known = STOP_SENTENCES[reason];
  return {
    tone: 'problem',
    label: reason.replaceAll('_', ' '),
    sentence: known ?? `The run stopped with the reason "${reason}".`,
  };
}
