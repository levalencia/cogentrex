import { beforeEach, describe, expect, it, vi } from 'vitest';
vi.mock('$lib/auth', () => ({ authenticatedFetch: vi.fn() }));
import { authenticatedFetch } from '$lib/auth';
import {
  STATUS_LABEL,
  NEED_STATE_LABEL,
  SORT_OPTIONS,
  SOURCE_ERROR_LABEL,
  acceptWarning,
  addSource,
  buildCatalogQuery,
  deleteSource,
  describeSync,
  sharedNames,
  shortPath,
  isValidRepo,
  listSources,
  relativeTime,
  syncSource,
  type Source,
  canPromote,
  canTrial,
  getSuggestedSources,
  addSuggestedSources,
  getFacets,
  buildFacetsQuery,
  STATUS_CHIP_ORDER,
  runTrial,
  TRIAL_SCOPE_LABEL,
  getEntry,
  getRequirements,
  listCatalog,
  getIndexStatus,
  indexBatch,
  describeSearch,
  listTags,
  promoteEntry,
  provenanceLine,
  scanEntry,
  type CatalogItem,
} from './skills-admin';

const fetchMock = vi.mocked(authenticatedFetch);
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

beforeEach(() => fetchMock.mockReset());

const item = (over: Partial<CatalogItem> = {}): CatalogItem => ({
  catalog_id: 'c1',
  display_name: 'pdf-tools',
  description: 'd',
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

const source = (over: Partial<Source> = {}): Source => ({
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

describe('buildCatalogQuery', () => {
  it('uses the defaults when nothing is chosen', () => {
    expect(buildCatalogQuery({})).toBe('limit=25&offset=0');
  });

  it('adds only the filters that are set', () => {
    expect(buildCatalogQuery({ tag: 'seo', status: 'verified' })).toBe(
      'limit=25&offset=0&tag=seo&status=verified',
    );
  });

  it('encodes free text so a & or # cannot change the query', () => {
    expect(buildCatalogQuery({ q: 'a&b #c' })).toContain('q=a%26b%20%23c');
  });

  it('ignores blank filters', () => {
    expect(buildCatalogQuery({ q: '   ', tag: '', collection: '' })).toBe('limit=25&offset=0');
  });

  it('clamps paging to what the server accepts', () => {
    expect(buildCatalogQuery({ limit: 5000, offset: -3 })).toBe('limit=1000&offset=0');
    expect(buildCatalogQuery({ limit: 0 })).toBe('limit=1&offset=0');
  });

  it('trims the text filter and caps it at 500 characters', () => {
    expect(buildCatalogQuery({ q: '  hi  ' })).toContain('q=hi');
    expect(buildCatalogQuery({ q: 'x'.repeat(900) })).toContain('q=' + 'x'.repeat(500));
    expect(buildCatalogQuery({ q: 'x'.repeat(900) })).not.toContain('x'.repeat(501));
  });
});

describe('listCatalog', () => {
  it('returns the page the server sent', async () => {
    fetchMock.mockResolvedValue(json({ items: [item()], total: 1, limit: 25, offset: 0 }));

    const page = await listCatalog({});

    expect(page.total).toBe(1);
    expect(page.items[0].display_name).toBe('pdf-tools');
    expect(fetchMock.mock.calls[0][0]).toBe('/api/skills-admin/catalog?limit=25&offset=0');
  });

  it('turns a 403 into a message that says who may use the page', async () => {
    fetchMock.mockResolvedValue(json({ detail: 'Administrator access required' }, 403));

    await expect(listCatalog({})).rejects.toThrow(/administrator/i);
  });

  it('survives a malformed body without throwing a TypeError', async () => {
    fetchMock.mockResolvedValue(json({ unexpected: true }));

    expect(await listCatalog({})).toEqual({ items: [], total: 0, limit: 25, offset: 0, terms: [], match: '', mode: 'words', fallbackReason: null });
  });

  it('reports a server failure with its status code', async () => {
    fetchMock.mockResolvedValue(json({}, 500));

    await expect(listCatalog({})).rejects.toThrow(/500/);
  });
});

describe('listTags', () => {
  it('returns tags with counts', async () => {
    fetchMock.mockResolvedValue(json({ items: [{ tag: 'seo', count: 3 }] }));

    expect(await listTags()).toEqual([{ tag: 'seo', count: 3 }]);
  });

  it('returns an empty list on a malformed body', async () => {
    fetchMock.mockResolvedValue(json({}));

    expect(await listTags()).toEqual([]);
  });
});

describe('getEntry / getRequirements', () => {
  it('encodes the id so a slash cannot escape the path', async () => {
    fetchMock.mockResolvedValue(json({ catalog_id: 'a/b' }));

    await getEntry('a/b ?');

    expect(fetchMock.mock.calls[0][0]).toBe('/api/skills-admin/catalog/a%2Fb%20%3F');
  });

  it('turns a 404 into "not found"', async () => {
    fetchMock.mockResolvedValue(json({}, 404));

    await expect(getEntry('x')).rejects.toThrow(/not found/i);
  });

  it('asks for the requirements of ONE named project', async () => {
    fetchMock.mockResolvedValue(json({ project_id: 'alpha', ready: true, needs: [] }));

    await getRequirements('c1', 'alpha');

    expect(fetchMock.mock.calls[0][0]).toBe(
      '/api/skills-admin/catalog/c1/requirements?project_id=alpha',
    );
  });

  it('encodes the project name', async () => {
    fetchMock.mockResolvedValue(json({ needs: [] }));

    await getRequirements('c1', 'a b');

    expect(String(fetchMock.mock.calls[0][0])).toContain('project_id=a%20b');
  });
});

describe('scan, accept and promote', () => {
  it('scan posts and returns the verdict and the new status', async () => {
    fetchMock.mockResolvedValue(json({ verdict: 'pass', status: 'verified', findings: [] }));

    const result = await scanEntry('c1');

    expect(result.status).toBe('verified');
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ method: 'POST' });
  });

  it('promote sends the reason as JSON', async () => {
    fetchMock.mockResolvedValue(json({ status: 'installed', installed_revision_id: 'r1' }));

    await promoteEntry('c1', 'clear gain');

    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(init.method).toBe('POST');
    expect(JSON.parse(String(init.body))).toEqual({ reason: 'clear gain' });
  });

  it('promote trims the reason', async () => {
    fetchMock.mockResolvedValue(json({ status: 'installed' }));

    await promoteEntry('c1', '  ok  ');

    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      reason: 'ok',
    });
  });

  it('promote refuses a blank reason BEFORE calling the server', async () => {
    await expect(promoteEntry('c1', '   ')).rejects.toThrow(/reason/i);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('a 409 carries the server code and message so the page can show why', async () => {
    fetchMock.mockResolvedValue(
      json({ detail: { code: 'warning_not_accepted', message: 'accept the warning first' } }, 409),
    );

    await expect(promoteEntry('c1', 'ok')).rejects.toMatchObject({
      code: 'warning_not_accepted',
      message: 'accept the warning first',
    });
  });

  it('accept-warning posts the reason and refuses a blank one locally', async () => {
    await expect(acceptWarning('c1', '')).rejects.toThrow(/reason/i);
    expect(fetchMock).not.toHaveBeenCalled();
    fetchMock.mockResolvedValue(json({ accepted_by: 'root' }));

    await acceptWarning('c1', 'reviewed');

    expect(String(fetchMock.mock.calls[0][0])).toBe('/api/skills-admin/catalog/c1/accept-warning');
  });
});

describe('canPromote (mirrors the server rules; the server still decides)', () => {
  it('is false for an entry that was never scanned', () => {
    expect(canPromote('imported', [])).toBe(false);
  });

  it('is true for a verified entry', () => {
    expect(canPromote('verified', [{ verdict: 'pass', accepted_by: null }])).toBe(true);
  });

  it('is false for a blocked entry, whatever else is true', () => {
    expect(canPromote('blocked', [{ verdict: 'pass', accepted_by: 'x' }])).toBe(false);
  });

  it('is false for a warning that nobody accepted', () => {
    expect(canPromote('needs_review', [{ verdict: 'warn', accepted_by: null }])).toBe(false);
  });

  it('is true for a warning someone accepted', () => {
    expect(canPromote('needs_review', [{ verdict: 'warn', accepted_by: 'root' }])).toBe(true);
  });

  it('is false for an entry that is already installed', () => {
    expect(canPromote('installed', [{ verdict: 'pass', accepted_by: null }])).toBe(false);
  });

  it('looks at the NEWEST scan only', () => {
    const scans = [
      { verdict: 'pass', accepted_by: null },
      { verdict: 'dangerous', accepted_by: null },
    ];
    expect(canPromote('verified', scans)).toBe(true); // newest is a pass
    expect(canPromote('verified', [...scans].reverse())).toBe(false); // newest is dangerous
  });
});

describe('labels', () => {
  it('has a plain label for every status the server can send', () => {
    for (const s of ['imported', 'needs_review', 'blocked', 'verified', 'installed']) {
      expect(STATUS_LABEL[s as keyof typeof STATUS_LABEL]).toBeTruthy();
    }
  });

  it('has a plain label for every need state', () => {
    for (const s of ['ready', 'missing', 'blocked', 'unavailable']) {
      expect(NEED_STATE_LABEL[s as keyof typeof NEED_STATE_LABEL]).toBeTruthy();
    }
  });

  it('never calls an unscanned skill "safe"', () => {
    expect(STATUS_LABEL.imported.toLowerCase()).not.toContain('safe');
    expect(STATUS_LABEL.verified.toLowerCase()).not.toContain('safe');
  });
});

describe('provenanceLine', () => {
  it('shows the declared author and licence when they exist', () => {
    expect(
      provenanceLine(item({ declared_author: 'Ada', declared_license: 'MIT', provenance_quality: 'declared' })),
    ).toBe('Ada · MIT');
  });

  it('says "author unknown" instead of inventing one', () => {
    expect(provenanceLine(item())).toBe('Author unknown · licence not declared');
  });

  it('shows only what is declared', () => {
    expect(provenanceLine(item({ declared_license: 'MIT' }))).toBe('Author unknown · MIT');
    expect(provenanceLine(item({ declared_author: 'Ada' }))).toBe('Ada · licence not declared');
  });
});


describe('buildCatalogQuery: source and sort', () => {
  it('adds the source and the sort only when chosen', () => {
    expect(buildCatalogQuery({ sourceId: 's1', sort: '-name' })).toBe('limit=25&offset=0&source_id=s1&sort=-name');
  });

  it('leaves the default sort out of the query', () => {
    expect(buildCatalogQuery({ sort: 'name' })).toBe('limit=25&offset=0');
  });

  it('keeps the special "none" source for entries that came from the command line', () => {
    expect(buildCatalogQuery({ sourceId: 'none' })).toContain('source_id=none');
  });

  it('refuses a sort the server would refuse, instead of sending it', () => {
    expect(buildCatalogQuery({ sort: 'name;drop' as never })).toBe('limit=25&offset=0');
  });

  it('offers exactly the sorts the server accepts, each with a label', () => {
    expect(SORT_OPTIONS.map((o) => o.value)).toEqual(['relevance', 'name', '-name', 'source', '-source', 'status', 'imported', '-imported']);
    expect(SORT_OPTIONS.every((o) => o.label.length > 0)).toBe(true);
  });
});

describe('isValidRepo (mirrors the server; the server still decides)', () => {
  it.each(['o/r', 'levalencia/agent-god-mode', 'mattpocock/skills', 'o/c_d.e', 'A1/B2', 'a-b/c'])('accepts %s', (v) =>
    expect(isValidRepo(v)).toBe(true),
  );

  it.each(['', 'noslash', 'a/b/c', 'evil.com/x/y', 'https://github.com/o/r', 'o/r?x=1', 'o/..', 'a.b/c', 'o/r.git', 'o /r', '-o/r', 'o/-r', 'x'.repeat(101) + '/r'])(
    'rejects %j',
    (v) => expect(isValidRepo(v)).toBe(false),
  );

  it('trims surrounding whitespace', () => {
    expect(isValidRepo('  o/r  ')).toBe(true);
  });
});

describe('sources API', () => {
  it('lists sources', async () => {
    fetchMock.mockResolvedValue(json({ items: [source()], total: 1, limit: 100, offset: 0 }));

    const page = await listSources();

    expect(page.items[0].repo).toBe('levalencia/agent-god-mode');
    expect(fetchMock.mock.calls[0][0]).toBe('/api/skills-admin/sources');
  });

  it('survives a malformed body', async () => {
    fetchMock.mockResolvedValue(json({ nope: true }));

    expect(await listSources()).toEqual({ items: [], total: 0, limit: 100, offset: 0 });
  });

  it('registers a source with only a repo and a ref', async () => {
    fetchMock.mockResolvedValue(json(source(), 201));

    const result = await addSource('  levalencia/agent-god-mode ', '  dev ');

    expect(result.created).toBe(true);
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(JSON.parse(String(init.body))).toEqual({ repo: 'levalencia/agent-god-mode', ref: 'dev' });
  });

  it('says "already registered" on a 200 instead of "created"', async () => {
    fetchMock.mockResolvedValue(json(source(), 200));

    expect((await addSource('o/r')).created).toBe(false);
  });

  it('defaults the ref to main', async () => {
    fetchMock.mockResolvedValue(json(source(), 201));

    await addSource('o/r');

    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({ repo: 'o/r', ref: 'main' });
  });

  it('refuses an invalid repository BEFORE calling the server', async () => {
    await expect(addSource('evil.com/x/y')).rejects.toThrow(/owner\/name/);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('syncs one source and returns what happened', async () => {
    fetchMock.mockResolvedValue(json({ ok: true, commit: 'a'.repeat(40), total: 3, created: 2, already_present: 0, skipped: 1, failed: 0, skip_reasons: { no_frontmatter: 1 }, duplicate_names: 0, error_code: null, source_id: 's1' }));

    const result = await syncSource('s1');

    expect(result.created).toBe(2);
    const init = fetchMock.mock.calls[0][1] as RequestInit;
    expect(fetchMock.mock.calls[0][0]).toBe('/api/skills-admin/sources/s1/sync');
    expect(init.method).toBe('POST');
    expect(JSON.parse(String(init.body))).toEqual({});
  });

  it('turns a 409 into "already running" so the page can say it', async () => {
    fetchMock.mockResolvedValue(json({ detail: { code: 'sync_running', message: 'A sync of this source is already running.' } }, 409));

    await expect(syncSource('s1')).rejects.toMatchObject({ status: 409, code: 'sync_running' });
  });

  it('encodes the source id', async () => {
    fetchMock.mockResolvedValue(json({ ok: true }));

    await syncSource('a/b ?');

    expect(fetchMock.mock.calls[0][0]).toBe('/api/skills-admin/sources/a%2Fb%20%3F/sync');
  });

  it('deletes a source and reports how many skills were kept', async () => {
    fetchMock.mockResolvedValue(json({ id: 's1', entries_detached: 2 }));

    expect((await deleteSource('s1')).entries_detached).toBe(2);
    expect((fetchMock.mock.calls[0][1] as RequestInit).method).toBe('DELETE');
  });

  it('turns a 404 into "not found"', async () => {
    fetchMock.mockResolvedValue(json({}, 404));

    await expect(deleteSource('x')).rejects.toThrow(/not found/i);
  });
});

describe('describeSync', () => {
  it('says "never synced" for a new source', () => {
    expect(describeSync(source())).toBe('Never synced');
  });

  it('shows the short commit and the counts after a good sync', () => {
    const text = describeSync(source({ last_status: 'ok', last_commit: 'fa638b97a18f'.padEnd(40, '0'), importable: 2586, skipped: 56, total_files: 2642, last_synced_at: new Date().toISOString() }));

    expect(text).toContain('fa638b9');
    expect(text).toContain('2,586 importable');
    expect(text).toContain('56 skipped');
  });

  it('explains a failure with a plain reason, never a raw code', () => {
    const text = describeSync(source({ last_status: 'failed', last_error_code: 'rate_limit' }));

    expect(text).toContain('rate limit');
    expect(text).not.toContain('rate_limit');
  });

  it('keeps the last good commit visible next to a later failure', () => {
    const text = describeSync(source({ last_status: 'failed', last_error_code: 'network', last_commit: 'abcdef1'.padEnd(40, '0'), importable: 5 }));

    expect(text).toContain('abcdef1');
  });

  it('has a plain label for every code the server can send', () => {
    for (const code of ['network', 'http', 'rate_limit', 'redirect', 'too_large', 'files', 'unpacked', 'ratio', 'archive', 'commit', 'repository', 'ref', 'partial', 'internal']) {
      expect(SOURCE_ERROR_LABEL[code]).toBeTruthy();
    }
  });

  it('falls back to a generic message for a code it has never seen', () => {
    expect(describeSync(source({ last_status: 'failed', last_error_code: 'brand_new' }))).toContain('failed');
  });
});

describe('relativeTime', () => {
  const now = new Date('2026-12-03T12:00:00Z');

  it.each([
    ['2026-12-03T11:59:30Z', 'just now'],
    ['2026-12-03T11:55:00Z', '5 minutes ago'],
    ['2026-12-03T11:00:00Z', '1 hour ago'],
    ['2026-12-03T06:00:00Z', '6 hours ago'],
    ['2026-12-02T12:00:00Z', 'yesterday'],
    ['2026-11-26T12:00:00Z', '7 days ago'],
  ])('%s is %s', (iso, expected) => expect(relativeTime(iso, now)).toBe(expected));

  it('does not invent a time for nothing', () => {
    expect(relativeTime(null, now)).toBe('never');
    expect(relativeTime('not a date', now)).toBe('unknown');
  });

  it('never says a time in the future', () => {
    expect(relativeTime('2026-12-04T12:00:00Z', now)).toBe('just now');
  });
});


describe('canTrial (mirrors the server rules; the server still decides)', () => {
  it('is false for an entry that was never scanned', () => {
    expect(canTrial('imported', [])).toBe(false);
  });
  it('is true for a verified entry', () => {
    expect(canTrial('verified', [{ verdict: 'pass', accepted_by: null }])).toBe(true);
  });
  it('is TRUE for an installed entry (unlike install, trying is still useful)', () => {
    expect(canTrial('installed', [{ verdict: 'pass', accepted_by: null }])).toBe(true);
  });
  it('is false for a blocked entry, whatever else is true', () => {
    expect(canTrial('blocked', [{ verdict: 'pass', accepted_by: 'x' }])).toBe(false);
  });
  it('is false for a warning nobody accepted and true once accepted', () => {
    expect(canTrial('needs_review', [{ verdict: 'warn', accepted_by: null }])).toBe(false);
    expect(canTrial('needs_review', [{ verdict: 'warn', accepted_by: 'root' }])).toBe(true);
  });
  it('is false when the newest scan is dangerous', () => {
    expect(canTrial('verified', [{ verdict: 'dangerous', accepted_by: null }])).toBe(false);
  });
});

describe('runTrial', () => {
  const ok = {
    skill: { catalog_id: 'c1', name: 'pdf-tools', status: 'verified', content_hash: 'h'.repeat(64), instruction_bytes: 40 },
    with_skill: { output: 'A', input_tokens: 10, output_tokens: 3, elapsed_ms: 5 },
    without_skill: { output: 'B', input_tokens: 4, output_tokens: 3, elapsed_ms: 4 },
    scope: 'single_turn_no_tools_no_references',
    persisted: false,
  };

  it('posts only the prompt to the trial route', async () => {
    fetchMock.mockResolvedValue(json(ok));

    const result = await runTrial('c1', 'Summarise this.');

    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain('/catalog/c1/trial');
    expect((init as RequestInit).method).toBe('POST');
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ prompt: 'Summarise this.' });
    expect(result.with_skill.output).toBe('A');
  });

  it('refuses a blank prompt without calling the server', async () => {
    await expect(runTrial('c1', '   ')).rejects.toThrow(/prompt/i);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('refuses a prompt over 4000 characters without calling the server', async () => {
    await expect(runTrial('c1', 'x'.repeat(4001))).rejects.toThrow(/4000/);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('turns a refusal into a readable error carrying the status', async () => {
    fetchMock.mockResolvedValue(
      json({ detail: { code: 'not_scanned', message: 'scan the skill before trying it' } }, 409),
    );

    await expect(runTrial('c1', 'hi')).rejects.toMatchObject({ status: 409 });
  });

  it('says plainly what a trial does not cover', () => {
    expect(TRIAL_SCOPE_LABEL).toMatch(/one model turn/i);
    expect(TRIAL_SCOPE_LABEL).toMatch(/no tools/i);
  });
});


describe('facets (the counts on the filter chips)', () => {
  const body = {
    total: 3,
    status: [{ value: 'imported', count: 2 }, { value: 'verified', count: 1 }],
    sources: [{ id: 's1', repo: 'acme/skills', ref: 'main', count: 3 }],
    no_source: 1,
  };

  it('asks with the same filters as the list, minus paging and sort', () => {
    const query = buildFacetsQuery({ q: 'pdf', tag: 'docs', status: 'verified', sourceId: 's1', limit: 24, offset: 48, sort: '-name' });

    expect(query).toBe('tag=docs&status=verified&q=pdf&source_id=s1');
  });

  it('sends nothing when no filter is set', () => {
    expect(buildFacetsQuery({})).toBe('');
  });

  it('reads the counts from the facets route', async () => {
    fetchMock.mockResolvedValue(json(body));

    const facets = await getFacets({ sourceId: 's1' });

    expect(String(fetchMock.mock.calls[0][0])).toContain('/facets?source_id=s1');
    expect(facets.total).toBe(3);
    expect(facets.status).toEqual(body.status);
    expect(facets.sources[0].repo).toBe('acme/skills');
    expect(facets.no_source).toBe(1);
  });

  it('survives a malformed body with safe empty values', async () => {
    fetchMock.mockResolvedValue(json({ nonsense: true }));

    expect(await getFacets({})).toEqual({ total: 0, status: [], sources: [], no_source: 0 });
  });

  it('turns a server refusal into a readable error', async () => {
    fetchMock.mockResolvedValue(json({ detail: 'x' }, 403));

    await expect(getFacets({})).rejects.toMatchObject({ status: 403 });
  });

  it('lists the statuses in the order a skill moves through them', () => {
    expect(STATUS_CHIP_ORDER).toEqual(['imported', 'needs_review', 'blocked', 'verified', 'installed']);
  });
});


describe('suggested sources', () => {
  const list = {
    items: [
      { repo: 'anthropics/skills', ref: 'main', why: 'reference', registered: true },
      { repo: 'huggingface/skills', ref: 'main', why: 'ml', registered: false },
    ],
    registered: 1,
    missing: 1,
  };

  it('reads the curated list with what is already registered', async () => {
    fetchMock.mockResolvedValue(json(list));

    const result = await getSuggestedSources();

    expect(String(fetchMock.mock.calls[0][0])).toContain('/suggested-sources');
    expect(result.items).toHaveLength(2);
    expect(result.missing).toBe(1);
  });

  it('survives a malformed body with safe empty values', async () => {
    fetchMock.mockResolvedValue(json({ nonsense: 1 }));

    expect(await getSuggestedSources()).toEqual({ items: [], registered: 0, missing: 0 });
  });

  it('adds every missing suggestion with an empty body', async () => {
    fetchMock.mockResolvedValue(json({ added: 19, already_registered: 1, failed: 0 }));

    const result = await addSuggestedSources();

    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain('/suggested-sources/add');
    expect((init as RequestInit).method).toBe('POST');
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({});
    expect(result.added).toBe(19);
  });

  it('adds one suggestion by repository', async () => {
    fetchMock.mockResolvedValue(json({ added: 1, already_registered: 0, failed: 0 }));

    await addSuggestedSources('huggingface/skills');

    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({ repo: 'huggingface/skills' });
  });

  it('turns a refusal into a readable error', async () => {
    fetchMock.mockResolvedValue(json({ detail: 'x' }, 403));

    await expect(addSuggestedSources()).rejects.toMatchObject({ status: 403 });
  });
});

describe('rate limit', () => {
  it('turns a 429 into a plain message with the wait time', async () => {
    const { listSources } = await import('./skills-admin');
    const { authenticatedFetch } = await import('$lib/auth');
    vi.mocked(authenticatedFetch).mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: { error: 'rate_limit_exceeded', message: 'Request rate limit exceeded', retry_after: 17 } }), { status: 429 }),
    );

    await expect(listSources()).rejects.toMatchObject({ status: 429, message: expect.stringContaining('17 seconds') });
  });
});

describe('search mode and relevance', () => {
  it('sends the mode only when it is not the default', () => {
    expect(buildCatalogQuery({ q: 'python', mode: 'semantic' })).toContain('mode=semantic');
    expect(buildCatalogQuery({ q: 'python', mode: 'words' })).not.toContain('mode=');
    expect(buildCatalogQuery({ q: 'python' })).not.toContain('mode=');
  });

  it('does not send a mode without a query, because there is nothing to rank', () => {
    expect(buildCatalogQuery({ mode: 'semantic' })).not.toContain('mode=');
  });

  it('accepts relevance as a sort', () => {
    expect(buildCatalogQuery({ q: 'x', sort: 'relevance' })).toContain('sort=relevance');
  });

  it('offers relevance first in the sort options', () => {
    expect(SORT_OPTIONS[0].value).toBe('relevance');
  });

  it('reads how the server understood the query', async () => {
    fetchMock.mockResolvedValueOnce(
      json({ items: [], total: 0, limit: 25, offset: 0, terms: ['python'], match: 'any', mode: 'words', fallback_reason: null }),
    );

    const page = await listCatalog({ q: 'python' });

    expect(page.terms).toEqual(['python']);
    expect(page.match).toBe('any');
    expect(page.mode).toBe('words');
    expect(page.fallbackReason).toBeNull();
  });

  it('defaults the new fields when an older server does not send them', async () => {
    fetchMock.mockResolvedValueOnce(json({ items: [], total: 0, limit: 25, offset: 0 }));

    const page = await listCatalog({});

    expect(page.terms).toEqual([]);
    expect(page.match).toBe('');
    expect(page.mode).toBe('words');
    expect(page.fallbackReason).toBeNull();
  });
});

describe('describeSearch', () => {
  const page = (over: object) => ({ items: [], total: 3, limit: 25, offset: 0, terms: [], match: '', mode: 'words' as const, fallbackReason: null, ...over });

  it('says nothing without a query', () => {
    expect(describeSearch(page({}), '')).toBe('');
  });

  it('says every word matched', () => {
    expect(describeSearch(page({ terms: ['python', 'logg'], match: 'all' }), 'python logging')).toBe('Every word matched: python, logg.');
  });

  it('says it fell back to the best partial matches', () => {
    expect(describeSearch(page({ terms: ['python', 'svelte'], match: 'any' }), 'x')).toBe('No skill has every word, so these match some of: python, svelte. Best first.');
  });

  it('says what was found by meaning', () => {
    expect(describeSearch(page({ mode: 'semantic' }), 'x')).toBe('Ranked by meaning, closest first.');
  });

  it('explains each reason the meaning search was not used', () => {
    expect(describeSearch(page({ fallbackReason: 'not_indexed' }), 'x')).toContain('not indexed yet');
    expect(describeSearch(page({ fallbackReason: 'no_real_provider' }), 'x')).toContain('real embedding provider');
    expect(describeSearch(page({ fallbackReason: 'no_close_match' }), 'x')).toContain('found nothing close enough');
  });
});

describe('the meaning index', () => {
  it('reads the cost without spending anything', async () => {
    fetchMock.mockResolvedValueOnce(json({ total: 5670, indexed: 0, pending: 5670, characters: 900000, approx_tokens: 300000, model: 'm', usable: true }));

    const status = await getIndexStatus();

    expect(fetchMock).toHaveBeenCalledWith('/api/skills-admin/catalog/index');
    expect(status.pending).toBe(5670);
    expect(status.approxTokens).toBe(300000);
    expect(status.usable).toBe(true);
  });

  it('indexes one bounded batch', async () => {
    fetchMock.mockResolvedValueOnce(json({ embedded: 100, failed: 0, remaining: 5570 }));

    const report = await indexBatch(100);

    const [url, init] = fetchMock.mock.calls.at(-1)!;
    expect(url).toBe('/api/skills-admin/catalog/index');
    expect(JSON.parse(String((init as RequestInit).body))).toEqual({ limit: 100 });
    expect(report).toEqual({ embedded: 100, failed: 0, remaining: 5570 });
  });

  it('turns a refusal into the server message', async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: { code: 'no_real_provider', message: 'needs a real provider' } }, 409));

    await expect(indexBatch(10)).rejects.toThrow('needs a real provider');
  });
});

