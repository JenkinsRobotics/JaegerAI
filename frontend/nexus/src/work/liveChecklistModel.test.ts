import test from 'node:test';
import assert from 'node:assert/strict';
import { LIVE_WORK_SCHEMA, type LiveWorkSnapshot } from './liveWorkContract.ts';
import { buildChecklistModel } from './liveChecklistModel.ts';

function sampleSnapshot(): LiveWorkSnapshot {
  return {
    schema: LIVE_WORK_SCHEMA,
    cursor: 22,
    generated_at: 200,
    health: {
      enabled: true,
      up: 3,
      degraded: 1,
      down: 0,
      off: 1,
      unknown: 0,
      modules: [
        {
          module: 'gateway',
          health: 'up',
          status_health: 'healthy',
          maturity: 'stable',
          open_defects: [],
          last_evidence_at: 200,
        },
        {
          module: 'self_repair',
          health: 'degraded',
          status_health: 'degraded',
          maturity: 'beta',
          open_defects: ['peer check stale'],
          last_evidence_at: 190,
        },
      ],
      open_defect_count: 1,
    },
    runs: [
      {
        run_id: 'run-a',
        kind: 'subagent',
        agent: 'Designer',
        session_id: 'sess-design',
        generation: 1,
        status: 'running',
        task: 'Build checklist view',
        plan_id: 'plan-b',
        step_id: 'step-b1',
        current_tool: {
          call_id: 'c1',
          tool: 'write_file',
          file: 'src/work/LiveChecklistView.tsx',
          summary: 'Writing checklist',
          started_at: 198,
          progress: '60%',
          fraction: 0.6,
        },
        started_at: 195,
      },
      {
        run_id: 'run-b',
        kind: 'turn',
        agent: 'QA',
        session_id: 'sess-qa',
        generation: 2,
        status: 'running',
        task: 'Verify step',
        plan_id: 'plan-b',
        step_id: '',
        current_tool: null,
        started_at: 199,
      },
    ],
    plans: [
      {
        plan_id: 'plan-a',
        project_id: 'proj-1',
        title: 'Completed Plan',
        state: 'done',
        done: 1,
        verified: 1,
        total: 1,
        steps: [
          {
            step_id: 'step-a1',
            plan_id: 'plan-a',
            project_id: 'proj-1',
            key: 'A1',
            title: 'Done step',
            state: 'done',
            owner: 'SWE',
            holder: '',
            deliverables: ['a.ts'],
            verification: 'verified',
            verification_detail: {},
            result: 'All green',
            active: false,
            updated_at: 150,
          },
        ],
      },
      {
        plan_id: 'plan-b',
        project_id: 'proj-1',
        title: 'Active Plan',
        state: 'active',
        done: 0,
        verified: 0,
        total: 2,
        steps: [
          {
            step_id: 'step-b1',
            plan_id: 'plan-b',
            project_id: 'proj-1',
            key: 'B1',
            title: 'Build UI',
            state: 'working',
            owner: 'Designer',
            holder: '',
            deliverables: ['LiveChecklistView.tsx'],
            verification: 'pending',
            verification_detail: {},
            result: 'Drafting components',
            active: true,
            updated_at: 200,
          },
          {
            step_id: 'step-b2',
            plan_id: 'plan-b',
            project_id: 'proj-1',
            key: 'B2',
            title: 'Verify UI',
            state: 'ready',
            owner: '',
            holder: 'QA',
            deliverables: [],
            verification: 'unverified',
            verification_detail: {},
            result: '',
            active: false,
            updated_at: 199,
          },
        ],
      },
    ],
    receipts: [
      {
        receipt_id: 'rc-1',
        kind: 'step_verify',
        subject: 'step-b1',
        outcome: 'pass',
        verifier: 'qa-bot',
        checks: [{ name: 'tsc', ok: true }],
        recorded_at: 200,
      },
    ],
  };
}

test('buildChecklistModel handles null snapshot cleanly', () => {
  const m = buildChecklistModel(null, null);
  assert.equal(m.health, null);
  assert.equal(m.selectedPlan, null);
  assert.deepEqual(m.plans, []);
  assert.deepEqual(m.steps, []);
});

test('buildChecklistModel auto-selects active plan, links runs by step_id and owner, and maps health/receipts', () => {
  const snap = sampleSnapshot();
  const model = buildChecklistModel(snap, null);

  // Auto-selects plan-b because it has an active step
  assert.equal(model.selectedPlan?.plan_id, 'plan-b');
  assert.equal(model.plans.length, 2);
  assert.equal(model.health?.defectiveModules.length, 1);
  assert.equal(model.health?.defectiveModules[0].module, 'self_repair');

  // Step 1: active, matched by step_id, has tool and receipt
  const row1 = model.steps[0];
  assert.equal(row1.isActive, true);
  assert.equal(row1.ownerLabel, 'Designer');
  assert.equal(row1.liveRun?.run_id, 'run-a');
  assert.equal(row1.activeTool?.tool, 'write_file');
  assert.equal(row1.activeTool?.file, 'src/work/LiveChecklistView.tsx');
  assert.equal(row1.receipts.length, 1);
  assert.equal(row1.receipts[0].outcome, 'pass');

  // Step 2: owner falls back to holder ('QA'), matches run-b by agent
  const row2 = model.steps[1];
  assert.equal(row2.ownerLabel, 'QA');
  assert.equal(row2.liveRun?.run_id, 'run-b');

  // Explicit plan selection overrides auto-selection
  const explicit = buildChecklistModel(snap, 'plan-a');
  assert.equal(explicit.selectedPlan?.plan_id, 'plan-a');
  assert.equal(explicit.steps[0].step.step_id, 'step-a1');
});

test('buildChecklistModel exposes active runs when the snapshot has no project plans', () => {
  const base = sampleSnapshot();
  const noPlans: LiveWorkSnapshot = { ...base, plans: [] };
  const model = buildChecklistModel(noPlans, null);
  assert.equal(model.plans.length, 0);
  assert.equal(model.selectedPlan, null);
  assert.equal(model.activeRunCount, 2);
  assert.deepEqual(model.unlinkedRuns.map((r) => r.run_id), ['run-a', 'run-b']);
  assert.equal(model.unlinkedRuns[0].current_tool?.file, 'src/work/LiveChecklistView.tsx');

  // With plans present, runs are shown through their steps, not as an unlinked section.
  assert.deepEqual(buildChecklistModel(base, null).unlinkedRuns, []);
  // No plans and no runs: nothing to list.
  assert.deepEqual(buildChecklistModel({ ...noPlans, runs: [] }, null).unlinkedRuns, []);
  assert.deepEqual(buildChecklistModel(null, null).unlinkedRuns, []);
});
