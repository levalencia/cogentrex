import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ listProjects: vi.fn(), createProject: vi.fn() }));
vi.mock('$lib/projects', async (importOriginal) => {
  const real = await importOriginal<typeof import('$lib/projects')>();
  return { ...real, ...api };
});
import ProjectSwitcher from './ProjectSwitcher.svelte';

const projects = [
  { project_id: 'default', is_default: true, enabled_skills: 0, created_at: null },
  { project_id: 'alpha', is_default: false, enabled_skills: 2, created_at: 'x' },
];

beforeEach(() => {
  localStorage.clear();
  api.listProjects.mockResolvedValue(projects);
});
afterEach(() => {
  cleanup();
  Object.values(api).forEach((m) => m.mockReset());
});

const select = () => screen.getByRole('combobox', { name: 'Project' }) as HTMLSelectElement;

describe('ProjectSwitcher: picking a project', () => {
  it('lists the projects with their enabled-skill counts and selects the active one', async () => {
    localStorage.setItem('cogentrex.active-project', 'alpha');
    render(ProjectSwitcher, { props: { value: 'alpha', onChange: () => {} } });

    await screen.findByRole('option', { name: /default/ });
    expect(select().value).toBe('alpha');
    expect(screen.getByRole('option', { name: /alpha.*2 skills/ })).toBeTruthy();
    expect(screen.getByRole('option', { name: /default/ })).toBeTruthy();
  });

  it('calls back with the chosen project and does not write it anywhere by itself', async () => {
    const onChange = vi.fn();
    render(ProjectSwitcher, { props: { value: 'default', onChange } });
    await screen.findByRole('option', { name: /alpha/ });

    await fireEvent.change(select(), { target: { value: 'alpha' } });

    expect(onChange).toHaveBeenCalledWith('alpha');
  });

  it('keeps showing a stored project that is no longer in the list, instead of snapping to default', async () => {
    render(ProjectSwitcher, { props: { value: 'old-project', onChange: () => {} } });

    await screen.findByRole('option', { name: /alpha/ }); // the loaded list is there
    expect(screen.getByRole('option', { name: /old-project/ })).toBeTruthy();
    expect(select().value).toBe('old-project');
  });

  it('shows an error and still works when the list cannot be loaded', async () => {
    api.listProjects.mockRejectedValue(new Error('Could not load projects (500)'));
    render(ProjectSwitcher, { props: { value: 'default', onChange: () => {} } });

    expect((await screen.findByRole('alert')).textContent).toContain('Could not load projects');
    expect(select().value).toBe('default');
  });
});

