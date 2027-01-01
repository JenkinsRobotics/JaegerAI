import assert from 'node:assert/strict';
import { test } from 'node:test';
import { newTopic } from './gateway/agent.ts';

test('New topic resets working context on the same session', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', async (_path: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === 'POST') {
      assert.deepEqual(JSON.parse(String(init.body)), {reason: 'ui_new_topic'});
      return Response.json({ok: true, session_id: 'existing', context_reset_after_id: 42});
    }
    return Response.json({ok: true, active: false, queue: []});
  });
  assert.equal(await newTopic('existing'), 42);
  assert.deepEqual(fetch.mock.calls.map(call => call.arguments[0]), [
    '/v1/sessions/existing/queue',
    '/v1/sessions/existing/reset',
  ]);
});

test('New topic leaves an active conversation alone', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json({ok: true, active: true, queue: []}));
  await assert.rejects(newTopic('existing'), /current work/);
  assert.equal(fetch.mock.callCount(), 1);
});
