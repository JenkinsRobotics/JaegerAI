import test from 'node:test';
import assert from 'node:assert/strict';
import { LIVE_WORK_SCHEMA, type LiveWorkSnapshot } from './liveWorkContract.ts';
import { buildOfficeModel } from './officeLiveWorkModel.ts';

test('buildOfficeModel maps runs, tools, assigned steps (by step_id and owner/holder), health, and receipts', () => {
  const snapshot: LiveWorkSnapshot = {
    schema: LIVE_WORK_SCHEMA,
    cursor: 30,
    generated_at: 500,
    health: {
      enabled: true,
      up: 4,
      degraded: 1,
      down: 1,
      off: 0,
      unknown: 0,
      modules: [
        {
          module: 'dispatcher',
          health: 'down',
          status_health: 'failing',
          maturity: 'stable',
          open_defects: ['worker crash'],
          last_evidence_at: 499,
        },
      ],
      open_defect_count: 1,
    },
    runs: [
      {
        run_id: 'run-1',
        kind: 'subagent',
        agent: 'Builder',
        session_id: 'sess-1',
        generation: 1,
        status: 'running',
        task: 'Wire office adapter',
        plan_id: 'plan-1',
        step_id: 'step-1',
        current_tool: {
          call_id: 'tc-1',
          tool: 'edit_file',
          file: 'src/LiveOffice.tsx',
          summary: 'Editing LiveOffice',
          started_at: 495,
          progress: 'patching',
          fraction: null,
        },
        started_at: 490,
      },
      {
        run_id: 'run-2',
        kind: 'turn',
        agent: 'Reviewer',
        session_id: 'sess-2',
        generation: 3,
        status: 'waiting_approval',
        task: 'Review diff',
        plan_id: '',
        step_id: '',
        current_tool: null,
        started_at: 498,
      },
    ],
    plans: [
      {
        plan_id: 'plan-1',
        project_id: 'proj-1',
        title: 'Office Live Upgrade',
        state: 'active',
        done: 0,
        verified: 0,
        total: 2,
        steps: [
          {
            step_id: 'step-1',
            plan_id: 'plan-1',
            project_id: 'proj-1',
            key: 'O1',
            title: 'Connect LiveOffice',
            state: 'working',
            owner: 'Builder',
            holder: '',
            deliverables: ['LiveOffice.tsx'],
            verification: 'pending',
            verification_detail: {},
            result: '',
            active: true,
            updated_at: 495,
          },
          {
            step_id: 'step-2',
            plan_id: 'plan-1',
            project_id: 'proj-1',
            key: 'O2',
            title: 'Peer audit',
            state: 'working',
            owner: '',
            holder: 'Reviewer',
            deliverables: [],
            verification: 'unverified',
            verification_detail: {},
            result: '',
            active: true,
            updated_at: 498,
          },
        ],
      },
    ],
    receipts: [
      {
        receipt_id: 'rc-9',
        kind: 'self_repair_peer',
        subject: 'repair-9',
        outcome: 'fail',
        verifier: 'peer-agent',
        checks: [{ name: 'pytest', ok: false }, { name: 'tsc', ok: true }],
        recorded_at: 500,
      },
    ],
  };

  const model = buildOfficeModel(snapshot);
  assert.equal(model.agents.length, 2);

  // Agent 1 matched by explicit step_id
  assert.equal(model.agents[0].run.agent, 'Builder');
  assert.equal(model.agents[0].currentTool?.tool, 'edit_file');
  assert.equal(model.agents[0].currentTool?.file, 'src/LiveOffice.tsx');
  assert.equal(model.agents[0].assignedStep?.step_id, 'step-1');
  assert.equal(model.agents[0].assignedPlanTitle, 'Office Live Upgrade');

  // Agent 2 matched by active step whose holder === run.agent
  assert.equal(model.agents[1].run.status, 'waiting_approval');
  assert.equal(model.agents[1].assignedStep?.step_id, 'step-2');

  // Health strip & recent outcomes
  assert.equal(model.health?.up, 4);
  assert.equal(model.health?.down, 1);
  assert.equal(model.health?.openDefectCount, 1);
  assert.equal(model.recentOutcomes.length, 1);
  assert.equal(model.recentOutcomes[0].receipt.outcome, 'fail');
  assert.equal(model.recentOutcomes[0].checkCount, 2);
});

test('buildOfficeModel handles null snapshot and empty runs cleanly', () => {
  const empty = buildOfficeModel(null);
  assert.deepEqual(empty.agents, []);
  assert.equal(empty.health, null);
  assert.deepEqual(empty.recentOutcomes, []);
});
