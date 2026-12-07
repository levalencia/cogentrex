import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({
  listSources: vi.fn(),
  addSource: vi.fn(),
  syncSource: vi.fn(),
  deleteSource: vi.fn(),
  listCatalog: vi.fn(),
  getIndexStatus: vi.fn(),
  indexBatch: vi.fn(),
  listTags: vi.fn(),
  getEntry: vi.fn(),
  getRequirements: vi.fn(),
  scanEntry: vi.fn(),
  acceptWarning: vi.fn(),
  promoteEntry: vi.fn(),
  runTrial: vi.fn(),
  getFacets: vi.fn(),
  getSuggestedSources: vi.fn(),
  addSuggestedSources: vi.fn(),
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
  source_id: null,
  source_repo: null,
  ...over,
});

const src = (over: Record<string, unknown> = {}) => ({
  id: 's1',
  host: 'github.com',
  repo: 'levalencia/agent-god-mode',
  ref: 'main',
  url: 'https://github.com/levalencia/agent-god-mode',
  created_by: 'root',
  created_at: '2026-12-03T10:00:00Z',
  last_status: 'never',
  last_commit: null,
  last_synced_at: null,
  last_error_code: null,
  total_files: 0,
  importable: 0,
  skipped: 0,
  entries: 0,
  installed: 0,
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
  api.listCatalog.mockResolvedValue({ items: [item()], total: 1, limit: 24, offset: 0, terms: [], match: '', mode: 'words', fallbackReason: null });
  api.listTags.mockResolvedValue([{ tag: 'pdf', count: 1 }]);
  api.getIndexStatus.mockResolvedValue({ total: 5670, indexed: 0, pending: 5670, characters: 900000, approxTokens: 300000, model: 'text-embedding-3-small', usable: true });
  api.listSources.mockResolvedValue({ items: [], total: 0, limit: 100, offset: 0 });
  api.getEntry.mockResolvedValue(detail());
  api.getRequirements.mockResolvedValue(readyReq);
  api.getSuggestedSources.mockResolvedValue({ items: [{ repo: 'anthropics/skills', ref: 'main', why: 'reference skills', registered: true }, { repo: 'huggingface/skills', ref: 'main', why: 'ml and datasets', registered: false }, { repo: 'obra/superpowers', ref: 'main', why: 'methodology', registered: false }], registered: 1, missing: 2 });
  api.getFacets.mockResolvedValue({ total: 5, status: [{ value: 'imported', count: 3 }, { value: 'verified', count: 1 }, { value: 'installed', count: 1 }], sources: [{ id: 's1', repo: 'acme/skills', ref: 'main', count: 4 }], no_source: 1 });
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


describe('sources panel', () => {
  const withSources = (...s: ReturnType<typeof src>[]) => api.listSources.mockResolvedValue({ items: s, total: s.length, limit: 100, offset: 0 });

  it('explains what a source is when there are none, and offers to add one', async () => {
    render(Page);

    const panel = await screen.findByTestId('sources-panel');

    expect(panel.textContent).toContain('No sources yet');
    expect(panel.textContent).toContain('owner/name');
    expect(screen.getByTestId('source-repo-input')).toBeTruthy();
  });

  it('lists each source with its repo, branch and an honest sync line', async () => {
    withSources(src({ last_status: 'ok', last_commit: 'fa638b97a18f'.padEnd(40, '0'), importable: 2586, skipped: 56, total_files: 2642, last_synced_at: new Date().toISOString(), entries: 2586 }));
    render(Page);

    const row = await screen.findByTestId('source-row');

    expect(row.textContent).toContain('levalencia/agent-god-mode');
    expect(row.textContent).toContain('main');
    expect(row.textContent).toContain('fa638b9');
    expect(row.textContent).toContain('2,586 importable');
  });

  it('says "Never synced" for a new source and offers Sync', async () => {
    withSources(src());
    render(Page);

    const row = await screen.findByTestId('source-row');

    expect(row.textContent).toContain('Never synced');
    expect(within(row).getByRole('button', { name: /sync/i })).toBeTruthy();
  });

  it('every source button\'s accessible name STARTS with its visible text (label in name)', async () => {
    withSources(src({ last_status: 'ok', last_commit: 'a'.repeat(40), last_synced_at: new Date().toISOString() }));
    render(Page);
    const row = await screen.findByTestId('source-row');

    for (const button of within(row).getAllByRole('button') as HTMLButtonElement[]) {
      const visible = (button.textContent ?? '').trim();
      const name = button.getAttribute('aria-label') ?? visible;
      expect(name.startsWith(visible), `"${name}" should start with "${visible}"`).toBe(true);
    }
    expect(within(row).getByRole('button', { name: /^Sync again/ })).toBeTruthy();
  });

  it('links each source to GitHub so you can see where it came from', async () => {
    withSources(src());
    render(Page);

    const link = (await screen.findByTestId('source-row')).querySelector('a') as HTMLAnchorElement;

    expect(link.href).toBe('https://github.com/levalencia/agent-god-mode');
    expect(link.rel).toContain('noopener');
  });

  it('keeps Add disabled for a name the server would refuse, and says why', async () => {
    render(Page);
    await screen.findByTestId('sources-panel');

    await fireEvent.input(screen.getByTestId('source-repo-input'), { target: { value: 'evil.com/x/y' } });

    expect((screen.getByTestId('source-add') as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId('source-repo-help').textContent).toContain('owner/name');
  });

  it('adds a source, refreshes the list and says it was added', async () => {
    api.addSource.mockResolvedValue({ source: src(), created: true });
    render(Page);
    await screen.findByTestId('sources-panel');
    api.listSources.mockResolvedValue({ items: [src()], total: 1, limit: 100, offset: 0 });

    await fireEvent.input(screen.getByTestId('source-repo-input'), { target: { value: 'levalencia/agent-god-mode' } });
    await fireEvent.click(screen.getByTestId('source-add'));

    await waitFor(() => expect(api.addSource).toHaveBeenCalledWith('levalencia/agent-god-mode', 'main'));
    expect((await screen.findByTestId('source-notice')).textContent).toContain('added');
    expect(await screen.findByTestId('source-row')).toBeTruthy();
  });

  it('says "already registered" instead of "added" when the server says so', async () => {
    api.addSource.mockResolvedValue({ source: src(), created: false });
    render(Page);
    await screen.findByTestId('sources-panel');

    await fireEvent.input(screen.getByTestId('source-repo-input'), { target: { value: 'o/r' } });
    await fireEvent.click(screen.getByTestId('source-add'));

    expect((await screen.findByTestId('source-notice')).textContent).toContain('already');
  });

  it('syncs a source and reports exactly what happened, in numbers', async () => {
    withSources(src());
    api.syncSource.mockResolvedValue({ ok: true, source_id: 's1', commit: 'a'.repeat(40), total: 3, created: 2, already_present: 0, skipped: 1, failed: 0, skip_reasons: { no_frontmatter: 1 }, duplicate_names: 0, error_code: null });
    render(Page);
    const row = await screen.findByTestId('source-row');

    await fireEvent.click(within(row).getByRole('button', { name: /sync/i }));

    await waitFor(() => expect(api.syncSource).toHaveBeenCalledWith('s1'));
    const notice = await screen.findByTestId('source-notice');
    expect(notice.textContent).toContain('2 new');
    expect(notice.textContent).toContain('1 skipped');
    expect(notice.textContent).toContain('Nothing was scanned or installed');
  });

  it('reloads the catalog after a sync so the new skills appear', async () => {
    withSources(src());
    api.syncSource.mockResolvedValue({ ok: true, source_id: 's1', commit: 'a'.repeat(40), total: 1, created: 1, already_present: 0, skipped: 0, failed: 0, skip_reasons: {}, duplicate_names: 0, error_code: null });
    render(Page);
    const row = await screen.findByTestId('source-row');
    api.listCatalog.mockClear();

    await fireEvent.click(within(row).getByRole('button', { name: /sync/i }));

    await waitFor(() => expect(api.listCatalog).toHaveBeenCalled());
  });

  it('does not reload the suggestions or the sources list more than once after a sync', async () => {
    withSources(src());
    api.syncSource.mockResolvedValue({ ok: true, source_id: 's1', commit: 'a'.repeat(40), total: 1, created: 1, already_present: 0, skipped: 0, failed: 0, skip_reasons: {}, duplicate_names: 0, error_code: null });
    render(Page);
    const row = await screen.findByTestId('source-row');
    api.getSuggestedSources.mockClear();
    api.listSources.mockClear();

    await fireEvent.click(within(row).getByRole('button', { name: /sync/i }));
    await waitFor(() => expect(api.listSources).toHaveBeenCalled());

    // a sync changes which sources exist? No: the suggestion list cannot change, so it is not refetched
    expect(api.getSuggestedSources).not.toHaveBeenCalled();
    expect(api.listSources).toHaveBeenCalledTimes(1);
  });

  it('shows a failed sync as a failure with a plain reason, never as success', async () => {
    withSources(src());
    api.syncSource.mockResolvedValue({ ok: false, source_id: 's1', commit: null, total: 0, created: 0, already_present: 0, skipped: 0, failed: 0, skip_reasons: {}, duplicate_names: 0, error_code: 'rate_limit' });
    render(Page);
    const row = await screen.findByTestId('source-row');

    await fireEvent.click(within(row).getByRole('button', { name: /sync/i }));

    const notice = await screen.findByTestId('source-notice');
    expect(notice.getAttribute('data-tone')).toBe('bad');
    expect(notice.textContent).toContain('rate limit');
    expect(notice.textContent).not.toContain('rate_limit');
  });

  it('says "already syncing" for a 409 instead of a generic error', async () => {
    withSources(src());
    const { SkillsAdminError } = await import('$lib/skills-admin');
    api.syncSource.mockRejectedValue(new SkillsAdminError('A sync of this source is already running.', 409, 'sync_running'));
    render(Page);
    const row = await screen.findByTestId('source-row');

    await fireEvent.click(within(row).getByRole('button', { name: /sync/i }));

    expect((await screen.findByTestId('source-notice')).textContent).toContain('already running');
  });

  it('disables Sync while it runs, so a double click sends one request', async () => {
    withSources(src());
    let release: (v: unknown) => void = () => {};
    api.syncSource.mockReturnValue(new Promise((r) => (release = r)));
    render(Page);
    const row = await screen.findByTestId('source-row');
    const button = within(row).getByRole('button', { name: /sync/i }) as HTMLButtonElement;

    await fireEvent.click(button);
    await fireEvent.click(button);

    expect(api.syncSource).toHaveBeenCalledTimes(1);
    expect(button.disabled).toBe(true);
    release({ ok: true, source_id: 's1', commit: 'a'.repeat(40), total: 0, created: 0, already_present: 0, skipped: 0, failed: 0, skip_reasons: {}, duplicate_names: 0, error_code: null });
  });

  it('shows the confirmation inside the row you clicked, not at the end of a long list', async () => {
    withSources(src({ id: 's1', repo: 'a/one' }), src({ id: 's2', repo: 'b/two' }), src({ id: 's3', repo: 'c/three' }));
    render(Page);
    const rows = await screen.findAllByTestId('source-row');

    await fireEvent.click(within(rows[1]).getByRole('button', { name: /remove/i }));

    const confirm = screen.getByTestId('source-confirm');
    expect(rows[1].contains(confirm)).toBe(true);
    expect(confirm.textContent).toContain('b/two');
    expect(screen.getAllByTestId('source-confirm')).toHaveLength(1);
  });

  it('removes a source only after confirming, and says the skills are kept', async () => {
    withSources(src({ entries: 5 }));
    api.deleteSource.mockResolvedValue({ id: 's1', entries_detached: 5 });
    render(Page);
    const row = await screen.findByTestId('source-row');

    await fireEvent.click(within(row).getByRole('button', { name: /remove/i }));
    expect(api.deleteSource).not.toHaveBeenCalled();
    expect(screen.getByTestId('source-confirm').textContent).toContain('5 skills');
    expect(screen.getByTestId('source-confirm').textContent).toContain('kept');
    await fireEvent.click(screen.getByRole('button', { name: /yes, remove/i }));

    await waitFor(() => expect(api.deleteSource).toHaveBeenCalledWith('s1'));
  });

  it('cancelling the confirmation removes nothing', async () => {
    withSources(src());
    render(Page);
    const row = await screen.findByTestId('source-row');

    await fireEvent.click(within(row).getByRole('button', { name: /remove/i }));
    await fireEvent.click(screen.getByRole('button', { name: /cancel/i }));

    expect(api.deleteSource).not.toHaveBeenCalled();
    expect(screen.queryByTestId('source-confirm')).toBeNull();
  });

  it('filtering by a source narrows the catalog to it', async () => {
    withSources(src());
    render(Page);
    const row = await screen.findByTestId('source-row');

    await fireEvent.click(within(row).getByRole('button', { name: /show skills/i }));

    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ sourceId: 's1', offset: 0 })));
  });

  it('a failed list of sources does not break the catalog below it', async () => {
    api.listSources.mockRejectedValue(new Error('Could not load the sources (500)'));
    render(Page);

    expect(await screen.findByTestId('skill-card')).toBeTruthy();
    expect((await screen.findByTestId('sources-error')).textContent).toContain('500');
  });
});

