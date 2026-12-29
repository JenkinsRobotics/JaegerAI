import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { buildLiveArtifactBundle, canApprovePlanState } from './artifactReviewModel.ts';
import { approveWorkPlan, steerWorkTarget } from '../gateway/liveWorkActions.ts';
import { LIVE_WORK_SCHEMA, type LiveWorkSnapshot } from './liveWorkContract.ts';

function makeSnapshot(): LiveWorkSnapshot {
  return {
    schema: LIVE_WORK_SCHEMA,
    cursor: 5,
    generated_at: 1000,
    health: { enabled: true, up: 4, degraded: 0, down: 0, off: 0, unknown: 0, modules: [], open_defect_count: 0 },
    runs: [
      {
        run_id: 'r1',
        kind: 'turn',
        agent: 'nexus-bot',
        session_id: 'sess-9',
        generation: 1,
        status: 'running',
        task: 'Implement artifact review',
        plan_id: 'p1',
        step_id: 's1',
        current_tool: { call_id: 'c1', tool: 'edit_file', file: 'src/a.ts', summary: '', started_at: 900, progress: '', fraction: null },
        started_at: 800,
      },
    ],
    plans: [
      {
        plan_id: 'p1',
        project_id: 'proj-1',
        title: 'UI/UX Score Raise',
        state: 'draft',
        done: 1,
        verified: 1,
        total: 2,
        steps: [
          {
            step_id: 's1',
            plan_id: 'p1',
            project_id: 'proj-1',
            key: 'S1',
            title: 'Build diff review',
            state: 'done',
            owner: 'design',
            holder: 'design',
            deliverables: ['src/WorkReview.tsx'],
            verification: 'verified',
            verification_detail: {},
            result: '460 tests passed',
            active: false,
            updated_at: 950,
          },
          {
            step_id: 's2',
            plan_id: 'p1',
            project_id: 'proj-1',
            key: 'S2',
            title: 'Polish responsive regions',
            state: 'running',
            owner: 'design',
            holder: 'design',
            deliverables: [],
            verification: 'pending',
            verification_detail: {},
            result: '',
            active: true,
            updated_at: 990,
          },
        ],
      },
    ],
    receipts: [
      {
        receipt_id: 'rc-1',
        kind: 'step_verify',
        subject: 's1',
        outcome: 'pass',
        verifier: 'ci-bot',
        checks: [{ name: 'tsc', ok: true }],
        recorded_at: 960,
      },
    ],
  };
}

describe('artifactReviewModel', () => {
  it('builds plan, task list, and walkthrough evidence bundle', () => {
    const bundle = buildLiveArtifactBundle(makeSnapshot(), 'p1', [{ name: 'plan.md', path: '/tmp/plan.md' }]);
    assert.equal(bundle.plan?.plan_id, 'p1');
    assert.equal(bundle.canApprove, true);
    assert.equal(bundle.approveLabel, 'Approve plan');
    assert.deepEqual(bundle.taskCounts, { total: 2, done: 1, verified: 1, failed: 0, active: 1 });
    assert.equal(bundle.walkthrough.length, 1);
    assert.equal(bundle.walkthrough[0].receipts.length, 1);
    assert.deepEqual(bundle.receiptSummary, { total: 1, passed: 1, failed: 0 });
    assert.equal(bundle.linkedSessionId, 'sess-9');
    assert.equal(canApprovePlanState('running'), false);
    assert.equal(canApprovePlanState('paused'), true);
  });
});

describe('liveWorkActions gateway adapters', () => {
  it('approves a draft plan via /v1/projects/{pid}/plans/{planId}/action', async () => {
    let calledUrl = '';
    let calledBody = '';
    const mockFetch: typeof fetch = async (input, init) => {
      calledUrl = String(input);
      calledBody = String(init?.body ?? '');
      return new Response(JSON.stringify({ ok: true, plan: { id: 'p1', status: 'running' } }), { status: 200 });
    };
    const res = await approveWorkPlan('proj-1', 'p1', 'draft', mockFetch);
    assert.equal(res.ok, true);
    assert.equal(calledUrl, '/v1/projects/proj-1/plans/p1/action');
    assert.match(calledBody, /"action":"run"/);
  });

  it('steers active session via /v1/sessions/{sid}/steer and degrades cleanly on plan steer 404', async () => {
    const calls: string[] = [];
    const mockFetch: typeof fetch = async (input) => {
      const url = String(input);
      calls.push(url);
      if (url.endsWith('/steer') && url.includes('/plans/')) {
        return new Response('{}', { status: 404 });
      }
      return new Response(JSON.stringify({ ok: true, steered: true }), { status: 200 });
    };

    const sessOutcome = await steerWorkTarget({ sessionId: 'sess-9' }, 'Focus on tests first', mockFetch);
    assert.equal(sessOutcome.ok, true);
    assert.equal(sessOutcome.via, 'session_steer');

    const planOutcome = await steerWorkTarget({ projectId: 'proj-1', planId: 'p1' }, 'Skip step 3', mockFetch);
    assert.equal(planOutcome.ok, false);
    assert.equal(planOutcome.endpointUnavailable, true);
    assert.equal(calls.length, 2);
  });
});
