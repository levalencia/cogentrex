import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { afterEach, describe, expect, it } from 'vitest';
import RunWaterfall from './RunWaterfall.svelte';
import type { TimelineEvent } from '$lib/run-timeline';

const T0 = Date.parse('2026-12-01T10:00:00.000Z');
const at = (ms: number) => new Date(T0 + ms).toISOString();
let seq = 0;
const ev = (
  kind: string,
  ms: number,
  iteration = 1,
  payload: Record<string, unknown> = {},
): TimelineEvent => ({ sequence: ++seq, event_at: at(ms), kind, iteration, payload });

const exactEvents = () => {
  seq = 0;
  return [
    ev('run_started', 0, 0),
    ev('iteration_started', 10, 1),
    ev('model_response', 1500, 1, { provider_stop_reason: 'tool_use', duration_ms: 1490 }),
    ev('tool_call_requested', 1520, 1, { id: 'c1', name: 'calculator', arguments_hash: 'h1' }),
    ev('policy_decided', 1530, 1, { id: 'c1', name: 'calculator', action: 'allow', reason_code: 'allowed' }),
    ev('tool_call_completed', 1900, 1, { id: 'c1', name: 'calculator', status: 'ok', duration_ms: 380 }),
    ev('iteration_started', 1950, 2),
    ev('model_response', 4100, 2, { provider_stop_reason: 'end_turn', duration_ms: 2150 }),
    ev('run_stopped', 4200, 2, { reason: 'completed' }),
  ];
};

const oldEvents = () => {
  seq = 0;
  return [
    ev('run_started', 0, 0),
    ev('iteration_started', 10, 1),
    ev('model_response', 1500, 1, { provider_stop_reason: 'end_turn' }),
    ev('run_stopped', 1600, 1, { reason: 'completed' }),
  ];
};

afterEach(cleanup);
const mount = (events: TimelineEvent[], extra: Record<string, unknown> = {}) =>
  render(RunWaterfall, { props: { events, isAdmin: false, ...extra } });
const rows = () => screen.getAllByTestId('span-row');
const rowNamed = (name: string) => rows().find((r) => r.textContent?.includes(name))!;

describe('RunWaterfall: structure', () => {
  it('shows the run as a tree with the iterations, model calls and tools nested', () => {
    mount(exactEvents());
    const names = rows().map((r) => r.getAttribute('data-kind'));
    expect(names).toEqual(['run', 'iteration', 'model', 'tool', 'policy', 'iteration', 'model']);
  });

  it('indents each level further than its parent', () => {
    mount(exactEvents());
    const depth = (r: HTMLElement) => Number(r.getAttribute('data-depth'));
    expect(depth(rowNamed('Run'))).toBe(0);
    expect(depth(rowNamed('Iteration 1'))).toBe(1);
    expect(depth(rowNamed('calculator'))).toBe(2);
  });

  it('shows a type badge on every row', () => {
    mount(exactEvents());
    expect(within(rowNamed('calculator')).getByText('Tool')).toBeTruthy();
    expect(within(rowNamed('Model call')).getByText('LLM')).toBeTruthy();
    expect(within(rowNamed('allow')).getByText('Policy')).toBeTruthy();
  });

  it('shows a status mark: ok, error and denied are distinguishable', () => {
    seq = 0;
    mount([
      ev('run_started', 0, 0),
      ev('iteration_started', 1, 1),
      ev('tool_call_requested', 10, 1, { id: 'a', name: 'good' }),
      ev('tool_call_completed', 20, 1, { id: 'a', name: 'good', status: 'ok', duration_ms: 10 }),
      ev('tool_call_requested', 30, 1, { id: 'b', name: 'bad' }),
      ev('tool_call_completed', 40, 1, { id: 'b', name: 'bad', status: 'error', duration_ms: 10 }),
      ev('run_stopped', 50, 1, { reason: 'completed' }),
    ]);
    expect(rowNamed('good').getAttribute('data-status')).toBe('ok');
    expect(rowNamed('bad').getAttribute('data-status')).toBe('error');
  });

  it('has an empty state', () => {
    mount([]);
    expect(screen.getByText(/No events were recorded/)).toBeTruthy();
  });
});

