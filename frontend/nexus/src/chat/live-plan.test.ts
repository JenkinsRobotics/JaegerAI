import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  TRUST_TIERS,
  buildLivePlan,
  planStatus,
  extractSafeCodePath,
  inferPopOutTarget,
  isFullAccessMode,
  isWorkspaceFileTool,
  latestEditRowId,
  resolveTurnCheckpointBadge,
} from './live-plan.ts';
import type { ChatRow, ReplyDraft } from './state.ts';
import type { SessionDiffInfo } from '../gateway/index.ts';

test('buildLivePlan returns null when idle with no active subagents', () => {
  assert.equal(buildLivePlan({ pending: null, turnState: null }, []), null);
});

test('finished tools and checklists cannot claim completion before the reply settles', () => {
  const pending: ReplyDraft = {
    requestId: 'audit', kind: 'chat', reasoning: '', answer: '',
    tools: [{ callId: 't1', tool: 'read_file', status: 'complete' }],
  };
  const tools = buildLivePlan({ pending, turnState: null });
  const checklist = buildLivePlan({
    pending, turnState: null, todoRequestId: 'audit',
    todoSteps: [{ id: 'step', title: 'Read file', status: 'done' }],
  });
  for (const plan of [tools, checklist]) {
    assert.ok(plan);
    assert.equal(plan.completed, plan.total);
    assert.equal(planStatus(plan), 'Reply in progress');
    assert.equal(planStatus(plan, true), 'E-Stop latched');
    assert.equal(planStatus({ ...plan, replyPending: false }), 'Complete');
  }
});

test('buildLivePlan builds checklist from real streaming tool calls', () => {
  const pending: ReplyDraft = {
    requestId: 'req_1',
    kind: 'chat',
    answer: '',
    reasoning: '',
    tools: [
      { callId: 'c1', tool: 'read_file', status: 'complete', args: { path: 'src/main.tsx' }, output: 'ok' },
      { callId: 'c2', tool: 'edit_file', status: 'running', args: { path: 'src/styles/tokens.css' } },
      { callId: 'c3', tool: 'run_tests', status: 'error', error: '1 failure' },
    ],
  };
  const plan = buildLivePlan({ pending, turnState: 'tool_use' }, []);
  assert.ok(plan);
  assert.equal(plan.completed, 1);
  assert.equal(plan.total, 3);
  assert.equal(plan.steps[0].state, 'done');
  assert.equal(plan.steps[1].state, 'active');
  assert.equal(plan.steps[2].state, 'failed');
  assert.equal(plan.headline, 'edit_file');
  assert.doesNotMatch(JSON.stringify(plan), /tokens.css|1 failure/);
  const shell = buildLivePlan({ pending: { ...pending, tools: [
    { callId: 'sh', tool: 'shell', status: 'running', args: { command: 'echo hidden' } },
  ] }, turnState: 'tool_use' }, []);
  assert.equal(shell?.headline, 'Shell command');
  assert.doesNotMatch(JSON.stringify(shell), /echo hidden/);
});

test('buildLivePlan emits active thinking phase before first tool call', () => {
  const pending: ReplyDraft = {
    requestId: 'req_2',
    kind: 'chat',
    answer: '',
    reasoning: 'Checking layout...',
    tools: [],
  };
  const plan = buildLivePlan({ pending, turnState: 'thinking' }, []);
  assert.ok(plan);
  assert.equal(plan.total, 1);
  assert.equal(plan.completed, 0);
  assert.equal(plan.headline, 'Reasoning through task');
});

test('inferPopOutTarget routes diff, shell, and file blocks to the right Workbench panel', () => {
  assert.deepEqual(inferPopOutTarget('diff', '+added'), { panel: 'review' });
  assert.deepEqual(inferPopOutTarget('patch', '--- a/x'), { panel: 'review' });
  assert.deepEqual(inferPopOutTarget('bash', 'npm test'), { panel: 'terminal' });
  assert.deepEqual(inferPopOutTarget('zsh', './jaeger verify'), { panel: 'terminal' });
  assert.deepEqual(inferPopOutTarget('ts:src/main.tsx', 'export const x = 1;'), {
    panel: 'files',
    revealPath: 'src/main.tsx',
  });
  assert.deepEqual(inferPopOutTarget('css', '/* src/styles/tokens.css */\n:root {}'), {
    panel: 'files',
    revealPath: 'src/styles/tokens.css',
  });
  assert.equal(extractSafeCodePath('ts', '// ../../etc/passwd'), undefined);
});

test('isWorkspaceFileTool identifies workspace file tools accurately', () => {
  assert.equal(isWorkspaceFileTool('edit_file'), true);
  assert.equal(isWorkspaceFileTool('read_file'), true);
  assert.equal(isWorkspaceFileTool('web_search'), false);
});

