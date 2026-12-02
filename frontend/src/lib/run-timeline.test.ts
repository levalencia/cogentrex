import { describe, expect, it } from 'vitest';
import {
  buildTimeline,
  categoryOf,
  describeStop,
  formatOffset,
  summarizeEvent,
  type TimelineEvent,
} from './run-timeline';

const T0 = Date.parse('2026-12-01T10:00:00.000Z');
const at = (ms: number) => new Date(T0 + ms).toISOString();
let seq = 0;
const ev = (
  kind: string,
  ms: number,
  iteration = 1,
  payload: Record<string, unknown> = {},
): TimelineEvent => ({
  sequence: ++seq,
  event_at: at(ms),
  kind,
  iteration,
  payload,
});
const reset = () => (seq = 0);

describe('formatOffset', () => {
  it('formats milliseconds under a second', () => {
    expect(formatOffset(0)).toBe('+0ms');
    expect(formatOffset(240)).toBe('+240ms');
  });
  it('formats seconds with one decimal', () => {
    expect(formatOffset(1000)).toBe('+1.0s');
    expect(formatOffset(1234)).toBe('+1.2s');
    expect(formatOffset(59_949)).toBe('+59.9s');
  });
  it('formats minutes and seconds', () => {
    expect(formatOffset(60_000)).toBe('+1m 0s');
    expect(formatOffset(125_000)).toBe('+2m 5s');
  });
  it('never shows a negative offset', () => {
    expect(formatOffset(-50)).toBe('+0ms');
  });
});

describe('categoryOf', () => {
  it.each([
    ['run_started', 'run'],
    ['run_stopped', 'run'],
    ['iteration_started', 'run'],
    ['model_response', 'model'],
    ['model_progress', 'model'],
    ['text_delta', 'model'],
    ['tool_call_requested', 'tool'],
    ['tool_call_completed', 'tool'],
    ['tool_progress', 'tool'],
    ['policy_decided', 'policy'],
    ['tool_denied', 'policy'],
    ['approval_required', 'approval'],
    ['approval_decided', 'approval'],
    ['evidence_retrieved', 'evidence'],
    ['claim_verified', 'evidence'],
    ['grounded_answer', 'evidence'],
    ['orchestration_routed', 'agents'],
    ['delegation_requested', 'agents'],
    ['delegation_completed', 'agents'],
    ['reflection_started', 'reflection'],
    ['reflection_verdict', 'reflection'],
    ['reflection_completed', 'reflection'],
    ['budget_blocked', 'problem'],
    ['provider_capability_rejected', 'problem'],
    ['structured_output_rejected', 'problem'],
  ])('%s is in the %s category', (kind, category) => {
    expect(categoryOf(kind)).toBe(category);
  });

  it('puts an unknown kind in "other" rather than throwing', () => {
    expect(categoryOf('some_future_event')).toBe('other');
  });
});

describe('summarizeEvent', () => {
  it('names the tool for tool events', () => {
    reset();
    expect(summarizeEvent(ev('tool_call_requested', 0, 1, { name: 'calculator' }))).toBe(
      'calculator',
    );
  });
  it('reports the policy action and rule', () => {
    reset();
    expect(
      summarizeEvent(ev('policy_decided', 0, 1, { name: 'web_search', action: 'allow' })),
    ).toBe('web_search: allow');
  });
  it('reports the stop reason', () => {
    reset();
    expect(summarizeEvent(ev('run_stopped', 0, 1, { reason: 'completed' }))).toBe('completed');
  });
  it('reports the provider stop reason on a model response', () => {
    reset();
    expect(summarizeEvent(ev('model_response', 0, 1, { provider_stop_reason: 'max_tokens' }))).toBe(
      'stopped: max_tokens',
    );
  });
  it('reports counts for retrieval and verification', () => {
    reset();
    expect(summarizeEvent(ev('evidence_retrieved', 0, 1, { evidence_count: 4 }))).toBe(
      '4 evidence items',
    );
    expect(
      summarizeEvent(ev('claim_verified', 0, 1, { supported_count: 3, unsupported_count: 1 })),
    ).toBe('3 supported, 1 unsupported');
  });
  it('reports routing', () => {
    reset();
    expect(
      summarizeEvent(
        ev('orchestration_routed', 0, 1, { requested_mode: 'auto', resolved_mode: 'single' }),
      ),
    ).toBe('auto → single');
  });
  it('falls back to a readable kind for anything else', () => {
    reset();
    expect(summarizeEvent(ev('iteration_started', 0, 2))).toBe('iteration 2');
    expect(summarizeEvent(ev('some_future_event', 0))).toBe('some future event');
  });
  it('never includes raw payload values it was not designed to show', () => {
    reset();
    const text = summarizeEvent(
      ev('tool_call_completed', 0, 1, { name: 'calc', output_hash: 'abc123', arguments_hash: 'zzz' }),
    );
    expect(text).not.toContain('abc123');
    expect(text).not.toContain('zzz');
  });
});

