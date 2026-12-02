import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ listProjects: vi.fn() }));
vi.mock('$lib/projects', async (importOriginal) => {
  const real = await importOriginal<typeof import('$lib/projects')>();
  return { ...real, ...api };
});
import ProjectChip from './ProjectChip.svelte';

const projects = [
  { project_id: 'default', is_default: true, enabled_skills: 0, created_at: null },
  { project_id: 'debugging', is_default: false, enabled_skills: 1, created_at: 'x' },
  { project_id: 'skill-test', is_default: false, enabled_skills: 3, created_at: 'x' },
];

beforeEach(() => {
  api.listProjects.mockReset();
  api.listProjects.mockResolvedValue(projects);
});
afterEach(cleanup);

const select = () => screen.getByRole('combobox', { name: 'Project for this chat' }) as HTMLSelectElement;
const mount = (over: Record<string, unknown> = {}) =>
  render(ProjectChip, { props: { value: 'default', onChange: vi.fn(), ...over } });

describe('ProjectChip', () => {
  it('shows the active project immediately, before the list has loaded', () => {
    api.listProjects.mockReturnValue(new Promise(() => {}));
    mount({ value: 'debugging' });

    expect(select().value).toBe('debugging');
  });

  it('lists every project with its enabled-skill count once loaded', async () => {
    mount();

    await screen.findByRole('option', { name: /skill-test/ });
    expect(screen.getByRole('option', { name: /skill-test.*3 skills/ })).toBeTruthy();
    expect(screen.getByRole('option', { name: /debugging.*1 skill\b/ })).toBeTruthy();
    expect(screen.getByRole('option', { name: /default/ })).toBeTruthy();
  });

  it('does not print "(default)" after a project that is already named default', async () => {
    mount();

    expect((await screen.findByRole('option', { name: /skill-test/ })).textContent).not.toContain('(default)');
    expect(screen.getByRole('option', { name: 'default' }).textContent).toBe('default');
  });

  it('selects the active project in the list', async () => {
    mount({ value: 'skill-test' });

    await screen.findByRole('option', { name: /debugging/ });
    expect(select().value).toBe('skill-test');
  });

  it('calls back with the chosen project', async () => {
    const onChange = vi.fn();
    mount({ onChange });
    await screen.findByRole('option', { name: /skill-test/ });

    await fireEvent.change(select(), { target: { value: 'skill-test' } });

    expect(onChange).toHaveBeenCalledWith('skill-test');
  });

  it('does not call back when the same project is picked again', async () => {
    const onChange = vi.fn();
    mount({ onChange, value: 'default' });
    await screen.findByRole('option', { name: /skill-test/ });

    await fireEvent.change(select(), { target: { value: 'default' } });

    expect(onChange).not.toHaveBeenCalled();
  });

  it('keeps showing a project that is not in the list instead of jumping to default', async () => {
    mount({ value: 'old-project' });

    await screen.findByRole('option', { name: /skill-test/ });
    expect(select().value).toBe('old-project');
    expect(screen.getByRole('option', { name: /old-project/ })).toBeTruthy();
  });

  it('still shows the active project when the list cannot be loaded, and says so', async () => {
    api.listProjects.mockRejectedValueOnce(new Error('Could not load projects (500)'));
    mount({ value: 'debugging' });

    expect((await screen.findByRole('status')).textContent).toMatch(/could not load/i);
    expect(select().value).toBe('debugging');
  });

  it('can be locked while a response is streaming', () => {
    mount({ disabled: true });

    expect(select().disabled).toBe(true);
  });

  it('links to Settings, where projects are created and skills are enabled', async () => {
    mount();
    await screen.findByRole('option', { name: /skill-test/ });

    const link = screen.getByRole('link', { name: /Manage projects/i });
    expect(link.getAttribute('href')).toBe('/settings');
  });

  it('refreshes the list when the active project changes (a new project was just created)', async () => {
    const view = mount({ value: 'default' });
    await screen.findByRole('option', { name: /skill-test/ });
    const before = api.listProjects.mock.calls.length;

    await view.rerender({ value: 'brand-new', onChange: vi.fn() });

    await waitFor(() => expect(api.listProjects.mock.calls.length).toBeGreaterThan(before));
  });

  it('ignores a slow earlier list that arrives after a newer one', async () => {
    let slow: (v: unknown) => void = () => {};
    api.listProjects
      .mockReturnValueOnce(new Promise((r) => (slow = r)))
      .mockResolvedValueOnce([{ project_id: 'default', is_default: true, enabled_skills: 0, created_at: null }, { project_id: 'fresh', is_default: false, enabled_skills: 0, created_at: 'x' }]);
    const view = mount({ value: 'default' });

    await view.rerender({ value: 'fresh', onChange: vi.fn() });
    await screen.findByRole('option', { name: /fresh/ });
    slow([{ project_id: 'stale-only', is_default: false, enabled_skills: 0, created_at: 'x' }]);
    await new Promise((r) => setTimeout(r, 20));

    expect(screen.queryByRole('option', { name: /stale-only/ })).toBeNull();
  });
});
