import test from 'node:test';
import assert from 'node:assert/strict';
import { activitySummary } from './activity-summary.ts';

test('mixed progress keeps failures visible alongside live work', () => {
  assert.equal(activitySummary(['complete','error','running']), '1 of 3 done · 1 running · 1 failed');
  assert.equal(activitySummary(['error','complete']), '1 of 2 done · 1 failed');
  assert.equal(activitySummary(['complete','complete']), '2 steps completed');
});