describe('buildTimeline', () => {
  it('is empty for no events', () => {
    expect(buildTimeline([])).toEqual({ iterations: [], totalMs: 0, hidden: 0 });
  });

  it('computes each offset from the first event', () => {
    reset();
    const t = buildTimeline([
      ev('run_started', 0, 0),
      ev('iteration_started', 100, 1),
      ev('model_response', 1300, 1),
    ]);
    const rows = t.iterations.flatMap((i) => i.rows);
    expect(rows.map((r) => r.offsetMs)).toEqual([0, 100, 1300]);
    expect(t.totalMs).toBe(1300);
  });

  it('groups events by iteration, in order', () => {
    reset();
    const t = buildTimeline([
      ev('run_started', 0, 0),
      ev('iteration_started', 10, 1),
      ev('model_response', 500, 1),
      ev('iteration_started', 600, 2),
      ev('model_response', 900, 2),
      ev('run_stopped', 950, 2),
    ]);
    expect(t.iterations.map((i) => i.iteration)).toEqual([0, 1, 2]);
    expect(t.iterations[1].rows.map((r) => r.kind)).toEqual([
      'iteration_started',
      'model_response',
    ]);
  });

  it('orders by sequence even if the input is shuffled', () => {
    reset();
    const a = ev('run_started', 0, 0);
    const b = ev('iteration_started', 10, 1);
    const c = ev('model_response', 20, 1);
    const t = buildTimeline([c, a, b]);
    expect(t.iterations.flatMap((i) => i.rows).map((r) => r.kind)).toEqual([
      'run_started',
      'iteration_started',
      'model_response',
    ]);
  });

  it('hides tool_progress by default and counts what it hid', () => {
    reset();
    const t = buildTimeline([
      ev('tool_call_requested', 0, 1, { id: 'c1', name: 'web_search' }),
      ev('tool_progress', 5, 1, { id: 'c1' }),
      ev('tool_progress', 6, 1, { id: 'c1' }),
      ev('tool_progress', 7, 1, { id: 'c1' }),
      ev('tool_call_completed', 90, 1, { id: 'c1', name: 'web_search', status: 'ok' }),
    ]);
    expect(t.hidden).toBe(3);
    expect(t.iterations.flatMap((i) => i.rows).some((r) => r.kind === 'tool_progress')).toBe(false);
  });

  it('can include the noisy events when asked', () => {
    reset();
    const t = buildTimeline(
      [
        ev('tool_call_requested', 0, 1, { id: 'c1', name: 'x' }),
        ev('tool_progress', 5, 1, { id: 'c1' }),
        ev('tool_call_completed', 9, 1, { id: 'c1', name: 'x', status: 'ok' }),
      ],
      { showProgress: true },
    );
    expect(t.hidden).toBe(0);
    expect(t.iterations[0].rows.some((r) => r.kind === 'tool_progress')).toBe(true);
  });

  it('collapses requested + policy + completed into one tool block with a duration', () => {
    reset();
    const t = buildTimeline([
      ev('tool_call_requested', 1000, 1, { id: 'c1', name: 'web_search' }),
      ev('policy_decided', 1010, 1, { id: 'c1', name: 'web_search', action: 'allow' }),
      ev('tool_call_completed', 1420, 1, { id: 'c1', name: 'web_search', status: 'ok' }),
    ]);
    const rows = t.iterations[0].rows;
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({
      kind: 'tool_call',
      title: 'web_search',
      status: 'ok',
      offsetMs: 0,
      durationMs: 420,
      approximate: true,
    });
    expect(rows[0].parts?.map((p) => p.kind)).toEqual([
      'tool_call_requested',
      'policy_decided',
      'tool_call_completed',
    ]);
  });

  it('keeps two interleaved tool calls separate', () => {
    reset();
    const t = buildTimeline([
      ev('tool_call_requested', 0, 1, { id: 'a', name: 'calc' }),
      ev('tool_call_requested', 5, 1, { id: 'b', name: 'search' }),
      ev('tool_call_completed', 50, 1, { id: 'a', name: 'calc', status: 'ok' }),
      ev('tool_call_completed', 900, 1, { id: 'b', name: 'search', status: 'ok' }),
    ]);
    const blocks = t.iterations[0].rows.filter((r) => r.kind === 'tool_call');
    expect(blocks.map((b) => [b.title, b.durationMs])).toEqual([
      ['calc', 50],
      ['search', 895],
    ]);
  });

  it('shows a requested tool that never completed as still open', () => {
    reset();
    const t = buildTimeline([ev('tool_call_requested', 0, 1, { id: 'c1', name: 'slow' })]);
    expect(t.iterations[0].rows[0]).toMatchObject({
      kind: 'tool_call',
      status: 'incomplete',
      durationMs: null,
    });
  });

  it('marks a denied tool and a failed tool', () => {
    reset();
    const t = buildTimeline([
      ev('tool_call_requested', 0, 1, { id: 'a', name: 'rm' }),
      ev('policy_decided', 1, 1, { id: 'a', name: 'rm', action: 'deny' }),
      ev('tool_denied', 2, 1, { id: 'a', name: 'rm' }),
      ev('tool_call_requested', 10, 1, { id: 'b', name: 'x' }),
      ev('tool_call_completed', 20, 1, { id: 'b', name: 'x', status: 'error' }),
    ]);
    const blocks = t.iterations[0].rows.filter((r) => r.kind === 'tool_call');
    expect(blocks.map((b) => b.status)).toEqual(['denied', 'error']);
  });

  it('gives a model response a duration measured from the iteration start', () => {
    reset();
    const t = buildTimeline([
      ev('iteration_started', 0, 1),
      ev('model_response', 2200, 1, { provider_stop_reason: 'end_turn' }),
    ]);
    const response = t.iterations[0].rows.find((r) => r.kind === 'model_response');
    expect(response?.durationMs).toBe(2200);
    expect(response?.approximate).toBe(true);
  });

  it('flags the whole timeline when a problem event is present', () => {
    reset();
    const t = buildTimeline([ev('budget_blocked', 0, 1, {})]);
    expect(t.iterations[0].hasProblem).toBe(true);
  });

  it('tolerates a missing or unparseable timestamp without throwing', () => {
    reset();
    const bad: TimelineEvent = { sequence: 1, event_at: 'not a date', kind: 'run_started', iteration: 0, payload: {} };
    const good = ev('run_stopped', 500, 0);
    expect(() => buildTimeline([bad, good])).not.toThrow();
  });

  it('survives a payload that is not an object', () => {
    reset();
    const odd = { sequence: 1, event_at: at(0), kind: 'run_started', iteration: 0, payload: null } as unknown as TimelineEvent;
    expect(() => buildTimeline([odd])).not.toThrow();
  });
});

