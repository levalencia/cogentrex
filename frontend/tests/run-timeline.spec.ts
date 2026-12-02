import { expect, test, type Page } from '@playwright/test';

const T0 = Date.parse('2026-12-01T10:00:00.000Z');
const at = (ms: number) => new Date(T0 + ms).toISOString();

const run = {
  run_id: 'run-tl',
  conversation_id: 'conv-tl',
  project_id: 'default',
  provider: 'foundry',
  model: 'claude-opus-4-6',
  status: 'completed',
  started_at: at(0),
  completed_at: at(4200),
  answer_summary: 'Computed the answer.',
  input_tokens: 14000,
  output_tokens: 1421,
  total_tokens: 15421,
  cost_usd: 0.1234,
  latency_ms: 4200,
  iterations: 2,
  stop_reason: 'completed',
  parent_run_id: null,
  fork_source_sequence: null,
};

const events = [
  { sequence: 1, event_at: at(0), kind: 'run_started', iteration: 0, payload: {} },
  { sequence: 2, event_at: at(10), kind: 'iteration_started', iteration: 1, payload: {} },
  { sequence: 3, event_at: at(1500), kind: 'model_response', iteration: 1, payload: { provider_stop_reason: 'tool_use', duration_ms: 1490 } },
  { sequence: 4, event_at: at(1520), kind: 'tool_call_requested', iteration: 1, payload: { id: 'c1', name: 'calculator', arguments_hash: 'h1' } },
  { sequence: 5, event_at: at(1530), kind: 'policy_decided', iteration: 1, payload: { id: 'c1', name: 'calculator', action: 'allow', reason_code: 'allowed' } },
  { sequence: 6, event_at: at(1700), kind: 'tool_progress', iteration: 1, payload: { id: 'c1', status: 'running' } },
  { sequence: 7, event_at: at(1900), kind: 'tool_call_completed', iteration: 1, payload: { id: 'c1', name: 'calculator', status: 'ok', output_size: 12, duration_ms: 380 } },
  { sequence: 8, event_at: at(1950), kind: 'iteration_started', iteration: 2, payload: {} },
  { sequence: 9, event_at: at(4100), kind: 'model_response', iteration: 2, payload: { provider_stop_reason: 'end_turn', duration_ms: 2150 } },
  { sequence: 10, event_at: at(4200), kind: 'run_stopped', iteration: 2, payload: { reason: 'completed' } },
];

async function open(page: Page, opts: { admin: boolean; runOverride?: object; evts?: unknown[] }) {
  await page.addInitScript((admin) => {
    localStorage.setItem('cogentrex_token', 'playwright-token');
    localStorage.setItem(
      'cogentrex_user',
      JSON.stringify({ id: 'u1', username: 'tester', is_admin: admin }),
    );
  }, opts.admin);
  const r = { ...run, ...(opts.runOverride ?? {}) };
  await page.route('**/api/conversations', (route) =>
    route.fulfill({ contentType: 'application/json', body: '[]' }),
  );
  await page.route('**/api/admin/health', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify({ llm_model: 'm' }) }),
  );
  await page.route('**/api/runs?**', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify({ items: [r] }) }),
  );
  await page.route('**/api/runs/run-tl', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify(r) }),
  );
  await page.route('**/api/runs/run-tl/events?**', (route) =>
    route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify({ items: opts.evts ?? events }),
    }),
  );
  await page.route('**/api/runs/run-tl/exports', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify({ items: [] }) }),
  );
  await page.route('**/api/runs/run-tl/children', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify({ items: [] }) }),
  );
  await page.route('**/api/runs/run-tl/effective-context', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify({ run_id: 'run-tl' }) }),
  );
  await page.route('**/api/chat/history/*', (route) =>
    route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify({ messages: [{ role: 'user', content: 'hi' }, { role: 'assistant', content: 'ok' }] }),
    }),
  );
  await page.route('**/api/logs/stream', (route) =>
    route.fulfill({ status: 200, contentType: 'text/event-stream', body: '' }),
  );
  for (const pattern of ['**/api/projects/default/instructions', '**/api/skills/catalog?**', '**/api/capabilities/search', '**/api/mcp/profiles', '**/api/mcp/servers?**', '**/api/documents']) {
    await page.route(pattern, (route) => route.fulfill({ contentType: 'application/json', body: '[]' }));
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/chat/conv-tl');
  // open the inspector on desktop (it starts collapsed)
  const toggle = page.getByRole('button', { name: /inspector/i }).first();
  if (await toggle.isVisible().catch(() => false)) await toggle.click().catch(() => {});
}

