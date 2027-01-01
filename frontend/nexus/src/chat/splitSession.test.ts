import { test } from 'node:test';
import assert from 'node:assert/strict';
import { chooseSecondarySession } from './splitSession.ts';
import { createChatTabs } from './openChatTabs.ts';
import type { Gateway } from '../gateway/index.ts';

const rows = ['home', 'recent', 'chosen'].map(sessionId => ({sessionId, title: sessionId, updatedAt: 1}));
const ids = rows.map(row => row.sessionId);

test('split reload prefers the actual secondary over the first other tab', () => {
  assert.equal(chooseSecondarySession('home', rows, ids, 'chosen'), 'chosen');
  assert.equal(chooseSecondarySession('home', rows, ids, null), 'recent');
  assert.equal(chooseSecondarySession('home', rows, ids, 'home'), 'recent');
  assert.equal(chooseSecondarySession('home', rows.slice(0, 1), ids, null), undefined);
});

test('unavailable, closed and archived secondary tabs never restore an unrelated conversation', () => {
  assert.equal(chooseSecondarySession('home', rows, ids, 'missing'), undefined);
  assert.equal(chooseSecondarySession('home', rows, ids.slice(0, 2), 'chosen'), undefined);
  const archived = rows.map(row => ({...row, archived:row.sessionId === 'chosen'}));
  assert.equal(chooseSecondarySession('home', archived, ids, 'chosen'), undefined);
});

test('reload labels a canonical DM only after Gateway confirmation and does not requery on every poll', async () => {
  const tabs = createChatTabs(null);
  const id = 'sess_bot_reviewer';
  tabs.open('home'); tabs.open(id);
  const dm = {sessionId:id, canonicalSessionId:id, isHome:true, agentId:'reviewer', title:'Desk', updatedAt:1};
  let requests = 0;
  const gateway = { listSessions: async () => rows, restoreDirectTabs: async (saved: string[]) => {
    requests++;
    assert.deepEqual(saved,[id]);
    return [dm, {...dm, sessionId:'sess_bot_unknown'}];
  }} as unknown as Gateway;
  assert.deepEqual(await tabs.loadSessions(gateway, true), [...rows, dm]);
  assert.deepEqual(await tabs.loadSessions(gateway, false), [...rows, dm]);
  assert.equal(requests, 1);
  tabs.close(id);
  assert.deepEqual(await tabs.loadSessions(gateway, false), rows);
});
