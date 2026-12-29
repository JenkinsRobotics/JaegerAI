import test from 'node:test';
import assert from 'node:assert/strict';

import {
  isSubagentActive,
  selectActiveSubagents,
  summarizeWorkingPill,
  workerKeys,
} from './handoffs.ts';
import { classifySessionRunBucket } from './rail-helpers.ts';
import { buildLivePlan } from './live-plan.ts';
import type { SubagentRun } from '../gateway/types.ts';

function makeRun(overrides: Partial<SubagentRun> & Record<string, unknown>): SubagentRun {
  return {
    agentId: 'sub_alpha_1',
    role: 'alpha',
    title: 'Fix task',
    status: 'running',
    steps: 1,
    progress: [],
    startedAt: Date.now() - 5000,
    ...overrides,
  } as SubagentRun;
}

test('isSubagentActive rejects paused, blocked, idle, offline, stalled, and finished runs', () => {
  for (const status of ['paused', 'blocked', 'needs_input', 'idle', 'offline', 'stalled', 'completed', 'failed', 'cancelled']) {
    assert.equal(isSubagentActive(makeRun({ status })), false, `expected ${status} to be inactive`);
  }
  assert.equal(isSubagentActive(makeRun({ status: 'running', finishedAt: Date.now() })), false);
  for (const status of ['running', 'working', 'thinking', 'executing']) {
    assert.equal(isSubagentActive(makeRun({ status })), true, `expected ${status} to be active`);
  }
});

test('workerKeys distinguishes permanent owner identities from temporary sub_* worker IDs and skips inactive runs', () => {
  const runs = [
    makeRun({ agentId: 'sub_alpha_111', role: 'alpha', status: 'executing' }),
    makeRun({ agentId: 'sub_alpha_222', role: 'alpha', status: 'thinking' }),
    makeRun({ agentId: 'sub_ares_333', role: 'ares', status: 'paused' }),
    makeRun({ agentId: 'sub_ghost_444', role: 'ghost', status: 'blocked' }),
  ];

  const keys = workerKeys(runs);
  assert.equal(keys.has('alpha'), true);
  assert.equal(keys.has('sub_alpha_111'), false);
  assert.equal(keys.has('sub_alpha_222'), false);
  assert.equal(keys.has('ares'), false);
  assert.equal(keys.has('ghost'), false);

  const pill = summarizeWorkingPill(selectActiveSubagents(runs), Date.now());
  assert.ok(pill);
  assert.equal(pill.count, 2);
  assert.equal(pill.headline, '2 tasks running');
  assert.equal(pill.detail, 'Alpha');
});

test('classifySessionRunBucket maps executing, blocked, and terminal/paused states truthfully', () => {
  assert.equal(classifySessionRunBucket({ sessionId: 's1', status: 'executing' }), 'running');
  assert.equal(classifySessionRunBucket({ sessionId: 's2', status: 'thinking' }), 'running');
  assert.equal(classifySessionRunBucket({ sessionId: 's3', status: 'blocked' }), 'needs_input');
  assert.equal(classifySessionRunBucket({ sessionId: 's4', status: 'needs_input' }), 'needs_input');
  assert.equal(classifySessionRunBucket({ sessionId: 's5', status: 'paused' }), 'idle');
  assert.equal(classifySessionRunBucket({ sessionId: 's6', status: 'failed' }), 'idle');
  assert.equal(classifySessionRunBucket({ sessionId: 's7', status: 'completed' }), 'idle');
  assert.equal(classifySessionRunBucket({ sessionId: 's8', status: 'offline' }), 'idle');
});

test('saved in_progress checklist steps render as paused, never active, when no turn is pending', () => {
  const plan = buildLivePlan(
    {
      pending: null,
      turnState: 'idle',
      todoSteps: [
        { id: '1', title: 'Audit logs', status: 'done' },
        { id: '2', title: 'Implement fix', status: 'in_progress' },
        { id: '3', title: 'Verify tests', status: 'pending' },
      ],
    },
    [],
  );
  assert.ok(plan);
  assert.equal(plan.steps[0].state, 'done');
  assert.equal(plan.steps[1].state, 'paused');
  assert.equal(plan.steps[2].state, 'pending');
});
