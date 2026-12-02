import { describe, expect, it } from 'vitest';
import {
  axisTicks,
  buildSpanTree,
  filterSpans,
  flattenSpans,
  type SpanNode,
} from './run-spans';
import type { TimelineEvent } from './run-timeline';

const T0 = Date.parse('2026-12-01T10:00:00.000Z');
const at = (ms: number) => new Date(T0 + ms).toISOString();
let seq = 0;
const reset = () => (seq = 0);
const ev = (
  kind: string,
  ms: number,
  iteration = 1,
  payload: Record<string, unknown> = {},
): TimelineEvent => ({ sequence: ++seq, event_at: at(ms), kind, iteration, payload });

const find = (nodes: SpanNode[], pred: (n: SpanNode) => boolean): SpanNode | undefined => {
  for (const n of nodes) {
    if (pred(n)) return n;
    const inner = find(n.children, pred);
    if (inner) return inner;
  }
  return undefined;
};

const sample = () => {
  reset();
  return [
    ev('run_started', 0, 0),
    ev('iteration_started', 10, 1),
    ev('model_response', 1500, 1, { provider_stop_reason: 'tool_use', duration_ms: 1490 }),
    ev('tool_call_requested', 1520, 1, { id: 'c1', name: 'calculator' }),
    ev('policy_decided', 1530, 1, { id: 'c1', name: 'calculator', action: 'allow' }),
    ev('tool_call_completed', 1900, 1, { id: 'c1', name: 'calculator', status: 'ok', duration_ms: 380 }),
    ev('iteration_started', 1950, 2),
    ev('model_response', 4100, 2, { provider_stop_reason: 'end_turn', duration_ms: 2150 }),
    ev('run_stopped', 4200, 2, { reason: 'completed' }),
  ];
};