test('resolveTurnCheckpointBadge only returns real diff or checkpoint evidence on matching edit row', () => {
  const assistantRow: ChatRow = { kind: 'message', id: 'm2', role: 'assistant', content: 'Done', createdAt: 2 };
  const userRow: ChatRow = { kind: 'message', id: 'm1', role: 'user', content: 'Fix it', createdAt: 1 };
  const emptyDiff: SessionDiffInfo = { sessionId: 's1', workspace: '/tmp/ws', changedFiles: [], checkpoints: [], unifiedDiff: '', shadowDiff: '' };
  const realDiff: SessionDiffInfo = {
    sessionId: 's1',
    workspace: '/tmp/ws',
    changedFiles: ['src/main.tsx'],
    checkpoints: [{ checkpointId: 'ckpt_14', workspace: '/tmp/ws', label: 'turn:s1:step1', timestamp: 1700000000 }],
    unifiedDiff: '',
    shadowDiff: '',
  };

  assert.equal(resolveTurnCheckpointBadge(assistantRow, true, emptyDiff), null);
  assert.equal(resolveTurnCheckpointBadge(assistantRow, true, { ...realDiff, changedFiles: [] }), null);
  assert.equal(resolveTurnCheckpointBadge(assistantRow, false, realDiff), null);
  assert.equal(resolveTurnCheckpointBadge(userRow, true, realDiff), null);
  const foreign = { ...realDiff.checkpoints[0], label: 'turn:s2:step1' };
  assert.deepEqual(resolveTurnCheckpointBadge(assistantRow, true, {
    ...realDiff, checkpoints: [foreign, ...realDiff.checkpoints],
  }), { changedFilesCount: 1 });
  assert.deepEqual(resolveTurnCheckpointBadge(assistantRow, true, realDiff), {
    checkpointId: 'ckpt_14',
    changedFilesCount: 1,
  });
});

test('isFullAccessMode identifies elevated host access states', () => {
  assert.equal(isFullAccessMode('full_access'), true);
  assert.equal(isFullAccessMode('yolo'), true);
  assert.equal(isFullAccessMode('ask_on_write'), false);
  assert.equal(isFullAccessMode('workspace_sandbox'), false);
});

test('TRUST_TIERS maps strictly to real Gateway execution-mode autonomy policies', () => {
  assert.deepEqual(
    TRUST_TIERS.map((t) => t.id),
    ['ask_on_write', 'auto_accept_edits', 'workspace_sandbox'],
  );
  assert.deepEqual(
    TRUST_TIERS.map((t) => t.label),
    ['Ask', 'Edits', 'Auto'],
  );
});

test('buildLivePlan includes active subagent runs alongside active turn', () => {
  const plan = buildLivePlan(
    { pending: null, turnState: 'idle' },
    [{
      agentId: 'sub_1',
      title: 'Audit tokens',
      role: 'QA',
      status: 'running',
      steps: 2,
      startedAt: 1,
      finishedAt: null,
      project: '',
      controlRevision: 0,
      controlState: 'running',
      deliveryIncomplete: false,
      progress: [],
    }],
  );
  assert.ok(plan);
  assert.equal(plan.total, 1);
  assert.equal(plan.steps[0].state, 'active');
  assert.ok(plan.headline.includes('Audit tokens'));
});

test('a settled 2/5 checklist pauses without restarting on an unrelated reply', () => {
  const pending: ReplyDraft = { requestId: 'a', kind: 'chat', answer: '', reasoning: '', tools: [] };
  const statuses = ['done', 'done', 'in_progress', 'pending', 'pending'] as const;
  const state = { turnState: null, todoRequestId: 'a', todoSteps: statuses.map((status, i) => ({
    id: String(i), title: `Step ${i + 1}`, status,
  })) };
  assert.equal(buildLivePlan({ ...state, pending })?.steps[2].state, 'active');
  const idle = buildLivePlan({ ...state, pending: null });
  assert.ok(idle);
  assert.equal(idle.completed, 2);
  assert.equal(idle.total, 5);
  assert.deepEqual(idle.steps.map(s => s.state), ['done', 'done', 'paused', 'pending', 'pending']);
  const next = buildLivePlan({ ...state, pending: { ...pending, requestId: 'b' } });
  assert.equal(next?.steps[0].id, 'phase:b');
});

test('an interrupted edit and a later text response never inherit an earlier session diff', () => {
  const diff: SessionDiffInfo = { sessionId: 's1', workspace: '/ws', changedFiles: ['a.txt'],
    checkpoints: [], unifiedDiff: '', shadowDiff: '' };
  const write = { callId: 'w', tool: 'write_file', status: 'complete' as const, args: { path: '/ws/a.txt' } };
  const edit: ChatRow = { kind: 'message', id: 'edit', role: 'assistant', content: 'Saved', createdAt: 1, tools: [write] };
  const later: ChatRow[] = [
    { kind: 'reply', id: 'stop', status: 'stopped', requestId: 'r', answer: '', reasoning: '', tools: [{ ...write, status: 'error' }] },
    { kind: 'message', id: 'text', role: 'assistant', content: 'Journal', createdAt: 2 },
  ];
  assert.equal(latestEditRowId([edit, ...later], diff), 'edit');
  assert.equal(latestEditRowId(later, diff), null);
  assert.equal(latestEditRowId([edit], { ...diff, changedFiles: ['b.txt'] }), null);
  assert.equal(latestEditRowId([edit], { ...diff, changedFiles: [] }), null);
});
