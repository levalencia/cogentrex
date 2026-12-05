import { expect, test, type Page } from '@playwright/test';

/** Settings is four tabs; each is a URL hash so it can be linked. Unit rules: src/lib/settings-tabs.test.ts. */
async function backend(page: Page, admin: boolean) {
  await page.addInitScript((isAdmin) => {
    localStorage.setItem('cogentrex_token', 't');
    localStorage.setItem('cogentrex_user', JSON.stringify({ id: 'u', username: 'root', is_admin: isAdmin }));
  }, admin);
  const json = (body: unknown) => ({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
  await page.route('**/api/auth/me', (r) => r.fulfill(json({ user_id: 'u', username: 'root', is_admin: admin })));
  await page.route('**/api/conversations**', (r) => r.fulfill(json([])));
  await page.route('**/api/projects', (r) => r.fulfill(json({ items: [{ project_id: 'default', is_default: true, enabled_skills: 0, created_at: null }] })));
  await page.route('**/api/skills/catalog**', (r) => r.fulfill(json([])));
  await page.route('**/api/mcp/**', (r) => r.fulfill(json({ items: [] })));
  await page.route('**/api/capabilities**', (r) => r.fulfill(json({ items: [] })));
  await page.route('**/api/admin/**', (r) => r.fulfill(json({})));
  await page.route('**/api/instructions**', (r) => r.fulfill(json({ items: [] })));
}
const tab = (page: Page, name: string) => page.getByRole('tab', { name });
// The project switcher renders only after the page has hydrated; interact after that.
const ready = (page: Page) => page.getByRole('combobox', { name: 'Project' }).waitFor();

test('opens on Overview and shows one panel at a time', async ({ page }) => {
  await backend(page, true);
  await page.goto('/settings');
  await ready(page);
  await expect(tab(page, 'Overview')).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('heading', { name: 'MCP integrations' })).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'Skills Catalog' })).toHaveCount(0);
  await tab(page, 'Skills').click();
  await expect(page.getByRole('heading', { name: 'Skills Catalog' })).toBeVisible();
  await expect(page).toHaveURL(/#skills$/);
});

test('a tab is linkable: opening the URL with a hash lands on that tab', async ({ page }) => {
  await backend(page, true);
  await page.goto('/settings#integrations');
  await expect(tab(page, 'Integrations')).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('heading', { name: 'MCP integrations' })).toBeVisible();
});

test('old anchors still work', async ({ page }) => {
  await backend(page, true);
  await page.goto('/settings#mcp');
  await expect(tab(page, 'Integrations')).toHaveAttribute('aria-selected', 'true');
  await page.goto('/settings#workspace');
  await expect(tab(page, 'Instructions')).toHaveAttribute('aria-selected', 'true');
});

test('arrow keys move between tabs', async ({ page }) => {
  await backend(page, true);
  await page.goto('/settings');
  await ready(page);
  await tab(page, 'Overview').focus();
  await page.keyboard.press('ArrowRight');
  await expect(tab(page, 'Instructions')).toHaveAttribute('aria-selected', 'true');
  await expect(tab(page, 'Instructions')).toBeFocused();
  await page.keyboard.press('End');
  await expect(tab(page, 'Integrations')).toHaveAttribute('aria-selected', 'true');
});

test('only an administrator gets the runtime limits and "+ New skill"', async ({ page }) => {
  await backend(page, true);
  await page.goto('/settings#skills');
  await expect(page.getByRole('button', { name: '+ New skill' })).toBeVisible();
  await expect(page.getByRole('form', { name: 'Create a skill' })).toHaveCount(0);
  await page.getByRole('button', { name: '+ New skill' }).click();
  await expect(page.getByRole('form', { name: 'Create a skill' })).toBeVisible();
  await page.goto('/settings');
  await expect(page.getByRole('region', { name: 'Runtime limits' })).toBeVisible();
});

test('a non-administrator sees neither', async ({ page }) => {
  await backend(page, false);
  await page.goto('/settings#skills');
  await expect(page.getByRole('heading', { name: 'Skills Catalog' })).toBeVisible();
  await expect(page.getByRole('button', { name: '+ New skill' })).toHaveCount(0);
  await page.goto('/settings');
  await expect(page.getByRole('region', { name: 'Runtime limits' })).toHaveCount(0);
});

test('the tabs fit a phone with 44px targets and no horizontal overflow', async ({ page }) => {
  await backend(page, true);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/settings');
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  const heights = await page.getByRole('tab').evaluateAll((n) => n.map((x) => x.getBoundingClientRect().height));
  expect(heights).toHaveLength(4);
  expect(heights.every((h) => h >= 44)).toBe(true);
});
