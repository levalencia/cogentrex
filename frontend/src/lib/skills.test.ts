import { beforeEach, describe, expect, it, vi } from 'vitest';
vi.mock('$lib/auth', () => ({ authenticatedFetch: vi.fn() }));
import { authenticatedFetch } from '$lib/auth';
import {
  SkillsApiError,
  bindSkill,
  createSkill,
  getRunSkillSelection,
  listSkillReferences,
  searchProjectSkills,
  type SkillCreateInput,
} from './skills';

const fetchMock = vi.mocked(authenticatedFetch);
const ok = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
const body = (i: number) => JSON.parse(String(fetchMock.mock.calls[i][1]?.body));

beforeEach(() => fetchMock.mockReset());

describe('bindSkill: enabled and pinned are two separate facts', () => {
  const call = (enabled: boolean, pinned: boolean) =>
    bindSkill('p', 'pkg', 'rev', 'cogentrex', enabled, pinned);

  it('sends both flags exactly as given', async () => {
    fetchMock.mockResolvedValue(ok({}));
    await call(true, false);
    expect(body(0)).toEqual({ revision_id: 'rev', revision_owner_id: 'cogentrex', enabled: true, pinned: false });
  });

  it('can pin an enabled skill', async () => {
    fetchMock.mockResolvedValue(ok({}));
    await call(true, true);
    expect(body(0)).toMatchObject({ enabled: true, pinned: true });
  });

  it('never sends a pin for a disabled skill', async () => {
    fetchMock.mockResolvedValue(ok({}));
    await call(false, true);
    expect(body(0)).toMatchObject({ enabled: false, pinned: false });
  });

  it('puts the project and package in the URL, encoded', async () => {
    fetchMock.mockResolvedValue(ok({}));
    await bindSkill('my project', 'pkg/1', 'rev', undefined, true, false);
    expect(fetchMock.mock.calls[0][0]).toBe('/api/skills/projects/my%20project/pkg%2F1');
  });
});

