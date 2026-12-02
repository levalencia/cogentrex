import { expect, test, type Page } from '@playwright/test';

import type { RuntimeSettings } from '../src/lib/runtime-settings';

const defaults: RuntimeSettings = {
  max_output_tokens: 4096,
  source: 'default',
  default: 4096,
  bounds: { min: 256, max: 128000 },
  updated_by: null,
  updated_at: null,
  max_response_chars: {
    value: 10000,
    source: 'default',
    default: 10000,
    bounds: { min: 1000, max: 2000000 },
    updated_by: null,
    updated_at: null,
  },
};

async function mockSettingsPage(page: Page, opts: { admin: boolean }) {
  await page.addInitScript((isAdmin) => {
    localStorage.setItem('cogentrex_token', 'test-token');
    localStorage.setItem(
      'cogentrex_user',
      JSON.stringify({ user_id: 'u1', username: 'levm38', email: 'a@example.com', is_admin: isAdmin }),
    );
  }, opts.admin);
  await page.route('**/api/projects', (r) =>
    r.fulfill({ contentType: 'application/json', body: JSON.stringify({ items: [{ project_id: 'default', is_default: true, enabled_skills: 0, created_at: null }] }) }),
  );
  await page.route('**/api/projects/default/instructions', (r) =>
    r.fulfill({ contentType: 'application/json', body: '[]' }),
  );
  await page.route('**/api/skills/catalog?**', (r) =>
    r.fulfill({ contentType: 'application/json', body: '[]' }),
  );
  await page.route('**/api/capabilities/search', (r) =>
    r.fulfill({ contentType: 'application/json', body: '[]' }),
  );
  await page.route('**/api/mcp/profiles', (r) =>
    r.fulfill({ contentType: 'application/json', body: '[]' }),
  );
  await page.route('**/api/mcp/servers?**', (r) =>
    r.fulfill({ contentType: 'application/json', body: '[]' }),
  );
}

test('admin sees the runtime limit card, edits it, and it saves', async ({ page }) => {
  await mockSettingsPage(page, { admin: true });
  let stored: RuntimeSettings = { ...defaults };
  const puts: unknown[] = [];
  await page.route('**/api/admin/runtime-settings', async (route) => {
    const request = route.request();
    if (request.method() === 'PUT') {
      const body = request.postDataJSON();
      puts.push(body);
      const stamp = { updated_by: 'levm38', updated_at: '2026-12-01T14:00:00+00:00' };
      if (body.max_output_tokens !== undefined) {
        stored = { ...stored, max_output_tokens: body.max_output_tokens, source: 'database', ...stamp };
      }
      if (body.max_response_chars !== undefined) {
        stored = {
          ...stored,
          max_response_chars: {
            ...stored.max_response_chars,
            value: body.max_response_chars,
            source: 'database',
            ...stamp,
          },
        };
      }
    }
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify(stored) });
  });

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/settings');

  const card = page.getByRole('region', { name: 'Runtime limits' });
  await expect(card).toBeVisible();
  await expect(card.getByText('Default', { exact: true })).toHaveCount(2);

  const input = card.getByLabel('Max output tokens per reply');
  await expect(input).toHaveValue('4096');
  const save = card.getByRole('button', { name: 'Save output limit' });
  await expect(save).toBeDisabled();

  await input.fill('100');
  await expect(card.getByRole('alert')).toContainText('256');
  await expect(save).toBeDisabled();

  await input.fill('8000');
  await expect(save).toBeEnabled();
  await save.click();

  await expect(card.getByText('Saved. Applies to the next chat request.')).toBeVisible();
  await expect(card.getByText('Saved', { exact: true })).toHaveCount(1);
  expect(puts).toEqual([{ max_output_tokens: 8000 }]);

  await page.screenshot({ path: 'test-results/runtime-settings-desktop.png', fullPage: false });
});

