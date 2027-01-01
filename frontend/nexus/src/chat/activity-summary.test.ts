import test from 'node:test';
import assert from 'node:assert/strict';
import { emptyState, reduce } from './state.ts';
import { activityStatus, activitySummary } from './activity-summary.ts';

test('mixed progress keeps failures visible alongside live work', () => {
  assert.equal(activitySummary(['complete','error','running']), '1 of 3 done · 1 running · 1 failed');
  assert.equal(activitySummary(['error','complete']), '1 of 2 done · 1 failed');
  assert.equal(activitySummary(['complete','complete']), '2 steps completed');
});

test('owner stop distinguishes an interrupted approval from earlier errors and late success', () => {
  const start = { type:'tool.start', requestId:'r', tool:'write_file', callId:'w' } as const;
  const done = { ...start, type:'tool.complete' } as const;
  const running = reduce(reduce(reduce(emptyState(), start), {...done, error:'denied'}), {...start,callId:'b'});
  const stopped = reduce(running,{type:'stopped'});
  const row = stopped.rows[0];
  assert.ok(row.kind === 'reply');
  assert.equal(activitySummary(row.tools.map(activityStatus)), '0 of 2 done · 1 stopped · 1 failed');
  for (const [error, expected] of [['denied','stopped'],['disk full','error'],[undefined,'complete']] as const) {
    const late = reduce(stopped, {...done,callId:'b',error}).rows[0];
    assert.ok(late.kind === 'reply');
    assert.equal(activityStatus(late.tools[1]),expected);
  }
});
