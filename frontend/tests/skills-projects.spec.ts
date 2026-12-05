import { expect, test, type Page } from '@playwright/test';

/** One in-memory backend for projects and skills, so a click changes what the next request sees. */
type Skill = { id: string; revision_id: string; name: string; description: string; enabled: boolean; pinned: boolean };

async function backend(page: Page, opts: { admin: boolean }) {
  const state = {
    projects: [{ project_id: 'default', is_default: true, enabled_skills: 0, created_at: null as string | null }],
    skills: new Map<string, Skill[]>(),
    binds: [] as unknown[],
    created: [] as unknown[],
    searches: [] as unknown[],
    chatBodies: [] as Record<string, unknown>[],
  };
  const catalog = (project: string): Skill[] => {
    if (!state.skills.has(project)) {
      state.skills.set(project, ['code-review', 'performance-analysis'].map((name) => ({
        id: `pkg-${name}`, revision_id: `rev-${name}`, name, description: `${name} description`, enabled: false, pinned: false,
      })));
    }
    return state.skills.get(project)!;
  };

  await page.addInitScript((admin) => {
    localStorage.setItem('cogentrex_token', 'test-token');
    localStorage.setItem('cogentrex_user', JSON.stringify({ id: 'u1', username: 'tester', is_admin: admin }));
  }, opts.admin);

  await page.route('**/api/projects', async (route) => {
    if (route.request().method() === 'POST') {
      const { project_id } = route.request().postDataJSON();
      const existing = state.projects.find((p) => p.project_id === project_id);
      if (!existing) state.projects.push({ project_id, is_default: false, enabled_skills: 0, created_at: 'now' });
      return route.fulfill({
        status: existing ? 200 : 201,
        contentType: 'application/json',
        body: JSON.stringify({ project_id, is_default: false, enabled_skills: 0, created_at: 'now', created: !existing }),
      });
    }
    return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ items: state.projects }) });
  });

  await page.route('**/api/skills/catalog?**', (route) => {
    const project = new URL(route.request().url()).searchParams.get('project_id') ?? 'default';
    return route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify(catalog(project).map((s) => ({
        ...s, kind: 'skill', source: 'bundled', version: '1', trust_state: 'approved', risk_classes: ['read'], revision_owner_id: 'cogentrex',
      }))),
    });
  });

  await page.route(/\/api\/skills\/projects\/([^/]+)\/(pkg-[^/]+)$/, async (route) => {
    const [, project, id] = route.request().url().match(/projects\/([^/]+)\/(pkg-[^/?]+)/)!;
    const body = route.request().postDataJSON();
    state.binds.push({ project, id, ...body });
    const skill = catalog(project).find((s) => s.id === id)!;
    skill.enabled = body.enabled;
    skill.pinned = body.enabled && body.pinned;
    const row = state.projects.find((p) => p.project_id === project);
    if (row) row.enabled_skills = catalog(project).filter((s) => s.enabled).length;
    return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ ...skill, enabled: skill.enabled, pinned: skill.pinned }) });
  });

  await page.route('**/api/skills', async (route) => {
    if (route.request().method() !== 'POST') return route.fallback();
    if (!opts.admin) return route.fulfill({ status: 403, contentType: 'application/json', body: '{"detail":"Administrator access required"}' });
    const body = route.request().postDataJSON();
    state.created.push(body);
    return route.fulfill({ status: 201, contentType: 'application/json', body: JSON.stringify({ id: 'pkg-new', name: body.name }) });
  });

  await page.route('**/api/skills/project-search', async (route) => {
    const body = route.request().postDataJSON();
    state.searches.push(body);
    const q = String(body.query).toLowerCase();
    const items = catalog(body.project_id)
      .filter((s) => s.enabled)
      .filter((s) => s.name.includes(q) || (q.includes('sluggish') && s.name === 'performance-analysis'))
      .map((s) => ({
        capability_id: `cogentrex.${s.name}`, revision_id: s.revision_id, package_id: s.id, name: s.name,
        description: s.description, score: 100, reason: q.includes('sluggish') ? 'vector:0.82' : 'trigger:' + q,
        similarity: q.includes('sluggish') ? 0.82 : null, pinned: s.pinned, enabled: true,
      }));
    return route.fulfill({ contentType: 'application/json', body: JSON.stringify({ project_id: body.project_id, query: body.query, degraded: false, items }) });
  });

  // the rest of the settings page and the chat page
  for (const [pattern, body] of [
    ['**/api/projects/*/instructions', '[]'], ['**/api/capabilities/search', '[]'], ['**/api/mcp/profiles', '[]'],
    ['**/api/mcp/servers?**', '[]'], ['**/api/conversations', '[]'], ['**/api/documents', '[]'], ['**/api/skills/catalog?**', ''],
  ] as const) {
    if (!body) continue;
    await page.route(pattern, (r) => r.fulfill({ contentType: 'application/json', body }));
  }
  await page.route('**/api/admin/health', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ llm_model: 'm' }) }));
  await page.route('**/api/admin/runtime-settings', (r) => r.fulfill({ status: 404, body: '{}' }));
  await page.route('**/api/runs?**', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ items: [] }) }));
  await page.route('**/api/logs/stream', (r) => r.fulfill({ status: 200, contentType: 'text/event-stream', body: '' }));
  await page.route('**/api/chat/history/*', (r) => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ messages: [] }) }));
  await page.route('**/api/chat/stream', async (route) => {
    state.chatBodies.push(route.request().postDataJSON());
    return route.fulfill({ status: 200, contentType: 'text/event-stream', body: 'event: token\ndata: ok\n\nevent: done\ndata: {"run_id":"run-1","iterations":1,"elapsed_ms":5}\n\n' });
  });
  await page.route('**/healthz', (r) => r.fulfill({ contentType: 'application/json', body: '{}' }));
  return state;
}

