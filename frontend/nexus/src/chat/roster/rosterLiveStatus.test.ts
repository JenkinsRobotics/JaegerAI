import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { LiveWorkStore } from '../../work/liveWorkStore.ts';
import type { LiveWorkStreamHandlers } from '../../gateway/liveWork.ts';
import type { LiveWorkSnapshot } from '../../work/liveWorkContract.ts';
import type { AssignmentSummary } from '../../gateway/rosterTypes.ts';
import { buildChatRoster, type FinishedRunOverride } from './roster-model.ts';
import { buildRosterAttention, filterAttentionItems, type AttentionFilter } from './roster-attention-model.ts';

const NOW = 1_767_100_000_000;

test('Live status updates via work.* SSE without polling: failing worker stops showing working and filter counts match', async () => {
  // Guard: fail immediately if any setInterval polling timer is registered.
  const origSetInterval = globalThis.setInterval;
  let intervalCalls = 0;
  (globalThis as { setInterval: typeof setInterval }).setInterval = ((...args: Parameters<typeof setInterval>) => {
    intervalCalls += 1;
    return origSetInterval(...args);
  }) as typeof setInterval;

  try {
    let snapshotFetches = 0;
    let streamHandlers: LiveWorkStreamHandlers | null = null;

    const initialSnapshot: LiveWorkSnapshot = {
      schema: 'jaeger.work.live.v1',
      cursor: 10,
      generated_at: NOW,
      health: { enabled: true, up: 1, degraded: 0, down: 0, off: 0, unknown: 0, modules: [], open_defect_count: 0 },
      runs: [
        {
          run_id: 'w-1',
          kind: 'subagent',
          agent: 'alpha',
          session_id: 'sess_bot_alpha',
          generation: 1,
          status: 'running',
          task: 'Run Duo audit',
          plan_id: '',
          step_id: '',
          current_tool: null,
          started_at: NOW - 5_000,
        },
        {
          run_id: 'w-2',
          kind: 'subagent',
          agent: 'rivet',
          session_id: 'sess_bot_rivet',
          generation: 1,
          status: 'running',
          task: 'Compile tokens',
          plan_id: '',
          step_id: '',
          current_tool: null,
          started_at: NOW - 4_000,
        },
      ],
      plans: [],
      receipts: [],
    };

    const initialAssignments: AssignmentSummary[] = [
      {
        assignmentId: 'w-1',
        agentId: 'alpha',
        sessionId: 'sess_bot_alpha',
        parentAgentId: 'alpha',
        projectId: 'jaeger',
        title: 'Run Duo audit',
        state: 'running',
        rolePreset: 'review',
        batchId: null,
        updatedAt: NOW - 5_000,
        evidenceSummary: '',
        failureReason: null,
      },
      {
        assignmentId: 'w-2',
        agentId: 'rivet',
        sessionId: 'sess_bot_rivet',
        parentAgentId: 'rivet',
        projectId: 'jaeger',
        title: 'Compile tokens',
        state: 'running',
        rolePreset: 'technical',
        batchId: null,
        updatedAt: NOW - 4_000,
        evidenceSummary: '',
        failureReason: null,
      },
    ];

    const store = new LiveWorkStore({
      fetchSnapshot: async () => {
        snapshotFetches += 1;
        return structuredClone(initialSnapshot);
      },
      openStream: (_req, handlers) => {
        streamHandlers = handlers;
        return { close() { /* noop */ } };
      },
    });

    const release = store.acquire();
    await new Promise((r) => setTimeout(r, 20));
    assert.equal(snapshotFetches, 1, 'must take exactly one initial snapshot');
    assert.ok(streamHandlers !== null, 'SSE stream must be open');

    const overrides = new Map<string, FinishedRunOverride>();

    // Before failure event: 2 working workers.
    const beforeAttention = buildRosterAttention({
      assignments: initialAssignments,
      liveWork: store.getState().snapshot,
      finishedOverrides: overrides,
    });
    assert.equal(beforeAttention.counts.working, 2);
    assert.equal(filterAttentionItems(beforeAttention, 'working').length, 2);

    // Push C's work.run.finished failure event over SSE (no polling, no reload).
    const failEvent = {
      seq: 11,
      event: 'work.run.finished',
      run_id: 'w-1',
      session_id: 'sess_bot_alpha',
      status: 'failed',
      failure_reason: 'Playwright assertion failed',
    };
    overrides.set(failEvent.run_id, {
      state: failEvent.status,
      failureReason: failEvent.failure_reason,
      updatedAt: NOW + 1_000,
    });
    (streamHandlers as LiveWorkStreamHandlers).onFrame({
      id: '11',
      event: 'work.run.finished',
      data: JSON.stringify(failEvent),
    });

    // (a) Running Worker that failed stops showing working and shows failed/stalled.
    const afterRoster = buildChatRoster({
      sessions: [{ sessionId: 'sess_bot_alpha', agentId: 'alpha', title: 'Alpha', updatedAt: NOW }],
      agents: [{ id: 'alpha', name: 'Alpha', kind: 'agent' }],
      assignments: initialAssignments,
      liveWork: store.getState().snapshot,
      finishedOverrides: overrides,
      now: NOW + 1_000,
    });
    const failedWorker = afterRoster.active.find((i) => i.assignmentId === 'w-1')!;
    assert.equal(failedWorker.status, 'stalled');
    assert.equal(failedWorker.failed, true);
    assert.equal(failedWorker.failureReason, 'Playwright assertion failed');

    // (b) Working filter shows 1 row matching working count, and every filter's count matches its list.
    const afterAttention = buildRosterAttention({
      assignments: initialAssignments,
      liveWork: store.getState().snapshot,
      finishedOverrides: overrides,
    });
    assert.equal(afterAttention.counts.working, 1);
    assert.equal(afterAttention.counts.stalled, 1);
    for (const f of ['all', 'needs_you', 'working', 'stalled', 'done'] as AttentionFilter[]) {
      assert.equal(afterAttention.counts[f], filterAttentionItems(afterAttention, f).length);
    }

    assert.equal(snapshotFetches, 1, 'must not re-fetch snapshot via polling');
    assert.equal(intervalCalls, 0, 'must not register any setInterval polling timer');
    release();
  } finally {
    globalThis.setInterval = origSetInterval;
  }
});

test('TaskRoster.tsx and ChatRoster.tsx contain zero setInterval polling timers', () => {
  const taskRosterSrc = readFileSync(fileURLToPath(new URL('../TaskRoster.tsx', import.meta.url)), 'utf8');
  const chatRosterSrc = readFileSync(fileURLToPath(new URL('./ChatRoster.tsx', import.meta.url)), 'utf8');
  assert.equal(/\bsetInterval\b/.test(taskRosterSrc), false, 'TaskRoster.tsx must not poll with setInterval');
  assert.equal(/\bsetInterval\b/.test(chatRosterSrc), false, 'ChatRoster.tsx must not poll with setInterval');
});