describe('source filter and sort on the catalog', () => {
  it('offers a source filter listing every registered source plus the command line', async () => {
    api.listSources.mockResolvedValue({ items: [src(), src({ id: 's2', repo: 'mattpocock/skills' })], total: 2, limit: 100, offset: 0 });
    render(Page);
    await screen.findByTestId('skill-card');

    const select = (await screen.findByTestId('skills-source')) as HTMLSelectElement;

    expect([...select.options].map((o) => o.textContent?.trim())).toEqual(['Any source', 'levalencia/agent-god-mode', 'mattpocock/skills', 'Command line imports']);
  });

  it('choosing a source sends it to the server and starts again from page one', async () => {
    api.listSources.mockResolvedValue({ items: [src()], total: 1, limit: 100, offset: 0 });
    render(Page);
    await screen.findByTestId('skill-card');

    await fireEvent.change(await screen.findByTestId('skills-source'), { target: { value: 's1' } });

    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ sourceId: 's1', offset: 0 })));
  });

  it('choosing "Command line imports" sends the special none value', async () => {
    api.listSources.mockResolvedValue({ items: [src()], total: 1, limit: 100, offset: 0 });
    render(Page);
    await screen.findByTestId('skill-card');

    await fireEvent.change(await screen.findByTestId('skills-source'), { target: { value: 'none' } });

    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ sourceId: 'none' })));
  });

  it('offers every sort and sends the chosen one', async () => {
    render(Page);
    await screen.findByTestId('skill-card');
    const select = screen.getByTestId('skills-sort') as HTMLSelectElement;

    expect([...select.options].map((o) => o.textContent?.trim())).toContain('Needs attention first');
    await fireEvent.change(select, { target: { value: '-imported' } });

    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ sort: '-imported', offset: 0 })));
  });

  it('shows each skill\'s source on its card, and "command line" when it has none', async () => {
    api.listCatalog.mockResolvedValue({
      items: [item({ catalog_id: 'c1', display_name: 'from-github', source_id: 's1', source_repo: 'levalencia/agent-god-mode' }), item({ catalog_id: 'c2', display_name: 'from-cli' })],
      total: 2,
      limit: 24,
      offset: 0,
    });
    render(Page);

    const cards = await screen.findAllByTestId('skill-card');

    expect(cards[0].textContent).toContain('levalencia/agent-god-mode');
    expect(cards[1].textContent).toContain('command line');
  });
});

