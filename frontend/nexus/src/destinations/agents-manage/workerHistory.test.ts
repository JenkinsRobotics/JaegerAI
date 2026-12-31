import test from 'node:test';
import assert from 'node:assert/strict';
import {
  approvePromotionProposal,
  dismissPromotionProposal,
  getAssignmentHistory,
  listAssignments,
  listPromotionProposals,
  manualPromoteAssignment,
  resumeAssignment,
  type AssignmentSummary,
} from '../../gateway/agentsManageClient.ts';
import {
  computeWorkerCounts,
  filterWorkers,
  normalizeWorkerState,
} from './agentsManageModel.ts';

const SAMPLE_WORKERS: AssignmentSummary[] = [
  {
    assignment_id: 'asg-1',
    agent_id: 'wrk-1',
    session_id: 'sess-1',
    parent_agent_id: 'ares',
    project_id: 'jaeger-core',
    title: 'Run lint suite',
    state: 'completed',
    role_preset: 'review',
    batch_id: '',
    updated_at: 100,
    evidence_summary: '0 lint errors',
    failure_reason: null,
  },
  {
    assignment_id: 'asg-2',
    agent_id: 'wrk-2',
    session_id: 'sess-1',
    parent_agent_id: 'ares',
    project_id: 'jaeger-ui',
    title: 'Build release bundle',
    state: 'failed',
    role_preset: 'technical',
    batch_id: '',
    updated_at: 200,
    evidence_summary: '',
    failure_reason: 'TypeScript error in WorkView.tsx',
  },
  {
    assignment_id: 'asg-3',
    agent_id: 'wrk-3',
    session_id: 'sess-2',
    parent_agent_id: 'jaeger',
    project_id: 'jaeger-core',
    title: 'Index docs',
    state: 'running',
    role_preset: 'research',
    batch_id: '',
    updated_at: 300,
    evidence_summary: '',
    failure_reason: null,
  },
];

test('WorkerHistory defaults to all states, filters by state and project, and preserves failure_reason', () => {
  const counts = computeWorkerCounts(SAMPLE_WORKERS);
  assert.deepEqual(counts, { all: 3, running: 1, completed: 1, failed: 1 });

  assert.equal(filterWorkers(SAMPLE_WORKERS, 'all', 'all').length, 3);
  assert.equal(filterWorkers(SAMPLE_WORKERS, 'failed', 'all')[0]?.failure_reason, 'TypeScript error in WorkView.tsx');
  assert.equal(filterWorkers(SAMPLE_WORKERS, 'all', 'jaeger-core').length, 2);
  assert.equal(filterWorkers(SAMPLE_WORKERS, 'completed', 'jaeger-core').length, 1);
  assert.equal(normalizeWorkerState('Verifying'), 'running');
  assert.equal(normalizeWorkerState('Interrupted'), 'failed');
});

test('agentsManageClient Worker history and promotion endpoints call expected URLs', async () => {
  const calls: string[] = [];
  const fakeFetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method || 'GET';
    calls.push(`${method} ${url}`);
    if (url.includes('/history')) {
      return new Response(
        JSON.stringify({
          ok: true,
          assignment_id: 'asg-2',
          agent_id: 'wrk-2',
          state: 'failed',
          steps: [{ label: 'Compile', status: 'failed' }],
          tool_calls: [],
          events: [],
          output: '',
          failure_reason: 'TypeScript error',
        }),
        { status: 200 },
      );
    }
    if (url.includes('/resume')) {
      return new Response(JSON.stringify({ ok: true, assignment: SAMPLE_WORKERS[1] }), { status: 200 });
    }
    if (url.includes('/promotion-proposals') && method === 'GET') {
      return new Response(JSON.stringify({ ok: true, proposals: [] }), { status: 200 });
    }
    return new Response(JSON.stringify({ ok: true, assignments: SAMPLE_WORKERS }), { status: 200 });
  }) as typeof fetch;

  await listAssignments({ projectId: 'jaeger-core' }, fakeFetch);
  const hist = await getAssignmentHistory('asg-2', fakeFetch);
  assert.equal(hist.failure_reason, 'TypeScript error');
  assert.equal(hist.steps.length, 1);
  await resumeAssignment('asg-2', 'Retry build', fakeFetch);
  await listPromotionProposals('pending', fakeFetch);
  await approvePromotionProposal('prop-1', { name: 'Builder' }, fakeFetch);
  await dismissPromotionProposal('prop-2', 'not needed', fakeFetch);
  await manualPromoteAssignment('asg-1', { name: 'Linter', role: 'review' }, fakeFetch);

  assert.deepEqual(calls, [
    'GET /v1/assignments?project_id=jaeger-core',
    'GET /v1/assignments/asg-2/history',
    'POST /v1/assignments/asg-2/resume',
    'GET /v1/workers/promotion-proposals?status=pending',
    'POST /v1/workers/promotion-proposals/prop-1/approve',
    'POST /v1/workers/promotion-proposals/prop-2/dismiss',
    'POST /v1/assignments/asg-1/promote',
  ]);
});
