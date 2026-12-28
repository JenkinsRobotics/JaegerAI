import test from 'node:test';
import assert from 'node:assert/strict';
import {
  computePlanProgress,
  normalizePlanStep,
  verifyProjectStep,
  visiblePlanActions,
} from './projectsPlans.ts';
import { createGoal, listGoals, normalizeGoal, updateGoal } from './goals.ts';

function mockFetch(payload: unknown, status = 200): typeof fetch {
  return (async (_input: RequestInfo | URL, _init?: RequestInit) =>
    new Response(JSON.stringify(payload), {
      status,
      headers: { 'Content-Type': 'application/json' },
    })) as typeof fetch;
}

test('BUG-113: normalizePlanStep preserves deliverables, verification, and live_deliverable_check', () => {
  const step = normalizePlanStep({
    item_id: 'itm_42',
    key: 's1',
    title: 'Build adapter',
    owner: 'swe',
    state: 'working',
    depends_on: ['itm_41'],
    deliverables: ['src/adapter.ts', { path: 'src/adapter.test.ts' }],
    verification: { ok: false, error: 'missing test' },
    live_deliverable_check: { ok: true, artifacts: [{ path: 'src/adapter.ts', exists: true }] },
  });
  assert.equal(step.id, 'itm_42');
  assert.deepEqual(step.deliverables, ['src/adapter.ts', 'src/adapter.test.ts']);
  assert.equal(step.verification?.ok, false);
  assert.equal(step.live_deliverable_check?.ok, true);
  assert.deepEqual(step.depends_on, ['itm_41']);
});

test('BUG-113: computePlanProgress computes done, verified, total, and percent', () => {
  const progress = computePlanProgress({
    steps: [
      { id: '1', title: 'A', state: 'done', verification: { ok: true } },
      { id: '2', title: 'B', state: 'working', live_deliverable_check: { ok: true } },
      { id: '3', title: 'C', state: 'ready' },
      { id: '4', title: 'D', state: 'done' },
    ],
  });
  assert.deepEqual(progress, { done: 2, verified: 2, total: 4, percent: 50 });
});

test('BUG-113: visiblePlanActions gates dismiss to suggested, pause to active, cancel to active|paused', () => {
  assert.deepEqual(visiblePlanActions('suggested'), {
    canRun: true,
    canDismiss: true,
    canResume: false,
    canPause: false,
    canCancel: false,
  });
  assert.deepEqual(visiblePlanActions('active'), {
    canRun: false,
    canDismiss: false,
    canResume: false,
    canPause: true,
    canCancel: true,
  });
  assert.deepEqual(visiblePlanActions('paused'), {
    canRun: false,
    canDismiss: false,
    canResume: true,
    canPause: false,
    canCancel: true,
  });
  assert.deepEqual(visiblePlanActions('dismissed'), {
    canRun: false,
    canDismiss: false,
    canResume: false,
    canPause: false,
    canCancel: false,
  });
});

test('BUG-113: verifyProjectStep posts summary to /v1/projects/{id}/steps/{item_id}/verify', async () => {
  let seenUrl = '';
  let seenBody = '';
  const fakeFetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    seenUrl = String(input);
    seenBody = String(init?.body ?? '');
    return new Response(JSON.stringify({ ok: true, verification: { ok: true } }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  }) as typeof fetch;

  const res = await verifyProjectStep('proj_1', 'itm_42', 'Deliverables checked', fakeFetch);
  assert.equal(seenUrl, '/v1/projects/proj_1/steps/itm_42/verify');
  assert.deepEqual(JSON.parse(seenBody), { summary: 'Deliverables checked' });
  assert.equal(res.ok, true);
});

test('BUG-115: goals adapter parses exact /v1/memory/goals GET, POST, and PATCH contracts', async () => {
  const sampleGoal = {
    goal_id: 'goal_001',
    domain: 'engineering',
    title: 'Ship parity wave 2',
    status: 'active',
    priority: 1,
    checkpoint: { phase: 'verify' },
    notes: 'All tests green',
    updated_at: 1735390000,
  };

  assert.equal(normalizeGoal(sampleGoal).goal_id, 'goal_001');

  const listed = await listGoals(
    { status: 'active' },
    mockFetch({ ok: true, goals: [sampleGoal], count: 1 }),
  );
  assert.equal(listed.length, 1);
  assert.equal(listed[0].title, 'Ship parity wave 2');
  assert.equal(listed[0].priority, 1);

  const created = await createGoal(
    { title: 'Ship parity wave 2', domain: 'engineering', priority: 1 },
    mockFetch({ ok: true, goal: sampleGoal }, 201),
  );
  assert.equal(created.goal_id, 'goal_001');

  let patchUrl = '';
  let patchBody = '';
  const patched = await updateGoal('goal_001', { status: 'paused' }, (async (url: RequestInfo | URL, init?: RequestInit) => {
    patchUrl = String(url);
    patchBody = String(init?.body ?? '');
    return new Response(JSON.stringify({ ok: true, goal: { ...sampleGoal, status: 'paused' } }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  }) as typeof fetch);
  assert.equal(patchUrl, '/v1/memory/goals/goal_001');
  assert.deepEqual(JSON.parse(patchBody), { status: 'paused' });
  assert.equal(patched.status, 'paused');
});
