import test from 'node:test';
import assert from 'node:assert/strict';
import {BoardDisabled, dispatcherJobs, workRequest} from './work.ts';

test('jobs use the current dispatcher and escape its ID', async t => {
  t.mock.method(globalThis, 'fetch', async (path: string) => {
    assert.equal(path, '/v1/chat/session/dispatch');
    return Response.json({ok:true, session_id:'promoted/chat'});
  });
  assert.equal(await dispatcherJobs({}), '/v1/sessions/promoted%2Fchat/jobs');
});

test('disabled Kanban is distinct from failure and empty work', async t => {
  t.mock.method(globalThis,'fetch', async () => Response.json({error:'disabled'},{status:409}));
  await assert.rejects(workRequest('/v1/board'), BoardDisabled);
  await assert.rejects(workRequest('/v1/autonomy/board'), err => !(err instanceof BoardDisabled));
});
