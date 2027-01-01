import { test } from 'node:test';
import assert from 'node:assert/strict';
import { restoreDirectTabs } from './restoreDirectTabs.ts';
import { readActivityLogs, cancelScheduledCheck } from './activityLogs.ts';
import { readReminders, saveReview } from './workReview.ts';
import { relievePressure } from './monitor.ts';

test('tab restoration is a read-only lookup restricted to requested canonical IDs', async t => {
  const id = 'sess_bot_reviewer';
  const row = { session_id:id, canonical_session_id:id, is_home:true, agent_id:'reviewer', title:'Desk' };
  t.mock.method(globalThis, 'fetch', async (path:string, init:RequestInit) => {
    assert.equal(path, '/v1/sessions/with-agent?id=' + id);
    assert.equal(init.method ?? 'GET', 'GET');
    assert.equal(init.cache, 'no-store');
    return Response.json({ok:true, sessions:[{...row, archived:true}, {...row, canonical_session_id:'other'},
      {...row, session_id:'sess_bot_other', canonical_session_id:'sess_bot_other'},row]});
  });
  assert.deepEqual((await restoreDirectTabs('', '', [id,'home',id])).map(r=>r.sessionId),[id]);
});

test('activity sources settle independently and retain cancellation and encoded IDs', async t => {
  const { signal } = new AbortController();
  t.mock.method(globalThis, 'fetch', async (path:string, init:RequestInit) => {
    if (init.method === 'POST') {
      assert.equal(path, '/v1/autonomy/check-backs/a%2Fb/cancel');
      return new Response(null,{status:204});
    }
    assert.equal(init.signal, signal);
    return Response.json({ok:!path.endsWith('subagents')});
  });
  const results = await readActivityLogs(signal);
  assert.deepEqual(results.map(r=>r.status),['fulfilled','rejected','fulfilled']);
  await cancelScheduledCheck('a/b');
});

test('review mutation and reminder lookup use the same Gateway contracts, failed relief cannot show success', async t => {
  const calls: string[] = [];
  t.mock.method(globalThis,'fetch',async (url:string,init:RequestInit) => {
    calls.push([init.method ?? 'GET',url,init.body].filter(Boolean).join(' '));
    return Response.json({ok:!url.endsWith('/relieve')});
  });
  await readReminders('A & B');
  await saveReview({title:'Test'});
  await assert.rejects(relievePressure(),/Relief failed/);
  assert.deepEqual(calls,['GET /v1/work/apple-reminders?list=A%20%26%20B',
    'POST /v1/work/review {"title":"Test"}','POST /v1/system/monitor/relieve {}']);
});