/** Open the chat and wait until the composer is usable, so a click is never lost to hydration. */
async function openChat(page: Page) {
  await page.goto('/');
  await expect(page.getByRole('textbox', { name: 'Message' })).toBeEnabled();
  await expect(page.getByRole('button', { name: 'Skills', exact: true })).toBeEnabled();
  await page.waitForLoadState('networkidle');
}

async function openPicker(page: Page) {
  const dialog = page.getByRole('dialog', { name: 'Choose skills for this message' });
  // hydration can swallow the first click; retry until the dialog is really there
  await expect(async () => {
    if ((await dialog.count()) === 0) await page.getByRole('button', { name: 'Skills', exact: true }).click();
    await expect(dialog).toBeVisible({ timeout: 1000 });
  }).toPass({ timeout: 8000 });
  return dialog;
}

test('typing a project name and pressing Enter creates it and switches to it', async ({ page }) => {
  const state = await backend(page, { admin: false });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/settings');
  await page.getByRole('button', { name: 'New project' }).click();
  const input = page.getByRole('textbox', { name: 'New project name' });

  await input.fill('skill-test');
  await expect.poll(() => state.projects.length).toBe(1); // typing alone created nothing
  await input.press('Enter');

  await expect(page.getByRole('combobox', { name: 'Project' })).toHaveValue('skill-test');
  expect(state.projects.map((p) => p.project_id)).toEqual(['default', 'skill-test']);
  expect(await page.evaluate(() => localStorage.getItem('cogentrex.active-project'))).toBe('skill-test');
  await expect(page.getByText(/Project "skill-test" created/)).toBeVisible();
  await page.screenshot({ path: 'test-results/projects-switcher.png' });
});

test('an invalid project name is explained and nothing is created', async ({ page }) => {
  const state = await backend(page, { admin: false });
  await page.goto('/settings');
  await page.getByRole('button', { name: 'New project' }).click();
  const input = page.getByRole('textbox', { name: 'New project name' });

  await input.fill('has space');
  await input.press('Enter');

  await expect(page.getByRole('alert')).toContainText(/letters, digits/);
  expect(state.projects).toHaveLength(1);
});

test('the chosen project is the one used by the next chat message', async ({ page }) => {
  const state = await backend(page, { admin: false });
  await page.goto('/settings');
  await page.getByRole('button', { name: 'New project' }).click();
  await page.getByRole('textbox', { name: 'New project name' }).fill('alpha');
  await page.getByRole('textbox', { name: 'New project name' }).press('Enter');
  await expect(page.getByRole('combobox', { name: 'Project' })).toHaveValue('alpha');

  await openChat(page);
  await page.getByRole('textbox', { name: 'Message' }).fill('hello');
  await page.getByRole('button', { name: 'Send' }).click();

  await expect.poll(() => state.chatBodies.length).toBe(1);
  expect(state.chatBodies[0].project_id).toBe('alpha');
});