describe('buildSpanTree', () => {
  it('is empty for no events', () => {
    expect(buildSpanTree([])).toEqual({ roots: [], totalMs: 0, exact: true });
  });

  it('has one run span at the root covering the whole run', () => {
    const t = buildSpanTree(sample());
    expect(t.roots).toHaveLength(1);
    expect(t.roots[0]).toMatchObject({ kind: 'run', startMs: 0, endMs: 4200 });
    expect(t.totalMs).toBe(4200);
  });

  it('nests iterations under the run, in order', () => {
    const run = buildSpanTree(sample()).roots[0];
    expect(run.children.map((c) => c.kind)).toEqual(['iteration', 'iteration']);
    expect(run.children.map((c) => c.title)).toEqual(['Iteration 1', 'Iteration 2']);
  });

  it('puts the model call and the tool call inside their iteration', () => {
    const it1 = buildSpanTree(sample()).roots[0].children[0];
    expect(it1.children.map((c) => c.kind)).toEqual(['model', 'tool']);
  });

  it('uses the recorded duration for a model call and places its bar at its real start', () => {
    const model = find(buildSpanTree(sample()).roots, (n) => n.kind === 'model')!;
    expect(model.durationMs).toBe(1490);
    expect(model.exact).toBe(true);
    expect(model.startMs).toBe(10); // 1500 - 1490
    expect(model.endMs).toBe(1500);
  });

  it('uses the recorded duration for a tool call', () => {
    const tool = find(buildSpanTree(sample()).roots, (n) => n.kind === 'tool')!;
    expect(tool.title).toBe('calculator');
    expect(tool.durationMs).toBe(380);
    expect(tool.exact).toBe(true);
    expect(tool.status).toBe('ok');
    expect(tool.endMs).toBe(1900);
  });

  it('puts the policy decision under the tool call as a child', () => {
    const tool = find(buildSpanTree(sample()).roots, (n) => n.kind === 'tool')!;
    expect(tool.children.map((c) => c.kind)).toEqual(['policy']);
    expect(tool.children[0].title).toBe('allow');
  });

  it('falls back to the approximate gap when no duration was recorded (older runs)', () => {
    reset();
    const events = [
      ev('run_started', 0, 0),
      ev('iteration_started', 100, 1),
      ev('model_response', 1300, 1, { provider_stop_reason: 'end_turn' }),
      ev('run_stopped', 1350, 1, { reason: 'completed' }),
    ];
    const model = find(buildSpanTree(events).roots, (n) => n.kind === 'model')!;
    expect(model.durationMs).toBe(1200);
    expect(model.exact).toBe(false);
    expect(model.startMs).toBe(100);
  });

  it('treats a tool call with no recorded duration as approximate, never exact', () => {
    reset();
    const events = [
      ev('run_started', 0, 0),
      ev('iteration_started', 1, 1),
      ev('tool_call_requested', 10, 1, { id: 'a', name: 'old-run-tool' }),
      ev('tool_call_completed', 410, 1, { id: 'a', name: 'old-run-tool', status: 'ok' }),
      ev('run_stopped', 420, 1, { reason: 'completed' }),
    ];
    const tree = buildSpanTree(events);
    const tool = find(tree.roots, (n) => n.kind === 'tool')!;
    expect(tool.durationMs).toBe(400); // the gap is still drawn...
    expect(tool.exact).toBe(false); // ...but never presented as a measurement
    expect(tree.exact).toBe(false);
  });

  it('reports the whole tree as exact only when every timed span is exact', () => {
    expect(buildSpanTree(sample()).exact).toBe(true);
    reset();
    const mixed = [
      ev('run_started', 0, 0),
      ev('iteration_started', 10, 1),
      ev('model_response', 500, 1, {}),
      ev('run_stopped', 510, 1, { reason: 'completed' }),
    ];
    expect(buildSpanTree(mixed).exact).toBe(false);
  });

  it('never lets a recorded duration push a span before the start of the run', () => {
    reset();
    const events = [
      ev('run_started', 0, 0),
      ev('iteration_started', 5, 1),
      ev('model_response', 100, 1, { duration_ms: 5000 }),
      ev('run_stopped', 110, 1, { reason: 'completed' }),
    ];
    const model = find(buildSpanTree(events).roots, (n) => n.kind === 'model')!;
    expect(model.startMs).toBeGreaterThanOrEqual(0);
    expect(model.endMs).toBe(100);
  });

  it('keeps two interleaved tool calls as separate siblings', () => {
    reset();
    const events = [
      ev('run_started', 0, 0),
      ev('iteration_started', 1, 1),
      ev('tool_call_requested', 10, 1, { id: 'a', name: 'calc' }),
      ev('tool_call_requested', 15, 1, { id: 'b', name: 'search' }),
      ev('tool_call_completed', 60, 1, { id: 'a', name: 'calc', status: 'ok', duration_ms: 50 }),
      ev('tool_call_completed', 910, 1, { id: 'b', name: 'search', status: 'ok', duration_ms: 895 }),
      ev('run_stopped', 920, 1, { reason: 'completed' }),
    ];
    const tools = find(buildSpanTree(events).roots, (n) => n.kind === 'iteration')!.children;
    expect(tools.map((t) => [t.title, t.startMs, t.endMs])).toEqual([
      ['calc', 10, 60],
      ['search', 15, 910],
    ]);
  });

  it('marks a denied tool and a failed tool', () => {
    reset();
    const events = [
      ev('run_started', 0, 0),
      ev('iteration_started', 1, 1),
      ev('tool_call_requested', 10, 1, { id: 'a', name: 'rm' }),
      ev('policy_decided', 11, 1, { id: 'a', name: 'rm', action: 'deny' }),
      ev('tool_denied', 12, 1, { id: 'a', name: 'rm' }),
      ev('tool_call_requested', 20, 1, { id: 'b', name: 'x' }),
      ev('tool_call_completed', 30, 1, { id: 'b', name: 'x', status: 'error', duration_ms: 10 }),
      ev('run_stopped', 40, 1, { reason: 'completed' }),
    ];
    const tools = flattenSpans(buildSpanTree(events).roots).filter((s) => s.node.kind === 'tool');
    expect(tools.map((s) => s.node.status)).toEqual(['denied', 'error']);
  });

  it('shows a tool that never completed as running and ending at the end of the run', () => {
    reset();
    const events = [
      ev('run_started', 0, 0),
      ev('iteration_started', 1, 1),
      ev('tool_call_requested', 10, 1, { id: 'a', name: 'slow' }),
      ev('run_stopped', 500, 1, { reason: 'deadline_exceeded' }),
    ];
    const tool = find(buildSpanTree(events).roots, (n) => n.kind === 'tool')!;
    expect(tool.status).toBe('incomplete');
    expect(tool.endMs).toBe(500);
    expect(tool.exact).toBe(false);
  });

  it('marks the run span as a problem when the run stopped on a failure', () => {
    reset();
    const events = [
      ev('run_started', 0, 0),
      ev('iteration_started', 1, 1),
      ev('run_stopped', 50, 1, { reason: 'provider_error' }),
    ];
    expect(buildSpanTree(events).roots[0].status).toBe('error');
  });

  it('puts evidence, agents and reflection events as leaf spans under their iteration', () => {
    reset();
    const events = [
      ev('run_started', 0, 0),
      ev('iteration_started', 1, 1),
      ev('evidence_retrieved', 20, 1, { evidence_count: 4 }),
      ev('delegation_requested', 30, 1, { child_id: 'k1' }),
      ev('reflection_completed', 40, 1, {}),
      ev('run_stopped', 50, 1, { reason: 'completed' }),
    ];
    const it1 = find(buildSpanTree(events).roots, (n) => n.kind === 'iteration')!;
    expect(it1.children.map((c) => c.kind)).toEqual(['evidence', 'agents', 'reflection']);
  });

  it('hides tool_progress and counts nothing for it', () => {
    reset();
    const events = [
      ev('run_started', 0, 0),
      ev('iteration_started', 1, 1),
      ev('tool_call_requested', 10, 1, { id: 'a', name: 'x' }),
      ev('tool_progress', 15, 1, { id: 'a' }),
      ev('tool_call_completed', 20, 1, { id: 'a', name: 'x', status: 'ok', duration_ms: 10 }),
      ev('run_stopped', 30, 1, { reason: 'completed' }),
    ];
    const all = flattenSpans(buildSpanTree(events).roots).map((s) => s.node.kind);
    expect(all).not.toContain('progress');
  });

  it('survives unparseable timestamps and null payloads', () => {
    reset();
    const bad: TimelineEvent[] = [
      { sequence: 1, event_at: 'nope', kind: 'run_started', iteration: 0, payload: null as never },
      { sequence: 2, event_at: '', kind: 'run_stopped', iteration: 0, payload: {} },
    ];
    expect(() => buildSpanTree(bad)).not.toThrow();
  });

  it('gives every span a stable unique id', () => {
    const ids = flattenSpans(buildSpanTree(sample()).roots).map((s) => s.node.id);
    expect(new Set(ids).size).toBe(ids.length);
  });
});