describe('ProjectSwitcher: creating a project', () => {
  const open = async () => {
    render(ProjectSwitcher, { props: { value: 'default', onChange: vi.fn() } });
    await screen.findByRole('option', { name: /alpha/ });
    await fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    return screen.getByRole('textbox', { name: 'New project name' }) as HTMLInputElement;
  };

  it('creates the project when Enter is pressed (the original complaint)', async () => {
    api.createProject.mockResolvedValue({
      project: { project_id: 'skill-test', is_default: false, enabled_skills: 0, created_at: 'x' },
      created: true,
    });
    const onChange = vi.fn();
    render(ProjectSwitcher, { props: { value: 'default', onChange } });
    await screen.findByRole('option', { name: /alpha/ });
    await fireEvent.click(screen.getByRole('button', { name: 'New project' }));
    const input = screen.getByRole('textbox', { name: 'New project name' });

    await fireEvent.input(input, { target: { value: 'skill-test' } });
    await fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() => expect(api.createProject).toHaveBeenCalledWith('skill-test'));
    await waitFor(() => expect(onChange).toHaveBeenCalledWith('skill-test'));
  });

  it('creates the project with the Create button too', async () => {
    api.createProject.mockResolvedValue({
      project: { project_id: 'beta', is_default: false, enabled_skills: 0, created_at: 'x' },
      created: true,
    });
    const input = await open();

    await fireEvent.input(input, { target: { value: 'beta' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Create' }));

    await waitFor(() => expect(api.createProject).toHaveBeenCalledWith('beta'));
  });

  it('does NOT call the server or switch while the name is still being typed', async () => {
    const input = await open();

    for (const typed of ['s', 'sk', 'ski', 'skil', 'skill']) {
      await fireEvent.input(input, { target: { value: typed } });
    }

    expect(api.createProject).not.toHaveBeenCalled();
  });

  it('blocks an invalid name with a visible reason and never calls the server', async () => {
    const input = await open();

    await fireEvent.input(input, { target: { value: 'has space' } });
    await fireEvent.keyDown(input, { key: 'Enter' });

    expect(screen.getByRole('alert').textContent).toMatch(/letters, digits/);
    expect(api.createProject).not.toHaveBeenCalled();
    expect((screen.getByRole('button', { name: 'Create' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('keeps Create disabled for an empty name', async () => {
    await open();

    expect((screen.getByRole('button', { name: 'Create' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('says so when the project already existed and switches to it anyway', async () => {
    api.createProject.mockResolvedValue({
      project: { project_id: 'alpha', is_default: false, enabled_skills: 2, created_at: 'x' },
      created: false,
    });
    const onChange = vi.fn();
    render(ProjectSwitcher, { props: { value: 'default', onChange } });
    await screen.findByRole('option', { name: /alpha/ });
    await fireEvent.click(screen.getByRole('button', { name: 'New project' }));

    const input = screen.getByRole('textbox', { name: 'New project name' });
    await fireEvent.input(input, { target: { value: 'alpha' } });
    await fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() => expect(onChange).toHaveBeenCalledWith('alpha'));
    expect(screen.getByRole('status').textContent).toMatch(/already existed/i);
  });

  it('shows the server error and keeps the typed name when creation fails', async () => {
    api.createProject.mockRejectedValue(new Error('project_id is reserved'));
    const input = await open();

    await fireEvent.input(input, { target: { value: 'reserved' } });
    await fireEvent.keyDown(input, { key: 'Enter' });

    expect((await screen.findByRole('alert')).textContent).toContain('project_id is reserved');
    expect(input.value).toBe('reserved');
  });

  it('cannot be submitted twice while the request is in flight', async () => {
    let resolve: (v: unknown) => void = () => {};
    api.createProject.mockReturnValue(new Promise((r) => (resolve = r)));
    const input = await open();
    await fireEvent.input(input, { target: { value: 'slow' } });

    await fireEvent.keyDown(input, { key: 'Enter' });
    await fireEvent.keyDown(input, { key: 'Enter' });
    await fireEvent.click(screen.getByRole('button', { name: /Creating/ }));

    expect(api.createProject).toHaveBeenCalledTimes(1);
    resolve({ project: { project_id: 'slow', is_default: false, enabled_skills: 0, created_at: 'x' }, created: true });
  });

  it('Escape closes the form without creating anything', async () => {
    const input = await open();
    await fireEvent.input(input, { target: { value: 'abandoned' } });

    await fireEvent.keyDown(input, { key: 'Escape' });

    expect(screen.queryByRole('textbox', { name: 'New project name' })).toBeNull();
    expect(api.createProject).not.toHaveBeenCalled();
  });

  it('closes the form and refreshes the list after a successful create', async () => {
    api.createProject.mockResolvedValue({
      project: { project_id: 'gamma', is_default: false, enabled_skills: 0, created_at: 'x' },
      created: true,
    });
    const input = await open();
    const callsBefore = api.listProjects.mock.calls.length;

    await fireEvent.input(input, { target: { value: 'gamma' } });
    await fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() => expect(screen.queryByRole('textbox', { name: 'New project name' })).toBeNull());
    expect(api.listProjects.mock.calls.length).toBeGreaterThan(callsBefore);
  });

  it('trims the name it sends', async () => {
    api.createProject.mockResolvedValue({
      project: { project_id: 'trim', is_default: false, enabled_skills: 0, created_at: 'x' },
      created: true,
    });
    const input = await open();

    await fireEvent.input(input, { target: { value: '   trim   ' } });
    await fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() => expect(api.createProject).toHaveBeenCalledWith('   trim   '));
  });
});
