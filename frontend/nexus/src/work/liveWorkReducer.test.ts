import test from 'node:test';
import assert from 'node:assert/strict';
import {
  LIVE_WORK_SCHEMA,
  type LiveWorkSnapshot,
  type WorkRun,
  type WorkStep,
} from './liveWorkContract.ts';
import {
  applyLiveWorkDelta,
  evaluateSeqAdvance,
  isValidLiveWorkSchema,
} from './liveWorkReducer.ts';

function makeSnapshot(): LiveWorkSnapshot {
  const step1: WorkStep = {
    step_id: 'step-1',
    plan_id: 'plan-1',
    project_id: 'proj-1',
    key: 'S1',
    title: 'Implement contract',
    state: 'working',
    owner: 'SWE',
    holder: 'SWE',
    deliverables: ['liveWorkContract.ts'],
    verification: 'unverified',
    verification_detail: {},
    result: '',
    active: true,
    updated_at: 100,
  };
  const step2: WorkStep = {
    step_id: 'step-2',
    plan_id: 'plan-1',
    project_id: 'proj-1',
    key: 'S2',
    title: 'Run tests',
    state: 'ready',
    owner: 'SWE',
    holder: '',
    deliverables: [],
    verification: 'unverified',
    verification_detail: {},
    result: '',
    active: false,
    updated_at: 100,
  };
  const run1: WorkRun = {
    run_id: 'run-1',
    kind: 'turn',
    agent: 'SWE',
    session_id: 'sess-1',
    generation: 1,
    status: 'running',
    task: 'Build live view',
    plan_id: 'plan-1',
    step_id: 'step-1',
    current_tool: null,
    started_at: 100,
  };
  return {
    schema: LIVE_WORK_SCHEMA,
    cursor: 10,
    generated_at: 100,
    health: {
      enabled: true,
      up: 1,
      degraded: 0,
      down: 0,
      off: 0,
      unknown: 0,
      modules: [
        {
          module: 'gateway',
          health: 'up',
          status_health: 'healthy',
          maturity: 'stable',
          open_defects: [],
          last_evidence_at: 100,
        },
      ],
      open_defect_count: 0,
    },
    runs: [run1],
    plans: [
      {
        plan_id: 'plan-1',
        project_id: 'proj-1',
        title: 'Live Work View',
        state: 'active',
        steps: [step1, step2],
        done: 0,
        verified: 0,
        total: 2,
      },
    ],
    receipts: [],
  };
}

