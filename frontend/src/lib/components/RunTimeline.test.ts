import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({
  getRun: vi.fn(),
  getRunEventsPaged: vi.fn(),
  listRuns: vi.fn(),
}));
const skillsApi = vi.hoisted(() => ({ getRunSkillSelection: vi.fn() }));
vi.mock('$lib/skills', async (importOriginal) => {
  const real = await importOriginal<typeof import('$lib/skills')>();
  return { ...real, ...skillsApi };
});
vi.mock('$lib/auth', () => ({
  isAdmin: () => false,
  authenticatedFetch: vi.fn(async () => new Response(JSON.stringify({ items: [] }), { status: 200 })),
}));
vi.mock('$lib/runs', async (importOriginal) => {
  const real = await importOriginal<typeof import('$lib/runs')>();
  return { ...real, ...api };
});
import RunTimeline from './RunTimeline.svelte';
import RunTimelineHarness from './__fixtures__/RunTimelineHarness.svelte';

const T0 = Date.parse('2026-12-01T10:00:00.000Z');
const at = (ms: number) => new Date(T0 + ms).toISOString();
const base = {
  run_id: 'r1',
  conversation_id: 'c1',
  project_id: 'default',
  provider: 'foundry',
  model: 'm',
  started_at: at(0),
  answer_summary: null,
  input_tokens: 1,
  output_tokens: 1,
  total_tokens: 2,
  cost_usd: 0.01,
  iterations: 2,
  parent_run_id: null,
  fork_source_sequence: null,
};
const running = { ...base, status: 'running', stop_reason: null, completed_at: null, latency_ms: null };
const completed = { ...base, status: 'completed', stop_reason: 'completed', completed_at: at(4000), latency_ms: 4000 };
const events = [
  { sequence: 1, event_at: at(0), kind: 'run_started', iteration: 0, payload: {} },
  { sequence: 2, event_at: at(4000), kind: 'run_stopped', iteration: 1, payload: { reason: 'completed' } },
];

const header = () => screen.getByRole('region', { name: 'Why the run stopped' });

beforeEach(() => {
  skillsApi.getRunSkillSelection.mockReset();
  skillsApi.getRunSkillSelection.mockResolvedValue(null);
  api.listRuns.mockResolvedValue([running]);
  api.getRun.mockResolvedValue(running);
  api.getRunEventsPaged.mockResolvedValue({ items: events, complete: true });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  Object.values(api).forEach((m) => m.mockReset());
});

describe('RunTimeline: a run that finishes while the tab is open', () => {
  it('starts as running when the run is still in progress', async () => {
    render(RunTimeline, { props: { conversationId: 'c1' } });
    await waitFor(() => expect(header().getAttribute('data-tone')).toBe('running'));
    expect(header().textContent).toContain('Running');
  });

  it('reloads when told the run changed, and then shows it completed', async () => {
    const view = render(RunTimeline, { props: { conversationId: 'c1', refreshKey: 'streaming:' } });
    await waitFor(() => expect(header().getAttribute('data-tone')).toBe('running'));

    api.listRuns.mockResolvedValue([completed]);
    api.getRun.mockResolvedValue(completed);
    await view.rerender({ conversationId: 'c1', refreshKey: 'completed:r1' });

    await waitFor(() => expect(header().getAttribute('data-tone')).toBe('ok'));
    expect(header().textContent).toContain('The run finished normally.');
  });

  it('does not reload when the parent re-renders for an unrelated reason', async () => {
    api.listRuns.mockResolvedValue([completed]);
    api.getRun.mockResolvedValue(completed);
    render(RunTimelineHarness, { props: { refreshKey: 'same' } });
    await waitFor(() => expect(header().getAttribute('data-tone')).toBe('ok'));
    const calls = api.getRun.mock.calls.length;

    // the chat page re-renders on every streamed token; none of that may re-read the run
    for (let i = 0; i < 5; i += 1) await fireEvent.click(screen.getByRole('button', { name: /tick/ }));
    await new Promise((r) => setTimeout(r, 60));

    expect(api.getRun.mock.calls.length).toBe(calls);
  });

  it('keeps checking by itself while the run is running, then stops once it is done', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(RunTimeline, { props: { conversationId: 'c1' } });
    await waitFor(() => expect(header().getAttribute('data-tone')).toBe('running'));

    api.getRun.mockResolvedValue(completed);
    await vi.advanceTimersByTimeAsync(3000);
    await waitFor(() => expect(header().getAttribute('data-tone')).toBe('ok'));

    const settled = api.getRun.mock.calls.length;
    await vi.advanceTimersByTimeAsync(10_000);
    expect(api.getRun.mock.calls.length).toBe(settled); // no polling once finished
  });

  it('stops polling when the component is removed', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(RunTimeline, { props: { conversationId: 'c1' } });
    await waitFor(() => expect(header()).toBeTruthy());
    cleanup();
    const calls = api.getRun.mock.calls.length;
    await vi.advanceTimersByTimeAsync(10_000);
    expect(api.getRun.mock.calls.length).toBe(calls);
  });

  it('does not poll a run that is already finished', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    api.listRuns.mockResolvedValue([completed]);
    api.getRun.mockResolvedValue(completed);
    render(RunTimeline, { props: { conversationId: 'c1' } });
    await waitFor(() => expect(header().getAttribute('data-tone')).toBe('ok'));
    const calls = api.getRun.mock.calls.length;
    await vi.advanceTimersByTimeAsync(10_000);
    expect(api.getRun.mock.calls.length).toBe(calls);
  });

  it('gives up polling after a bounded time so a stuck run does not poll forever', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(RunTimeline, { props: { conversationId: 'c1' } });
    await waitFor(() => expect(header().getAttribute('data-tone')).toBe('running'));
    await vi.advanceTimersByTimeAsync(10 * 60_000);
    const atCap = api.getRun.mock.calls.length;
    await vi.advanceTimersByTimeAsync(10 * 60_000);
    expect(api.getRun.mock.calls.length).toBe(atCap);
  });
});