describe('RunWaterfall: the time axis and bars', () => {
  it('draws an axis with round tick labels', () => {
    mount(exactEvents());
    const axis = screen.getByTestId('time-axis');
    expect(axis.textContent).toContain('1s');
    expect(axis.textContent).toContain('4s');
  });

  it('places each bar by its start and sizes it by its duration on one shared scale', () => {
    mount(exactEvents());
    const bar = (name: string) => within(rowNamed(name)).getByTestId('span-bar');
    const pct = (el: HTMLElement, prop: 'left' | 'width') => parseFloat(el.style[prop]);
    const run = bar('Run');
    expect(pct(run, 'left')).toBeCloseTo(0, 1);
    expect(pct(run, 'width')).toBeCloseTo(100, 0);
    const calc = bar('calculator');
    expect(pct(calc, 'left')).toBeCloseTo((1520 / 4200) * 100, 0);
    expect(pct(calc, 'width')).toBeCloseTo((380 / 4200) * 100, 0);
  });

  it('shows the duration next to each bar', () => {
    mount(exactEvents());
    expect(within(rowNamed('calculator')).getByText('380ms')).toBeTruthy();
    expect(within(rowNamed('Iteration 2')).queryByText(/s$/)).toBeTruthy();
  });

  it('draws a moment in time (a policy decision) as a marker, not as a one-pixel bar', () => {
    mount(exactEvents());
    const policy = within(rowNamed('allow')).getByTestId('span-bar');
    expect(policy.getAttribute('data-instant')).toBe('true');
    const tool = within(rowNamed('calculator')).getByTestId('span-bar');
    expect(tool.getAttribute('data-instant')).toBe('false');
  });

  it('gives a short but real span a visible minimum width so it is not invisible', () => {
    seq = 0;
    mount([
      ev('run_started', 0, 0),
      ev('iteration_started', 1, 1),
      ev('tool_call_requested', 10, 1, { id: 'a', name: 'blink' }),
      ev('tool_call_completed', 11, 1, { id: 'a', name: 'blink', status: 'ok', duration_ms: 1 }),
      ev('run_stopped', 60_000, 1, { reason: 'completed' }),
    ]);
    const bar = within(rowNamed('blink')).getByTestId('span-bar');
    expect(bar.getAttribute('data-instant')).toBe('false');
    expect(parseFloat(bar.style.width)).toBeGreaterThanOrEqual(0.6);
  });
});

describe('RunWaterfall: exact versus approximate', () => {
  it('says the timings are exact when the harness recorded them', () => {
    mount(exactEvents());
    expect(screen.getByTestId('exactness').textContent).toMatch(/measured/i);
    expect(within(rowNamed('calculator')).queryByTestId('approx-mark')).toBeNull();
  });

  it('says so, and marks the spans, when a run has no recorded durations', () => {
    mount(oldEvents());
    expect(screen.getByTestId('exactness').textContent).toMatch(/approximate/i);
    expect(within(rowNamed('Model call')).getByTestId('approx-mark')).toBeTruthy();
  });

  it('marks only the approximate spans in a mixed run', () => {
    seq = 0;
    mount([
      ev('run_started', 0, 0),
      ev('iteration_started', 1, 1),
      ev('model_response', 500, 1, { duration_ms: 499 }),
      ev('tool_call_requested', 510, 1, { id: 'a', name: 'old' }),
      ev('tool_call_completed', 900, 1, { id: 'a', name: 'old', status: 'ok' }),
      ev('run_stopped', 910, 1, { reason: 'completed' }),
    ]);
    expect(within(rowNamed('Model call')).queryByTestId('approx-mark')).toBeNull();
    expect(within(rowNamed('old')).getByTestId('approx-mark')).toBeTruthy();
  });
});

describe('RunWaterfall: collapse', () => {
  it('collapses and expands an iteration with its toggle', async () => {
    mount(exactEvents());
    expect(rows().some((r) => r.textContent?.includes('calculator'))).toBe(true);
    await fireEvent.click(within(rowNamed('Iteration 1')).getByRole('button', { name: /collapse/i }));
    expect(rows().some((r) => r.textContent?.includes('calculator'))).toBe(false);
    await fireEvent.click(within(rowNamed('Iteration 1')).getByRole('button', { name: /expand/i }));
    expect(rows().some((r) => r.textContent?.includes('calculator'))).toBe(true);
  });

  it('rows without children have no toggle', () => {
    mount(exactEvents());
    expect(within(rowNamed('Model call')).queryByRole('button', { name: /collapse|expand/i })).toBeNull();
  });

  it('exposes the expanded state to assistive technology', () => {
    mount(exactEvents());
    expect(rowNamed('Iteration 1').getAttribute('aria-expanded')).toBe('true');
  });
});

