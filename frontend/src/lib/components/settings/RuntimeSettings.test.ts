import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({
  getRuntimeSettings: vi.fn(),
  updateRuntimeSettings: vi.fn(),
}));
vi.mock('$lib/runtime-settings', async (importOriginal) => {
  const real = await importOriginal<typeof import('$lib/runtime-settings')>();
  return { ...real, ...api };
});
import RuntimeSettings from './RuntimeSettings.svelte';

const chars = {
  value: 10000,
  source: 'default',
  default: 10000,
  bounds: { min: 1000, max: 2000000 },
  updated_by: null,
  updated_at: null,
};
const fromDefault = {
  max_output_tokens: 4096,
  source: 'default',
  default: 4096,
  bounds: { min: 256, max: 128000 },
  updated_by: null,
  updated_at: null,
  max_response_chars: chars,
};
const tokensSaved = {
  ...fromDefault,
  max_output_tokens: 8000,
  source: 'database',
  updated_by: 'levm38',
  updated_at: '2026-12-01T14:00:00+00:00',
};
const charsSaved = {
  ...fromDefault,
  max_response_chars: {
    ...chars,
    value: 80000,
    source: 'database',
    updated_by: 'levm38',
    updated_at: '2026-12-01T15:00:00+00:00',
  },
};

const TOKENS = 'Max output tokens per reply';
const CHARS = 'Max answer length (characters)';

afterEach(() => {
  cleanup();
  api.getRuntimeSettings.mockReset();
  api.updateRuntimeSettings.mockReset();
});

const field = (name: string) => screen.getByLabelText(name) as HTMLInputElement;
const saveFor = (name: string) =>
  screen.getByRole('button', { name: `Save ${name}` }) as HTMLButtonElement;