describe('RunTimeline: the Reload button reloads everything on the tab', () => {
  it('re-reads the run, its events and the skills used', async () => {
    api.listRuns.mockResolvedValue([completed]);
    api.getRun.mockResolvedValue(completed);
    render(RunTimeline, { props: { conversationId: 'c1' } });
    await screen.findByRole('region', { name: 'Why the run stopped' });
    await waitFor(() => expect(skillsApi.getRunSkillSelection).toHaveBeenCalledTimes(1));
    const runCalls = api.getRun.mock.calls.length;
    const eventCalls = api.getRunEventsPaged.mock.calls.length;

    await fireEvent.click(screen.getByRole('button', { name: 'Reload' }));

    await waitFor(() => expect(api.getRun.mock.calls.length).toBeGreaterThan(runCalls));
    await waitFor(() => expect(api.getRunEventsPaged.mock.calls.length).toBeGreaterThan(eventCalls));
    await waitFor(() => expect(skillsApi.getRunSkillSelection).toHaveBeenCalledTimes(2));
  });

  it('shows what the skills box says NOW after a reload, not what it said before', async () => {
    api.listRuns.mockResolvedValue([completed]);
    api.getRun.mockResolvedValue(completed);
    skillsApi.getRunSkillSelection
      .mockResolvedValueOnce({ run_id: 'r1', project_id: 'default', enabled_skills: 0, snapshot_available: true, selected: [], rejected: [], summary: 'OLD answer' })
      .mockResolvedValueOnce({ run_id: 'r1', project_id: 'default', enabled_skills: 1, snapshot_available: true, selected: [], rejected: [], summary: 'NEW answer' });
    render(RunTimeline, { props: { conversationId: 'c1' } });
    await screen.findByText('OLD answer');

    await fireEvent.click(screen.getByRole('button', { name: 'Reload' }));

    expect(await screen.findByText('NEW answer')).toBeTruthy();
    expect(screen.queryByText('OLD answer')).toBeNull();
  });

  it('is disabled while it is loading, so a double click cannot start two loads', async () => {
    let release: (v: unknown) => void = () => {};
    api.listRuns.mockReturnValue(new Promise((r) => (release = r)));
    render(RunTimeline, { props: { conversationId: 'c1' } });

    expect((screen.getByRole('button', { name: 'Reload' }) as HTMLButtonElement).disabled).toBe(true);
    release([completed]);
  });

  it('keeps the page usable and says so when a reload fails', async () => {
    api.listRuns.mockResolvedValueOnce([completed]).mockRejectedValueOnce(new Error('Runs unavailable'));
    api.getRun.mockResolvedValue(completed);
    render(RunTimeline, { props: { conversationId: 'c1' } });
    await screen.findByRole('region', { name: 'Why the run stopped' });

    await fireEvent.click(screen.getByRole('button', { name: 'Reload' }));

    expect((await screen.findByRole('alert')).textContent).toContain('Runs unavailable');
    expect((screen.getByRole('button', { name: 'Reload' }) as HTMLButtonElement).disabled).toBe(false);
  });
});