describe('sharedNames and shortPath: telling same-named skills apart', () => {
  const it1 = (id: string, name: string, path = 'a/SKILL.md', repo = 'o/r') =>
    ({ catalog_id: id, display_name: name, path, repo }) as never;

  it('lists a name only when two different entries carry it', () => {
    const items = [it1('1', 'clean-architecture', 'x/SKILL.md'), it1('2', 'clean-architecture', 'y/SKILL.md'), it1('3', 'pdf')];
    expect([...sharedNames(items)]).toEqual(['clean-architecture']);
  });

  it('ignores the case of the name', () => {
    expect(sharedNames([it1('1', 'Foo'), it1('2', 'foo', 'b/SKILL.md')]).size).toBe(1);
  });

  it('does not count the same entry twice', () => {
    expect(sharedNames([it1('1', 'foo'), it1('1', 'foo')]).size).toBe(0);
  });

  it('is empty for an empty list', () => {
    expect(sharedNames([]).size).toBe(0);
  });

  it('shortPath drops the file name and keeps the folder', () => {
    expect(shortPath('skills/clean-architecture-nestjs/SKILL.md')).toBe('skills/clean-architecture-nestjs');
    expect(shortPath('SKILL.md')).toBe('(repository root)');
    expect(shortPath('a/b/skill.md')).toBe('a/b');
  });
});
