import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { resolveSafeRunLabels } from './liveWorkSafeLabels.ts';
import { buildOfficeModel } from './officeLiveWorkModel.ts';
import { LIVE_WORK_SCHEMA, type LiveWorkSnapshot, type WorkRun } from './liveWorkContract.ts';

describe('resolveSafeRunLabels', () => {
  it('prefers explicit Lane A safe-label fields when published', () => {
    const run: WorkRun = {
      run_id: 'r1',
      kind: 'turn',
      agent: 'jaeger-swe',
      session_id: 's1',
      generation: 1,
      status: 'waiting_approval',
      task: 'fallback task',
      plan_id: 'p1',
      step_id: 'st1',
      current_tool: { call_id: 'c1', tool: 'shell', file: 'old.ts', summary: '', started_at: 1, progress: '', fraction: null },
      started_at: 1,
      step_title: 'Verify boundary checks',
      tool_name: 'run_tests',
      file_path: 'frontend/nexus/src/WorkReview.tsx',
    };
    const labels = resolveSafeRunLabels(run, []);
    assert.equal(labels.stepTitle, 'Verify boundary checks');
    assert.equal(labels.toolName, 'run_tests');
    assert.equal(labels.filePath, 'frontend/nexus/src/WorkReview.tsx');
    assert.equal(labels.agent, 'jaeger-swe');
    assert.equal(labels.status, 'waiting_approval');
    assert.equal(labels.statusLabel, 'Waiting approval');
    assert.equal(labels.statusTone, 'waiting');
  });

  it('falls back cleanly to WorkStep, current_tool, and defaults when safe labels are absent', () => {
    const snapshot: LiveWorkSnapshot = {
      schema: LIVE_WORK_SCHEMA,
      cursor: 1,
      generated_at: 100,
      health: { enabled: true, up: 1, degraded: 0, down: 0, off: 0, unknown: 0, modules: [], open_defect_count: 0 },
      runs: [
        {
          run_id: 'r2',
          kind: 'subagent',
          agent: 'worker-2',
          session_id: 's2',
          generation: 1,
          status: 'running',
          task: '',
          plan_id: 'p1',
          step_id: 'st2',
          current_tool: { call_id: 'c2', tool: 'read_file', file: 'src/main.tsx', summary: '', started_at: 1, progress: '', fraction: null },
          started_at: 1,
        },
      ],
      plans: [
        {
          plan_id: 'p1',
          project_id: 'proj',
          title: 'Plan A',
          state: 'running',
          done: 0,
          verified: 0,
          total: 1,
          steps: [
            {
              step_id: 'st2',
              plan_id: 'p1',
              project_id: 'proj',
              key: 'S2',
              title: 'Inspect main entry',
              state: 'running',
              owner: 'worker-2',
              holder: 'worker-2',
              deliverables: [],
              verification: 'pending',
              verification_detail: {},
              result: '',
              active: true,
              updated_at: 1,
            },
          ],
        },
      ],
      receipts: [],
    };

    const office = buildOfficeModel(snapshot);
    assert.equal(office.agents.length, 1);
    const { safeLabels } = office.agents[0];
    assert.equal(safeLabels.stepTitle, 'Inspect main entry');
    assert.equal(safeLabels.toolName, 'read_file');
    assert.equal(safeLabels.filePath, 'src/main.tsx');
    assert.equal(safeLabels.agent, 'worker-2');
    assert.equal(safeLabels.statusLabel, 'Running');
  });
});