test('the Run tab shows why the run stopped and a readable timeline', async ({ page }) => {
  await open(page, { admin: false });
  const header = page.getByRole('region', { name: 'Why the run stopped' });
  await expect(header).toContainText('The run finished normally.');
  await expect(header).toContainText('2 iterations');
  await expect(page.getByRole('heading', { name: 'Iteration 1' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Iteration 2' })).toBeVisible();
  const rows = page.getByTestId('timeline-row');
  await expect(rows.filter({ hasText: 'calculator' })).toHaveCount(1);
  await expect(page.getByText(/1 progress event hidden/)).toBeVisible();
  await page.screenshot({ path: 'test-results/timeline-compact.png' });
});

test('a failed run is explained in words and flagged as a problem', async ({ page }) => {
  await open(page, { admin: false, runOverride: { status: 'failed', stop_reason: 'provider_length_limit' } });
  const header = page.getByRole('region', { name: 'Why the run stopped' });
  await expect(header).toContainText(/output limit/i);
  await expect(header).toHaveAttribute('data-tone', 'problem');
});

test('a non-admin never sees a raw payload', async ({ page }) => {
  await open(page, { admin: false });
  await page.getByTestId('timeline-row').filter({ hasText: 'calculator' }).click();
  await expect(page.getByTestId('row-detail')).toHaveCount(0);
  await expect(page.locator('body')).not.toContainText('arguments_hash');
});

test('an admin sees the redacted payload of a selected row', async ({ page }) => {
  await open(page, { admin: true });
  await page.getByTestId('timeline-row').filter({ hasText: 'calculator' }).click();
  const detail = page.getByTestId('row-detail');
  await expect(detail).toContainText('Redacted persisted payload');
  await expect(detail).toContainText('"action": "allow"');
});

test('Expand opens a waterfall: a span tree on one shared time axis', async ({ page }) => {
  await open(page, { admin: false });
  await page.getByRole('button', { name: 'Expand timeline' }).click();
  const dialog = page.getByRole('dialog', { name: 'Run timeline, expanded' });
  await expect(dialog).toBeVisible();

  const box = await dialog.boundingBox();
  expect(box!.width).toBeGreaterThan(600); // wider than the 344px panel: the point of expanding

  // a tree: run > iteration > model/tool > policy, each with a type badge
  const rows = dialog.getByTestId('span-row');
  await expect(rows.first()).toHaveAttribute('data-kind', 'run');
  await expect(dialog.getByTestId('span-row').filter({ hasText: 'calculator' })).toHaveAttribute('data-depth', '2');
  await expect(dialog.getByTestId('span-row').filter({ hasText: 'calculator' }).getByText('Tool')).toBeVisible();

  // one shared axis, and each bar positioned on it by its own start time
  await expect(dialog.getByTestId('time-axis')).toContainText('1s');
  const laneBox = await rows.first().locator('.lane').boundingBox();
  const calcBar = await dialog.getByTestId('span-row').filter({ hasText: 'calculator' }).getByTestId('span-bar').boundingBox();
  const leftFrac = (calcBar!.x - laneBox!.x) / laneBox!.width;
  expect(leftFrac).toBeGreaterThan(0.3); // starts at 1.52s of 4.2s: well to the right of the run start
  expect(leftFrac).toBeLessThan(0.45);

  await page.screenshot({ path: 'test-results/timeline-expanded.png' });

  await page.getByRole('button', { name: 'Close expanded timeline' }).click();
  await expect(dialog).toHaveCount(0);
});

test('the waterfall collapses, searches and filters by duration', async ({ page }) => {
  await open(page, { admin: false });
  await page.getByRole('button', { name: 'Expand timeline' }).click();
  const dialog = page.getByRole('dialog', { name: 'Run timeline, expanded' });

  await dialog.getByRole('button', { name: 'Collapse Iteration 1' }).click();
  await expect(dialog.getByTestId('span-row').filter({ hasText: 'calculator' })).toHaveCount(0);
  await dialog.getByRole('button', { name: 'Expand Iteration 1' }).click();
  await expect(dialog.getByTestId('span-row').filter({ hasText: 'calculator' })).toHaveCount(1);

  await dialog.getByRole('searchbox', { name: 'Find in trace' }).fill('calc');
  await expect(dialog.getByTestId('span-row').filter({ hasText: 'Iteration 2' })).toHaveCount(0);
  await dialog.getByRole('searchbox', { name: 'Find in trace' }).fill('');

  await dialog.getByRole('combobox', { name: 'Minimum duration' }).selectOption('1000');
  await expect(dialog.getByTestId('span-row').filter({ hasText: 'calculator' })).toHaveCount(0);
  await expect(dialog.getByTestId('span-row').filter({ hasText: 'Model call' }).first()).toBeVisible();
});

test('the waterfall is operable from the keyboard', async ({ page }) => {
  await open(page, { admin: false });
  await page.getByRole('button', { name: 'Expand timeline' }).click();
  const dialog = page.getByRole('dialog', { name: 'Run timeline, expanded' });
  const first = dialog.getByTestId('span-row').first();
  await first.focus();
  await page.keyboard.press('ArrowDown');
  await expect(dialog.getByTestId('span-row').nth(1)).toBeFocused();
  await page.keyboard.press('ArrowLeft'); // collapse the iteration it landed on
  await expect(dialog.getByTestId('span-row').filter({ hasText: 'calculator' })).toHaveCount(0);
  await page.keyboard.press('Enter');
  await expect(dialog.getByTestId('span-detail')).toBeVisible();
});

test('a non-admin sees no payload in the waterfall; an admin does', async ({ page }) => {
  await open(page, { admin: false });
  await page.getByRole('button', { name: 'Expand timeline' }).click();
  let dialog = page.getByRole('dialog', { name: 'Run timeline, expanded' });
  await dialog.getByTestId('span-row').filter({ hasText: 'calculator' }).click();
  await expect(dialog.getByTestId('span-detail')).toBeVisible();
  await expect(dialog.getByTestId('span-payload')).toHaveCount(0);
  await expect(page.locator('body')).not.toContainText('arguments_hash');
});

test('an admin sees the redacted payload of a span in the waterfall', async ({ page }) => {
  await open(page, { admin: true });
  await page.getByRole('button', { name: 'Expand timeline' }).click();
  const dialog = page.getByRole('dialog', { name: 'Run timeline, expanded' });
  await dialog.getByTestId('span-row').filter({ hasText: 'calculator' }).click();
  await expect(dialog.getByTestId('span-payload')).toContainText('Redacted persisted payload');
  await expect(dialog.getByTestId('span-payload')).toContainText('"action": "allow"');
});

test('a run recorded without durations says its bars are approximate', async ({ page }) => {
  await open(page, {
    admin: false,
    evts: [
      { sequence: 1, event_at: at(0), kind: 'run_started', iteration: 0, payload: {} },
      { sequence: 2, event_at: at(10), kind: 'iteration_started', iteration: 1, payload: {} },
      { sequence: 3, event_at: at(900), kind: 'model_response', iteration: 1, payload: { provider_stop_reason: 'end_turn' } },
      { sequence: 4, event_at: at(950), kind: 'run_stopped', iteration: 1, payload: { reason: 'completed' } },
    ],
  });
  await page.getByRole('button', { name: 'Expand timeline' }).click();
  const dialog = page.getByRole('dialog', { name: 'Run timeline, expanded' });
  await expect(dialog.getByTestId('exactness')).toContainText(/approximate/i);
  await expect(dialog.getByTestId('approx-mark').first()).toBeVisible();
});

test('events with empty timestamps (older data) do not break the view', async ({ page }) => {
  await open(page, {
    admin: false,
    evts: [
      { sequence: 1, event_at: '', kind: 'orchestration_routed', iteration: 0, payload: { requested_mode: 'auto', resolved_mode: 'single' } },
      { sequence: 2, event_at: '', kind: 'run_stopped', iteration: 0, payload: { reason: 'completed' } },
    ],
  });
  await expect(page.getByText('orchestration routed · auto → single')).toBeVisible();
});

test('the compact timeline never overflows the 344px inspector', async ({ page }) => {
  await open(page, { admin: true });
  await page.getByTestId('timeline-row').first().click();
  const overflow = await page.evaluate(() => {
    const panel = document.querySelector('.inspector-content') as HTMLElement | null;
    return panel ? panel.scrollWidth - panel.clientWidth : -1;
  });
  expect(overflow).toBeLessThanOrEqual(1);
});

test('in the compact panel a long label wraps instead of being cut off', async ({ page }) => {
  await open(page, { admin: false });
  const row = page.getByTestId('timeline-row').filter({ hasText: 'model response' }).first();
  const clipped = await row.locator('.title').evaluate((el) => el.scrollWidth > el.clientWidth + 1);
  expect(clipped).toBe(false);
  await expect(row).toContainText('stopped: tool_use');
});

test('a run with more than 200 events is read across pages and shown in full', async ({ page }) => {
  const many = Array.from({ length: 437 }, (_, i) => ({
    sequence: i + 1,
    event_at: at(i * 5),
    kind: i === 0 ? 'run_started' : i === 436 ? 'run_stopped' : 'iteration_started',
    iteration: i === 0 ? 0 : 1 + Math.floor(i / 50),
    payload: i === 436 ? { reason: 'completed' } : {},
  }));
  const seen: string[] = [];
  await open(page, { admin: false, evts: [] });
  await page.unroute('**/api/runs/run-tl/events?**');
  await page.route('**/api/runs/run-tl/events?**', async (route) => {
    const url = new URL(route.request().url());
    const after = Number(url.searchParams.get('after_sequence') ?? 0);
    seen.push(String(after));
    await route.fulfill({
      contentType: 'application/json',
      body: JSON.stringify({ items: many.filter((e) => e.sequence > after).slice(0, 200) }),
    });
  });
  await page.reload();

  await expect(page.getByText('run stopped · completed')).toBeVisible();
  // Two components read a run's events (this timeline and the inline Team loader), so each page is
  // requested once per reader. What matters: every page up to 400 is read, and none past the end.
  expect([...new Set(seen)].sort()).toEqual(['0', '200', '400']);
  await expect(page.getByRole('status', { name: 'Partial timeline' })).toHaveCount(0);
});

test('a run longer than the page cap shows an honest partial notice', async ({ page }) => {
  await open(page, { admin: false, evts: [] });
  await page.unroute('**/api/runs/run-tl/events?**');
  await page.route('**/api/runs/run-tl/events?**', async (route) => {
    const after = Number(new URL(route.request().url()).searchParams.get('after_sequence') ?? 0);
    const items = Array.from({ length: 200 }, (_, i) => ({
      sequence: after + i + 1,
      event_at: at((after + i) * 2),
      kind: 'iteration_started',
      iteration: 1,
      payload: {},
    }));
    await route.fulfill({ contentType: 'application/json', body: JSON.stringify({ items }) });
  });
  await page.reload();

  const note = page.getByRole('status', { name: 'Partial timeline' });
  await expect(note).toBeVisible();
  await expect(note).toContainText('2,000');
});

test('the Run tab stops saying Running once the persisted run has finished', async ({ page }) => {
  // The run is "running" when the page loads and "completed" on the next read, as a real run is.
  await open(page, { admin: false, runOverride: { status: 'running', stop_reason: null, completed_at: null, latency_ms: null } });
  const header = page.getByRole('region', { name: 'Why the run stopped' });
  await expect(header).toHaveAttribute('data-tone', 'running');
  await expect(header).toContainText('Running');

  await page.unroute('**/api/runs/run-tl');
  await page.unroute('**/api/runs?**');
  await page.route('**/api/runs/run-tl', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify(run) }),
  );
  await page.route('**/api/runs?**', (route) =>
    route.fulfill({ contentType: 'application/json', body: JSON.stringify({ items: [run] }) }),
  );

  // no reload, no click: the tab notices by itself within the poll interval
  await expect(header).toHaveAttribute('data-tone', 'ok', { timeout: 8000 });
  await expect(header).toContainText('The run finished normally.');
});