describe('RuntimeSettings: two independent limits', () => {
  it('shows both limits with their sources and ranges', async () => {
    api.getRuntimeSettings.mockResolvedValue(fromDefault);
    render(RuntimeSettings);
    await screen.findByLabelText(TOKENS);
    expect(field(TOKENS).value).toBe('4096');
    expect(field(CHARS).value).toBe('10000');
    expect(screen.getAllByText('Default').length).toBe(2);
    expect(screen.getByText(/256 to 128,000/)).toBeTruthy();
    expect(screen.getByText(/1,000 to 2,000,000/)).toBeTruthy();
  });

  it('marks only the limit that comes from the database as Saved', async () => {
    api.getRuntimeSettings.mockResolvedValue(charsSaved);
    render(RuntimeSettings);
    await screen.findByLabelText(CHARS);
    expect(field(CHARS).value).toBe('80000');
    expect(screen.getAllByText('Saved').length).toBe(1);
    expect(screen.getAllByText('Default').length).toBe(1);
    expect(screen.getByText(/levm38/)).toBeTruthy();
  });

  it('each Save button is disabled until ITS field changes', async () => {
    api.getRuntimeSettings.mockResolvedValue(fromDefault);
    render(RuntimeSettings);
    await screen.findByLabelText(TOKENS);
    expect(saveFor('output limit').disabled).toBe(true);
    expect(saveFor('answer length').disabled).toBe(true);

    await fireEvent.input(field(CHARS), { target: { value: '80000' } });

    expect(saveFor('answer length').disabled).toBe(false);
    expect(saveFor('output limit').disabled).toBe(true);
  });

  it('saving the answer length sends ONLY that field', async () => {
    api.getRuntimeSettings.mockResolvedValue(fromDefault);
    api.updateRuntimeSettings.mockResolvedValue(charsSaved);
    render(RuntimeSettings);
    await screen.findByLabelText(CHARS);
    await fireEvent.input(field(CHARS), { target: { value: '80000' } });
    await fireEvent.click(saveFor('answer length'));

    await waitFor(() =>
      expect(api.updateRuntimeSettings).toHaveBeenCalledWith({ max_response_chars: 80000 }),
    );
    await screen.findByText(/Saved\. Applies to the next chat request/);
  });

  it('saving the token limit sends ONLY that field', async () => {
    api.getRuntimeSettings.mockResolvedValue(fromDefault);
    api.updateRuntimeSettings.mockResolvedValue(tokensSaved);
    render(RuntimeSettings);
    await screen.findByLabelText(TOKENS);
    await fireEvent.input(field(TOKENS), { target: { value: '8000' } });
    await fireEvent.click(saveFor('output limit'));

    await waitFor(() =>
      expect(api.updateRuntimeSettings).toHaveBeenCalledWith({ max_output_tokens: 8000 }),
    );
  });

  it('an unsaved edit in one field survives saving the other', async () => {
    api.getRuntimeSettings.mockResolvedValue(fromDefault);
    api.updateRuntimeSettings.mockResolvedValue(tokensSaved);
    render(RuntimeSettings);
    await screen.findByLabelText(TOKENS);
    await fireEvent.input(field(CHARS), { target: { value: '55555' } });
    await fireEvent.input(field(TOKENS), { target: { value: '8000' } });
    await fireEvent.click(saveFor('output limit'));
    await waitFor(() => expect(api.updateRuntimeSettings).toHaveBeenCalledTimes(1));
    await screen.findByText(/Saved\./);

    expect(field(CHARS).value).toBe('55555');
    expect(saveFor('answer length').disabled).toBe(false);
  });

  it('blocks an out-of-range answer length locally without calling the server', async () => {
    api.getRuntimeSettings.mockResolvedValue(fromDefault);
    render(RuntimeSettings);
    await screen.findByLabelText(CHARS);
    await fireEvent.input(field(CHARS), { target: { value: '500' } });

    expect(saveFor('answer length').disabled).toBe(true);
    const alert = screen.getByRole('alert');
    expect(alert.textContent).toContain('1000');
    expect(api.updateRuntimeSettings).not.toHaveBeenCalled();
  });

  it('a validation error in one field does not disable the other', async () => {
    api.getRuntimeSettings.mockResolvedValue(fromDefault);
    render(RuntimeSettings);
    await screen.findByLabelText(TOKENS);
    await fireEvent.input(field(CHARS), { target: { value: '5' } });
    await fireEvent.input(field(TOKENS), { target: { value: '8000' } });

    expect(saveFor('output limit').disabled).toBe(false);
    expect(saveFor('answer length').disabled).toBe(true);
  });

  it('shows a server error against the field that was saved and keeps the typed value', async () => {
    api.getRuntimeSettings.mockResolvedValue(fromDefault);
    api.updateRuntimeSettings.mockRejectedValue(new Error('Input should be >= 1000'));
    render(RuntimeSettings);
    await screen.findByLabelText(CHARS);
    await fireEvent.input(field(CHARS), { target: { value: '80000' } });
    await fireEvent.click(saveFor('answer length'));

    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('Input should be >= 1000');
    expect(field(CHARS).value).toBe('80000');
  });

  it('"Use default" resets each field independently', async () => {
    api.getRuntimeSettings.mockResolvedValue({ ...tokensSaved, max_response_chars: charsSaved.max_response_chars });
    render(RuntimeSettings);
    await screen.findByLabelText(CHARS);

    await fireEvent.click(screen.getByRole('button', { name: 'Use default (10000)' }));

    expect(field(CHARS).value).toBe('10000');
    expect(field(TOKENS).value).toBe('8000');
  });

  it('shows a clear message to non-admins and offers no form', async () => {
    api.getRuntimeSettings.mockRejectedValue(new Error('Administrator access required'));
    render(RuntimeSettings);
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('Administrator access required');
    expect(screen.queryByLabelText(TOKENS)).toBeNull();
    expect(screen.queryByLabelText(CHARS)).toBeNull();
  });

  it('explains what each limit does, in its own words', async () => {
    api.getRuntimeSettings.mockResolvedValue(fromDefault);
    render(RuntimeSettings);
    await screen.findByLabelText(TOKENS);

    const tokenNote = screen.getByTestId('runtime-settings-note').textContent ?? '';
    expect(tokenNote).toContain('continue');
    expect(tokenNote.toLowerCase()).toContain('billed');

    const charsNote = screen.getByTestId('response-limit-note').textContent ?? '';
    expect(charsNote.toLowerCase()).toContain('cut');
    expect(charsNote.toLowerCase()).toContain('artifact');
  });

  it('the two notes are distinct so neither limit is mistaken for the other', async () => {
    api.getRuntimeSettings.mockResolvedValue(fromDefault);
    render(RuntimeSettings);
    await screen.findByLabelText(TOKENS);
    const section = screen.getByRole('region', { name: 'Runtime limits' });

    expect(within(section).getByText(/per reply/i)).toBeTruthy();
    expect(within(section).getByText(/Max answer length/i)).toBeTruthy();
  });
});
