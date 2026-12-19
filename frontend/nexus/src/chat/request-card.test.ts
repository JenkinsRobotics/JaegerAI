import assert from 'node:assert/strict';
import test from 'node:test';
import { APPROVAL_SCOPE_META, approvalChoicesFor } from './request-card-helpers.ts';
import { emptyState, reduce } from './state.ts';
import { toRequestOpenEvent } from '../gateway/index.ts';

test('approvalChoicesFor defaults to all four scopes in canonical order', () => {
  assert.deepEqual(
    approvalChoicesFor({ requestId: 'ap_1', kind: 'approval', prompt: 'Run pytest' }),
    ['approve', 'allow_session', 'allow_always', 'deny'],
  );
});

test('approvalChoicesFor respects restricted server choices and canonicalizes order', () => {
  assert.deepEqual(
    approvalChoicesFor({ requestId: 'ap_2', kind: 'approval', choices: ['deny', 'approve'] }),
    ['approve', 'deny'],
  );
  assert.deepEqual(
    approvalChoicesFor({ requestId: 'ap_3', kind: 'approval', choices: ['deny', 'allow_always', 'allow_session', 'approve'] }),
    ['approve', 'allow_session', 'allow_always', 'deny'],
  );
});

test('toRequestOpenEvent preserves toolName, command, and choices without polluting minimal prompts', () => {
  const minimal = toRequestOpenEvent({
    kind: 'approval',
    prompt_id: 'ap_min',
    session_id: 's1',
    execution_generation: 1,
    approval: { summary: 'Run rm -rf?' },
  });
  assert.deepEqual(minimal, { type: 'request.open', requestId: 'ap_min', kind: 'approval', prompt: 'Run rm -rf?' });

  const scoped = toRequestOpenEvent({
    kind: 'approval',
    prompt_id: 'ap_scoped',
    session_id: 's1',
    execution_generation: 2,
    approval: {
      tool_name: 'run_shell',
      summary: 'Run git status',
      command: 'git status',
      choices: ['approve', 'allow_session', 'allow_always', 'deny'],
    },
  });
  assert.deepEqual(scoped, {
    type: 'request.open',
    requestId: 'ap_scoped',
    kind: 'approval',
    prompt: 'Run git status',
    toolName: 'run_shell',
    command: 'git status',
    choices: ['approve', 'allow_session', 'allow_always', 'deny'],
  });

  const next = reduce({ ...emptyState(), sessionId: 's1' }, scoped);
  assert.deepEqual(next.openRequest, {
    requestId: 'ap_scoped',
    kind: 'approval',
    prompt: 'Run git status',
    toolName: 'run_shell',
    command: 'git status',
    choices: ['approve', 'allow_session', 'allow_always', 'deny'],
  });
  assert.equal(APPROVAL_SCOPE_META.allow_session.label, 'Allow for session');
  assert.equal(APPROVAL_SCOPE_META.allow_always.label, 'Allow always');
});