test('enabling a skill does not pin it; pinning is a separate control', async ({ page }) => {
  const state = await backend(page, { admin: false });
  await page.goto('/settings#skills');
  const enable = page.getByRole('switch', { name: 'Enable code-review' });
  const pin = page.getByRole('checkbox', { name: 'Always include code-review' });
  await expect(pin).toBeDisabled();

  await enable.click();
  await expect(enable).toHaveAttribute('aria-checked', 'true');
  expect(state.binds.at(-1)).toMatchObject({ enabled: true, pinned: false });
  await expect(pin).toBeEnabled();
  await expect(pin).not.toBeChecked();

  await pin.check();
  expect(state.binds.at(-1)).toMatchObject({ enabled: true, pinned: true });
  await expect(page.getByText('Pinned', { exact: true })).toBeVisible();

  await pin.uncheck();
  expect(state.binds.at(-1)).toMatchObject({ enabled: true, pinned: false });
  await expect(enable).toHaveAttribute('aria-checked', 'true');

  await enable.click();
  expect(state.binds.at(-1)).toMatchObject({ enabled: false, pinned: false });
  await page.screenshot({ path: 'test-results/skills-enable-vs-pin.png' });
});

test('the chat skill chip searches by a word, lets the user tick skills, and sends them with ONE message', async ({ page }) => {
  const state = await backend(page, { admin: false });
  await page.goto('/settings#skills');
  for (const name of ['code-review', 'performance-analysis']) {
    await page.getByRole('switch', { name: `Enable ${name}` }).click();
  }

  await openChat(page);
  const dialog = await openPicker(page);
  await expect(dialog.getByRole('searchbox', { name: 'Search skills' })).toBeFocused();

  await dialog.getByRole('searchbox', { name: 'Search skills' }).fill('my app is sluggish');
  await dialog.getByRole('searchbox', { name: 'Search skills' }).press('Enter');
  await expect(dialog.locator('strong', { hasText: 'performance-analysis' })).toBeVisible();
  await expect(dialog.getByText(/82% similar/)).toBeVisible(); // a paraphrase with no shared word
  await expect(dialog.locator('strong', { hasText: 'code-review' })).toHaveCount(0);
  await page.screenshot({ path: 'test-results/skill-picker.png' });

  await dialog.getByRole('checkbox', { name: 'Use performance-analysis' }).check();
  await dialog.getByRole('button', { name: /Use 1 skill/ }).click();
  await expect(page.getByRole('button', { name: 'Skills (1)' })).toBeVisible();

  await page.getByRole('textbox', { name: 'Message' }).fill('why is it slow?');
  await page.getByRole('button', { name: 'Send' }).click();
  await expect.poll(() => state.chatBodies.length).toBe(1);
  expect(state.chatBodies[0].skill_ids).toEqual(['cogentrex.performance-analysis']);

  // the choice applied to that one message only
  await expect(page.getByRole('button', { name: 'Skills', exact: true })).toBeVisible();
  await page.getByRole('textbox', { name: 'Message' }).fill('and now?');
  await page.getByRole('button', { name: 'Send' }).click();
  await expect.poll(() => state.chatBodies.length).toBe(2);
  expect(state.chatBodies[1].skill_ids).toEqual([]);
});

test('the picker only offers skills enabled in the active project', async ({ page }) => {
  const state = await backend(page, { admin: false });
  await openChat(page);
  const dialog = await openPicker(page);

  await dialog.getByRole('searchbox', { name: 'Search skills' }).fill('code-review');
  await dialog.getByRole('searchbox', { name: 'Search skills' }).press('Enter');

  await expect(dialog.getByText(/No enabled skill matches/)).toBeVisible();
  expect(state.searches[0]).toMatchObject({ project_id: 'default' });
});

test('Escape closes the picker without choosing anything', async ({ page }) => {
  await backend(page, { admin: false });
  await openChat(page);
  await openPicker(page);

  await page.keyboard.press('Escape');

  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Skills', exact: true })).toBeVisible();
});

