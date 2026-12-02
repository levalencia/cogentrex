import { cleanup, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ getRunSkillSelection: vi.fn() }));
vi.mock('$lib/skills', async (importOriginal) => {
  const real = await importOriginal<typeof import('$lib/skills')>();
  return { ...real, ...api };
});
import RunSkillSelection from './RunSkillSelection.svelte';

const selection = (over: Record<string, unknown> = {}) => ({
  run_id: 'r1',
  project_id: 'default',
  enabled_skills: 2,
  snapshot_available: true,
  selected: [],
  rejected: [],
  summary: '',
  ...over,
});

beforeEach(() => api.getRunSkillSelection.mockReset());
afterEach(cleanup);

const mount = (runId = 'r1') => render(RunSkillSelection, { props: { runId } });

describe('RunSkillSelection', () => {
  it('shows the summary sentence so an empty result is explained', async () => {
    api.getRunSkillSelection.mockResolvedValue(
      selection({ enabled_skills: 0, summary: "No skills are enabled for project 'default', so none were considered." }),
    );
    mount();

    expect(await screen.findByText(/No skills are enabled for project 'default'/)).toBeTruthy();
  });

  it('lists each selected skill with how it was chosen and why', async () => {
    api.getRunSkillSelection.mockResolvedValue(
      selection({
        summary: '2 of 3 enabled skills used in project default.',
        selected: [
          { name: 'cogentrex.code-review', revision_id: 'a', reason: 'trigger:code review,metadata_overlap:2', how: 'matched' },
          { name: 'cogentrex.documentation', revision_id: 'b', reason: 'project_pin', how: 'pinned' },
        ],
      }),
    );
    mount();

    const review = (await screen.findByText('cogentrex.code-review')).closest('li') as HTMLElement;
    expect(review.textContent).toMatch(/matched/i);
    expect(review.textContent).toContain('trigger:code review');
    const docs = screen.getByText('cogentrex.documentation').closest('li') as HTMLElement;
    expect(docs.textContent).toMatch(/pinned/i);
  });

  it('labels a skill the user picked as chosen by the user', async () => {
    api.getRunSkillSelection.mockResolvedValue(
      selection({
        selected: [{ name: 'cogentrex.code-review', revision_id: 'a', reason: 'user_selected', how: 'chosen' }],
      }),
    );
    mount();

    const row = (await screen.findByText('cogentrex.code-review')).closest('li') as HTMLElement;
    expect(row.textContent).toMatch(/you chose/i);
  });

  it('explains vector reasons in plain words', async () => {
    api.getRunSkillSelection.mockResolvedValue(
      selection({
        selected: [{ name: 'cogentrex.performance-analysis', revision_id: 'a', reason: 'vector:0.81', how: 'matched' }],
      }),
    );
    mount();

    const row = (await screen.findByText('cogentrex.performance-analysis')).closest('li') as HTMLElement;
    expect(row.textContent).toMatch(/81% similar/);
  });

  it('lists the skills that were considered but not used', async () => {
    api.getRunSkillSelection.mockResolvedValue(
      selection({ rejected: [{ name: 'cogentrex.deploy-safety' }, { name: 'cogentrex.api-design' }] }),
    );
    mount();

    expect(await screen.findByText('cogentrex.deploy-safety')).toBeTruthy();
    expect(screen.getByText(/Considered, not used/i)).toBeTruthy();
  });

  it('shows nothing extra when there is nothing to show', async () => {
    api.getRunSkillSelection.mockResolvedValue(selection({ summary: 'x', selected: [], rejected: [] }));
    mount();

    await screen.findByText('x');
    expect(screen.queryByText(/Considered, not used/i)).toBeNull();
  });

  it('says plainly when selection was not recorded for an old run', async () => {
    api.getRunSkillSelection.mockResolvedValue(
      selection({ snapshot_available: false, summary: 'Skill selection was not recorded for this run (0 skills enabled).' }),
    );
    mount();

    expect(await screen.findByText(/not recorded for this run/)).toBeTruthy();
  });

  it('stays quiet when the run does not exist', async () => {
    api.getRunSkillSelection.mockResolvedValue(null);
    const { container } = mount();

    await waitFor(() => expect(container.textContent).not.toContain('Loading skills'));
    expect(container.textContent?.trim()).toBe('');
  });

  it('shows a short message and not a crash when loading fails', async () => {
    api.getRunSkillSelection.mockRejectedValueOnce(new Error('Skills request failed (http_500)'));
    mount();

    expect((await screen.findByRole('status')).textContent).toMatch(/could not load/i);
  });

  it('shows a loading state first', async () => {
    let resolve: (v: unknown) => void = () => {};
    api.getRunSkillSelection.mockReturnValue(new Promise((r) => (resolve = r)));
    mount();

    expect(await screen.findByText(/Loading skills/i)).toBeTruthy();
    resolve(null);
  });

  it('reloads when the run changes and ignores a slow earlier answer', async () => {
    let slow: (v: unknown) => void = () => {};
    api.getRunSkillSelection
      .mockReturnValueOnce(new Promise((r) => (slow = r)))
      .mockResolvedValueOnce(selection({ run_id: 'r2', summary: 'second run summary' }));
    const view = mount('r1');

    await view.rerender({ runId: 'r2' });
    await screen.findByText('second run summary');
    slow(selection({ run_id: 'r1', summary: 'stale first run summary' }));
    await new Promise((r) => setTimeout(r, 20));

    expect(screen.queryByText('stale first run summary')).toBeNull();
    expect(screen.getByText('second run summary')).toBeTruthy();
  });

  it('does nothing without a run id', () => {
    mount('');

    expect(api.getRunSkillSelection).not.toHaveBeenCalled();
  });

  it('is a labelled region', async () => {
    api.getRunSkillSelection.mockResolvedValue(selection({ summary: 's' }));
    mount();

    expect(await screen.findByRole('region', { name: 'Skills used' })).toBeTruthy();
  });
});

describe('RunSkillSelection: malformed answers never crash the Run tab', () => {
  it.each([
    ['no lists at all', { run_id: 'r1', summary: 'only a summary' }],
    ['selected is null', { run_id: 'r1', summary: 's', selected: null, rejected: [] }],
    ['rejected is a string', { run_id: 'r1', summary: 's', selected: [], rejected: 'nope' }],
    ['an empty object', {}],
  ])('renders without throwing when the answer has %s', async (_label, body) => {
    api.getRunSkillSelection.mockResolvedValue(body as never);
    const errors: unknown[] = [];
    const onError = (event: ErrorEvent) => errors.push(event.error);
    window.addEventListener('error', onError);

    mount();
    await new Promise((r) => setTimeout(r, 30));

    window.removeEventListener('error', onError);
    expect(errors).toEqual([]);
  });

  it('shows the summary when there is one, even if the lists are missing', async () => {
    api.getRunSkillSelection.mockResolvedValue({ run_id: 'r1', summary: 'only a summary' } as never);
    mount();

    expect(await screen.findByText('only a summary')).toBeTruthy();
  });
});