describe('inline actions on a card', () => {
  it('an unscanned skill offers Verify right on the card, without opening it', async () => {
    api.scanEntry.mockResolvedValue({ ...scan('pass'), status: 'verified' });
    render(Page);
    const card = await screen.findByTestId('skill-card');

    await fireEvent.click(within(card).getByRole('button', { name: /verify/i }));

    await waitFor(() => expect(api.scanEntry).toHaveBeenCalledWith('c1'));
  });

  it('clicking Verify on a card does not also select it', async () => {
    api.scanEntry.mockResolvedValue({ ...scan('pass'), status: 'verified' });
    render(Page);
    const card = await screen.findByTestId('skill-card');

    await fireEvent.click(within(card).getByRole('button', { name: /verify/i }));
    await waitFor(() => expect(api.scanEntry).toHaveBeenCalled());

    expect(api.getEntry).not.toHaveBeenCalled();
  });

  it('shows the scan verdict on the card after verifying, with the right tone', async () => {
    api.scanEntry.mockResolvedValue({ ...scan('dangerous'), status: 'blocked' });
    api.listCatalog.mockResolvedValueOnce({ items: [item()], total: 1, limit: 24, offset: 0 }).mockResolvedValue({ items: [item({ status: 'blocked' })], total: 1, limit: 24, offset: 0 });
    render(Page);
    const card = await screen.findByTestId('skill-card');

    await fireEvent.click(within(card).getByRole('button', { name: /verify/i }));

    const after = await screen.findByTestId('skill-card');
    await waitFor(() => expect(after.getAttribute('data-status')).toBe('blocked'));
    expect(within(after).queryByRole('button', { name: /verify/i })).toBeNull();
    expect(within(after).queryByRole('button', { name: /install/i })).toBeNull();
  });

  it('a verified skill offers "Review and install", which opens the detail where the reason is typed', async () => {
    api.listCatalog.mockResolvedValue({ items: [item({ status: 'verified' })], total: 1, limit: 24, offset: 0 });
    api.getEntry.mockResolvedValue(detail({ status: 'verified', scans: [scan('pass')] }));
    render(Page);
    const card = await screen.findByTestId('skill-card');

    await fireEvent.click(within(card).getByRole('button', { name: /review and install/i }));

    await screen.findByTestId('detail-status');
    expect(api.promoteEntry).not.toHaveBeenCalled(); // installing never happens from a card: a reason is required
    expect(screen.getByTestId('reason')).toBeTruthy();
  });

  it('a skill that needs review offers no install shortcut on the card', async () => {
    api.listCatalog.mockResolvedValue({ items: [item({ status: 'needs_review' })], total: 1, limit: 24, offset: 0 });
    render(Page);
    const card = await screen.findByTestId('skill-card');

    expect(within(card).queryByRole('button', { name: /install/i })).toBeNull();
    expect(within(card).getByRole('button', { name: /read the warnings/i })).toBeTruthy();
  });

  it('an installed skill shows no action, only its state', async () => {
    api.listCatalog.mockResolvedValue({ items: [item({ status: 'installed' })], total: 1, limit: 24, offset: 0 });
    render(Page);
    const card = await screen.findByTestId('skill-card');

    // The only button is the skill's name (the keyboard path to open it); there is no ACTION to take.
    const names = within(card).getAllByRole('button').map((b) => b.textContent?.trim());
    expect(names).toEqual(['pdf-tools']);
  });

  it('a card action disables itself while it runs', async () => {
    let release: (v: unknown) => void = () => {};
    api.scanEntry.mockReturnValue(new Promise((r) => (release = r)));
    render(Page);
    const card = await screen.findByTestId('skill-card');
    const button = within(card).getByRole('button', { name: /verify/i }) as HTMLButtonElement;

    await fireEvent.click(button);
    await fireEvent.click(button);

    expect(api.scanEntry).toHaveBeenCalledTimes(1);
    release({ ...scan('pass'), status: 'verified' });
  });

  it('a failed inline verify shows the error on the page, not silently', async () => {
    api.scanEntry.mockRejectedValue(new Error('Could not scan the skill (500)'));
    render(Page);
    const card = await screen.findByTestId('skill-card');

    await fireEvent.click(within(card).getByRole('button', { name: /verify/i }));

    expect((await screen.findByTestId('card-error')).textContent).toContain('500');
  });
});


