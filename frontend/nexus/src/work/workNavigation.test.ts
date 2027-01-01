import assert from 'node:assert/strict';
import test from 'node:test';
import { browse, closeWork, emptyWorkspace, openWork, workKey, workSectionFromHash } from './workNavigation.ts';

const task = { kind: 'task', id: 'same', label: 'Review results' } as const;
const file = { kind: 'asset', id: 'same', sessionId: 'one', label: 'Report' } as const;

test('browsing sections never creates work tabs or forgets opened items', () => {
  const state = browse(browse(emptyWorkspace, 'library'), 'board');
  assert.deepEqual(state.items, []);
  const list = browse(openWork(state, task), 'plans');
  assert.equal(list.active, null);
  assert.deepEqual(list.items, [task]);
  assert.equal(workSectionFromHash('#/work/plans'), 'plans');
  assert.equal(workSectionFromHash('#/work/toString'), undefined);
});

test('opening a work item focuses it once by kind and identity, never by title', () => {
  const other = { ...file, sessionId: 'two' };
  const state = openWork(openWork(openWork(emptyWorkspace, task), file), other);
  assert.equal(state.items.length, 3);
  const updated = openWork(state, { ...file, label: 'Renamed' });
  assert.equal(updated.items.length, 3);
  assert.equal(updated.items[1].label, 'Renamed');
  assert.equal(updated.active, workKey(file));
  assert.equal(updated.section, 'library');
});

test('closing an inactive tab preserves focus, last close returns to the owning list', () => {
  const both = openWork(openWork(emptyWorkspace, task), file);
  assert.equal(closeWork(both, workKey(task)).active, workKey(file));
  const one = closeWork(both, workKey(file));
  assert.equal(one.active, workKey(task));
  assert.equal(one.section, 'board');
  assert.deepEqual(closeWork(one, workKey(task)), browse(emptyWorkspace, 'board'));
  const browsing = browse(both, 'activity');
  assert.equal(closeWork(browsing, workKey(task)).section, 'activity');
});
