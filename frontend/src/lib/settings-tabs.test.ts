import { describe, expect, it } from 'vitest';
import { SETTINGS_TABS, tabFromHash, hashForTab, nextTab } from './settings-tabs';

describe('settings tabs', () => {
  it('has the four agreed tabs in order', () => {
    expect(SETTINGS_TABS.map((t) => t.id)).toEqual(['overview', 'instructions', 'skills', 'integrations']);
  });
  it('opens Overview when there is no hash or an unknown one', () => {
    expect(tabFromHash('')).toBe('overview');
    expect(tabFromHash('#nonsense')).toBe('overview');
  });
  it('reads the new hashes', () => {
    expect(tabFromHash('#skills')).toBe('skills');
    expect(tabFromHash('#instructions')).toBe('instructions');
    expect(tabFromHash('#integrations')).toBe('integrations');
    expect(tabFromHash('#overview')).toBe('overview');
  });
  it('keeps old anchors working', () => {
    expect(tabFromHash('#workspace')).toBe('instructions');
    expect(tabFromHash('#mcp')).toBe('integrations');
    expect(tabFromHash('#capabilities')).toBe('overview');
    expect(tabFromHash('#runtime')).toBe('overview');
  });
  it('writes a hash for each tab', () => {
    for (const t of SETTINGS_TABS) expect(tabFromHash(hashForTab(t.id))).toBe(t.id);
  });
  it('writes a real URL hash, with the #', () => {
    expect(hashForTab('skills')).toBe('#skills');
  });
  it('moves with arrow keys and wraps', () => {
    expect(nextTab('overview', 'ArrowRight')).toBe('instructions');
    expect(nextTab('integrations', 'ArrowRight')).toBe('overview');
    expect(nextTab('overview', 'ArrowLeft')).toBe('integrations');
    expect(nextTab('skills', 'Home')).toBe('overview');
    expect(nextTab('skills', 'End')).toBe('integrations');
    expect(nextTab('skills', 'x')).toBeNull();
  });
});
