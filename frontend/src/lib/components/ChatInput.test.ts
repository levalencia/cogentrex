import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const skillsApi = vi.hoisted(() => ({ searchProjectSkills: vi.fn() }));
const projectsApi = vi.hoisted(() => ({ listProjects: vi.fn() }));
vi.mock('$lib/projects', async (importOriginal) => {
  const real = await importOriginal<typeof import('$lib/projects')>();
  return { ...real, ...projectsApi };
});
vi.mock('$lib/skills', async (importOriginal) => {
  const real = await importOriginal<typeof import('$lib/skills')>();
  return { ...real, ...skillsApi };
});
import ChatInput from './ChatInput.svelte';

beforeEach(() => {
  projectsApi.listProjects.mockReset();
  projectsApi.listProjects.mockResolvedValue([
    { project_id: 'default', is_default: true, enabled_skills: 0, created_at: null },
    { project_id: 'alpha', is_default: false, enabled_skills: 2, created_at: 'x' },
  ]);
});
afterEach(() => {
  cleanup();
  skillsApi.searchProjectSkills.mockReset();
});

describe('ChatInput image contract', () => {
  it('sends the complete bounded image Data URI', async () => {
    const onSend = vi.fn();
    const { container } = render(ChatInput, { props: { onSend } });
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    const file = new File([new Uint8Array([137, 80, 78, 71])], 'tiny.png', {
      type: 'image/png',
    });
    Object.defineProperty(input, 'files', { configurable: true, value: [file] });
    await fireEvent.change(input);
    await waitFor(() => expect(screen.getByAltText('Selected upload')).toBeTruthy());
    await fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    expect(onSend).toHaveBeenCalledWith(
      'Describe this image',
      expect.stringMatching(/^data:image\/png;base64,/),
      [], // no skills chosen
    );
  });

  it('offers Auto, Single, and Team without changing mode while streaming', async () => {
    render(ChatInput, {
      props: { executionMode: 'auto' },
    });

    await fireEvent.click(screen.getByRole('radio', { name: 'Team' }));
    expect((screen.getByRole('radio', { name: 'Team' }) as HTMLInputElement).checked).toBe(true);

    cleanup();
    render(ChatInput, { props: { executionMode: 'auto', streaming: true } });
    expect((screen.getByRole('radio', { name: 'Auto' }) as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole('radio', { name: 'Single' }) as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole('radio', { name: 'Team' }) as HTMLInputElement).disabled).toBe(true);
  });
});

const found = {
  items: [
    {
      capability_id: 'cogentrex.code-review',
      revision_id: 'r',
      package_id: 'p',
      name: 'code-review',
      description: 'Review code',
      score: 120,
      reason: 'trigger:code review',
      similarity: null,
      pinned: false,
      enabled: true,
    },
  ],
  degraded: false,
};

const openPicker = async () => fireEvent.click(screen.getByRole('button', { name: /^Skills/ }));
const searchFor = async (text: string) => {
  const box = screen.getByRole('searchbox', { name: 'Search skills' });
  await fireEvent.input(box, { target: { value: text } });
  await fireEvent.keyDown(box, { key: 'Enter' });
};

