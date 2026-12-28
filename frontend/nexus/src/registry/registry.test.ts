import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ALL_DESTINATIONS, phoneTabs, sidebarKey, ADDON_DESTINATIONS,
  CORE_DESTINATIONS,
  SECONDARY_DESTINATIONS,
  findDestination,
  resolveDestinationId,
} from './destinations.ts';
import { ADD_MENU_PANELS, DOCKABLE_PANELS, PANEL_REGISTRY, isValidPanelId } from './panels.ts';
import { COMMAND_REGISTRY } from './commands.ts';

test('core navigation is clean and duplicate aliases / empty launcher stubs are removed', () => {
  assert.deepEqual(CORE_DESTINATIONS.map((d) => d.id), ['home', 'chat', 'agents', 'work', 'library']);
  assert.equal(SECONDARY_DESTINATIONS.length, 0, 'Duplicate aliases Jaeger and Memory Wiki must be removed');
  assert.ok(!ADDON_DESTINATIONS.some((d) => d.id === 'work'));
  for (const dead of ['robotics', 'creative', 'developer']) {
    assert.ok(!ALL_DESTINATIONS.some((d) => d.id === dead), 'Empty launcher stub must be removed: ' + dead);
  }
  assert.ok(ADDON_DESTINATIONS.some((d) => d.id === 'market'), 'Market should live under More/Add-ons');
  for (const d of ADDON_DESTINATIONS) assert.equal(resolveDestinationId(sidebarKey(d.id)), d.id);
  // Deep-link backward compatibility
  assert.equal(resolveDestinationId('jaeger'), 'chat');
  assert.equal(resolveDestinationId('memory-wiki'), 'library');
  assert.equal(resolveDestinationId('research'), 'library');
  assert.equal(resolveDestinationId('routines'), 'work');
  assert.equal(resolveDestinationId('inbox'), 'work');
  assert.equal(resolveDestinationId('connections'), 'settings');
});

test('phone matrix defaults to Chat / Agents / Work / Research / More and rejects corrupt preferences', () => {
  const defaults = phoneTabs(null);
  assert.deepEqual(defaults.map((d) => d.id), ['chat', 'agents', 'work', 'library', 'more']);
  assert.deepEqual(defaults.map((d) => d.phoneLabel ?? d.label), ['Chat', 'Agents', 'Work', 'Research', 'More']);

  const custom = ['more', 'home', 'work', 'agents', 'chat'];
  assert.deepEqual(phoneTabs(custom).map((d) => d.id), custom);
  for (const bad of [null, [], [...custom, 'library'], ['chat', ...custom.slice(1)], ['more', 'more', ...custom.slice(2)], ['more', 'bogus', ...custom.slice(2)]]) {
    assert.deepEqual(phoneTabs(bad).map((d) => d.id), ['chat', 'agents', 'work', 'library', 'more']);
  }
});

test('All destinations and panels have unique IDs and valid definitions', () => {
  const destIds = ALL_DESTINATIONS.map((d) => d.id);
  assert.equal(new Set(destIds).size, destIds.length, 'destination IDs must be unique');
  assert.equal(resolveDestinationId('mac'), 'machine');
  assert.equal(resolveDestinationId('unknown-route'), 'chat');
  assert.equal(findDestination('work')?.label, 'Work');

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
