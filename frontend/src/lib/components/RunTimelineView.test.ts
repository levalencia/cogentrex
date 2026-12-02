import { cleanup, fireEvent, render, screen, within } from '@testing-library/svelte';
import { afterEach, describe, expect, it } from 'vitest';
import RunTimelineView from './RunTimelineView.svelte';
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

const run = (over: Record<string, unknown> = {}) => ({
  run_id: 'r1',
  status: 'completed',
  stop_reason: 'completed',
  iterations: 2,
  total_tokens: 15421,
  input_tokens: 14000,
  output_tokens: 1421,
  cost_usd: 0.1234,
  latency_ms: 4200,
  provider: 'foundry',
  model: 'claude-opus-4-6',
  ...over,
});

const events = () => {
  seq = 0;
  return [
    ev('run_started', 0, 0),
    ev('iteration_started', 10, 1),
    ev('model_response', 1500, 1, { provider_stop_reason: 'tool_use' }),
    ev('tool_call_requested', 1520, 1, { id: 'c1', name: 'calculator' }),
    ev('policy_decided', 1530, 1, { id: 'c1', name: 'calculator', action: 'allow' }),
    ev('tool_call_completed', 1900, 1, { id: 'c1', name: 'calculator', status: 'ok' }),
    ev('tool_progress', 1700, 1, { id: 'c1' }),
    ev('iteration_started', 1950, 2),
    ev('model_response', 4100, 2, { provider_stop_reason: 'end_turn' }),
    ev('run_stopped', 4200, 2, { reason: 'completed' }),
  ];
};

afterEach(cleanup);

describe('RunTimelineView', () => {
  it('opens with a plain-language answer to "why did it stop"', () => {
    render(RunTimelineView, { props: { run: run(), events: events(), isAdmin: false } });
    const header = screen.getByRole('region', { name: 'Why the run stopped' });
    expect(within(header).getByText('The run finished normally.')).toBeTruthy();
    expect(within(header).getByText(/2 iterations/)).toBeTruthy();
    expect(within(header).getByText(/15,421 tokens/)).toBeTruthy();
    expect(within(header).getByText(/\$0\.1234/)).toBeTruthy();
  });

  it('explains a failure in words and marks it as a problem', () => {
    render(RunTimelineView, { props: {
      run: run({ status: 'failed', stop_reason: 'provider_length_limit' }),
      events: events(),
      isAdmin: false,
    } });
    const header = screen.getByRole('region', { name: 'Why the run stopped' });
    expect(within(header).getByText(/output limit/i)).toBeTruthy();
    expect(header.getAttribute('data-tone')).toBe('problem');
  });

  it('groups rows by iteration and shows time offsets', () => {
    render(RunTimelineView, { props: { run: run(), events: events(), isAdmin: false } });
    expect(screen.getByText('Iteration 1')).toBeTruthy();
    expect(screen.getByText('Iteration 2')).toBeTruthy();
    const offsets = screen.getAllByTestId('timeline-row').map((r) => r.querySelector('time')?.textContent);
    expect(offsets).toContain('+1.5s');
    expect(offsets).toContain('+4.1s');
  });

  it('collapses a tool call into one row with its status and duration', () => {
    render(RunTimelineView, { props: { run: run(), events: events(), isAdmin: false } });
    const rows = screen.getAllByTestId('timeline-row');
    const tool = rows.find((r) => r.textContent?.includes('calculator'))!;
    expect(tool.textContent).toContain('ok');
    expect(tool.textContent).toMatch(/380ms/);
    // requested + policy + completed became one row, not three
    expect(screen.queryAllByText('calculator').length).toBe(1);
  });

  it('says that durations are approximate', () => {
    render(RunTimelineView, { props: { run: run(), events: events(), isAdmin: false } });
    expect(screen.getByText(/approximate/i)).toBeTruthy();
  });

  it('hides noisy progress events and says how many it hid', () => {
    render(RunTimelineView, { props: { run: run(), events: events(), isAdmin: false } });
    expect(screen.getByText(/1 progress event hidden/)).toBeTruthy();
  });

  it('can reveal the hidden progress events', async () => {
    render(RunTimelineView, { props: { run: run(), events: events(), isAdmin: false } });
    await fireEvent.click(screen.getByRole('checkbox', { name: /progress/i }));
    expect(screen.getAllByTestId('timeline-row').some((r) => r.textContent?.includes('tool progress'))).toBe(true);
  });

  it('shows an empty state for a run with no events', () => {
    render(RunTimelineView, { props: { run: run(), events: [], isAdmin: false } });
    expect(screen.getByText(/No events were recorded/)).toBeTruthy();
  });

  it('exposes an Expand button that calls back', async () => {
    let expanded = 0;
    render(RunTimelineView, { props: {
      run: run(),
      events: events(),
      isAdmin: false,
      onExpand: () => (expanded += 1),
    } });
    await fireEvent.click(screen.getByRole('button', { name: 'Expand timeline' }));
    expect(expanded).toBe(1);
  });

  it('does not render Expand when no handler is given (it is already the wide view)', () => {
    render(RunTimelineView, { props: { run: run(), events: events(), isAdmin: false } });
    expect(screen.queryByRole('button', { name: 'Expand timeline' })).toBeNull();
  });
});

describe('RunTimelineView: payload visibility', () => {
  it('shows NO raw payload to a non-admin, even when a row is selected', async () => {
    render(RunTimelineView, { props: { run: run(), events: events(), isAdmin: false } });
    await fireEvent.click(screen.getAllByTestId('timeline-row')[0]);
    expect(screen.queryByTestId('row-detail')).toBeNull();
    expect(screen.queryByText(/payload/i)).toBeNull();
  });

  it('shows the redacted payload to an admin when a row is selected', async () => {
    render(RunTimelineView, { props: { run: run(), events: events(), isAdmin: true } });
    const tool = screen.getAllByTestId('timeline-row').find((r) => r.textContent?.includes('calculator'))!;
    await fireEvent.click(tool);
    const detail = screen.getByTestId('row-detail');
    expect(detail.textContent).toContain('"action": "allow"');
    expect(detail.textContent).toContain('tool_call_completed');
  });

  it('labels the admin view as redacted so nobody mistakes it for raw model output', async () => {
    render(RunTimelineView, { props: { run: run(), events: events(), isAdmin: true } });
    await fireEvent.click(screen.getAllByTestId('timeline-row')[1]);
    expect(screen.getByTestId('row-detail').textContent?.toLowerCase()).toContain('redacted');
  });

  it('selecting the same row twice closes the detail', async () => {
    render(RunTimelineView, { props: { run: run(), events: events(), isAdmin: true } });
    const row = screen.getAllByTestId('timeline-row')[1];
    await fireEvent.click(row);
    expect(screen.queryByTestId('row-detail')).not.toBeNull();
    await fireEvent.click(row);
    expect(screen.queryByTestId('row-detail')).toBeNull();
  });
});

describe('RunTimelineView: partial runs', () => {
  it('says so when only part of the run was loaded', () => {
    render(RunTimelineView, { props: { run: run(), events: events(), isAdmin: false, partial: true } });
    const note = screen.getByRole('status', { name: 'Partial timeline' });
    expect(note.textContent).toMatch(/only the first/i);
    expect(note.textContent).toContain(String(events().length));
  });

  it('shows no partial notice for a complete run', () => {
    render(RunTimelineView, { props: { run: run(), events: events(), isAdmin: false } });
    expect(screen.queryByRole('status', { name: 'Partial timeline' })).toBeNull();
  });

});