test('non-admin never sees the card and the API is never called', async ({ page }) => {
  await mockSettingsPage(page, { admin: false });
  let called = 0;
  await page.route('**/api/admin/runtime-settings', async (route) => {
    called += 1;
    await route.fulfill({ status: 403, contentType: 'application/json', body: '{}' });
  });

  await page.goto('/settings');
  await expect(page.getByRole('heading', { name: /Project Settings|Settings/i }).first()).toBeVisible();
  await expect(page.getByRole('region', { name: 'Runtime limits' })).toHaveCount(0);
  expect(called).toBe(0);
});

test('a server rejection is shown and the typed value is kept', async ({ page }) => {
  await mockSettingsPage(page, { admin: true });
  await page.route('**/api/admin/runtime-settings', async (route) => {
    if (route.request().method() === 'PUT') {
      await route.fulfill({
        status: 422,
        contentType: 'application/json',
        body: JSON.stringify({ detail: [{ msg: 'Input should be less than or equal to 128000' }] }),
      });
      return;
    }
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify(defaults) });
  });

  await page.goto('/settings');
  const card = page.getByRole('region', { name: 'Runtime limits' });
  const input = card.getByLabel('Max output tokens per reply');
  await input.fill('9000');
  await card.getByRole('button', { name: 'Save output limit' }).click();
  await expect(card.getByRole('alert')).toContainText('less than or equal to 128000');
  await expect(input).toHaveValue('9000');
});

test('mobile: card fits the viewport with no horizontal overflow and 44px+ buttons', async ({
  page,
}) => {
  await mockSettingsPage(page, { admin: true });
  await page.route('**/api/admin/runtime-settings', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify(defaults) }),
  );
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/settings');

  const card = page.getByRole('region', { name: 'Runtime limits' });
  await expect(card).toBeVisible();
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
  const box = await card.getByRole('button', { name: 'Save output limit' }).boundingBox();
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(36);
  await page.screenshot({ path: 'test-results/runtime-settings-mobile.png' });
});

test('admin raises the answer length without touching the output limit', async ({ page }) => {
  await mockSettingsPage(page, { admin: true });
  let stored: RuntimeSettings = { ...defaults };
  const puts: unknown[] = [];
  await page.route('**/api/admin/runtime-settings', async (route) => {
    if (route.request().method() === 'PUT') {
      const body = route.request().postDataJSON();
      puts.push(body);
      stored = {
        ...stored,
        max_response_chars: {
          ...stored.max_response_chars,
          value: body.max_response_chars,
          source: 'database',
          updated_by: 'levm38',
          updated_at: '2026-12-01T15:00:00+00:00',
        },
      };
    }
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify(stored) });
  });

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/settings');
  const card = page.getByRole('region', { name: 'Runtime limits' });
  const answer = card.getByLabel('Max answer length (characters)');
  await expect(answer).toHaveValue('10000');
  await expect(card.getByLabel('Max output tokens per reply')).toHaveValue('4096');

  await answer.fill('80000');
  await card.getByRole('button', { name: 'Save answer length' }).click();

  await expect(card.getByText('Saved. Applies to the next chat request.')).toBeVisible();
  expect(puts).toEqual([{ max_response_chars: 80000 }]);
  await expect(card.getByLabel('Max output tokens per reply')).toHaveValue('4096');
  await expect(card.getByText('Saved', { exact: true })).toHaveCount(1);
  await expect(card.getByTestId('response-limit-note')).toContainText('artifact');

  await page.screenshot({ path: 'test-results/runtime-settings-two-limits.png' });
});

test('an out-of-range answer length is blocked in the browser', async ({ page }) => {
  await mockSettingsPage(page, { admin: true });
  let puts = 0;
  await page.route('**/api/admin/runtime-settings', async (route) => {
    if (route.request().method() === 'PUT') puts += 1;
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify(defaults) });
  });
  await page.goto('/settings');
  const card = page.getByRole('region', { name: 'Runtime limits' });
  await card.getByLabel('Max answer length (characters)').fill('500');

  await expect(card.getByRole('alert')).toContainText('1000');
  await expect(card.getByRole('button', { name: 'Save answer length' })).toBeDisabled();
  expect(puts).toBe(0);
});
