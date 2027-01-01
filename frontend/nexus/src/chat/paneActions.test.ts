import test from 'node:test';
import assert from 'node:assert/strict';
import { matchesApproval } from './paneActions.ts';

test('native approval needs both the current session and the current request', () => {
  const state = {sessionId: 'left', openRequest: {kind:'approval', requestId: '1'}} as const;
  assert.ok(matchesApproval(state, {sessionId:'left',requestId:'1'}));
  assert.ok(!matchesApproval(state));
  assert.ok(!matchesApproval(state, {sessionId:'right',requestId:'1'}));
  assert.ok(!matchesApproval(state, {sessionId:'left',requestId:'old'}));
  assert.ok(!matchesApproval({...state,openRequest:null}, {sessionId:'left',requestId:'1'}));
});
