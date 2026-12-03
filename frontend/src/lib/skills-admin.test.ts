import { beforeEach, describe, expect, it, vi } from 'vitest';
vi.mock('$lib/auth', () => ({ authenticatedFetch: vi.fn() }));
import { authenticatedFetch } from '$lib/auth';
import {
  STATUS_LABEL,
  NEED_STATE_LABEL,
  acceptWarning,
  buildCatalogQuery,
  canPromote,
  getEntry,
  getRequirements,
  listCatalog,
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

    expect(await listCatalog({})).toEqual({ items: [], total: 0, limit: 25, offset: 0 });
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
