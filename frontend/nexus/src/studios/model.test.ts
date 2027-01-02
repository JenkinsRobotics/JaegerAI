import assert from 'node:assert/strict';
import test from 'node:test';
import { emptyWorkspace, openWork, workKey, workSectionFromHash } from '../work/workNavigation.ts';
import { studioItem, readInputs, latestProjects } from './model.ts';
import type { Studio, Job } from '../gateway/studios.ts';
const spec = {
  id: 'tools/render',
  title: 'Clip',
  fields: [
    { name: 'script', kind: 'string' },
    { name: 'seed', kind: 'integer' },
    { name: 'scenes', kind: 'array' },
  ],
} as Studio;
test('studio tabs retain project identity and do not collide with assets', () => {
  const item = studioItem(spec, 'p');
  const state = openWork(openWork(openWork(emptyWorkspace, item), studioItem(spec, 'q')), item);
  assert.equal(state.items.length, 2);
  assert.equal(state.section, 'studios');
  assert.equal(state.active, workKey(item));
  assert.equal(workSectionFromHash('#/library/outputs'), 'outputs');
});
test('studio requests only include declared inputs and support directed takes', () => {
  assert.deepEqual(readInputs(spec, { script: '', seed: '0', approved: 'true', scenes: '[{"text":"Hi"}]' }), {
    seed: 0,
    scenes: [{ text: 'Hi' }],
  });
  assert.throws(() => readInputs(spec, { scenes: 'x' }));
});
test('projects group revisions in newest-first order', () => {
  const jobs = [
    { id: '3', project: 'a' },
    { id: '2', project: 'b' },
    { id: '1', project: 'a' },
  ] as Job[];
  assert.deepEqual(latestProjects(jobs), jobs.slice(0, 2));
});