test('applyLiveWorkDelta applies health, run, tool, step, plan, and receipt deltas', () => {
  let snap = makeSnapshot();

  // health.changed
  let res = applyLiveWorkDelta(snap, {
    event: 'work.health.changed',
    module: {
      module: 'gateway',
      health: 'degraded',
      status_health: 'degraded',
      maturity: 'stable',
      open_defects: ['high latency'],
      last_evidence_at: 101,
    },
  });
  assert.equal(res.needsResync, false);
  snap = res.snapshot;
  assert.equal(snap.health.up, 0);
  assert.equal(snap.health.degraded, 1);
  assert.equal(snap.health.open_defect_count, 1);

  // tool.started -> tool.progress -> tool.finished
  res = applyLiveWorkDelta(snap, {
    event: 'work.tool.started',
    run_id: 'run-1',
    session_id: 'sess-1',
    tool: {
      call_id: 'call-1',
      tool: 'edit_file',
      file: 'src/work/LiveChecklistView.tsx',
      summary: 'Editing view',
      started_at: 102,
      progress: 'writing',
      fraction: 0.25,
    },
  });
  assert.equal(res.needsResync, false);
  snap = res.snapshot;
  assert.equal(snap.runs[0].current_tool?.tool, 'edit_file');

  res = applyLiveWorkDelta(snap, {
    event: 'work.tool.progress',
    run_id: 'run-1',
    call_id: 'call-1',
    progress: 'verifying',
    fraction: 0.75,
  });
  snap = res.snapshot;
  assert.equal(snap.runs[0].current_tool?.progress, 'verifying');
  assert.equal(snap.runs[0].current_tool?.fraction, 0.75);

  res = applyLiveWorkDelta(snap, {
    event: 'work.tool.finished',
    run_id: 'run-1',
    call_id: 'call-1',
    ok: true,
    output_preview: 'saved',
    file: 'src/work/LiveChecklistView.tsx',
  });
  snap = res.snapshot;
  assert.equal(snap.runs[0].current_tool, null);

  // step.changed recalculates plan done/verified counts
  res = applyLiveWorkDelta(snap, {
    event: 'work.step.changed',
    step: {
      ...snap.plans[0].steps[0],
      state: 'done',
      active: false,
      verification: 'verified',
      result: 'Contract written',
      updated_at: 105,
    },
  });
  assert.equal(res.needsResync, false);
  snap = res.snapshot;
  assert.equal(snap.plans[0].done, 1);
  assert.equal(snap.plans[0].verified, 1);
  assert.equal(snap.plans[0].steps[0].result, 'Contract written');

  // plan.changed
  res = applyLiveWorkDelta(snap, {
    event: 'work.plan.changed',
    plan_id: 'plan-1',
    state: 'completed',
    done: 2,
    verified: 2,
    total: 2,
  });
  snap = res.snapshot;
  assert.equal(snap.plans[0].state, 'completed');
  assert.equal(snap.plans[0].done, 2);

  // receipt.recorded prepends newest first and deduplicates by receipt_id
  res = applyLiveWorkDelta(snap, {
    event: 'work.receipt.recorded',
    receipt: {
      receipt_id: 'rc-1',
      kind: 'step_verify',
      subject: 'step-1',
      outcome: 'pass',
      verifier: 'qa-bot',
      checks: [{ name: 'tsc', ok: true }],
      recorded_at: 106,
    },
  });
  snap = res.snapshot;
  assert.equal(snap.receipts.length, 1);
  assert.equal(snap.receipts[0].receipt_id, 'rc-1');

  // run.finished removes run cleanly
  res = applyLiveWorkDelta(snap, {
    event: 'work.run.finished',
    run_id: 'run-1',
    session_id: 'sess-1',
    status: 'completed',
  });
  snap = res.snapshot;
  assert.equal(snap.runs.length, 0);
});

test('applyLiveWorkDelta triggers resync on unknown run, plan, step, or schema mismatch', () => {
  const snap = makeSnapshot();

  const unknownRun = applyLiveWorkDelta(snap, {
    event: 'work.tool.started',
    run_id: 'run-missing',
    session_id: 'sess-1',
    tool: { call_id: 'c1', tool: 'shell', file: '', summary: '', started_at: 1, progress: '', fraction: null },
  });
  assert.equal(unknownRun.needsResync, true);
  assert.equal(unknownRun.reason, 'unknown_run');

  const unknownPlan = applyLiveWorkDelta(snap, {
    event: 'work.plan.changed',
    plan_id: 'plan-missing',
    state: 'active',
    done: 0,
    verified: 0,
    total: 1,
  });
  assert.equal(unknownPlan.needsResync, true);
  assert.equal(unknownPlan.reason, 'unknown_plan');

  const unknownStep = applyLiveWorkDelta(snap, {
    event: 'work.step.changed',
    step: { ...snap.plans[0].steps[0], step_id: 'step-missing' },
  });
  assert.equal(unknownStep.needsResync, true);
  assert.equal(unknownStep.reason, 'unknown_step');

  const badSchemaSnap = { ...snap, schema: 'jaeger.work.live.v999' as typeof LIVE_WORK_SCHEMA };
  const schemaRes = applyLiveWorkDelta(badSchemaSnap, {
    event: 'work.run.finished',
    run_id: 'run-1',
    session_id: 'sess-1',
    status: 'done',
  });
  assert.equal(schemaRes.needsResync, true);
  assert.equal(schemaRes.reason, 'schema_mismatch');
  assert.equal(isValidLiveWorkSchema('jaeger.work.live.v1'), true);
  assert.equal(isValidLiveWorkSchema('jaeger.work.live.v2'), false);
});

test('evaluateSeqAdvance detects contiguous advance, duplicates, and sequence gaps', () => {
  assert.deepEqual(evaluateSeqAdvance(10, 11), { nextCursor: 11, gap: false, duplicate: false });
  assert.deepEqual(evaluateSeqAdvance(10, 10), { nextCursor: 10, gap: false, duplicate: true });
  assert.deepEqual(evaluateSeqAdvance(10, 8), { nextCursor: 10, gap: false, duplicate: true });
  assert.deepEqual(evaluateSeqAdvance(10, 13), { nextCursor: 13, gap: true, duplicate: false });
});