describe('describeStop', () => {
  it('explains a normal completion', () => {
    expect(describeStop({ stop_reason: 'completed', status: 'completed' })).toMatchObject({
      tone: 'ok',
    });
  });

  it.each([
    ['provider_length_limit', 'output limit'],
    ['provider_error', 'provider'],
    ['monetary_budget_exhausted', 'budget'],
    ['token_budget_exhausted', 'token'],
    ['deadline_exceeded', 'time'],
    ['max_iterations', 'iterations'],
  ])('explains %s in plain words', (reason, word) => {
    const stop = describeStop({ stop_reason: reason, status: 'failed' });
    expect(stop.tone).toBe('problem');
    expect(stop.sentence.toLowerCase()).toContain(word);
  });

  it('never claims success for a failed run with an unknown reason', () => {
    const stop = describeStop({ stop_reason: 'something_new', status: 'failed' });
    expect(stop.tone).toBe('problem');
    expect(stop.sentence).toContain('something_new');
  });

  it('does not call a failed run a success just because its reason says completed', () => {
    const stop = describeStop({ stop_reason: 'completed', status: 'failed' });
    expect(stop.tone).toBe('problem');
  });

  it('handles a run still in progress and a missing reason', () => {
    expect(describeStop({ stop_reason: null, status: 'running' }).tone).toBe('running');
    expect(describeStop({ stop_reason: null, status: 'failed' }).tone).toBe('problem');
  });
});
