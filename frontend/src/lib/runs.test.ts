import { beforeEach, describe, expect, it, vi } from 'vitest';
vi.mock('$lib/auth', () => ({ authenticatedFetch: vi.fn() }));
import { authenticatedFetch } from '$lib/auth';
import {
  RunApiError,
  compareRuns,
  createRunExport,
  createShareGrant,
  getRunContext,
  getRunEvents,
  getRunEventsPaged,
  MAX_EVENT_PAGES,
  listRunExports,
  listRuns,
  listShareGrants,
  rootRunId,
  revokeShareGrant,
} from './runs';

const fetchMock = vi.mocked(authenticatedFetch);
beforeEach(() => fetchMock.mockReset());

describe('persisted run client', () => {
  it('resolves child runs to their root parent for conversation replay', () => {
    const root = { run_id: 'parent-1', parent_run_id: null };
    const child = { run_id: 'child-1', parent_run_id: 'parent-1' };

    expect(rootRunId(root as Parameters<typeof rootRunId>[0])).toBe('parent-1');
    expect(rootRunId(child as Parameters<typeof rootRunId>[0])).toBe('parent-1');
  });

  it('encodes filters and normalizes events into sequence order', async () => {
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ items: [] }), { status: 200 }));
    await listRuns({ conversationId: 'conversation/a', projectId: 'p', offset: 2 });
    expect(fetchMock.mock.calls[0][0]).toContain('conversation_id=conversation%2Fa');
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ items: [
      { sequence: 2, event_at: '', kind: 'run_stopped', iteration: 1, payload: {} },
      { sequence: 1, event_at: '', kind: 'run_started', iteration: 0, payload: {} },
    ] }), { status: 200 }));
    expect((await getRunEvents('run/1')).map(e => e.sequence)).toEqual([1, 2]);
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ run_id: 'run/1' }), { status: 200 }));
    await getRunContext('run/1');
    expect(fetchMock.mock.calls[2][0]).toBe('/api/runs/run%2F1/context');
  });

  it('uses typed owner-scoped export and grant endpoints', async () => {
    fetchMock.mockImplementation(async (url, init) => {
      if (init?.method === 'DELETE') return new Response(null, { status: 204 });
      if (init?.method === 'POST' && String(url).endsWith('/exports')) {
        return new Response(JSON.stringify({ export_id: 'export-1', run_id: 'run/1' }), { status: 201 });
      }
      if (init?.method === 'POST') {
        return new Response(JSON.stringify({ grant_id: 'grant-1', token: 'one-time-token' }), { status: 201 });
      }
      return new Response(JSON.stringify({ items: [] }), { status: 200 });
    });

    await createRunExport('run/1');
    await listRunExports('run/1');
    await createShareGrant('run/1', 'export/1', 'recipient', 'audit', 3600);
    await listShareGrants('run/1', 'export/1');
    await revokeShareGrant('grant/1');

    expect(fetchMock.mock.calls[0][0]).toBe('/api/runs/run%2F1/exports');
    expect(fetchMock.mock.calls[2][0]).toBe('/api/runs/run%2F1/exports/export%2F1/shares');
    expect(JSON.parse(String(fetchMock.mock.calls[2][1]?.body))).toEqual({
      recipient_user_id: 'recipient', purpose: 'audit', expires_in_seconds: 3600,
    });
    expect(fetchMock.mock.calls[4]).toEqual([
      '/api/shares/grant%2F1', { method: 'DELETE' },
    ]);
  });

  it('uses explicit errors for auth/not-found and calls compare endpoint', async () => {
    fetchMock.mockResolvedValueOnce(new Response('', { status: 401 }));
    await expect(listRuns()).rejects.toEqual(expect.objectContaining<Partial<RunApiError>>({ status: 401, message: 'Sign in required' }));
    fetchMock.mockResolvedValueOnce(new Response(JSON.stringify({ a: {}, b: {} }), { status: 200 }));
    await compareRuns('a one', 'b/two');
    expect(fetchMock.mock.calls[1][0]).toBe('/api/runs/compare?a=a+one&b=b%2Ftwo');
  });
});