describe('the playground (try a skill before enabling it)', () => {
  const trialResult = {
    skill: { catalog_id: 'c1', name: 'pdf-tools', status: 'verified', content_hash: 'd'.repeat(64), instruction_bytes: 2048 },
    with_skill: { output: 'THREE BULLETS', input_tokens: 120, output_tokens: 20, elapsed_ms: 900 },
    without_skill: { output: 'A LONG PARAGRAPH', input_tokens: 30, output_tokens: 80, elapsed_ms: 700 },
    scope: 'single_turn_no_tools_no_references',
    persisted: false,
  };

  it('is not offered for a skill that was never scanned', async () => {
    await open();

    expect(screen.queryByTestId('trial-panel')).toBeNull();
  });

  it('is not offered for a dangerous skill', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'blocked', scans: [scan('dangerous')] }));
    await open();

    expect(screen.queryByTestId('trial-panel')).toBeNull();
  });

  it('is offered for a verified skill, even before it is installed', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'verified', scans: [scan('pass')] }));
    await open();

    expect(screen.getByTestId('trial-panel')).toBeTruthy();
  });

  it('is offered for an installed skill too', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'installed', scans: [scan('pass')], promoted_by: 'root' }));
    await open();

    expect(screen.getByTestId('trial-panel')).toBeTruthy();
  });

  it('cannot run with an empty prompt', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'verified', scans: [scan('pass')] }));
    await open();

    expect((screen.getByTestId('trial-run') as HTMLButtonElement).disabled).toBe(true);
  });

  it('runs the prompt and shows both answers side by side with their numbers', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'verified', scans: [scan('pass')] }));
    api.runTrial.mockResolvedValue(trialResult);
    await open();

    await fireEvent.input(screen.getByTestId('trial-prompt'), { target: { value: 'Summarise this PDF.' } });
    await fireEvent.click(screen.getByTestId('trial-run'));

    await waitFor(() => expect(api.runTrial).toHaveBeenCalledWith('c1', 'Summarise this PDF.'));
    const withSkill = await screen.findByTestId('trial-with');
    const without = screen.getByTestId('trial-without');
    expect(withSkill.textContent).toContain('THREE BULLETS');
    expect(withSkill.textContent).toContain('120');
    expect(without.textContent).toContain('A LONG PARAGRAPH');
    expect(without.textContent).toContain('80');
  });

  it('states what the trial does NOT cover, and that nothing was saved', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'verified', scans: [scan('pass')] }));
    api.runTrial.mockResolvedValue(trialResult);
    await open();

    await fireEvent.input(screen.getByTestId('trial-prompt'), { target: { value: 'hi' } });
    await fireEvent.click(screen.getByTestId('trial-run'));

    const scope = await screen.findByTestId('trial-scope');
    expect(scope.textContent).toMatch(/one model turn/i);
    expect(scope.textContent).toMatch(/no tools/i);
    expect(scope.textContent).toMatch(/nothing was saved|not saved/i);
  });

  it('identifies the revision by its hash, because names collide', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'verified', scans: [scan('pass')] }));
    api.runTrial.mockResolvedValue(trialResult);
    await open();

    await fireEvent.input(screen.getByTestId('trial-prompt'), { target: { value: 'hi' } });
    await fireEvent.click(screen.getByTestId('trial-run'));

    expect((await screen.findByTestId('trial-hash')).textContent).toContain('d'.repeat(12));
  });

  it('shows the server reason when the trial is refused', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'verified', scans: [scan('pass')] }));
    api.runTrial.mockRejectedValue(new Error('scan the skill before trying it'));
    await open();

    await fireEvent.input(screen.getByTestId('trial-prompt'), { target: { value: 'hi' } });
    await fireEvent.click(screen.getByTestId('trial-run'));

    expect((await screen.findByTestId('trial-error')).textContent).toContain('scan the skill');
  });

  it('prevents a double click from sending two requests', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'verified', scans: [scan('pass')] }));
    let release: (v: unknown) => void = () => {};
    api.runTrial.mockReturnValue(new Promise((r) => (release = r)));
    await open();
    await fireEvent.input(screen.getByTestId('trial-prompt'), { target: { value: 'hi' } });

    await fireEvent.click(screen.getByTestId('trial-run'));
    await fireEvent.click(screen.getByTestId('trial-run'));
    release(trialResult);

    await waitFor(() => expect(api.runTrial).toHaveBeenCalledTimes(1));
  });

  it('clears the previous answer when another skill is opened', async () => {
    api.getEntry.mockResolvedValue(detail({ status: 'verified', scans: [scan('pass')] }));
    api.runTrial.mockResolvedValue(trialResult);
    await open();
    await fireEvent.input(screen.getByTestId('trial-prompt'), { target: { value: 'hi' } });
    await fireEvent.click(screen.getByTestId('trial-run'));
    await screen.findByTestId('trial-with');

    api.getEntry.mockResolvedValue(detail({ catalog_id: 'c2', display_name: 'other', status: 'verified', scans: [scan('pass')] }));
    await fireEvent.click(await screen.findByTestId('skill-card'));

    await waitFor(() => expect(screen.queryByTestId('trial-with')).toBeNull());
  });
});


