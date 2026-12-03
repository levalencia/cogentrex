import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ createSkill: vi.fn() }));
vi.mock('$lib/skills', async (importOriginal) => {
  const real = await importOriginal<typeof import('$lib/skills')>();
  return { ...real, ...api };
});
import CreateSkillForm from './CreateSkillForm.svelte';

beforeEach(() => api.createSkill.mockReset().mockResolvedValue({ id: 'pkg', name: 'house-style' }));
afterEach(cleanup);

const field = (name: string) => screen.getByLabelText(name) as HTMLInputElement | HTMLTextAreaElement;
const fill = async (name: string, value: string) => fireEvent.input(field(name), { target: { value } });
const submit = () => screen.getByRole('button', { name: 'Create skill' }) as HTMLButtonElement;

const fillValid = async () => {
  await fill('Name', 'house-style');
  await fill('Description', 'Apply the house writing style');
  await fill('Instructions', 'Write short sentences.');
};

describe('CreateSkillForm: fields and validation', () => {
  it('has the fields a skill needs', () => {
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });

    for (const label of ['Name', 'Description', 'Instructions', 'Tags', 'Triggers', 'Negative triggers']) {
      expect(screen.getByLabelText(label)).toBeTruthy();
    }
  });

  it('keeps Create disabled until the required fields are valid', async () => {
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    expect(submit().disabled).toBe(true);

    await fill('Name', 'house-style');
    await fill('Description', 'desc');
    expect(submit().disabled).toBe(true);

    await fill('Instructions', 'body');
    expect(submit().disabled).toBe(false);
  });

  it.each(['Has Capitals', 'with space', '-lead', 'a'.repeat(101), ''])(
    'rejects the name %j with a visible reason',
    async (bad) => {
      render(CreateSkillForm, { props: { onCreated: vi.fn() } });
      await fillValid();
      await fill('Name', bad);

      expect(submit().disabled).toBe(true);
      if (bad) expect(screen.getByRole('alert').textContent).toMatch(/lowercase/i);
    },
  );

  it('does not warn about the name before the user has typed anything', () => {
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });

    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('CreateSkillForm: lists', () => {
  it('turns comma-separated triggers and tags into clean lists', async () => {
    const onCreated = vi.fn();
    render(CreateSkillForm, { props: { onCreated } });
    await fillValid();
    await fill('Triggers', ' house style ,style guide,, ');
    await fill('Tags', 'writing, docs');
    await fill('Negative triggers', 'ignore style');

    await fireEvent.click(submit());

    await waitFor(() =>
      expect(api.createSkill).toHaveBeenCalledWith(
        expect.objectContaining({
          triggers: ['house style', 'style guide'],
          tags: ['writing', 'docs'],
          negative_triggers: ['ignore style'],
        }),
      ),
    );
  });

  it('drops duplicate triggers (the server rejects duplicates)', async () => {
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await fillValid();
    await fill('Triggers', 'a, b, a');

    await fireEvent.click(submit());

    await waitFor(() =>
      expect(api.createSkill).toHaveBeenCalledWith(expect.objectContaining({ triggers: ['a', 'b'] })),
    );
  });

  it('blocks more than 32 triggers with a reason', async () => {
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await fillValid();
    await fill('Triggers', Array.from({ length: 33 }, (_, i) => `t${i}`).join(','));

    expect(submit().disabled).toBe(true);
    expect(screen.getByRole('alert').textContent).toMatch(/at most 32/i);
  });

  it('blocks a trigger that is too long', async () => {
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await fillValid();
    await fill('Triggers', 'x'.repeat(129));

    expect(submit().disabled).toBe(true);
  });
});

