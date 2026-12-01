import { beforeEach, describe, expect, it, vi } from 'vitest';
vi.mock('$lib/auth', () => ({ authenticatedFetch: vi.fn() }));
import { authenticatedFetch } from '$lib/auth';
import {
  OUTPUT_LIMIT_BOUNDS_FALLBACK,
  RESPONSE_LIMIT_BOUNDS_FALLBACK,
  getRuntimeSettings,
  parseOutputLimit,
  updateRuntimeSettings,
} from './runtime-settings';

const fetchMock = vi.mocked(authenticatedFetch);

const view = {
  max_output_tokens: 4096,
  source: 'default',
  default: 4096,
  bounds: { min: 256, max: 128000 },
  updated_by: null,
  updated_at: null,
  max_response_chars: {
    value: 10000,
    source: 'default',
    default: 10000,
    bounds: { min: 1000, max: 2000000 },
    updated_by: null,
    updated_at: null,
  },
};

beforeEach(() => fetchMock.mockReset());

describe('runtime settings client', () => {
  it('loads the current setting with a bounded signal', async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify(view), { status: 200 }));
    await expect(getRuntimeSettings()).resolves.toEqual(view);
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/admin/runtime-settings',
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );
  });

  it('turns a non-admin response into a clear, stable message', async () => {
    fetchMock.mockResolvedValue(new Response('{}', { status: 403 }));
    await expect(getRuntimeSettings()).rejects.toThrow('Administrator access required');
  });

  it('turns other failures into a status error', async () => {
    fetchMock.mockResolvedValue(new Response('{}', { status: 503 }));
    await expect(getRuntimeSettings()).rejects.toThrow('Runtime settings unavailable (503)');
  });

  it('PUTs only the fields it is given, as JSON', async () => {
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify({ ...view, max_output_tokens: 8000, source: 'database' }), {
        status: 200,
      }),
    );
    const saved = await updateRuntimeSettings({ max_output_tokens: 8000 });
    expect(saved.max_output_tokens).toBe(8000);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/admin/runtime-settings');
    expect(init?.method).toBe('PUT');
    expect(new Headers(init?.headers).get('Content-Type')).toBe('application/json');
    expect(JSON.parse(String(init?.body))).toEqual({ max_output_tokens: 8000 });
  });

  it('can send the response cap alone, or both together', async () => {
    // A Response body can be read once, so each call gets a fresh one.
    fetchMock.mockImplementation(async () => new Response(JSON.stringify(view), { status: 200 }));
    await updateRuntimeSettings({ max_response_chars: 80000 });
    await updateRuntimeSettings({ max_output_tokens: 9000, max_response_chars: 90000 });
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
      max_response_chars: 80000,
    });
    expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({
      max_output_tokens: 9000,
      max_response_chars: 90000,
    });
  });

  it('refuses to send an empty update', async () => {
    await expect(updateRuntimeSettings({})).rejects.toThrow('Nothing to save');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('never sends an undefined field', async () => {
    fetchMock.mockResolvedValue(new Response(JSON.stringify(view), { status: 200 }));
    await updateRuntimeSettings({ max_output_tokens: 5000, max_response_chars: undefined });
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
      max_output_tokens: 5000,
    });
  });

  it('surfaces the server validation message on 422', async () => {
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify({ detail: [{ msg: 'Input should be >= 256' }] }), { status: 422 }),
    );
    await expect(updateRuntimeSettings({ max_output_tokens: 100 })).rejects.toThrow(
      'Input should be >= 256',
    );
  });

  it('falls back to a generic message when 422 has no readable detail', async () => {
    fetchMock.mockResolvedValue(new Response('not json', { status: 422 }));
    await expect(updateRuntimeSettings({ max_output_tokens: 100 })).rejects.toThrow(
      'Value rejected by the server',
    );
  });
});

describe('parseOutputLimit', () => {
  const bounds = { min: 256, max: 128000 };

  it('accepts whole numbers inside the bounds, including both ends', () => {
    expect(parseOutputLimit('4096', bounds)).toEqual({ ok: true, value: 4096 });
    expect(parseOutputLimit('256', bounds)).toEqual({ ok: true, value: 256 });
    expect(parseOutputLimit('128000', bounds)).toEqual({ ok: true, value: 128000 });
    expect(parseOutputLimit('32001', bounds)).toEqual({ ok: true, value: 32001 });
    expect(parseOutputLimit('  8000  ', bounds)).toEqual({ ok: true, value: 8000 });
  });

  it.each(['', '   ', 'abc', '12.5', '1e3', '-5', '0', '255', '128001', '99999999'])(
    'rejects %j with a message',
    (raw) => {
      const result = parseOutputLimit(raw, bounds);
      expect(result.ok).toBe(false);
      if (!result.ok) expect(result.message.length).toBeGreaterThan(0);
    },
  );

  it('names the bounds in the out-of-range message', () => {
    const result = parseOutputLimit('100', bounds);
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.message).toContain('256');
    if (!result.ok) expect(result.message).toContain('128000');
  });

  it('exposes safe fallback bounds that match the backend', () => {
    expect(OUTPUT_LIMIT_BOUNDS_FALLBACK).toEqual({ min: 256, max: 128000 });
  });
});

describe('response-cap fallback bounds', () => {
  it('match the backend constants', () => {
    expect(RESPONSE_LIMIT_BOUNDS_FALLBACK).toEqual({ min: 1000, max: 2000000 });
  });

  it('parseOutputLimit validates against whatever bounds it is given', () => {
    const bounds = { min: 1000, max: 2000000 };
    expect(parseOutputLimit('10000', bounds)).toEqual({ ok: true, value: 10000 });
    expect(parseOutputLimit('999', bounds).ok).toBe(false);
    expect(parseOutputLimit('2000001', bounds).ok).toBe(false);
  });
});
