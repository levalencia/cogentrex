import { beforeEach, describe, expect, it, vi } from 'vitest';
vi.mock('$lib/auth', () => ({ authenticatedFetch: vi.fn() }));
import { authenticatedFetch } from '$lib/auth';
import {
  PROJECT_ID_PATTERN,
  createProject,
  isValidProjectId,
  listProjects,
  normalizeProjectId,
} from './projects';

const fetchMock = vi.mocked(authenticatedFetch);
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

beforeEach(() => fetchMock.mockReset());

describe('project id rules (mirror the backend)', () => {
  it.each(['a', 'A1', 'my.project', 'my_project', 'my-project', 'a'.repeat(100), 'skill-test'])(
    'accepts %s',
    (value) => expect(isValidProjectId(value)).toBe(true),
  );

  it.each([
    '',
    ' ',
    'has space',
    'slash/inside',
    'semi;colon',
    'ünïcode',
    'a'.repeat(101),
    '.',
    '..',
    '-lead',
    '_lead',
  ])('rejects %j', (value) => expect(isValidProjectId(value)).toBe(false));

  it('trims surrounding whitespace before validating', () => {
    expect(normalizeProjectId('  skill-test  ')).toBe('skill-test');
    expect(isValidProjectId('  skill-test  ')).toBe(true);
  });

  it('normalising an empty value gives an empty string, never "default"', () => {
    expect(normalizeProjectId('   ')).toBe('');
  });

  it('exposes the same pattern the backend uses', () => {
    expect(PROJECT_ID_PATTERN.source).toBe('^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$');
  });

  it('never accepts a non-string', () => {
    expect(isValidProjectId(5 as unknown as string)).toBe(false);
    expect(isValidProjectId(null as unknown as string)).toBe(false);
    expect(isValidProjectId(undefined as unknown as string)).toBe(false);
  });
});

describe('projects client', () => {
  it('lists projects from the API, default first as the server orders them', async () => {
    fetchMock.mockResolvedValueOnce(
      json({
        items: [
          { project_id: 'default', is_default: true, enabled_skills: 2, created_at: null },
          { project_id: 'alpha', is_default: false, enabled_skills: 0, created_at: '2026-12-02' },
        ],
      }),
    );

    const projects = await listProjects();

    expect(projects.map((p) => p.project_id)).toEqual(['default', 'alpha']);
    expect(fetchMock.mock.calls[0][0]).toBe('/api/projects');
  });

  it('falls back to just the default project when the list is missing or malformed', async () => {
    fetchMock.mockResolvedValueOnce(json({}));
    expect((await listProjects()).map((p) => p.project_id)).toEqual(['default']);
    fetchMock.mockResolvedValueOnce(json({ items: 'nope' }));
    expect((await listProjects()).map((p) => p.project_id)).toEqual(['default']);
  });

  it('propagates a failure to list instead of pretending there is only a default', async () => {
    fetchMock.mockResolvedValueOnce(new Response('nope', { status: 500 }));
    await expect(listProjects()).rejects.toThrow();
  });

  it('creates a project with a trimmed name and reports whether it was new', async () => {
    fetchMock.mockResolvedValueOnce(
      json({ project_id: 'skill-test', is_default: false, enabled_skills: 0, created_at: 'x', created: true }, 201),
    );

    const result = await createProject('  skill-test  ');

    expect(result.created).toBe(true);
    expect(result.project.project_id).toBe('skill-test');
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('/api/projects');
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toEqual({ project_id: 'skill-test' });
  });

  it('reports an existing project as not created', async () => {
    fetchMock.mockResolvedValueOnce(
      json({ project_id: 'alpha', is_default: false, enabled_skills: 1, created_at: 'x', created: false }),
    );

    expect((await createProject('alpha')).created).toBe(false);
  });

  it('refuses to send an invalid name and makes no request', async () => {
    await expect(createProject('has space')).rejects.toThrow(/letters, digits/);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('surfaces the server validation message on 422', async () => {
    fetchMock.mockResolvedValueOnce(
      json({ detail: [{ msg: 'Value error, project_id must start with a letter' }] }, 422),
    );

    await expect(createProject('ok-name')).rejects.toThrow('project_id must start with a letter');
  });

  it('gives a generic message when the server error has no detail', async () => {
    fetchMock.mockResolvedValueOnce(new Response('boom', { status: 500 }));

    await expect(createProject('ok-name')).rejects.toThrow(/could not create/i);
  });
});
