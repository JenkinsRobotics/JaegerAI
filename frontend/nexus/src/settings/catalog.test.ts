import test from 'node:test';
import assert from 'node:assert/strict';
import { groups } from './catalog.ts';

test('settings catalog surfaces all core and previously hidden real settings pages', () => {
  const ids = new Set(groups.flatMap((g) => g.rows.map((r) => r.id)));
  for (const required of [
    'agents', 'approvals', 'permissions', 'tools', 'skills', 'subagent-resume', 'worktrees',
    'models', 'providers', 'control-plane',
    'integrations', 'connectors', 'pairing', 'browser', 'mail-steward', 'vault',
    'memory',
    'general', 'billing', 'usage', 'sessions', 'backup', 'sqlite-backups',
    'appearance', 'notifications', 'keybinds',
    'gateway', 'system', 'reliability',
    'about', 'documentation', 'plugins', 'advanced',
  ]) {
    assert.ok(ids.has(required), 'Settings catalog must surface page: ' + required);
  }
  for (const row of groups.flatMap((g) => g.rows)) {
    assert.ok(row.label && row.icon && row.description);
  }
});
