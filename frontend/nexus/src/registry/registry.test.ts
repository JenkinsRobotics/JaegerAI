import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ALL_DESTINATIONS,
  CORE_DESTINATIONS,
  SECONDARY_DESTINATIONS,
  findDestination,
  resolveDestinationId,
} from './destinations.ts';
import { ADD_MENU_PANELS, DOCKABLE_PANELS, PANEL_REGISTRY, isValidPanelId } from './panels.ts';
import { COMMAND_REGISTRY } from './commands.ts';

test('CORE_DESTINATIONS preserves canonical Hermes order rebranded for Jaeger AI', () => {
  assert.deepEqual(
    CORE_DESTINATIONS.map((d) => [d.id, d.label]),
    [
      ['chat', 'Chats'],
      ['agents', 'Agents'],
      ['connections', 'Connections'],
      ['market', 'Jaeger Market'],
      ['library', 'Library'],
      ['routines', 'Routines'],
      ['inbox', 'Inbox'],
    ],
  );
  assert.deepEqual(
    SECONDARY_DESTINATIONS.map((d) => [d.id, d.label]),
    [
      ['jaeger', 'Jaeger'],
      ['memory-wiki', 'Memory Wiki'],
    ],
  );
});

test('All destinations and panels have unique IDs and valid definitions', () => {
  const destIds = ALL_DESTINATIONS.map((d) => d.id);
  assert.equal(new Set(destIds).size, destIds.length, 'destination IDs must be unique');
  assert.equal(resolveDestinationId('mac'), 'machine');
  assert.equal(resolveDestinationId('unknown-route'), 'chat');
  assert.equal(findDestination('work')?.label, 'Work & Queue');

  const panelIds = PANEL_REGISTRY.map((p) => p.id);
  assert.equal(new Set(panelIds).size, panelIds.length, 'panel IDs must be unique');
  assert.ok(isValidPanelId('worldview'));
  assert.ok(isValidPanelId('avatar'));
  assert.ok(isValidPanelId('machine'));
  assert.ok(!isValidPanelId('nonexistent'));
  assert.ok(DOCKABLE_PANELS.every((p) => p.id !== 'chat'));
  assert.ok(ADD_MENU_PANELS.some((p) => p.id === 'files'));
  assert.ok(ADD_MENU_PANELS.some((p) => p.id === 'terminal'));
  assert.ok(ADD_MENU_PANELS.some((p) => p.id === 'review'));
  assert.ok(ADD_MENU_PANELS.some((p) => p.id === 'browser'));
  assert.ok(ADD_MENU_PANELS.some((p) => p.id === 'worldview'));
  assert.ok(ADD_MENU_PANELS.some((p) => p.id === 'avatar'));
  assert.ok(COMMAND_REGISTRY.length >= 6);
});