describe('ChatInput skill chip', () => {
  it('shows a Skills chip with no count when nothing is chosen', () => {
    render(ChatInput, { props: { projectId: 'default' } });

    expect(screen.getByRole('button', { name: 'Skills' })).toBeTruthy();
  });

  it('opens the skill picker for the active project', async () => {
    skillsApi.searchProjectSkills.mockResolvedValue(found);
    render(ChatInput, { props: { projectId: 'alpha' } });

    await openPicker();
    await searchFor('review');

    await waitFor(() =>
      expect(skillsApi.searchProjectSkills).toHaveBeenCalledWith('alpha', 'review', expect.any(Number)),
    );
    expect(screen.getByRole('dialog', { name: 'Choose skills for this message' })).toBeTruthy();
  });

  it('shows how many skills are chosen, on the chip', async () => {
    skillsApi.searchProjectSkills.mockResolvedValue(found);
    render(ChatInput, { props: { projectId: 'default' } });
    await openPicker();
    await searchFor('review');
    await fireEvent.click(await screen.findByRole('checkbox', { name: 'Use code-review' }));
    await fireEvent.click(screen.getByRole('button', { name: /Use 1 skill/ }));

    expect(screen.getByRole('button', { name: 'Skills (1)' })).toBeTruthy();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('sends the chosen skills with the message and then forgets them', async () => {
    skillsApi.searchProjectSkills.mockResolvedValue(found);
    const onSend = vi.fn();
    render(ChatInput, { props: { projectId: 'default', onSend } });
    await openPicker();
    await searchFor('review');
    await fireEvent.click(await screen.findByRole('checkbox', { name: 'Use code-review' }));
    await fireEvent.click(screen.getByRole('button', { name: /Use 1 skill/ }));

    await fireEvent.input(screen.getByRole('textbox', { name: 'Message' }), {
      target: { value: 'please look at this' },
    });
    await fireEvent.click(screen.getByRole('button', { name: 'Send' }));

    expect(onSend).toHaveBeenCalledWith('please look at this', undefined, ['cogentrex.code-review']);
    expect(screen.getByRole('button', { name: 'Skills' })).toBeTruthy(); // cleared: one message only
  });

  it('sends no skills when none were chosen', async () => {
    const onSend = vi.fn();
    render(ChatInput, { props: { projectId: 'default', onSend } });

    await fireEvent.input(screen.getByRole('textbox', { name: 'Message' }), { target: { value: 'hi' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Send' }));

    expect(onSend).toHaveBeenCalledWith('hi', undefined, []);
  });

  it('keeps the choice when the picker is cancelled', async () => {
    skillsApi.searchProjectSkills.mockResolvedValue(found);
    render(ChatInput, { props: { projectId: 'default' } });
    await openPicker();
    await searchFor('review');
    await fireEvent.click(await screen.findByRole('checkbox', { name: 'Use code-review' }));
    await fireEvent.click(screen.getByRole('button', { name: /Use 1 skill/ }));

    await openPicker();
    await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

    expect(screen.getByRole('button', { name: 'Skills (1)' })).toBeTruthy();
  });

  it('is disabled while a response is streaming', () => {
    render(ChatInput, { props: { projectId: 'default', streaming: true } });

    expect((screen.getByRole('button', { name: 'Skills' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('drops the choice when the project changes, because the skills belong to a project', async () => {
    skillsApi.searchProjectSkills.mockResolvedValue(found);
    const view = render(ChatInput, { props: { projectId: 'default' } });
    await openPicker();
    await searchFor('review');
    await fireEvent.click(await screen.findByRole('checkbox', { name: 'Use code-review' }));
    await fireEvent.click(screen.getByRole('button', { name: /Use 1 skill/ }));

    await view.rerender({ projectId: 'other' });

    expect(screen.getByRole('button', { name: 'Skills' })).toBeTruthy();
  });
});

describe('ChatInput project chip', () => {
  it('shows which project this chat uses, next to the Skills chip', () => {
    render(ChatInput, { props: { projectId: 'alpha' } });

    const select = screen.getByRole('combobox', { name: 'Project for this chat' }) as HTMLSelectElement;
    expect(select.value).toBe('alpha');
  });

  it('asks the page to switch when another project is picked', async () => {
    const onProjectChange = vi.fn();
    render(ChatInput, { props: { projectId: 'default', onProjectChange } });
    await screen.findByRole('option', { name: /alpha/ });

    await fireEvent.change(screen.getByRole('combobox', { name: 'Project for this chat' }), {
      target: { value: 'alpha' },
    });

    expect(onProjectChange).toHaveBeenCalledWith('alpha');
  });

  it('is locked while a response is streaming', () => {
    render(ChatInput, { props: { projectId: 'default', streaming: true } });

    expect((screen.getByRole('combobox', { name: 'Project for this chat' }) as HTMLSelectElement).disabled).toBe(true);
  });

  it('switching project drops the skills chosen for the old project', async () => {
    skillsApi.searchProjectSkills.mockResolvedValue(found);
    const view = render(ChatInput, { props: { projectId: 'default' } });
    await openPicker();
    await searchFor('review');
    await fireEvent.click(await screen.findByRole('checkbox', { name: 'Use code-review' }));
    await fireEvent.click(screen.getByRole('button', { name: /Use 1 skill/ }));
    expect(screen.getByRole('button', { name: 'Skills (1)' })).toBeTruthy();

    await view.rerender({ projectId: 'alpha' });

    expect(screen.getByRole('button', { name: 'Skills' })).toBeTruthy();
  });
});