describe('flattenSpans', () => {
  it('lists spans depth first with their depth, honouring collapsed nodes', () => {
    const roots = buildSpanTree(sample()).roots;
    const open = flattenSpans(roots);
    expect(open[0]).toMatchObject({ depth: 0 });
    expect(open.some((s) => s.depth === 3)).toBe(true); // the policy under the tool

    const collapsed = flattenSpans(roots, new Set([roots[0].id]));
    expect(collapsed).toHaveLength(1);
  });

  it('collapsing one iteration hides only its own children', () => {
    const roots = buildSpanTree(sample()).roots;
    const it1 = roots[0].children[0];
    const rows = flattenSpans(roots, new Set([it1.id]));
    expect(rows.some((s) => s.node.id === it1.id)).toBe(true);
    expect(rows.some((s) => s.node.kind === 'tool')).toBe(false);
    expect(rows.some((s) => s.node.title === 'Iteration 2')).toBe(true);
  });
});

describe('filterSpans', () => {
  it('finds a span by its title, case-insensitively, and keeps its ancestors', () => {
    const roots = buildSpanTree(sample()).roots;
    const shown = filterSpans(roots, { query: 'CALC' });
    const titles = flattenSpans(shown).map((s) => s.node.title);
    expect(titles).toContain('calculator');
    expect(titles).toContain('Iteration 1'); // ancestor kept so the match has context
    expect(titles).not.toContain('Iteration 2');
  });

  it('hides spans shorter than the minimum duration but keeps their parents', () => {
    const roots = buildSpanTree(sample()).roots;
    const shown = filterSpans(roots, { minDurationMs: 1000 });
    const kinds = flattenSpans(shown).map((s) => s.node.kind);
    expect(kinds).toContain('model');
    expect(kinds).not.toContain('tool'); // 380ms
  });

  it('combines the search and the duration filter', () => {
    const roots = buildSpanTree(sample()).roots;
    const shown = filterSpans(roots, { query: 'calculator', minDurationMs: 1000 });
    expect(flattenSpans(shown)).toHaveLength(0);
  });

  it('can hide whole categories', () => {
    const roots = buildSpanTree(sample()).roots;
    const shown = filterSpans(roots, { hiddenKinds: new Set(['policy']) });
    expect(flattenSpans(shown).map((s) => s.node.kind)).not.toContain('policy');
  });

  it('returns everything for an empty filter', () => {
    const roots = buildSpanTree(sample()).roots;
    expect(flattenSpans(filterSpans(roots, {})).length).toBe(flattenSpans(roots).length);
  });

  it('does not mutate the original tree', () => {
    const roots = buildSpanTree(sample()).roots;
    const before = flattenSpans(roots).length;
    filterSpans(roots, { query: 'zzz' });
    expect(flattenSpans(roots).length).toBe(before);
  });
});

