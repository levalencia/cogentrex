import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ searchProjectSkills: vi.fn() }));
vi.mock('$lib/skills', async (importOriginal) => {
  const real = await importOriginal<typeof import('$lib/skills')>();
  return { ...real, ...api };
});
import SkillPicker from './SkillPicker.svelte';

const item = (name: string, over: Record<string, unknown> = {}) => ({
  capability_id: `cogentrex.${name}`,
  revision_id: `rev-${name}`,
  package_id: `pkg-${name}`,
  name,
  description: `${name} description`,
  score: 120,
  reason: 'trigger:code review',
  similarity: null,
  pinned: false,
  enabled: true,
  ...over,
});

const results = (items = [item('code-review'), item('performance-analysis', { reason: 'vector:0.81', similarity: 0.81 })]) => ({
  items,
  degraded: false,
});

const props = (over: Record<string, unknown> = {}) => ({
  projectId: 'default',
  selected: [] as string[],
  onApply: vi.fn(),
  onClose: vi.fn(),
  ...over,
});

beforeEach(() => {
  // reset FIRST so call counts and queued one-time values never leak from a previous test
  api.searchProjectSkills.mockReset();
  api.searchProjectSkills.mockResolvedValue(results());
});
afterEach(cleanup);

const box = () => screen.getByRole('searchbox', { name: 'Search skills' }) as HTMLInputElement;
const search = async (text: string) => {
  await fireEvent.input(box(), { target: { value: text } });
  await fireEvent.keyDown(box(), { key: 'Enter' });
};