describe('filter chips with counts', () => {
  it('shows a chip per status with its count, and "All" with the total', async () => {
    render(Page);

    const all = await screen.findByTestId('chip-status-all');
    expect(all.textContent).toContain('All');
    expect(all.textContent).toContain('5');
    expect(screen.getByTestId('chip-status-imported').textContent).toContain('Imported, not scanned');
    expect(screen.getByTestId('chip-status-imported').textContent).toContain('3');
    expect(screen.getByTestId('chip-status-verified').textContent).toContain('1');
    expect(screen.queryByTestId('chip-status-blocked')).toBeNull(); // zero skills: no chip clutter
  });

  it('clicking a status chip filters the list by it and marks the chip as pressed', async () => {
    render(Page);

    const chip = await screen.findByTestId('chip-status-verified');
    await fireEvent.click(chip);

    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ status: 'verified' })));
    expect(screen.getByTestId('chip-status-verified').getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByTestId('chip-status-all').getAttribute('aria-pressed')).toBe('false');
  });

  it('"All" clears the status filter', async () => {
    render(Page);
    await fireEvent.click(await screen.findByTestId('chip-status-verified'));

    await fireEvent.click(screen.getByTestId('chip-status-all'));

    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ status: '' })));
  });

  it('shows a chip per source with its count, plus the command line', async () => {
    render(Page);

    expect((await screen.findByTestId('chip-source-s1')).textContent).toContain('acme/skills');
    expect(screen.getByTestId('chip-source-s1').textContent).toContain('4');
    expect(screen.getByTestId('chip-source-none').textContent).toContain('Command line');
    expect(screen.getByTestId('chip-source-none').textContent).toContain('1');
  });

  it('clicking a source chip filters by that source id', async () => {
    render(Page);

    await fireEvent.click(await screen.findByTestId('chip-source-s1'));

    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ sourceId: 's1' })));
  });

  it('clicking the active chip again turns the filter off', async () => {
    render(Page);
    await fireEvent.click(await screen.findByTestId('chip-source-s1'));

    await fireEvent.click(screen.getByTestId('chip-source-s1'));

    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ sourceId: '' })));
  });

  it('reloads the counts whenever a filter changes, with that filter', async () => {
    render(Page);
    await fireEvent.click(await screen.findByTestId('chip-source-s1'));

    await waitFor(() => expect(api.getFacets).toHaveBeenLastCalledWith(expect.objectContaining({ sourceId: 's1' })));
  });

  it('keeps the list usable when the counts cannot be loaded', async () => {
    api.getFacets.mockRejectedValue(new Error('boom'));
    render(Page);

    expect(await screen.findByTestId('skill-card')).toBeTruthy();
    expect(screen.queryByTestId('chip-status-all')).toBeNull();
  });

  it('the dropdowns still work and stay in step with the chips', async () => {
    render(Page);
    await fireEvent.click(await screen.findByTestId('chip-status-verified'));

    expect((screen.getByTestId('skills-status') as HTMLSelectElement).value).toBe('verified');
  });

  it('refreshes the counts after a scan changes a status', async () => {
    api.scanEntry.mockResolvedValue({ ...scan('pass'), status: 'verified' });
    await open();
    const before = api.getFacets.mock.calls.length;

    await fireEvent.click(screen.getByTestId('scan-btn'));

    await waitFor(() => expect(api.getFacets.mock.calls.length).toBeGreaterThan(before));
  });
});


