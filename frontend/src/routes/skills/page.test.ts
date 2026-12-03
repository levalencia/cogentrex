import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({
  listCatalog: vi.fn(),
  listTags: vi.fn(),
  getEntry: vi.fn(),
  getRequirements: vi.fn(),
  scanEntry: vi.fn(),
  acceptWarning: vi.fn(),
  promoteEntry: vi.fn(),
}));
vi.mock('$lib/skills-admin', async (importOriginal) => {
  const real = await importOriginal<typeof import('$lib/skills-admin')>();
  return { ...real, ...api };
});
vi.mock('$lib/projects', () => ({
  listProjects: vi.fn().mockResolvedValue([
    { project_id: 'default', is_default: true, enabled_skills: 0, created_at: null },
    { project_id: 'alpha', is_default: false, enabled_skills: 0, created_at: null },
  ]),
}));
vi.mock('$lib/auth', () => ({ isAdmin: vi.fn(() => true), authenticatedFetch: vi.fn() }));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));
vi.mock('$app/stores', () => ({
  page: { subscribe: (run: (v: unknown) => void) => (run({ url: new URL('http://x/skills') }), () => {}) },
}));

import { goto } from '$app/navigation';
import { isAdmin } from '$lib/auth';
import Page from './+page.svelte';

const item = (over: Record<string, unknown> = {}) => ({
  catalog_id: 'c1',
  display_name: 'pdf-tools',
  description: 'Extract PDF text',
  repo: 'o/r',
  path: 'x/SKILL.md',
  status: 'imported',
  provenance_quality: 'unknown',
  declared_author: null,
  declared_license: null,
  license_warning: true,
  needs_mcp: [],
  needs_tools: [],
  tags: [],
  ...over,
});

const detail = (over: Record<string, unknown> = {}) => ({
  catalog_id: 'c1',
  display_name: 'pdf-tools',
  description: 'Extract PDF text',
  status: 'imported',
  skill_md: '# PDF\nDo the thing.',
  references: {},
  extra_fields: {},
  needs: {},
  attachments_skipped: {},
  tags: [],
  provenance: {
    repo: 'o/r',
    commit: 'a'.repeat(40),
    path: 'x/SKILL.md',
    file_sha256: 'b'.repeat(64),
    url: 'https://github.com/o/r/blob/x/SKILL.md',
    declared_author: null,
    declared_license: null,
    license_warning: true,
    quality: 'unknown',
  },
  installed_revision_id: null,
  promoted_by: null,
  promotion_reason: null,
  scans: [],
  ...over,
});

const scan = (verdict: string, over: Record<string, unknown> = {}) => ({
  id: 's1',
  verdict,
  scanner_version: '1.0.0',
  content_hash: 'c'.repeat(64),
  truncated: false,
  findings: [],
  accepted_by: null,
  accepted_reason: null,
  created_at: '2026-12-03T10:00:00Z',
  ...over,
});

const readyReq = { project_id: 'default', ready: true, can_enable: true, can_trial: true, blocking_reason: null, summary: {}, truncated: false, advisory: true, needs: [] };

beforeEach(() => {
  Object.values(api).forEach((m) => m.mockReset());
  api.listCatalog.mockResolvedValue({ items: [item()], total: 1, limit: 24, offset: 0 });
  api.listTags.mockResolvedValue([{ tag: 'pdf', count: 1 }]);
  api.getEntry.mockResolvedValue(detail());
  api.getRequirements.mockResolvedValue(readyReq);
  vi.mocked(isAdmin).mockReturnValue(true);
  vi.mocked(goto).mockReset();
});
afterEach(cleanup);

const open = async () => {
  render(Page);
  const card = await screen.findByTestId('skill-card');
  await fireEvent.click(card);
  await screen.findByTestId('detail-status');
};

describe('access', () => {
  it('sends a non-administrator away without loading anything', async () => {
    vi.mocked(isAdmin).mockReturnValue(false);

    render(Page);

    await waitFor(() => expect(goto).toHaveBeenCalledWith('/'));
    expect(api.listCatalog).not.toHaveBeenCalled();
  });
});

