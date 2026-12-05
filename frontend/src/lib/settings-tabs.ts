/** The Settings page tabs. Tests: settings-tabs.test.ts. A tab is a URL hash, so each one is linkable. */
export type SettingsTab = 'overview' | 'instructions' | 'skills' | 'integrations';

export const SETTINGS_TABS: { id: SettingsTab; label: string }[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'instructions', label: 'Instructions' },
  { id: 'skills', label: 'Skills' },
  { id: 'integrations', label: 'Integrations' }
];

// Anchors from before the tabs existed keep working.
const LEGACY: Record<string, SettingsTab> = {
  workspace: 'instructions',
  mcp: 'integrations',
  capabilities: 'overview',
  runtime: 'overview'
};

export function tabFromHash(hash: string): SettingsTab {
  const key = hash.replace(/^#/, '');
  if (SETTINGS_TABS.some((t) => t.id === key)) return key as SettingsTab;
  return LEGACY[key] ?? 'overview';
}

export const hashForTab = (tab: SettingsTab): string => `#${tab}`;

export function nextTab(current: SettingsTab, key: string): SettingsTab | null {
  const i = SETTINGS_TABS.findIndex((t) => t.id === current);
  const n = SETTINGS_TABS.length;
  if (key === 'ArrowRight') return SETTINGS_TABS[(i + 1) % n].id;
  if (key === 'ArrowLeft') return SETTINGS_TABS[(i - 1 + n) % n].id;
  if (key === 'Home') return SETTINGS_TABS[0].id;
  if (key === 'End') return SETTINGS_TABS[n - 1].id;
  return null;
}