describe('suggested sources', () => {
  it('offers the suggestions that are not registered yet, with the reason for each', async () => {
    render(Page);

    const panel = await screen.findByTestId('suggested-panel');
    expect(within(panel).getByText('huggingface/skills')).toBeTruthy();
    expect(panel.textContent).toContain('ml and datasets');
    expect(within(panel).queryByText('anthropics/skills')).toBeNull(); // already registered: not offered again
  });

  it('says how many are missing on the add-all button', async () => {
    render(Page);

    expect((await screen.findByTestId('suggested-add-all')).textContent).toContain('2');
  });

  it('adding all calls the server once, tells what was added and reloads the sources', async () => {
    api.addSuggestedSources.mockResolvedValue({ added: 2, already_registered: 1, failed: 0 });
    render(Page);

    await fireEvent.click(await screen.findByTestId('suggested-add-all'));

    await waitFor(() => expect(api.addSuggestedSources).toHaveBeenCalledTimes(1));
    expect(api.addSuggestedSources).toHaveBeenCalledWith();
    expect((await screen.findByTestId('source-notice')).textContent).toContain('2 sources added');
    expect(api.listSources.mock.calls.length).toBeGreaterThan(1);
  });

  it('says plainly that registering downloads and imports nothing', async () => {
    render(Page);

    expect((await screen.findByTestId('suggested-panel')).textContent).toMatch(/downloads nothing|nothing is downloaded/i);
  });

  it('adding one suggestion sends only that repository', async () => {
    api.addSuggestedSources.mockResolvedValue({ added: 1, already_registered: 0, failed: 0 });
    render(Page);

    await fireEvent.click(await screen.findByTestId('suggested-add-huggingface/skills'));

    await waitFor(() => expect(api.addSuggestedSources).toHaveBeenCalledWith('huggingface/skills'));
  });

  it('hides the panel when everything is already registered', async () => {
    api.getSuggestedSources.mockResolvedValue({ items: [{ repo: 'anthropics/skills', ref: 'main', why: 'x', registered: true }], registered: 1, missing: 0 });
    render(Page);
    await screen.findByTestId('skill-card');

    expect(screen.queryByTestId('suggested-panel')).toBeNull();
  });

  it('keeps the page usable when the suggestions cannot load', async () => {
    api.getSuggestedSources.mockRejectedValue(new Error('boom'));
    render(Page);

    expect(await screen.findByTestId('skill-card')).toBeTruthy();
    expect(screen.queryByTestId('suggested-panel')).toBeNull();
  });

  it('shows the server reason when adding fails', async () => {
    api.addSuggestedSources.mockRejectedValue(new Error('an owner can register at most 50 sources'));
    render(Page);

    await fireEvent.click(await screen.findByTestId('suggested-add-all'));

    expect((await screen.findByTestId('source-notice')).textContent).toContain('at most 50');
  });

  it('prevents a double click from sending two requests', async () => {
    let release: (v: unknown) => void = () => {};
    api.addSuggestedSources.mockReturnValue(new Promise((r) => (release = r)));
    render(Page);
    const button = await screen.findByTestId('suggested-add-all');

    await fireEvent.click(button);
    await fireEvent.click(button);
    release({ added: 2, already_registered: 0, failed: 0 });

    await waitFor(() => expect(api.addSuggestedSources).toHaveBeenCalledTimes(1));
  });
});


