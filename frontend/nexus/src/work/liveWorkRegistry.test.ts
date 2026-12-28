import test from 'node:test';
import assert from 'node:assert/strict';
import {
  createLiveWorkRegistry,
  getLiveWorkView,
  listLiveWorkViews,
} from './liveWorkRegistry.ts';
import type { LiveWorkViewPlugin } from './liveWorkPlugin.ts';

function dummyPlugin(id: string, label: string): LiveWorkViewPlugin {
  return {
    id,
    label,
    icon: null,
    Component: () => null,
  };
}

test('default registry registers checklist and office at module load', () => {
  const views = listLiveWorkViews();
  const ids = views.map((v) => v.id);
  assert.ok(ids.includes('checklist'), 'expected checklist plugin');
  assert.ok(ids.includes('office'), 'expected office plugin');
  assert.equal(getLiveWorkView('checklist')?.label, 'Checklist');
  assert.equal(getLiveWorkView('office')?.label, 'Office');
  assert.equal(getLiveWorkView('nonexistent'), undefined);
});

test('createLiveWorkRegistry supports plugin registration, lookup, and rejects duplicates', () => {
  const reg = createLiveWorkRegistry();
  reg.registerLiveWorkView(dummyPlugin('checklist', 'Checklist'));
  reg.registerLiveWorkView(dummyPlugin('office', 'Office'));
  reg.registerLiveWorkView(dummyPlugin('vr-office', 'VR Office'));

  assert.deepEqual(
    reg.listLiveWorkViews().map((v) => v.id),
    ['checklist', 'office', 'vr-office'],
  );
  assert.equal(reg.getLiveWorkView('vr-office')?.label, 'VR Office');

  assert.throws(
    () => reg.registerLiveWorkView(dummyPlugin('office', 'Office 2')),
    /Duplicate live work view plugin id: office/,
  );

  assert.throws(
    () => reg.registerLiveWorkView(dummyPlugin('   ', 'Blank')),
    /non-empty/,
  );
});
