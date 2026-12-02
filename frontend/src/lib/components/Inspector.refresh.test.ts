import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ getRun: vi.fn(), getRunEventsPaged: vi.fn(), listRuns: vi.fn() }));
vi.mock('$lib/auth', () => ({
  isAdmin: () => false,
  authenticatedFetch: vi.fn(async () => new Response(JSON.stringify({ items: [] }), { status: 200 })),
}));
vi.mock('$lib/runs', async (importOriginal) => {
  const real = await importOriginal<typeof import('$lib/runs')>();
  return { ...real, ...api };
});
import Inspector from './Inspector.svelte';
import InspectorHarness from './__fixtures__/InspectorHarness.svelte';
import type { Message } from '$lib/types';

const base = {
  run_id: 'r1', conversation_id: 'c1', project_id: 'default', provider: 'f', model: 'm',
  started_at: '2026-12-01T10:00:00.000Z', answer_summary: null, input_tokens: 1, output_tokens: 1,
  total_tokens: 2, cost_usd: 0.01, iterations: 2, parent_run_id: null, fork_source_sequence: null,
};
const running = { ...base, status: 'running', stop_reason: null, completed_at: null, latency_ms: null };
const completed = { ...base, status: 'completed', stop_reason: 'completed', completed_at: '2026-12-01T10:00:04.000Z', latency_ms: 4000 };
const stats = { iterations: 0, tools: 0, latency: '—', tokens: '—' };
const header = () => screen.getByRole('region', { name: 'Why the run stopped' });
const msg = (over: Partial<Message>): Message =>
  ({ id: 1, role: 'assistant', content: 'hi', timestamp: '10:00', ...over }) as Message;

beforeEach(() => {
  api.listRuns.mockResolvedValue([running]);
  api.getRun.mockResolvedValue(running);
  api.getRunEventsPaged.mockResolvedValue({ items: [], complete: true });
});
afterEach(() => {
  cleanup();
  Object.values(api).forEach((m) => m.mockReset());
});

describe('Inspector: the Run tab follows the streamed run', () => {
  it('re-reads the persisted run when the stream finishes, so it stops saying Running', async () => {
    const view = render(Inspector, {
      props: { stats, conversationId: 'c1', message: msg({ status: 'streaming' }), active: 'run' },
    });
    await waitFor(() => expect(header().getAttribute('data-tone')).toBe('running'));

    api.listRuns.mockResolvedValue([completed]);
    api.getRun.mockResolvedValue(completed);
    await view.rerender({
      stats, conversationId: 'c1', active: 'run',
      message: msg({ status: 'completed', run_id: 'r1' }),
    });

    await waitFor(() => expect(header().getAttribute('data-tone')).toBe('ok'));
    expect(header().textContent).toContain('The run finished normally.');
  });

  it('does not re-read on every streamed token, only when the run finishes', async () => {
    render(InspectorHarness);
    await waitFor(() => expect(header().getAttribute('data-tone')).toBe('running'));
    await new Promise((r) => setTimeout(r, 40));
    const calls = api.getRun.mock.calls.length;

    // the real chat page appends to the message on every streamed token
    for (let i = 0; i < 6; i += 1) await fireEvent.click(screen.getByRole('button', { name: 'token' }));
    await new Promise((r) => setTimeout(r, 60));
    expect(api.getRun.mock.calls.length).toBe(calls);

    api.listRuns.mockResolvedValue([completed]);
    api.getRun.mockResolvedValue(completed);
    await fireEvent.click(screen.getByRole('button', { name: 'finish' }));
    await waitFor(() => expect(header().getAttribute('data-tone')).toBe('ok'));
    expect(api.getRun.mock.calls.length).toBeGreaterThan(calls); // it did read again, exactly when the run ended
  });

  it('also re-reads when the stream fails', async () => {
    const view = render(Inspector, {
      props: { stats, conversationId: 'c1', message: msg({ status: 'streaming' }), active: 'run' },
    });
    await waitFor(() => expect(header().getAttribute('data-tone')).toBe('running'));
    const failed = { ...base, status: 'failed', stop_reason: 'provider_error', completed_at: '2026-12-01T10:00:02.000Z', latency_ms: 2000 };
    api.listRuns.mockResolvedValue([failed]);
    api.getRun.mockResolvedValue(failed);
    await view.rerender({ stats, conversationId: 'c1', active: 'run', message: msg({ status: 'failed' }) });
    await waitFor(() => expect(header().getAttribute('data-tone')).toBe('problem'));
  });
});
