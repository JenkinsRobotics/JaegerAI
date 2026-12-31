import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { LiveWorkStore } from '../../work/liveWorkStore.ts';
import type { LiveWorkStreamHandlers } from '../../gateway/liveWork.ts';
import type { LiveWorkSnapshot } from '../../work/liveWorkContract.ts';
import type { AssignmentSummary } from '../../gateway/agentsManageClient.ts';
import {
  computeWorkerCounts,
  filterWorkers,
  mergeWorkersWithLiveWork,
  type FinishedWorkerOverride,
  type WorkerStateFilter,
} from './agentsManageModel.ts';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const NOW = 1_767_100_000_000;

test('Agents tab live status uses useLiveWorkFeed SSE with zero setInterval polling', async () => {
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
      cursor: 1,
      generated_at: NOW,
      health: { enabled: true, up: 1, degraded: 0, down: 0, off: 0, unknown: 0, modules: [], open_defect_count: 0 },
      runs: [
        {
          run_id: 'wrk-a',
          kind: 'subagent',
          agent: 'ares',
          session_id: 'sess_bot_ares',
          generation: 1,
          status: 'running',
          task: 'Verify Duo layout',
          plan_id: '',
          step_id: '',
          current_tool: null,
          started_at: NOW - 3_000,
        },
        {
          run_id: 'wrk-b',
          kind: 'subagent',
          agent: 'nova',
          session_id: 'sess_bot_nova',
          generation: 1,
          status: 'running',
          task: 'Audit token usage',
          plan_id: '',
          step_id: '',
          current_tool: null,
          started_at: NOW - 2_000,
        },
      ],
      plans: [],
      receipts: [],
    };

    const initialAssignments: AssignmentSummary[] = [
      {
        assignment_id: 'wrk-a',
        agent_id: 'ares',
        session_id: 'sess_bot_ares',
        parent_agent_id: 'ares',
        project_id: 'jaeger',
        title: 'Verify Duo layout',
        state: 'running',
        role_preset: 'review',
        batch_id: '',
        updated_at: NOW - 3_000,
        evidence_summary: '',
        failure_reason: null,
      },
      {
        assignment_id: 'wrk-b',
        agent_id: 'nova',
        session_id: 'sess_bot_nova',
        parent_agent_id: 'nova',
        project_id: 'jaeger',
        title: 'Audit token usage',
        state: 'running',
        role_preset: 'research',
        batch_id: '',
        updated_at: NOW - 2_000,
        evidence_summary: '',
        failure_reason: null,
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
    assert.ok(streamHandlers !== null, 'SSE stream must be active');

    const overrides = new Map<string, FinishedWorkerOverride>();

    // Before failure: 2 running, 0 failed
    const before = mergeWorkersWithLiveWork(initialAssignments, store.getState().snapshot, overrides);
    const beforeCounts = computeWorkerCounts(before);
    assert.equal(beforeCounts.running, 2);
    assert.equal(filterWorkers(before, 'running').length, beforeCounts.running);

    // Deliver work.run.finished (failed) via SSE without any second snapshot fetch or polling
    const handlers = streamHandlers as LiveWorkStreamHandlers;
    const failEvent = {
      seq: 2,
      event: 'work.run.finished',
      run_id: 'wrk-a',
      session_id: 'sess_bot_ares',
      status: 'failed',
      failure_reason: 'Exit code 1 in check-duo-containment',
    };
    handlers.onFrame({
      id: '2',
      event: 'work.run.finished',
      data: JSON.stringify(failEvent),
    });
    overrides.set('wrk-a', { status: 'failed', failureReason: 'Exit code 1 in check-duo-containment' });

    const after = mergeWorkersWithLiveWork(initialAssignments, store.getState().snapshot, overrides);
    const afterCounts = computeWorkerCounts(after);

    // (a) Failed Worker stops showing running and shows failed with failure_reason
    const failedWorker = after.find((w) => w.assignment_id === 'wrk-a');
    assert.equal(failedWorker?.state, 'failed');
    assert.equal(failedWorker?.failure_reason, 'Exit code 1 in check-duo-containment');

    // (b) Running filter shows exactly as many rows as running count, and every filter's count matches its list
    for (const f of ['all', 'running', 'completed', 'failed'] as WorkerStateFilter[]) {
      assert.equal(filterWorkers(after, f).length, afterCounts[f], `filter "${f}" count must match list length`);
    }
    assert.equal(afterCounts.running, 1);
    assert.equal(afterCounts.failed, 1);
    assert.equal(snapshotFetches, 1, 'must not poll snapshot after initial fetch');
    assert.equal(intervalCalls, 0, 'must not register any setInterval polling timer');

    release();
  } finally {
    (globalThis as { setInterval: typeof setInterval }).setInterval = origSetInterval;
  }
});

test('Agents tab components contain zero setInterval polling', () => {
  for (const rel of ['TeammateManager.tsx', 'WorkerHistory.tsx', '../AgentHistory.tsx']) {
    const src = readFileSync(path.join(__dirname, rel), 'utf8');
    assert.doesNotMatch(src, /\bsetInterval\b/, `${rel} must not use setInterval polling`);
  }
});
