import { test } from 'node:test';
import assert from 'node:assert/strict';
import { emptyState, type ChatState } from './state.ts';
import type { GatewayRunRecord, SubagentRun } from '../gateway/index.ts';
import {
  bucketForState,
  buildTaskRoster,
  countTaskRoster,
  filterTaskRoster,
  formatTaskDuration,
  groupTaskRoster,
  normalizeRunState,
  normalizeSubagentState,
  taskStateLabel,
  workerStage,
} from './task-roster-model.ts';

function sampleSubagent(overrides: Partial<SubagentRun> = {}): SubagentRun {
  return {
    agentId: 'sub-1', role: 'executor', title: 'Audit gateway routes', status: 'running', steps: 4,
    startedAt: 1_700_000_000, finishedAt: null, controlRevision: 1, controlState: 'active',
    deliveryIncomplete: false, progress: [{ event: 'tool.complete', tool: 'grep', ok: true }],
    originSession: 'sess-a', canStop: true, canResume: false, ...overrides,
  };
}

function sampleRun(overrides: Partial<GatewayRunRecord> = {}): GatewayRunRecord {
  return {
    run_id: 'run-1', request_id: 'req-run-1', session_id: 'sess-a', status: 'queued',
    prompt: 'Summarize recent commits', created_at: 1_700_000_010, started_at: null,
    completed_at: null, error: '', result: {}, ...overrides,
  };
}

test('state normalizers and bucket mapping cover all task states', () => {
  assert.equal(normalizeSubagentState('working'), 'running');
  assert.equal(normalizeSubagentState('needs_approval'), 'waiting_approval');
  assert.equal(normalizeSubagentState('completed'), 'done');
  assert.equal(normalizeSubagentState('timed_out'), 'failed');
  assert.equal(normalizeSubagentState('cancelled'), 'stopped');
  assert.equal(normalizeRunState('pending'), 'queued');
  assert.equal(normalizeRunState('recovering'), 'running');
  assert.equal(normalizeRunState('error'), 'failed');
  assert.equal(bucketForState('waiting_approval', false), 'needs_you');
  assert.equal(bucketForState('done', true), 'needs_you');
  assert.equal(bucketForState('running', false), 'active');
  assert.equal(bucketForState('queued', false), 'active');
  assert.equal(bucketForState('done', false), 'done');
  assert.equal(taskStateLabel('waiting_approval'), 'Needs approval');
});

test('buildTaskRoster aggregates approval, active turn, subagents, and deduped runs in priority order', () => {
  const state: ChatState = {
    ...emptyState(),
    sessionId: 'sess-a',
    turnState: 'running',
    openRequest: { requestId: 'apr-1', kind: 'approval', toolName: 'shell', command: 'git status' },
    pending: {
      requestId: 'req-live', kind: 'chat', prompt: 'Check repo health', answer: '', reasoning: '',
      tools: [{ callId: 'c1', tool: 'grep', status: 'complete' }, { callId: 'c2', tool: 'shell', status: 'running' }],
    },
  };
  const subagents: SubagentRun[] = [
    sampleSubagent({ agentId: 'sub-active', status: 'running' }),
    sampleSubagent({ agentId: 'sub-incomplete', title: 'Finished with pending delivery', status: 'completed', deliveryIncomplete: true, finishedAt: 1_700_000_050 }),
    sampleSubagent({ agentId: 'sub-done', title: 'Earlier audit', status: 'completed', finishedAt: 1_700_000_020, originSession: 'sess-b' }),
  ];
  const runs: GatewayRunRecord[] = [
    sampleRun({ run_id: 'run-dup', request_id: 'req-live', status: 'running' }),
    sampleRun({ run_id: 'run-q', request_id: 'req-q', status: 'queued' }),
    sampleRun({ run_id: 'run-fail', request_id: 'req-fail', status: 'failed', error: 'Provider timeout', completed_at: 1_700_000_060 }),
  ];
  const cards = buildTaskRoster({ state, subagents, runs, readIds: new Set(['subagent:sub-done']) });
  assert.equal(cards.some((c) => c.runId === 'run-dup'), false);
  const counts = countTaskRoster(cards);
  assert.equal(counts.needsYou, 2);
  assert.equal(counts.active, 3);
  assert.equal(counts.done, 2);
  assert.equal(counts.unread, 2);
  const groups = groupTaskRoster(cards);
  assert.equal(groups.needsYou[0].id, 'approval:apr-1');
  assert.equal(groups.needsYou[1].id, 'subagent:sub-incomplete');
  assert.equal(groups.active[0].state, 'running');
  assert.equal(groups.active[2].id, 'run:run-q');
  assert.equal(groups.done[0].id, 'run:run-fail');
  assert.equal(groups.done[1].unread, false);
});

