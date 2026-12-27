import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ALL_DESTINATIONS,phoneTabs,sidebarKey,ADDON_DESTINATIONS,
  CORE_DESTINATIONS,
  SECONDARY_DESTINATIONS,
  findDestination,
  resolveDestinationId,
} from './destinations.ts';
import { ADD_MENU_PANELS, DOCKABLE_PANELS, PANEL_REGISTRY, isValidPanelId } from './panels.ts';
import { COMMAND_REGISTRY } from './commands.ts';

test('core navigation and permanent Work',()=>{
  assert.deepEqual(CORE_DESTINATIONS.map(d=>d.id),'home chat work agents library routines inbox connections market'.split(' '));
  assert.ok(!ADDON_DESTINATIONS.some(d=>d.id==='work'));
  for(const d of ADDON_DESTINATIONS) assert.equal(resolveDestinationId(sidebarKey(d.id)),d.id);
  for(const d of SECONDARY_DESTINATIONS) assert.equal(resolveDestinationId(d.id),d.routesTo);
});
test('phone customization preserves access and rejects corrupt preferences',()=>{
  const custom=['more','developer','home','work','agents'];
  assert.deepEqual(phoneTabs(custom).map(d=>d.id),custom);
  for(const bad of [null,[],[...custom,'chat'],['chat',...custom.slice(1)],['more','home',...custom.slice(2)],['more','bogus',...custom.slice(2)]])
    assert.deepEqual(phoneTabs(bad).map(d=>d.id),['chat','work','home','inbox','more']);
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