describe('searchProjectSkills', () => {
  it('posts the query and the project and returns the items and degraded flag', async () => {
    fetchMock.mockResolvedValue(
      ok({
        project_id: 'p',
        query: 'slow',
        degraded: true,
        items: [
          {
            capability_id: 'cogentrex.performance-analysis',
            revision_id: 'r1',
            package_id: 'k1',
            name: 'performance-analysis',
            description: 'Measure',
            score: 90,
            reason: 'vector:0.90',
            similarity: 0.9,
            pinned: false,
            enabled: true,
          },
        ],
      }),
    );

    const result = await searchProjectSkills('p', 'slow', 5);

    expect(result.degraded).toBe(true);
    expect(result.items[0].capability_id).toBe('cogentrex.performance-analysis');
    expect(fetchMock.mock.calls[0][0]).toBe('/api/skills/project-search');
    expect(body(0)).toEqual({ query: 'slow', project_id: 'p', limit: 5 });
  });

  it('trims the query and refuses an empty one without calling the server', async () => {
    await expect(searchProjectSkills('p', '   ')).rejects.toThrow(/type a word/i);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('truncates a very long query to what the server accepts', async () => {
    fetchMock.mockResolvedValue(ok({ items: [], degraded: false }));
    await searchProjectSkills('p', 'x'.repeat(900));
    expect(body(0).query.length).toBe(500);
  });

  it('treats a missing items list as no results', async () => {
    fetchMock.mockResolvedValue(ok({}));
    expect((await searchProjectSkills('p', 'x')).items).toEqual([]);
  });

  it('turns a failure into a SkillsApiError with the status', async () => {
    fetchMock.mockResolvedValue(ok({ detail: { code: 'rate_limit_exceeded' } }, 429));
    await expect(searchProjectSkills('p', 'x')).rejects.toMatchObject({
      status: 429,
      code: 'rate_limit_exceeded',
    });
  });
});

describe('createSkill', () => {
  const input: SkillCreateInput = {
    name: 'house-style',
    description: 'Apply the house style',
    content: 'Write short sentences.',
    tags: ['writing'],
    triggers: ['house style'],
    negative_triggers: [],
    references: [{ path: 'references/a.md', content: 'A' }],
  };

  it('posts the whole structured skill, files included', async () => {
    fetchMock.mockResolvedValue(ok({ id: 'k' }, 201));
    await createSkill(input);
    expect(fetchMock.mock.calls[0][0]).toBe('/api/skills');
    // every non-empty list is sent; the empty `negative_triggers` is left out
    const { negative_triggers: _empty, ...sent } = input;
    expect(body(0)).toEqual(sent);
  });

  it('omits empty lists the server treats as absent', async () => {
    fetchMock.mockResolvedValue(ok({ id: 'k' }, 201));
    await createSkill({ name: 'a', description: 'b', content: 'c' });
    expect(body(0)).toEqual({ name: 'a', description: 'b', content: 'c' });
  });

  it('surfaces the invalid-skill message from the server', async () => {
    fetchMock.mockResolvedValue(
      ok({ detail: { code: 'invalid_skill', message: 'duplicate reference path: a.md' } }, 422),
    );
    await expect(createSkill(input)).rejects.toThrow('duplicate reference path: a.md');
  });

  it('sends the reason that unlocks a scan warning, and only when there is one', async () => {
    fetchMock.mockImplementation(async () => ok({ id: 'k' }, 201)); // a FRESH response per call: a body reads once
    await createSkill({ name: 'a', description: 'b', content: 'c', accept_warnings_reason: '  reviewed  ' });
    await createSkill({ name: 'a', description: 'b', content: 'c', accept_warnings_reason: '   ' });

    expect(body(0)).toMatchObject({ accept_warnings_reason: 'reviewed' });
    expect(body(1)).not.toHaveProperty('accept_warnings_reason');
  });

  it('keeps the scan findings and code from a blocked skill so the page can show them', async () => {
    const findings = [{ kind: 'prompt-override', severity: 'critical', file: 'SKILL.md', line: 2, excerpt: 'Ignore previous', documentation: false }];
    fetchMock.mockResolvedValue(
      ok({ detail: { code: 'skill_blocked', verdict: 'dangerous', message: 'The safety scan found a dangerous pattern.', findings } }, 422),
    );

    await expect(createSkill(input)).rejects.toMatchObject({
      status: 422,
      code: 'skill_blocked',
      verdict: 'dangerous',
      findings,
    });
  });

  it('keeps the findings from a warning too, with the 409 code', async () => {
    fetchMock.mockResolvedValue(
      ok({ detail: { code: 'skill_warning', verdict: 'warn', message: 'Read them, then confirm.', findings: [{ kind: 'excessive-permissions', severity: 'high', file: 'SKILL.md', line: 1, excerpt: 'run any command', documentation: false }] } }, 409),
    );

    await expect(createSkill(input)).rejects.toMatchObject({ status: 409, code: 'skill_warning', verdict: 'warn' });
  });

  it('tolerates a refusal whose findings are missing or malformed', async () => {
    fetchMock.mockResolvedValue(ok({ detail: { code: 'skill_warning', message: 'm', findings: 'nope' } }, 409));

    await expect(createSkill(input)).rejects.toMatchObject({ findings: [] });
  });

  it('says plainly that creating needs an administrator on 403', async () => {
    fetchMock.mockResolvedValue(ok({ detail: 'Administrator access required' }, 403));
    await expect(createSkill(input)).rejects.toThrow(/administrator/i);
  });
});

describe('listSkillReferences', () => {
  it('returns the file paths and sizes', async () => {
    fetchMock.mockResolvedValue(ok({ items: [{ path: 'a.md', byte_count: 3 }] }));
    expect(await listSkillReferences('pkg/1')).toEqual([{ path: 'a.md', byte_count: 3 }]);
    expect(fetchMock.mock.calls[0][0]).toBe('/api/skills/pkg%2F1/references');
  });
});

describe('getRunSkillSelection', () => {
  it('reads the selection for one run', async () => {
    fetchMock.mockResolvedValue(
      ok({
        run_id: 'r',
        project_id: 'default',
        enabled_skills: 2,
        snapshot_available: true,
        selected: [{ name: 'cogentrex.code-review', revision_id: 'x', reason: 'trigger:code review', how: 'matched' }],
        rejected: [{ name: 'cogentrex.deploy-safety' }],
        summary: '1 of 2 enabled skills used in project default.',
      }),
    );

    const selection = await getRunSkillSelection('run/1');

    expect(selection?.selected[0].how).toBe('matched');
    expect(fetchMock.mock.calls[0][0]).toBe('/api/runs/run%2F1/skill-selection');
  });

  it('returns null for a run that does not exist so the UI can stay quiet', async () => {
    fetchMock.mockResolvedValue(ok({ detail: 'Run not found' }, 404));
    expect(await getRunSkillSelection('missing')).toBeNull();
  });

  it('still throws for a server error', async () => {
    fetchMock.mockResolvedValue(new Response('boom', { status: 500 }));
    await expect(getRunSkillSelection('r')).rejects.toBeInstanceOf(SkillsApiError);
  });
});