test('filterTaskRoster filters by bucket, session scope, and text query', () => {
  const state: ChatState = { ...emptyState(), sessionId: 'sess-a' };
  const cards = buildTaskRoster({
    state,
    subagents: [
      sampleSubagent({ agentId: 's1', title: 'Build frontend', originSession: 'sess-a', status: 'running' }),
      sampleSubagent({ agentId: 's2', title: 'Benchmark models', originSession: 'sess-b', status: 'completed' }),
    ],
  });
  assert.equal(filterTaskRoster(cards, { bucket: 'all', scope: 'session', query: '' }, 'sess-a').length, 1);
  assert.equal(filterTaskRoster(cards, { bucket: 'done', scope: 'all', query: '' }, 'sess-a').length, 1);
  assert.equal(filterTaskRoster(cards, { bucket: 'all', scope: 'all', query: 'benchmark' }, 'sess-a')[0].agentId, 's2');
});

test('formatTaskDuration handles seconds, minutes, hours, and unix-second timestamps', () => {
  assert.equal(formatTaskDuration(null, null, 1_700_000_000_000), '');
  assert.equal(formatTaskDuration(1_700_000_000, 1_700_000_045), '45s');
  assert.equal(formatTaskDuration(1_700_000_000, 1_700_000_125), '2m 5s');
  assert.equal(formatTaskDuration(1_700_000_000_000, 1_700_003_900_000), '1h 5m');
});

test('This chat cannot include unrelated or unbound workers in stop targets', () => {
  const state = {...emptyState(), sessionId:'a'};
  const cards = buildTaskRoster({state,subagents:['a','b',undefined].map((originSession,i)=>
    sampleSubagent({agentId:String(i),originSession}))});
  const scope = {bucket:'all',scope:'session',query:''} as const;
  assert.deepEqual(filterTaskRoster(cards,scope,'a').map(c=>c.agentId), ['0']);
  assert.equal(filterTaskRoster(cards,scope,null).length,0);
});

test('direct chat links never transfer stop ownership, output proof is distinct from tested work', () => {
  const run = sampleSubagent({ originSession: undefined, directSession: 'sess-a' });
  const cards = buildTaskRoster({ state: emptyState(), subagents: [run] });
  assert.equal(filterTaskRoster(cards, { bucket:'all', scope:'session', query:'' }, 'sess-a').length, 0);
  assert.equal(workerStage({ ...run, activity:'queued' }), 'Queued');
  const done = { ...run, status:'completed', contract:'verified' };
  assert.equal(workerStage(done), 'Output verified');
  assert.equal(workerStage({ ...done, review:'running' }), 'Reviewing');
  assert.equal(workerStage({ ...done, verification:'verified' }), 'Verified');
  assert.equal(workerStage({ ...done, status:'failed' }), 'Failed');
});

test('pending review keeps finished work active without exposing stale worker controls', () => {
  for (const review of ['queued', 'running']) {
    const run = sampleSubagent({ status: 'completed', finishedAt: 1_700_000_002, canStop: false, canResume: true, review });
    const [card] = buildTaskRoster({ state: emptyState(), subagents: [run] });
    assert.equal(card.bucket, 'active');
    assert.equal(card.canStop, false);
    assert.equal(card.canResume, false);
    assert.equal(card.canMessage, false);
  }
});