describe('searching by words and by meaning', () => {
  const search = async (text: string) => {
    const box = screen.getByTestId('skills-search');
    await fireEvent.input(box, { target: { value: text } });
    await fireEvent.keyDown(box, { key: 'Enter' });
  };

  it('asks for relevance order when there is a query', async () => {
    render(Page);
    await screen.findByTestId('skill-card');

    await search('software engineering');

    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ q: 'software engineering', sort: 'relevance' })));
  });

  it('keeps the chosen sort when the person picked one', async () => {
    render(Page);
    await screen.findByTestId('skill-card');
    await fireEvent.change(screen.getByTestId('skills-sort'), { target: { value: '-name' } });

    await search('python');

    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ sort: '-name' })));
  });

  it('tells the person how the query was understood', async () => {
    api.listCatalog.mockResolvedValue({ items: [item()], total: 1, limit: 24, offset: 0, terms: ['python', 'svelte'], match: 'any', mode: 'words', fallbackReason: null });
    render(Page);
    await screen.findByTestId('skill-card');

    await search('python and svelte');

    expect((await screen.findByTestId('search-explain')).textContent).toContain('No skill has every word');
  });

  it('shows no explanation when nothing was searched', async () => {
    render(Page);
    await screen.findByTestId('skill-card');

    expect(screen.queryByTestId('search-explain')).toBeNull();
  });

  it('offers a by-meaning toggle that sends the mode', async () => {
    render(Page);
    await screen.findByTestId('skill-card');

    await fireEvent.click(screen.getByTestId('mode-semantic'));
    await search('start a python and svelte project');

    await waitFor(() => expect(api.listCatalog).toHaveBeenLastCalledWith(expect.objectContaining({ mode: 'semantic' })));
  });

  it('shows the similarity of each result found by meaning', async () => {
    api.listCatalog.mockResolvedValue({ items: [item({ similarity: 0.4123 })], total: 1, limit: 24, offset: 0, terms: [], match: '', mode: 'semantic', fallbackReason: null });
    render(Page);
    await screen.findByTestId('skill-card');

    await search('python');

    expect((await screen.findByTestId('similarity')).textContent).toContain('41%');
  });

  it('says plainly when the meaning search was not used', async () => {
    api.listCatalog.mockResolvedValue({ items: [item()], total: 1, limit: 24, offset: 0, terms: ['python'], match: 'all', mode: 'words', fallbackReason: 'not_indexed' });
    render(Page);
    await screen.findByTestId('skill-card');

    await search('python');

    expect((await screen.findByTestId('search-explain')).textContent).toContain('not indexed yet');
  });
});

