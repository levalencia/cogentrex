import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ listSkillCatalog: vi.fn(), bindSkill: vi.fn() }));
vi.mock('$lib/skills', async (importOriginal) => {
  const real = await importOriginal<typeof import('$lib/skills')>();
  return { ...real, ...api };
});
vi.mock('$lib/auth', () => ({ isAdmin: () => false, authenticatedFetch: vi.fn() }));
import SkillsCatalog from './SkillsCatalog.svelte';

const skill = (name: string, over: Record<string, unknown> = {}) => ({
  id: `pkg-${name}`,
  revision_id: `rev-${name}`,
  revision_owner_id: 'cogentrex',
  name,
  description: `${name} description`,
  kind: 'skill',
  source: 'bundled',
  version: '1',
  trust_state: 'approved',
  enabled: false,
  pinned: false,
  risk_classes: ['read'],
  ...over,
});

const catalog = () => [
  skill('code-review'),
  skill('deploy-safety', { enabled: true, pinned: false }),
  skill('documentation', { enabled: true, pinned: true }),
];

beforeEach(() => {
  api.listSkillCatalog.mockReset().mockResolvedValue(catalog());
  api.bindSkill.mockReset().mockImplementation(async (_p, _id, _rev, _owner, enabled, pinned) => ({
    enabled,
    pinned: enabled && pinned,
  }));
});
afterEach(cleanup);

const mount = async (projectId = 'default') => {
  render(SkillsCatalog, { props: { projectId } });
  await screen.findByText('code-review');
};
const card = (name: string) => screen.getByRole('heading', { name }).closest('article') as HTMLElement;
const enable = (name: string) => within(card(name)).getByRole('switch', { name: new RegExp(`Enable ${name}`) });
const pin = (name: string) => within(card(name)).getByRole('checkbox', { name: new RegExp(`Always include ${name}`) });

describe('SkillsCatalog: enabled and pinned are two separate controls', () => {
  it('shows an Enable switch and a separate "Always include" checkbox for every skill', async () => {
    await mount();

    for (const name of ['code-review', 'deploy-safety', 'documentation']) {
      expect(enable(name)).toBeTruthy();
      expect(pin(name)).toBeTruthy();
    }
  });

  it('reflects the real state: enabled-not-pinned, enabled-and-pinned, off', async () => {
    await mount();

    expect(enable('code-review').getAttribute('aria-checked')).toBe('false');
    expect(enable('deploy-safety').getAttribute('aria-checked')).toBe('true');
    expect((pin('deploy-safety') as HTMLInputElement).checked).toBe(false);
    expect(enable('documentation').getAttribute('aria-checked')).toBe('true');
    expect((pin('documentation') as HTMLInputElement).checked).toBe(true);
  });

  it('enabling a skill does NOT pin it (the original bug)', async () => {
    await mount();

    await fireEvent.click(enable('code-review'));

    await waitFor(() =>
      expect(api.bindSkill).toHaveBeenCalledWith('default', 'pkg-code-review', 'rev-code-review', 'cogentrex', true, false),
    );
  });

  it('pinning an enabled skill keeps it enabled', async () => {
    await mount();

    await fireEvent.click(pin('deploy-safety'));

    await waitFor(() =>
      expect(api.bindSkill).toHaveBeenCalledWith('default', 'pkg-deploy-safety', 'rev-deploy-safety', 'cogentrex', true, true),
    );
  });

  it('unpinning keeps it enabled', async () => {
    await mount();

    await fireEvent.click(pin('documentation'));

    await waitFor(() =>
      expect(api.bindSkill).toHaveBeenCalledWith('default', 'pkg-documentation', 'rev-documentation', 'cogentrex', true, false),
    );
  });

  it('disabling a pinned skill turns both off', async () => {
    await mount();

    await fireEvent.click(enable('documentation'));

    await waitFor(() =>
      expect(api.bindSkill).toHaveBeenCalledWith('default', 'pkg-documentation', 'rev-documentation', 'cogentrex', false, false),
    );
  });

  it('the pin checkbox is disabled for a skill that is not enabled', async () => {
    await mount();

    expect((pin('code-review') as HTMLInputElement).disabled).toBe(true);
  });

  it('updates the card from the server answer', async () => {
    await mount();

    await fireEvent.click(enable('code-review'));

    await waitFor(() => expect(enable('code-review').getAttribute('aria-checked')).toBe('true'));
    expect((pin('code-review') as HTMLInputElement).checked).toBe(false);
  });

  it('explains the difference in one sentence', async () => {
    await mount();

    // the sentence spans <strong> elements, so match on the whole paragraph's text
    const help = screen.getByText(/Enabled skills are chosen by/, { exact: false });
    expect(help.textContent).toMatch(/relevance to each message/);
    expect(help.textContent).toMatch(/Always include/);
    expect(help.textContent).toMatch(/every message/);
  });

  it('shows the project the controls apply to', async () => {
    await mount('alpha');

    expect(screen.getByText('alpha', { selector: 'strong' })).toBeTruthy();
    expect(api.listSkillCatalog).toHaveBeenCalledWith('alpha');
  });
});

describe('SkillsCatalog: failures and edge cases', () => {
  it('shows the error and leaves the card unchanged when saving fails', async () => {
    api.bindSkill.mockRejectedValue(new Error('Skills request failed (http_500)'));
    await mount();

    await fireEvent.click(enable('code-review'));

    expect((await screen.findByRole('alert')).textContent).toContain('http_500');
    expect(enable('code-review').getAttribute('aria-checked')).toBe('false');
  });

  it('disables both controls of a skill while its change is saving', async () => {
    let resolve: (v: unknown) => void = () => {};
    api.bindSkill.mockReturnValue(new Promise((r) => (resolve = r)));
    await mount();

    await fireEvent.click(enable('code-review'));

    expect(enable('code-review').hasAttribute('disabled')).toBe(true);
    resolve({ enabled: true, pinned: false });
  });

  it('cannot change a skill that has no revision id', async () => {
    api.listSkillCatalog.mockResolvedValue([skill('orphan', { revision_id: undefined })]);
    render(SkillsCatalog, { props: { projectId: 'default' } });
    await screen.findByText('orphan');

    expect(enable('orphan').hasAttribute('disabled')).toBe(true);
    expect(screen.getByText(/Binding unavailable/)).toBeTruthy();
  });

  it('shows an empty state per tab', async () => {
    api.listSkillCatalog.mockResolvedValue([skill('code-review')]);
    render(SkillsCatalog, { props: { projectId: 'default' } });
    await screen.findByText('code-review');

    await fireEvent.click(screen.getByRole('tab', { name: 'enabled' }));

    expect(screen.getByText(/No enabled skills/)).toBeTruthy();
  });

  it('the Enabled tab lists enabled skills whether or not they are pinned', async () => {
    await mount();

    await fireEvent.click(screen.getByRole('tab', { name: 'enabled' }));

    expect(screen.getByText('deploy-safety')).toBeTruthy();
    expect(screen.getByText('documentation')).toBeTruthy();
    expect(screen.queryByText('code-review')).toBeNull();
  });

  it('reloads when the project changes', async () => {
    const view = render(SkillsCatalog, { props: { projectId: 'default' } });
    await screen.findByText('code-review');

    await view.rerender({ projectId: 'beta' });

    await waitFor(() => expect(api.listSkillCatalog).toHaveBeenCalledWith('beta'));
  });
});