describe('paged run events', () => {
  const page = (from: number, count: number) =>
    Array.from({ length: count }, (_, i) => ({
      sequence: from + i,
      event_at: '',
      kind: 'tool_progress',
      iteration: 1,
      payload: {},
    }));
  const respond = (items: unknown[]) => new Response(JSON.stringify({ items }), { status: 200 });

  it('makes one request when the run fits in one page', async () => {
    fetchMock.mockResolvedValueOnce(respond(page(1, 120)));
    const result = await getRunEventsPaged('r1');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(result.items).toHaveLength(120);
    expect(result.complete).toBe(true);
  });

  it('follows after_sequence until a short page', async () => {
    fetchMock
      .mockResolvedValueOnce(respond(page(1, 200)))
      .mockResolvedValueOnce(respond(page(201, 200)))
      .mockResolvedValueOnce(respond(page(401, 37)));
    const result = await getRunEvents('r1');
    expect(result).toHaveLength(437);
    expect(result.map((e) => e.sequence)).toEqual(Array.from({ length: 437 }, (_, i) => i + 1));
    const urls = fetchMock.mock.calls.map((c) => String(c[0]));
    expect(urls[0]).toContain('limit=200');
    expect(urls[0]).not.toContain('after_sequence');
    expect(urls[1]).toContain('after_sequence=200');
    expect(urls[2]).toContain('after_sequence=400');
  });

  it('asks again after an exactly full last page and stops on the empty one', async () => {
    fetchMock
      .mockResolvedValueOnce(respond(page(1, 200)))
      .mockResolvedValueOnce(respond([]));
    const result = await getRunEventsPaged('r1');
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(result.items).toHaveLength(200);
    expect(result.complete).toBe(true);
  });

  it('uses the highest sequence seen, not the last array position', async () => {
    const shuffled = page(1, 200).reverse();
    fetchMock.mockResolvedValueOnce(respond(shuffled)).mockResolvedValueOnce(respond([]));
    await getRunEventsPaged('r1');
    expect(String(fetchMock.mock.calls[1][0])).toContain('after_sequence=200');
  });

  it('stops at the page cap and reports the run as incomplete', async () => {
    fetchMock.mockImplementation(async (url) => {
      const after = Number(new URL(String(url), 'http://x').searchParams.get('after_sequence') ?? 0);
      return respond(page(after + 1, 200));
    });
    const result = await getRunEventsPaged('r1');
    expect(fetchMock).toHaveBeenCalledTimes(MAX_EVENT_PAGES);
    expect(result.items).toHaveLength(MAX_EVENT_PAGES * 200);
    expect(result.complete).toBe(false);
  });

  it('refuses to loop if the server repeats a page', async () => {
    fetchMock.mockImplementation(async () => respond(page(1, 200)));
    const result = await getRunEventsPaged('r1');
    expect(fetchMock.mock.calls.length).toBeLessThanOrEqual(2);
    expect(result.items).toHaveLength(200);
    expect(result.complete).toBe(false);
  });

  it('does not return duplicate sequences', async () => {
    fetchMock
      .mockResolvedValueOnce(respond(page(1, 200)))
      .mockResolvedValueOnce(respond(page(190, 30)));
    const result = await getRunEventsPaged('r1');
    const seqs = result.items.map((e) => e.sequence);
    expect(new Set(seqs).size).toBe(seqs.length);
  });

  it('propagates an error from a later page instead of returning a silent partial run', async () => {
    fetchMock
      .mockResolvedValueOnce(respond(page(1, 200)))
      .mockResolvedValueOnce(new Response('nope', { status: 500 }));
    await expect(getRunEventsPaged('r1')).rejects.toThrow();
  });
});