describe('axisTicks', () => {
  it('returns evenly spaced round ticks that cover the run', () => {
    const ticks = axisTicks(4200);
    expect(ticks[0]).toMatchObject({ ms: 0, label: '0' });
    expect(ticks.every((t, i) => i === 0 || t.ms > ticks[i - 1].ms)).toBe(true);
    expect(ticks.at(-1)!.ms).toBeLessThanOrEqual(4200);
    expect(ticks.length).toBeGreaterThanOrEqual(3);
    expect(ticks.length).toBeLessThanOrEqual(9);
  });

  it('chooses a round step for each scale', () => {
    expect(axisTicks(900).map((t) => t.ms)).toEqual([0, 200, 400, 600, 800]);
    expect(axisTicks(4200).map((t) => t.ms)).toEqual([0, 1000, 2000, 3000, 4000]);
    expect(axisTicks(62_000).map((t) => t.ms)).toEqual([0, 10_000, 20_000, 30_000, 40_000, 50_000, 60_000]);
  });

  it('labels in ms, seconds and minutes', () => {
    expect(axisTicks(900).map((t) => t.label)).toEqual(['0', '200ms', '400ms', '600ms', '800ms']);
    expect(axisTicks(4200).map((t) => t.label)).toEqual(['0', '1s', '2s', '3s', '4s']);
    expect(axisTicks(150_000).at(-1)!.label).toMatch(/m/);
  });

  it('copes with a zero or tiny total', () => {
    expect(axisTicks(0)).toEqual([{ ms: 0, label: '0' }]);
    expect(() => axisTicks(1)).not.toThrow();
  });

  it('never returns NaN or infinite ticks', () => {
    for (const total of [Number.NaN, Number.POSITIVE_INFINITY, -5]) {
      expect(axisTicks(total)).toEqual([{ ms: 0, label: '0' }]);
    }
  });
});

describe('a model call that writes the final answer', () => {
  const build = (events: TimelineEvent[]) => find(buildSpanTree(events).roots, (n) => n.kind === 'model');

  it('says it wrote the answer, and that its time includes streaming it', () => {
    reset();
    const model = build([
      ev('run_started', 0, 0),
      ev('iteration_started', 10, 1),
      ev('model_response', 37800, 1, { provider_stop_reason: 'end_turn', duration_ms: 37784 }),
      ev('text_delta', 37801, 1),
      ev('run_stopped', 37810, 1, { reason: 'completed' }),
    ]);

    expect(model?.subtitle).toBe('final answer · duration includes streaming it');
  });

  it('keeps the plain stop reason for a call that asks for a tool', () => {
    reset();
    const model = build([
      ev('iteration_started', 10, 1),
      ev('model_response', 1500, 1, { provider_stop_reason: 'tool_use', duration_ms: 1490 }),
      ev('text_delta', 1501, 1),
    ]);

    expect(model?.subtitle).toBe('stopped: tool_use');
  });

  it('does not claim a final answer when no text was written', () => {
    reset();
    const model = build([
      ev('iteration_started', 10, 1),
      ev('model_response', 900, 1, { provider_stop_reason: 'end_turn', duration_ms: 890 }),
    ]);

    expect(model?.subtitle).toBe('stopped: end_turn');
  });

  it('does not label a fast final answer as slow or streamed (the note is about content, not speed)', () => {
    reset();
    const model = build([
      ev('iteration_started', 10, 1),
      ev('model_response', 900, 1, { provider_stop_reason: 'end_turn', duration_ms: 890 }),
      ev('text_delta', 901, 1),
    ]);

    expect(model?.subtitle).toBe('final answer · duration includes streaming it');
  });

  it('only counts text written in the SAME iteration', () => {
    reset();
    const model = build([
      ev('iteration_started', 10, 1),
      ev('model_response', 900, 1, { provider_stop_reason: 'end_turn', duration_ms: 890 }),
      ev('iteration_started', 950, 2),
      ev('text_delta', 960, 2),
    ]);

    expect(model?.subtitle).toBe('stopped: end_turn');
  });

  it('a max_tokens stop is still an error and keeps its reason', () => {
    reset();
    const model = build([
      ev('iteration_started', 10, 1),
      ev('model_response', 900, 1, { provider_stop_reason: 'max_tokens', duration_ms: 890 }),
      ev('text_delta', 901, 1),
    ]);

    expect(model?.status).toBe('error');
    expect(model?.subtitle).toBe('stopped: max_tokens');
  });

  it('a text delta that arrives BEFORE the model response still counts (streaming order)', () => {
    reset();
    const model = build([
      ev('iteration_started', 10, 1),
      ev('text_delta', 500, 1),
      ev('model_response', 900, 1, { provider_stop_reason: 'end_turn', duration_ms: 890 }),
    ]);

    expect(model?.subtitle).toBe('final answer · duration includes streaming it');
  });
});
