import test from 'node:test';
import assert from 'node:assert/strict';
import { buildRosterAttention, filterAttentionItems, type AttentionFilter } from './roster-attention-model.ts';
import type { AssignmentSummary, RosterSessionSummary } from '../../gateway/rosterTypes.ts';
import type { LiveWorkSnapshot } from '../../work/liveWorkContract.ts';

const NOW = 1_767_100_000_000;

test('RosterAttention shows every old Home overview item once, deduplicated, and respects project filter', () => {
  const sessions: RosterSessionSummary[] = [
    { sessionId: 's1', title: 'Alpha chat', updatedAt: NOW, workspace: 'proj-alpha' },
    { sessionId: 's2', title: 'Beta chat', updatedAt: NOW, workspace: 'proj-beta' },
  ];
  const assignments: AssignmentSummary[] = [
    {
      assignmentId: 'run-1',
      agentId: 'alpha',
      sessionId: 's1',
      parentAgentId: 'alpha',
      projectId: 'proj-alpha',
      title: 'Build roster UI',
      state: 'running',
      rolePreset: 'technical',
      batchId: null,
      updatedAt: NOW - 1000,
      evidenceSummary: '',
      failureReason: null,
    },
    {
      assignmentId: 'asg-fail',
      agentId: 'rivet',
      sessionId: 's1',
      parentAgentId: 'rivet',
      projectId: 'proj-alpha',
      title: 'Verify contrast',
      state: 'failed',
      rolePreset: 'review',
      batchId: null,
      updatedAt: NOW - 2000,
      evidenceSummary: '',
      failureReason: 'Contrast below 4.5:1',
    },
    {
      assignmentId: 'asg-done',
      agentId: 'alpha',
      sessionId: 's2',
      parentAgentId: 'alpha',
      projectId: 'proj-beta',
      title: 'Export tokens',
      state: 'completed',
      rolePreset: 'technical',
      batchId: null,
      updatedAt: NOW - 3000,
      evidenceSummary: 'Passed',
      failureReason: null,
    },
  ];
  const liveWork: LiveWorkSnapshot = {
    schema: 'jaeger.work.live.v1',
    cursor: 5,
    generated_at: NOW,
    health: { enabled: true, up: 1, degraded: 0, down: 0, off: 0, unknown: 0, modules: [], open_defect_count: 0 },
    runs: [
      {
        // Duplicate of assignment 'run-1' — must appear ONCE.
        run_id: 'run-1',
        kind: 'subagent',
        agent: 'alpha',
        session_id: 's1',
        generation: 1,
        status: 'running',
        task: 'Build roster UI',
        plan_id: 'plan-alpha',
        step_id: 'step-1',
        current_tool: null,
        started_at: NOW - 1000,
      },
    ],
    plans: [
      {
        plan_id: 'plan-alpha',
        project_id: 'proj-alpha',
        title: 'Ship Workstream D',
        state: 'active',
        done: 1,
        verified: 1,
        total: 3,
        steps: [
          {
            step_id: 'step-1',
            plan_id: 'plan-alpha',
            project_id: 'proj-alpha',
            key: 'D-1',
            title: 'Build roster UI', // Duplicate title of run-1 — must appear ONCE.
            state: 'running',
            owner: 'alpha',
            holder: 'alpha',
            deliverables: [],
            verification: 'pending',
            verification_detail: {},
            result: '',
            active: true,
            updated_at: NOW - 1000,
          },
          {
            step_id: 'step-2',
            plan_id: 'plan-alpha',
            project_id: 'proj-alpha',
            key: 'D-2',
            title: 'Review layout',
            state: 'in_review',
            owner: 'alpha',
            holder: 'alpha',
            deliverables: [],
            verification: 'pending',
            verification_detail: {},
            result: '',
            active: false,
            updated_at: NOW - 1500,
          },
        ],
      },
    ],
    receipts: [],
  };

  const model = buildRosterAttention({
    assignments,
    liveWork,
    sessions,
    pendingApprovals: [{ id: 'ap-1', toolName: 'shell', sessionId: 's1' }],
    decisionCards: [{ id: 'dc-1', title: 'Choose default theme', sessionId: 's1' }],
  });

  // Deduplication check: "Build roster UI" appears strictly once.
  assert.equal(model.items.filter((i) => i.title === 'Build roster UI').length, 1);
  // Every Home overview category is represented.
  assert.ok(model.items.some((i) => i.title === 'Approval · shell' && i.bucket === 'needs_you'));
  assert.ok(model.items.some((i) => i.title === 'Choose default theme' && i.bucket === 'needs_you'));
  assert.ok(model.items.some((i) => i.title === 'Review layout' && i.bucket === 'needs_you'));
  assert.ok(model.items.some((i) => i.title === 'Verify contrast' && i.bucket === 'stalled'));
  assert.ok(model.items.some((i) => i.title === 'Ship Workstream D' && i.bucket === 'working'));
  assert.ok(model.items.some((i) => i.title === 'Export tokens' && i.bucket === 'done'));

  // Filter counts match list lengths.
  for (const f of ['all', 'needs_you', 'working', 'stalled', 'done'] as AttentionFilter[]) {
    assert.equal(model.counts[f], filterAttentionItems(model, f).length);
  }

  // Project filter excludes proj-beta items.
  const filtered = buildRosterAttention({
    assignments,
    liveWork,
    sessions,
    pendingApprovals: [{ id: 'ap-1', toolName: 'shell', sessionId: 's1' }],
    projectFilter: 'proj-alpha',
  });
  assert.ok(filtered.items.every((i) => i.projectId === 'proj-alpha'));
  assert.equal(filtered.items.some((i) => i.title === 'Export tokens'), false);
});
