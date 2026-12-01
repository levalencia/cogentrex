import { authenticatedFetch } from '$lib/auth';

export type SettingView = {
  value: number;
  source: 'default' | 'database';
  default: number;
  bounds: { min: number; max: number };
  updated_by: string | null;
  updated_at: string | null;
};

export type RuntimeSettings = {
  // The original flat shape for the token cap is kept for compatibility.
  max_output_tokens: number;
  source: 'default' | 'database';
  default: number;
  bounds: { min: number; max: number };
  updated_by: string | null;
  updated_at: string | null;
  max_response_chars: SettingView;
};

export type RuntimeSettingsPatch = {
  max_output_tokens?: number;
  max_response_chars?: number;
};

/** Used only until the server answers; the server's own bounds always win afterwards. */
export const OUTPUT_LIMIT_BOUNDS_FALLBACK = { min: 256, max: 128000 } as const;
export const RESPONSE_LIMIT_BOUNDS_FALLBACK = { min: 1000, max: 2000000 } as const;

const URL = '/api/admin/runtime-settings';

async function failure(response: Response, what: string): Promise<Error> {
  if (response.status === 403) return new Error('Administrator access required');
  if (response.status === 422) {
    try {
      const body = await response.json();
      const first = Array.isArray(body?.detail) ? body.detail[0]?.msg : undefined;
      if (typeof first === 'string' && first) return new Error(first);
    } catch {
      /* fall through to the generic message */
    }
    return new Error('Value rejected by the server');
  }
  return new Error(`${what} unavailable (${response.status})`);
}

export async function getRuntimeSettings(): Promise<RuntimeSettings> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 5_000);
  try {
    const response = await authenticatedFetch(URL, { signal: controller.signal });
    if (!response.ok) throw await failure(response, 'Runtime settings');
    return (await response.json()) as RuntimeSettings;
  } catch (cause) {
    if (controller.signal.aborted) throw new Error('Runtime settings timed out');
    throw cause;
  } finally {
    clearTimeout(timeout);
  }
}

export async function updateRuntimeSettings(patch: RuntimeSettingsPatch): Promise<RuntimeSettings> {
  // Only fields that are actually set are sent; the server treats an absent field as "leave alone".
  const body: Record<string, number> = {};
  if (patch.max_output_tokens !== undefined) body.max_output_tokens = patch.max_output_tokens;
  if (patch.max_response_chars !== undefined) body.max_response_chars = patch.max_response_chars;
  if (Object.keys(body).length === 0) throw new Error('Nothing to save');
  const response = await authenticatedFetch(URL, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw await failure(response, 'Runtime settings update');
  return (await response.json()) as RuntimeSettings;
}

export type ParsedLimit = { ok: true; value: number } | { ok: false; message: string };

/** Local check that mirrors the server rule so a bad value never leaves the browser. */
export function parseOutputLimit(raw: string, bounds: { min: number; max: number }): ParsedLimit {
  const text = raw.trim();
  if (text === '') return { ok: false, message: 'Enter a number of tokens.' };
  if (!/^[0-9]+$/.test(text)) {
    return { ok: false, message: 'Use whole numbers only, for example 8000.' };
  }
  const value = Number(text);
  if (value < bounds.min || value > bounds.max) {
    return { ok: false, message: `Must be between ${bounds.min} and ${bounds.max} tokens.` };
  }
  return { ok: true, value };
}
