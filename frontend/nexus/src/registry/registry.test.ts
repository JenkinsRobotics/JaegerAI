import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ALL_DESTINATIONS, phoneTabs, sidebarKey, ADDON_DESTINATIONS,
  CORE_DESTINATIONS,
  findDestination,
  resolveDestinationId,
} from './destinations.ts';
import { ADD_MENU_PANELS, DOCKABLE_PANELS, PANEL_REGISTRY, isValidPanelId } from './panels.ts';
import { COMMAND_REGISTRY } from './commands.ts';

test('core navigation is clean and duplicate aliases / empty launcher stubs are removed', () => {
  assert.deepEqual(CORE_DESTINATIONS.map((d) => d.id), ['home', 'chat', 'agents', 'work', 'library', 'automations', 'extensions']);
  assert.ok(!ADDON_DESTINATIONS.some((d) => d.id === 'work'));
  for (const dead of ['robotics', 'creative', 'developer']) {
    assert.ok(!ALL_DESTINATIONS.some((d) => d.id === dead), 'Empty launcher stub must be removed: ' + dead);
  }
  assert.equal(resolveDestinationId('market'), 'extensions');
  for (const d of ADDON_DESTINATIONS) assert.equal(resolveDestinationId(sidebarKey(d.id)), d.id);
  // Deep-link backward compatibility
  assert.equal(resolveDestinationId('jaeger'), 'chat');
  assert.equal(resolveDestinationId('library'), 'library');
  assert.equal(resolveDestinationId('artifacts'), 'library');
  assert.equal(resolveDestinationId('memory-wiki'), 'settings');
  assert.equal(resolveDestinationId('research'), 'library');
  assert.equal(resolveDestinationId('routines'), 'automations');
  assert.equal(resolveDestinationId('inbox'), 'work');
  assert.equal(resolveDestinationId('connections'), 'extensions');
});

test('phone matrix defaults to Home / Chat / Work / Library / More and rejects corrupt preferences', () => {
  const defaults = phoneTabs(null);
  assert.deepEqual(defaults.map((d) => d.id), ['home', 'chat', 'work', 'library', 'more']);
  assert.deepEqual(defaults.map((d) => d.phoneLabel ?? d.label), ['Home', 'Chat', 'Work', 'Library', 'More']);

  const custom = ['more', 'home', 'work', 'agents', 'chat'];
  assert.deepEqual(phoneTabs(custom).map((d) => d.id), custom);
  for (const bad of [null, [], [...custom, 'office'], ['chat', ...custom.slice(1)], ['more', 'more', ...custom.slice(2)], ['more', 'bogus', ...custom.slice(2)]]) {
    assert.deepEqual(phoneTabs(bad).map((d) => d.id), ['home', 'chat', 'work', 'library', 'more']);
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

test('Phone drawer keeps the chosen order without hiding essential pages or duplicating More', async () => {
  const {phoneMenu} = await import('./destinations.ts')
  const order = phoneMenu(phoneTabs(['work','market','chat','more','settings'])).map(d => d.id)
  assert.deepEqual(order, ['work','extensions','chat','home','agents','library','automations'])
  const defaults = phoneMenu(phoneTabs(null))
  assert.deepEqual(defaults.map(d => d.id), ['home','chat','work','library','agents','automations','extensions'])
  assert.deepEqual(new Set(defaults), new Set(CORE_DESTINATIONS))
})