test('only an administrator sees the create-skill form, and it sends every file', async ({ page }) => {
  const state = await backend(page, { admin: true });
  await page.goto('/settings#skills');
  await page.getByRole('button', { name: '+ New skill' }).click();
  const form = page.getByRole('form', { name: 'Create a skill' });
  await expect(form).toBeVisible();

  await form.getByLabel('Name').fill('house-style');
  await form.getByLabel('Description').fill('Apply the house style');
  await form.getByLabel('Instructions').fill('Write short sentences.');
  await form.getByLabel('Triggers', { exact: true }).fill('house style, style guide');
  await form.getByRole('button', { name: 'Add reference file' }).click();
  await form.getByLabel('File path').fill('references/checklist.md');
  await form.getByLabel('File content').fill('1. read the diff');
  await form.getByRole('button', { name: 'Create skill' }).click();

  await expect(form.getByText(/created/i)).toBeVisible();
  expect(state.created[0]).toMatchObject({
    name: 'house-style',
    triggers: ['house style', 'style guide'],
    references: [{ path: 'references/checklist.md', content: '1. read the diff' }],
  });
  await page.screenshot({ path: 'test-results/create-skill.png' });
});

test('a non-administrator never sees the create-skill form', async ({ page }) => {
  await backend(page, { admin: false });
  await page.goto('/settings#skills');

  await expect(page.getByRole('heading', { name: 'Skills Catalog' })).toBeVisible();
  await expect(page.getByRole('form', { name: 'Create a skill' })).toHaveCount(0);
});

test('the settings page has no horizontal overflow on a phone', async ({ page }) => {
  await backend(page, { admin: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/settings');
  await page.getByRole('button', { name: 'New project' }).click();

  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
});

test('the chat shows the active project and switching it there changes what the next message uses', async ({ page }) => {
  const state = await backend(page, { admin: false });
  state.projects.push({ project_id: 'debugging', is_default: false, enabled_skills: 1, created_at: 'x' });
  await page.setViewportSize({ width: 1440, height: 900 });
  await openChat(page);

  const chip = page.getByRole('combobox', { name: 'Project for this chat' });
  await expect(chip).toHaveValue('default');
  await page.screenshot({ path: 'test-results/chat-project-chip.png' });

  await expect(chip.locator('option', { hasText: 'debugging' })).toHaveCount(1);
  await chip.selectOption('debugging');
  await expect(chip).toHaveValue('debugging');
  expect(await page.evaluate(() => localStorage.getItem('cogentrex.active-project'))).toBe('debugging');

  await page.getByRole('textbox', { name: 'Message' }).fill('hello');
  await page.getByRole('button', { name: 'Send' }).click();
  await expect.poll(() => state.chatBodies.length).toBe(1);
  expect(state.chatBodies[0].project_id).toBe('debugging');
});

test('the project chosen in the chat is the one Settings shows, and the other way round', async ({ page }) => {
  const state = await backend(page, { admin: false });
  state.projects.push({ project_id: 'debugging', is_default: false, enabled_skills: 1, created_at: 'x' });
  await openChat(page);
  await page.getByRole('combobox', { name: 'Project for this chat' }).selectOption('debugging');

  await page.goto('/settings');
  await expect(page.getByRole('combobox', { name: 'Project', exact: true })).toHaveValue('debugging');
  await page.getByRole('combobox', { name: 'Project', exact: true }).selectOption('default');

  await openChat(page);
  await expect(page.getByRole('combobox', { name: 'Project for this chat' })).toHaveValue('default');
});

test('the project picker opens the skill search for the project that is showing', async ({ page }) => {
  const state = await backend(page, { admin: false });
  state.projects.push({ project_id: 'alpha', is_default: false, enabled_skills: 0, created_at: 'x' });
  await openChat(page);
  await page.getByRole('combobox', { name: 'Project for this chat' }).selectOption('alpha');

  const dialog = await openPicker(page);
  await dialog.getByRole('searchbox', { name: 'Search skills' }).fill('review');
  await dialog.getByRole('searchbox', { name: 'Search skills' }).press('Enter');

  await expect(dialog.getByText(/No enabled skill matches/)).toBeVisible();
  expect(state.searches.at(-1)).toMatchObject({ project_id: 'alpha' });
  await expect(dialog.getByText('alpha', { exact: true }).first()).toBeVisible();
});

test('the chat composer has no horizontal overflow on a phone with the project chip', async ({ page }) => {
  await backend(page, { admin: false });
  await page.setViewportSize({ width: 390, height: 844 });
  await openChat(page);

  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  const chip = page.getByRole('combobox', { name: 'Project for this chat' });
  await expect(chip).toBeVisible();
  const box = await chip.boundingBox();
  expect(box!.height).toBeGreaterThanOrEqual(36);
});