describe('the meaning index panel', () => {
  const openPanel = async () => {
    render(Page);
    await screen.findByTestId('skill-card');
    await fireEvent.click(screen.getByTestId('index-open'));
    return screen.findByTestId('index-panel');
  };

  it('shows the cost before anything is spent and spends nothing by opening', async () => {
    const panel = await openPanel();

    expect(panel.textContent).toContain('5,670');
    expect(panel.textContent).toContain('300,000');
    expect(api.indexBatch).not.toHaveBeenCalled();
  });

  it('asks for confirmation, then indexes batch by batch until none remain', async () => {
    api.indexBatch
      .mockResolvedValueOnce({ embedded: 100, failed: 0, remaining: 100 })
      .mockResolvedValueOnce({ embedded: 100, failed: 0, remaining: 0 });
    await openPanel();

    await fireEvent.click(screen.getByTestId('index-start'));
    expect(api.indexBatch).not.toHaveBeenCalled();
    await fireEvent.click(screen.getByTestId('index-confirm'));

    await waitFor(() => expect(api.indexBatch).toHaveBeenCalledTimes(2));
    expect(await screen.findByTestId('index-done')).toBeTruthy();
  });

  it('can be cancelled at the confirmation step without spending', async () => {
    await openPanel();

    await fireEvent.click(screen.getByTestId('index-start'));
    await fireEvent.click(screen.getByTestId('index-cancel'));

    expect(api.indexBatch).not.toHaveBeenCalled();
  });

  it('stops and says so when a batch fails', async () => {
    api.indexBatch.mockResolvedValueOnce({ embedded: 0, failed: 100, remaining: 5670 });
    await openPanel();

    await fireEvent.click(screen.getByTestId('index-start'));
    await fireEvent.click(screen.getByTestId('index-confirm'));

    expect((await screen.findByTestId('index-error')).textContent).toContain('failed');
    expect(api.indexBatch).toHaveBeenCalledTimes(1);
  });

  it('does not offer to spend when the provider is a mock', async () => {
    api.getIndexStatus.mockResolvedValue({ total: 5, indexed: 0, pending: 5, characters: 100, approxTokens: 34, model: 'mock', usable: false });
    const panel = await openPanel();

    expect(panel.textContent).toContain('real embedding provider');
    expect(screen.queryByTestId('index-start')).toBeNull();
  });

  it('says there is nothing to do when everything is indexed', async () => {
    api.getIndexStatus.mockResolvedValue({ total: 5, indexed: 5, pending: 0, characters: 0, approxTokens: 0, model: 'm', usable: true });
    const panel = await openPanel();

    expect(panel.textContent).toContain('up to date');
    expect(screen.queryByTestId('index-start')).toBeNull();
  });

  it('shows the folder of every skill so same-named ones can be told apart', async () => {
    api.listCatalog.mockResolvedValue({
      items: [item({ catalog_id: 'a', display_name: 'clean-architecture', path: 'skills/nestjs-clean/SKILL.md' })],
      total: 1, limit: 24, offset: 0, terms: [], match: '', mode: 'words', fallbackReason: null,
    });
    render(Page);
    const card = await screen.findByTestId('skill-card');
    expect(within(card).getByTestId('card-path').textContent).toContain('skills/nestjs-clean');
    expect(within(card).queryByTestId('card-twin')).toBeNull();
  });

  it('warns on each card whose name another skill on the page also carries', async () => {
    api.listCatalog.mockResolvedValue({
      items: [
        item({ catalog_id: 'a', display_name: 'clean-architecture', path: 'one/SKILL.md' }),
        item({ catalog_id: 'b', display_name: 'clean-architecture', path: 'two/SKILL.md' }),
        item({ catalog_id: 'c', display_name: 'pdf-tools', path: 'three/SKILL.md' }),
      ],
      total: 3, limit: 24, offset: 0, terms: [], match: '', mode: 'words', fallbackReason: null,
    });
    render(Page);
    const cards = await screen.findAllByTestId('skill-card');
    expect(cards).toHaveLength(3);
    expect(within(cards[0]).getByTestId('card-twin').textContent).toContain('Same name as another skill');
    expect(within(cards[1]).getByTestId('card-twin')).toBeTruthy();
    expect(within(cards[2]).queryByTestId('card-twin')).toBeNull();
  });
});