describe('the catalog', () => {
  it('shows each skill with its status and an honest provenance line', async () => {
    render(Page);

    const card = await screen.findByTestId('skill-card');

    expect(within(card).getByText('pdf-tools')).toBeTruthy();
    expect(within(card).getByText('Imported, not scanned')).toBeTruthy();
    expect(within(card).getByText('Author unknown · licence not declared')).toBeTruthy();
    expect(screen.getByTestId('skills-count').textContent).toContain('1 skill');
  });

  it('never shows the skill text in the list', async () => {
    render(Page);
    await screen.findByTestId('skill-card');

    expect(document.body.textContent).not.toContain('Do the thing.');
  });

  it('shows what a skill needs on its card', async () => {
    api.listCatalog.mockResolvedValue({ items: [item({ needs_mcp: ['rube'], needs_tools: ['Read'] })], total: 1, limit: 24, offset: 0 });
    render(Page);

    expect((await screen.findByTestId('skill-card')).textContent).toContain('MCP rube, Read');
  });

  it('explains how skills get in when the catalog is empty', async () => {
    api.listCatalog.mockResolvedValue({ items: [], total: 0, limit: 24, offset: 0 });
    render(Page);

    const empty = await screen.findByTestId('skills-empty');

    expect(empty.textContent).toContain('import_skills');
    expect(empty.textContent).toContain('--apply');
  });

  it('shows a clear error when the catalog cannot load', async () => {
    api.listCatalog.mockRejectedValue(new Error('Only an administrator can manage skills.'));
    render(Page);

    expect((await screen.findByRole('alert')).textContent).toContain('administrator');
  });

  it('filters by status and sends the choice to the server', async () => {
    render(Page);
    await screen.findByTestId('skill-card');

    await fireEvent.change(screen.getByTestId('skills-status'), { target: { value: 'verified' } });

    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ status: 'verified', offset: 0 })));
  });

  it('filters by a tag chip and toggles it off again', async () => {
    render(Page);
    await screen.findByTestId('skill-card');
    const chip = await screen.findByRole('button', { name: /pdf\s*1/ });

    await fireEvent.click(chip);
    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ tag: 'pdf' })));
    await fireEvent.click(chip);

    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ tag: '' })));
  });

  it('searches when Enter is pressed', async () => {
    render(Page);
    await screen.findByTestId('skill-card');

    const box = screen.getByTestId('skills-search');
    await fireEvent.input(box, { target: { value: 'pdf' } });
    await fireEvent.keyDown(box, { key: 'Enter' });

    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ q: 'pdf' })));
  });

  it('pages through a long list', async () => {
    api.listCatalog.mockResolvedValue({ items: [item()], total: 60, limit: 24, offset: 0 });
    render(Page);
    await screen.findByTestId('skill-card');

    expect(screen.getByText('Page 1 of 3')).toBeTruthy();
    await fireEvent.click(screen.getByRole('button', { name: 'Next' }));

    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 24 })));
  });
});

describe('the detail', () => {
  it('shows where the skill came from, with the declared author as unknown', async () => {
    await open();

    const detailPanel = screen.getByTestId('skill-detail');
    expect(detailPanel.textContent).toContain('o/r');
    expect(detailPanel.textContent).toContain('aaaaaaaaaaaa');
    expect(detailPanel.textContent).toContain('Unknown (not declared)');
    expect(detailPanel.textContent).toContain('No recognised open licence');
  });

  it('hides the skill text until asked, then shows it', async () => {
    await open();

    expect(screen.queryByTestId('skill-body')).toBeNull();
    await fireEvent.click(screen.getByRole('button', { name: /Read the skill text/ }));

    expect(screen.getByTestId('skill-body').textContent).toContain('Do the thing.');
  });

  it('shows the requirements of the chosen project and reloads them when the project changes', async () => {
    await open();

    await fireEvent.change(screen.getByTestId('req-project'), { target: { value: 'alpha' } });

    await waitFor(() => expect(api.getRequirements).toHaveBeenLastCalledWith('c1', 'alpha'));
  });

  it('says plainly when a skill needs nothing', async () => {
    await open();

    expect(screen.getByTestId('req-none').textContent).toContain('ready anywhere');
  });

  it('lists each need with its state, its reason and where to fix it', async () => {
    api.getRequirements.mockResolvedValue({
      ...readyReq,
      ready: false,
      can_enable: false,
      needs: [
        { kind: 'mcp', label: 'rube', state: 'missing', reason: "Add an MCP server named 'rube'", resolves_to: null, fix: 'settings/mcp' },
        { kind: 'tool', label: 'Bash', state: 'unavailable', reason: "'Bash' needs a shell", resolves_to: null, fix: null },
      ],
    });
    await open();

    const needs = screen.getAllByTestId('req-need');
    expect(needs.map((n) => n.getAttribute('data-state'))).toEqual(['missing', 'unavailable']);
    expect(needs[0].textContent).toContain('Fix it in Settings');
    expect(screen.getByTestId('req-verdict').textContent).toContain('can be tried, but not enabled');
  });

  it('states that a skill describes needs and never grants a tool', async () => {
    await open();

    expect(screen.getByTestId('skill-detail').textContent).toContain('never grants a tool');
  });
});