describe('SkillPicker: searching', () => {
  it('is a labelled dialog and focuses the search box', () => {
    render(SkillPicker, { props: props() });

    const dialog = screen.getByRole('dialog', { name: 'Choose skills for this message' });
    expect(dialog.getAttribute('aria-modal')).toBe('true');
    expect(document.activeElement).toBe(box());
  });

  it('searches the active project when Enter is pressed', async () => {
    render(SkillPicker, { props: props({ projectId: 'alpha' }) });

    await search('code review');

    await waitFor(() => expect(api.searchProjectSkills).toHaveBeenCalledWith('alpha', 'code review', expect.any(Number)));
    await screen.findByText('code-review');
  });

  it('also has a Search button', async () => {
    render(SkillPicker, { props: props() });
    await fireEvent.input(box(), { target: { value: 'slow' } });

    await fireEvent.click(screen.getByRole('button', { name: 'Search' }));

    await waitFor(() => expect(api.searchProjectSkills).toHaveBeenCalledTimes(1));
  });

  it('does not search on every keystroke', async () => {
    render(SkillPicker, { props: props() });

    for (const typed of ['s', 'sl', 'slo', 'slow']) await fireEvent.input(box(), { target: { value: typed } });

    expect(api.searchProjectSkills).not.toHaveBeenCalled();
  });

  it('keeps Search disabled for a blank query and never calls the server', async () => {
    render(SkillPicker, { props: props() });
    await fireEvent.input(box(), { target: { value: '   ' } });
    await fireEvent.keyDown(box(), { key: 'Enter' });

    expect((screen.getByRole('button', { name: 'Search' }) as HTMLButtonElement).disabled).toBe(true);
    expect(api.searchProjectSkills).not.toHaveBeenCalled();
  });

  it('shows each result with its description and why it matched', async () => {
    render(SkillPicker, { props: props() });
    await search('review');

    const row = (await screen.findByText('code-review')).closest('li') as HTMLElement;
    expect(row.textContent).toContain('code-review description');
    expect(row.textContent).toContain('matched “code review”');
    expect(row.textContent).not.toContain('trigger:');
  });

  it('shows the similarity of a vector match as a percentage', async () => {
    render(SkillPicker, { props: props() });
    await search('sluggish');

    const row = (await screen.findByText('performance-analysis')).closest('li') as HTMLElement;
    expect(row.textContent).toMatch(/81% similar/);
    expect(row.textContent).not.toContain('vector:');
  });

  it('shows a pin and a user choice in plain words', async () => {
    api.searchProjectSkills.mockResolvedValue(
      results([item('code-review', { reason: 'project_pin', pinned: true }), item('deploy-safety', { reason: 'user_selected' })]),
    );
    render(SkillPicker, { props: props() });
    await search('x');

    const pinned = (await screen.findByText('code-review')).closest('li') as HTMLElement;
    expect(pinned.textContent).toContain('pinned for this project');
    expect((screen.getByText('deploy-safety').closest('li') as HTMLElement).textContent).toContain('chosen by you');
  });

  it('falls back to a plain phrase when the only reason is a weak word match', async () => {
    api.searchProjectSkills.mockResolvedValue(results([item('documentation', { reason: 'metadata_overlap:1' })]));
    render(SkillPicker, { props: props() });
    await search('x');

    expect(((await screen.findByText('documentation')).closest('li') as HTMLElement).textContent).toContain('related by words');
  });

  it('labels a pinned skill', async () => {
    api.searchProjectSkills.mockResolvedValue(results([item('code-review', { pinned: true })]));
    render(SkillPicker, { props: props() });
    await search('review');

    expect((await screen.findByText('code-review')).closest('li')?.textContent).toMatch(/pinned/i);
  });

  it('says plainly when nothing matches, and how to get skills', async () => {
    api.searchProjectSkills.mockResolvedValue({ items: [], degraded: false });
    render(SkillPicker, { props: props() });
    await search('zzz');

    expect(await screen.findByText(/No enabled skill matches/)).toBeTruthy();
    expect(screen.getByText(/Enable skills in Settings/)).toBeTruthy();
  });

  it('warns that vector search is off when the server fell back to word matching', async () => {
    api.searchProjectSkills.mockResolvedValue({ items: [item('code-review')], degraded: true });
    render(SkillPicker, { props: props() });
    await search('review');

    expect(await screen.findByRole('status', { name: 'Search mode' })).toBeTruthy();
    expect(screen.getByRole('status', { name: 'Search mode' }).textContent).toMatch(/word matching/i);
  });

  it('an identical repeat while a search is running does not fire a second request', async () => {
    let resolve: (v: unknown) => void = () => {};
    api.searchProjectSkills.mockReturnValue(new Promise((r) => (resolve = r)));
    render(SkillPicker, { props: props() });

    await search('review');
    await fireEvent.keyDown(box(), { key: 'Enter' });
    await fireEvent.keyDown(box(), { key: 'Enter' });

    expect(api.searchProjectSkills).toHaveBeenCalledTimes(1);
    resolve(results());
  });

  it('shows a loading state and then the results', async () => {
    let resolve: (v: unknown) => void = () => {};
    api.searchProjectSkills.mockReturnValue(new Promise((r) => (resolve = r)));
    render(SkillPicker, { props: props() });
    await search('review');

    expect(await screen.findByText('Searching…')).toBeTruthy();
    resolve(results());
    await screen.findByText('code-review');
    expect(screen.queryByText('Searching…')).toBeNull();
  });

  it('shows the error and keeps the query when the search fails', async () => {
    api.searchProjectSkills.mockRejectedValue(new Error('Skills request failed (http_500)'));
    render(SkillPicker, { props: props() });
    await search('review');

    expect((await screen.findByRole('alert')).textContent).toContain('http_500');
    expect(box().value).toBe('review');
  });

  it('ignores a slow earlier search that finishes after a newer one', async () => {
    let slow: (v: unknown) => void = () => {};
    api.searchProjectSkills
      .mockReturnValueOnce(new Promise((r) => (slow = r)))
      .mockResolvedValueOnce({ items: [item('deploy-safety')], degraded: false });
    render(SkillPicker, { props: props() });

    await search('first');
    await search('second');
    await screen.findByText('deploy-safety');
    slow({ items: [item('stale-result')], degraded: false });
    await new Promise((r) => setTimeout(r, 20));

    expect(screen.queryByText('stale-result')).toBeNull();
    expect(screen.getByText('deploy-safety')).toBeTruthy();
  });
});