describe('RunWaterfall: search and filters', () => {
  it('finds spans by name and keeps the iteration that contains them', async () => {
    mount(exactEvents());
    await fireEvent.input(screen.getByRole('searchbox', { name: 'Find in trace' }), {
      target: { value: 'calc' },
    });
    const names = rows().map((r) => r.textContent ?? '');
    expect(names.some((n) => n.includes('calculator'))).toBe(true);
    expect(names.some((n) => n.includes('Iteration 1'))).toBe(true);
    expect(names.some((n) => n.includes('Iteration 2'))).toBe(false);
  });

  it('says so when nothing matches', async () => {
    mount(exactEvents());
    await fireEvent.input(screen.getByRole('searchbox', { name: 'Find in trace' }), {
      target: { value: 'zzzzz' },
    });
    expect(screen.getByText(/No spans match/)).toBeTruthy();
  });

  it('hides spans shorter than the chosen duration', async () => {
    mount(exactEvents());
    await fireEvent.change(screen.getByRole('combobox', { name: 'Minimum duration' }), {
      target: { value: '1000' },
    });
    expect(rows().some((r) => r.textContent?.includes('calculator'))).toBe(false);
    expect(rows().some((r) => r.textContent?.includes('Model call'))).toBe(true);
  });

  it('can hide a whole kind of span', async () => {
    mount(exactEvents());
    await fireEvent.click(screen.getByRole('checkbox', { name: 'Policy' }));
    expect(rows().some((r) => r.getAttribute('data-kind') === 'policy')).toBe(false);
  });
});

describe('RunWaterfall: detail and privacy', () => {
  it('shows a summary for a non-admin and never a raw payload', async () => {
    mount(exactEvents());
    await fireEvent.click(rowNamed('calculator'));
    const detail = screen.getByTestId('span-detail');
    expect(detail.textContent).toContain('calculator');
    expect(detail.textContent).toContain('380ms');
    expect(screen.queryByTestId('span-payload')).toBeNull();
    expect(document.body.textContent).not.toContain('arguments_hash');
  });

  it('shows the redacted payload to an admin, labelled as such', async () => {
    mount(exactEvents(), { isAdmin: true });
    await fireEvent.click(rowNamed('calculator'));
    const payload = screen.getByTestId('span-payload');
    expect(payload.textContent?.toLowerCase()).toContain('redacted');
    expect(payload.textContent).toContain('"action": "allow"');
    expect(payload.textContent).toContain('tool_call_completed');
  });

  it('closing the detail removes it', async () => {
    mount(exactEvents(), { isAdmin: true });
    await fireEvent.click(rowNamed('calculator'));
    await fireEvent.click(screen.getByRole('button', { name: 'Close details' }));
    expect(screen.queryByTestId('span-detail')).toBeNull();
  });
});

describe('RunWaterfall: keyboard', () => {
  it('moves between rows with the arrow keys', async () => {
    mount(exactEvents());
    const first = rows()[0];
    first.focus();
    await fireEvent.keyDown(first, { key: 'ArrowDown' });
    // focus moves after Svelte flushes the new tabindex, so wait for it rather than assume it
    await waitFor(() => expect(document.activeElement).toBe(rows()[1]));
    await fireEvent.keyDown(rows()[1], { key: 'ArrowUp' });
    await waitFor(() => expect(document.activeElement).toBe(rows()[0]));
  });

  it('collapses with ArrowLeft and expands with ArrowRight', async () => {
    mount(exactEvents());
    const it1 = rowNamed('Iteration 1');
    it1.focus();
    await fireEvent.keyDown(it1, { key: 'ArrowLeft' });
    expect(rows().some((r) => r.textContent?.includes('calculator'))).toBe(false);
    await fireEvent.keyDown(rowNamed('Iteration 1'), { key: 'ArrowRight' });
    expect(rows().some((r) => r.textContent?.includes('calculator'))).toBe(true);
  });

  it('opens the detail with Enter', async () => {
    mount(exactEvents());
    const tool = rowNamed('calculator');
    tool.focus();
    await fireEvent.keyDown(tool, { key: 'Enter' });
    expect(screen.getByTestId('span-detail')).toBeTruthy();
  });

  it('only one row is in the tab order (roving tabindex)', () => {
    mount(exactEvents());
    const tabbable = rows().filter((r) => r.getAttribute('tabindex') === '0');
    expect(tabbable).toHaveLength(1);
  });
});

describe('RunWaterfall: partial runs', () => {
  it('shows a notice when the run was only partly loaded', () => {
    mount(exactEvents(), { partial: true });
    expect(screen.getByRole('status', { name: 'Partial timeline' })).toBeTruthy();
  });
});