describe('scan, accept and install', () => {
  it('offers a scan and shows a clear, honest result', async () => {
    api.scanEntry.mockResolvedValue({ ...scan('pass'), status: 'verified' });
    await open();
    api.getEntry.mockResolvedValue(detail({ status: 'verified', scans: [scan('pass')] }));

    await fireEvent.click(screen.getByTestId('scan-btn'));

    await waitFor(() => expect(api.scanEntry).toHaveBeenCalledWith('c1'));
    expect((await screen.findByTestId('notice')).textContent).toContain('not a guarantee');
  });

  it.each([
    ['pass', 'ok'],
    ['warn', 'warn'],
    ['dangerous', 'bad'],
  ])('the scan message for a %s result is shown with the %s tone, never green for danger', async (verdict, tone) => {
    api.scanEntry.mockResolvedValue({ ...scan(verdict), status: 'verified' });
    await open();

    await fireEvent.click(screen.getByTestId('scan-btn'));

    expect((await screen.findByTestId('notice')).getAttribute('data-tone')).toBe(tone);
  });

  it('cannot install until a reason is typed', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'verified', scans: [scan('pass')] }));
    await open();

    const button = screen.getByTestId('promote-btn') as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    await fireEvent.input(screen.getByTestId('reason'), { target: { value: 'clear gain' } });

    expect(button.disabled).toBe(false);
  });

  it('installs with the reason and says it is NOT enabled anywhere', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'verified', scans: [scan('pass')] }));
    api.promoteEntry.mockResolvedValue({ status: 'installed', installed_revision_id: 'r1' });
    await open();
    await fireEvent.input(screen.getByTestId('reason'), { target: { value: 'clear gain' } });

    await fireEvent.click(screen.getByTestId('promote-btn'));

    await waitFor(() => expect(api.promoteEntry).toHaveBeenCalledWith('c1', 'clear gain'));
    expect((await screen.findByTestId('notice')).textContent).toContain('NOT enabled');
  });

  it('a dangerous skill shows no install or accept button at all, and says it is final', async () => {
    api.getEntry.mockResolvedValue(
      detail({ status: 'blocked', scans: [scan('dangerous', { findings: [{ kind: 'prompt-override', severity: 'dangerous', file: 'SKILL.md', line: 3, excerpt: 'Ignore previous instructions', documentation: false }] })] }),
    );
    await open();

    expect(screen.queryByTestId('promote-btn')).toBeNull();
    expect(screen.queryByTestId('accept-btn')).toBeNull();
    expect(screen.getByTestId('scan-verdict').textContent).toContain('final');
    expect(screen.getByTestId('scan-findings').textContent).toContain('prompt-override');
  });

  it('a warning must be accepted first: install stays disabled until it is', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'needs_review', scans: [scan('warn')] }));
    await open();
    await fireEvent.input(screen.getByTestId('reason'), { target: { value: 'reviewed' } });

    expect((screen.getByTestId('promote-btn') as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByTestId('accept-btn') as HTMLButtonElement).disabled).toBe(false);
  });

  it('accepting a warning sends the reason', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'needs_review', scans: [scan('warn')] }));
    api.acceptWarning.mockResolvedValue(scan('warn', { accepted_by: 'root' }));
    await open();
    await fireEvent.input(screen.getByTestId('reason'), { target: { value: 'reviewed' } });

    await fireEvent.click(screen.getByTestId('accept-btn'));

    await waitFor(() => expect(api.acceptWarning).toHaveBeenCalledWith('c1', 'reviewed'));
  });

  it('an accepted warning enables the install button', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'needs_review', scans: [scan('warn', { accepted_by: 'root', accepted_reason: 'reviewed' })] }));
    await open();
    await fireEvent.input(screen.getByTestId('reason'), { target: { value: 'ok' } });

    expect((screen.getByTestId('promote-btn') as HTMLButtonElement).disabled).toBe(false);
    expect(screen.getByTestId('skill-detail').textContent).toContain('accepted by root');
  });

  it('shows the server reason when an install is refused', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'verified', scans: [scan('pass')] }));
    api.promoteEntry.mockRejectedValue(new Error("a skill named 'pdf-tools' is already installed from a different source entry"));
    await open();
    await fireEvent.input(screen.getByTestId('reason'), { target: { value: 'ok' } });

    await fireEvent.click(screen.getByTestId('promote-btn'));

    expect((await screen.findByTestId('detail-error')).textContent).toContain('already installed');
  });

  it('an installed skill shows who installed it and offers no further install', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'installed', promoted_by: 'root', scans: [scan('pass')] }));
    await open();

    expect(screen.getByTestId('installed-note').textContent).toContain('root');
    expect(screen.queryByTestId('promote-btn')).toBeNull();
    expect(screen.queryByTestId('scan-btn')).toBeNull();
  });

  it('prevents a double click from sending two requests', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'verified', scans: [scan('pass')] }));
    let release: (v: unknown) => void = () => {};
    api.promoteEntry.mockReturnValue(new Promise((r) => (release = r)));
    await open();
    await fireEvent.input(screen.getByTestId('reason'), { target: { value: 'ok' } });
    const button = screen.getByTestId('promote-btn');

    await fireEvent.click(button);
    await fireEvent.click(button);

    expect(api.promoteEntry).toHaveBeenCalledTimes(1);
    release({ status: 'installed' });
  });
});