describe('SkillPicker: choosing', () => {
  const pick = async (name: string) =>
    fireEvent.click(screen.getByRole('checkbox', { name: `Use ${name}` }));

  it('nothing is chosen until the user ticks it', async () => {
    render(SkillPicker, { props: props() });
    await search('review');
    await screen.findByText('code-review');

    for (const box of screen.getAllByRole('checkbox')) expect((box as HTMLInputElement).checked).toBe(false);
  });

  it('applies the ticked skills as capability ids', async () => {
    const p = props();
    render(SkillPicker, { props: p });
    await search('review');
    await screen.findByText('code-review');

    await pick('code-review');
    await pick('performance-analysis');
    await fireEvent.click(screen.getByRole('button', { name: /Use 2 skills/ }));

    expect(p.onApply).toHaveBeenCalledWith(['cogentrex.code-review', 'cogentrex.performance-analysis']);
  });

  it('unticking removes it', async () => {
    const p = props();
    render(SkillPicker, { props: p });
    await search('review');
    await screen.findByText('code-review');

    await pick('code-review');
    expect(screen.getByRole('button', { name: /Use 1 skill/ })).toBeTruthy();
    await pick('code-review');

    // nothing chosen and nothing to undo: the primary button is a disabled "Apply"
    expect((screen.getByRole('button', { name: 'Apply' }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.queryByRole('button', { name: /Use \d+ skill/ })).toBeNull();
  });

  it('starts with the skills that are already chosen ticked, even before searching', () => {
    render(SkillPicker, { props: props({ selected: ['cogentrex.code-review'] }) });

    expect(screen.getByText('cogentrex.code-review')).toBeTruthy();
    expect(screen.getByRole('button', { name: /Use 1 skill/ })).toBeTruthy();
  });

  it('keeps a choice when a later search no longer returns that skill', async () => {
    const p = props();
    render(SkillPicker, { props: p });
    await search('review');
    await screen.findByText('code-review');
    await pick('code-review');

    api.searchProjectSkills.mockResolvedValue({ items: [item('deploy-safety')], degraded: false });
    await search('deploy');
    await screen.findByText('deploy-safety');

    expect(screen.getByRole('button', { name: /Use 1 skill/ })).toBeTruthy();
    expect(screen.getByText('cogentrex.code-review')).toBeTruthy();
  });

  it('caps the number of chosen skills at the server limit and says why', async () => {
    const many = Array.from({ length: 12 }, (_, i) => item(`skill-${i}`));
    api.searchProjectSkills.mockResolvedValue({ items: many, degraded: false });
    render(SkillPicker, { props: props() });
    await search('x');
    await screen.findByText('skill-0');

    for (let i = 0; i < 12; i += 1) await pick(`skill-${i}`);

    expect(screen.getByRole('button', { name: /Use 10 skills/ })).toBeTruthy();
    expect(screen.getByText(/at most 10/i)).toBeTruthy();
  });

  it('can clear everything that was chosen', async () => {
    const p = props({ selected: ['cogentrex.code-review'] });
    render(SkillPicker, { props: p });

    await fireEvent.click(screen.getByRole('button', { name: 'Clear choices' }));
    await fireEvent.click(screen.getByRole('button', { name: /Apply|Use/ }));

    expect(p.onApply).toHaveBeenCalledWith([]);
  });
});

describe('SkillPicker: closing and keyboard', () => {
  it('Escape closes without applying', async () => {
    const p = props();
    render(SkillPicker, { props: p });

    await fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });

    expect(p.onClose).toHaveBeenCalled();
    expect(p.onApply).not.toHaveBeenCalled();
  });

  it('Cancel closes without applying', async () => {
    const p = props();
    render(SkillPicker, { props: p });

    await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

    expect(p.onClose).toHaveBeenCalled();
    expect(p.onApply).not.toHaveBeenCalled();
  });

  it('clicking the backdrop closes it', async () => {
    const p = props();
    render(SkillPicker, { props: p });

    await fireEvent.click(screen.getByTestId('skill-picker-backdrop'));

    expect(p.onClose).toHaveBeenCalled();
  });

  it('keeps Tab inside the dialog', async () => {
    render(SkillPicker, { props: props() });
    const dialog = screen.getByRole('dialog');
    const focusable = dialog.querySelectorAll<HTMLElement>('button, input, [tabindex="0"]');
    const last = focusable[focusable.length - 1];
    last.focus();

    await fireEvent.keyDown(dialog, { key: 'Tab' });

    expect(dialog.contains(document.activeElement)).toBe(true);
  });
});