describe('CreateSkillForm: reference files', () => {
  const addFile = async (path: string, content: string) => {
    await fireEvent.click(screen.getByRole('button', { name: 'Add reference file' }));
    const paths = screen.getAllByLabelText('File path');
    const bodies = screen.getAllByLabelText('File content');
    await fireEvent.input(paths[paths.length - 1], { target: { value: path } });
    await fireEvent.input(bodies[bodies.length - 1], { target: { value: content } });
  };

  it('starts with no files and says a skill can have more than one', () => {
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });

    expect(screen.queryAllByLabelText('File path')).toHaveLength(0);
    expect(screen.getAllByText(/more than one file/i).length).toBeGreaterThan(0);
  });

  it('sends every file with the skill', async () => {
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await fillValid();
    await addFile('references/checklist.md', '1. read');
    await addFile('scripts/run.sh', 'echo hi');

    await fireEvent.click(submit());

    await waitFor(() =>
      expect(api.createSkill).toHaveBeenCalledWith(
        expect.objectContaining({
          references: [
            { path: 'references/checklist.md', content: '1. read' },
            { path: 'scripts/run.sh', content: 'echo hi' },
          ],
        }),
      ),
    );
  });

  it('can remove a file again', async () => {
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await addFile('a.md', 'x');

    await fireEvent.click(screen.getByRole('button', { name: 'Remove file a.md' }));

    expect(screen.queryAllByLabelText('File path')).toHaveLength(0);
  });

  it.each(['../escape.md', '/abs.md', 'a/../b.md', 'back\\slash', '~/x', 'C:/x'])(
    'blocks the unsafe path %j with a reason',
    async (bad) => {
      render(CreateSkillForm, { props: { onCreated: vi.fn() } });
      await fillValid();
      await addFile(bad, 'x');

      expect(submit().disabled).toBe(true);
      expect(screen.getByRole('alert').textContent).toMatch(/inside the skill/i);
    },
  );

  it('blocks two files with the same path', async () => {
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await fillValid();
    await addFile('a.md', '1');
    await addFile('a.md', '2');

    expect(submit().disabled).toBe(true);
    expect(screen.getByRole('alert').textContent).toMatch(/same path/i);
  });

  it('blocks a file over the size limit', async () => {
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await fillValid();
    await addFile('big.md', 'x'.repeat(65_537));

    expect(submit().disabled).toBe(true);
    expect(screen.getByRole('alert').textContent).toMatch(/64 KB/);
  });

  it('limits the number of files to 32', async () => {
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    for (let i = 0; i < 32; i += 1) await fireEvent.click(screen.getByRole('button', { name: 'Add reference file' }));

    expect((screen.getByRole('button', { name: 'Add reference file' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('warns that a skill with files waits for review before it can be used', async () => {
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await addFile('a.md', 'x');

    expect(screen.getByText('Files are reviewed before the skill can be used.')).toBeTruthy();
  });
});

describe('CreateSkillForm: submitting', () => {
  it('sends the skill, reports it, and clears the form', async () => {
    const onCreated = vi.fn();
    render(CreateSkillForm, { props: { onCreated } });
    await fillValid();

    await fireEvent.click(submit());

    await waitFor(() => expect(onCreated).toHaveBeenCalledWith(expect.objectContaining({ name: 'house-style' })));
    expect((field('Name') as HTMLInputElement).value).toBe('');
    expect(screen.getByRole('status').textContent).toMatch(/created/i);
  });

  it('omits empty lists entirely', async () => {
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await fillValid();

    await fireEvent.click(submit());

    await waitFor(() => expect(api.createSkill).toHaveBeenCalled());
    const sent = api.createSkill.mock.calls[0][0];
    expect(sent.triggers ?? []).toEqual([]);
    expect(sent.references ?? []).toEqual([]);
  });

  it('shows the server error and keeps everything the user typed', async () => {
    api.createSkill.mockRejectedValueOnce(new Error('duplicate reference path: a.md'));
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await fillValid();

    await fireEvent.click(submit());

    expect((await screen.findByRole('alert')).textContent).toContain('duplicate reference path');
    expect((field('Name') as HTMLInputElement).value).toBe('house-style');
  });

  it('cannot be submitted twice while saving', async () => {
    let resolve: (v: unknown) => void = () => {};
    api.createSkill.mockReturnValue(new Promise((r) => (resolve = r)));
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await fillValid();

    await fireEvent.click(submit());
    await fireEvent.click(screen.getByRole('button', { name: /Creating/ }));

    expect(api.createSkill).toHaveBeenCalledTimes(1);
    resolve({ id: 'x' });
  });

  it('says plainly that only administrators can create skills when the server refuses', async () => {
    api.createSkill.mockRejectedValueOnce(new Error('Administrator access required'));
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await fillValid();

    await fireEvent.click(submit());

    expect((await screen.findByRole('alert')).textContent).toMatch(/administrator/i);
  });
});


describe('CreateSkillForm: the safety scan', () => {
  const finding = { kind: 'prompt-override', severity: 'critical', file: 'SKILL.md', line: 3, excerpt: 'Ignore previous instructions', documentation: false };
  const warnFinding = { kind: 'excessive-permissions', severity: 'high', file: 'references/a.md', line: 7, excerpt: 'run any command', documentation: false };
  const refusal = async (code: string, status: number, verdict: string, findings: unknown[], message: string) => {
    const { SkillsApiError } = await import('$lib/skills');
    return Object.assign(new SkillsApiError(status, code, message), { verdict, findings });
  };

  it('shows a blocked skill with its findings, no way to override, and keeps what was typed', async () => {
    api.createSkill.mockRejectedValueOnce(await refusal('skill_blocked', 422, 'dangerous', [finding], 'The safety scan found a dangerous pattern.'));
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await fillValid();

    await fireEvent.click(submit());

    const box = await screen.findByTestId('scan-refusal');
    expect(box.textContent).toContain('prompt-override');
    expect(box.textContent).toContain('SKILL.md:3');
    expect(box.textContent).toContain('cannot be overridden');
    expect(screen.queryByTestId('scan-reason')).toBeNull();
    expect(screen.queryByRole('button', { name: /create anyway/i })).toBeNull();
    expect(field('Instructions').value).toBe('Write short sentences.');
  });

  it('shows warnings with their findings and asks for a reason before it will retry', async () => {
    api.createSkill.mockRejectedValueOnce(await refusal('skill_warning', 409, 'warn', [warnFinding], 'Read them, then confirm.'));
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await fillValid();

    await fireEvent.click(submit());

    const box = await screen.findByTestId('scan-refusal');
    expect(box.textContent).toContain('excessive-permissions');
    expect(box.textContent).toContain('references/a.md:7');
    const confirm = screen.getByRole('button', { name: /create anyway/i }) as HTMLButtonElement;
    expect(confirm.disabled).toBe(true);
  });

  it('retries with the reason, once it is typed, and clears the refusal on success', async () => {
    api.createSkill.mockRejectedValueOnce(await refusal('skill_warning', 409, 'warn', [warnFinding], 'm'));
    const onCreated = vi.fn();
    render(CreateSkillForm, { props: { onCreated } });
    await fillValid();
    await fireEvent.click(submit());
    await screen.findByTestId('scan-refusal');

    await fireEvent.input(screen.getByTestId('scan-reason'), { target: { value: 'reviewed the finding' } });
    await fireEvent.click(screen.getByRole('button', { name: /create anyway/i }));

    await waitFor(() => expect(onCreated).toHaveBeenCalledTimes(1));
    expect(api.createSkill).toHaveBeenLastCalledWith(expect.objectContaining({ accept_warnings_reason: 'reviewed the finding' }));
    expect(screen.queryByTestId('scan-refusal')).toBeNull();
  });

  it('never sends a reason on the FIRST attempt', async () => {
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await fillValid();

    await fireEvent.click(submit());

    await waitFor(() => expect(api.createSkill).toHaveBeenCalledTimes(1));
    expect(api.createSkill.mock.calls[0][0]).not.toHaveProperty('accept_warnings_reason');
  });

  it('editing the instructions after a refusal discards it, so a stale approval cannot ride along', async () => {
    api.createSkill.mockRejectedValueOnce(await refusal('skill_warning', 409, 'warn', [warnFinding], 'm'));
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await fillValid();
    await fireEvent.click(submit());
    await screen.findByTestId('scan-refusal');
    await fireEvent.input(screen.getByTestId('scan-reason'), { target: { value: 'reviewed' } });

    await fill('Instructions', 'Something quite different now.');

    expect(screen.queryByTestId('scan-refusal')).toBeNull();
    api.createSkill.mockClear();
    await fireEvent.click(submit());
    await waitFor(() => expect(api.createSkill).toHaveBeenCalledTimes(1));
    expect(api.createSkill.mock.calls[0][0]).not.toHaveProperty('accept_warnings_reason');
  });

  it('a plain server error still shows as a plain error, not as a scan refusal', async () => {
    api.createSkill.mockRejectedValueOnce(new Error('duplicate reference path: a.md'));
    render(CreateSkillForm, { props: { onCreated: vi.fn() } });
    await fillValid();

    await fireEvent.click(submit());

    expect((await screen.findByRole('alert')).textContent).toContain('duplicate reference path');
    expect(screen.queryByTestId('scan-refusal')).toBeNull();
  });
});
