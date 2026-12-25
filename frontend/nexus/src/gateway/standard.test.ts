import { test } from 'node:test';
import assert from 'node:assert/strict';
import { memberSession, standardSession } from './standard.ts';

test('unified private entry resumes only a server-confirmed member and pins requests to that user', async t => {
  let role = 'guest';
  t.mock.method(globalThis, 'fetch', async (url: string, init: RequestInit) => {
    assert.equal(init.credentials, 'same-origin');
    assert.equal(init.redirect, 'error');
    const headers = new Headers(init.headers);
    assert.equal(headers.has('authorization'), false);
    if (url === '/web/me') return Response.json({role, username: 'alex'});
    assert.equal(headers.get('X-Jaeger-Member'), 'alex');
    assert.equal(url, '/threads');
    return Response.json({threads: []});
  });
  assert.deepEqual(await (await memberSession()).threads(), []);
  role = 'owner';
  await assert.rejects(memberSession());
  role = 'unknown';
  await assert.rejects(memberSession());
});

test('standard chat uses only cookie-free same-origin POSTs; newest thread first in Nexus milliseconds', async (t) => {
  const calls: unknown[] = [];
  const history = [{ role: 'assistant', content: 'Hello' }];
  const responses = [{ token: 'fixture', role: 'standard' }, {threads: [
    { id: 'a', title: 'A', updated_at: 11 }, { id: 'b', title: 'B', updated_at: 22 },
  ]}, { username: 'member', memory: 'old', history }, {id: 'c'}, {history}, {ok:true}, {ok:true}];
  t.mock.method(globalThis, 'fetch', async (url: string, init: RequestInit) => {
    assert.equal(init.credentials, 'omit');
    assert.equal(init.method, 'POST');
    assert.equal(init.mode, 'same-origin');
    assert.equal(init.redirect, 'error');
    const headers = new Headers(init.headers);
    assert.equal(headers.get('content-type'), 'application/json');
    assert.equal(headers.get('authorization'), url === '/login' ? null : 'Bearer fixture');
    calls.push([url, JSON.parse(String(init.body))]);
    return Response.json(responses.shift());
  });
  const session = await standardSession('member', 'example');
  assert.deepEqual(await session.threads(), [
    {sessionId:'b',title:'B',updatedAt:22000}, {sessionId:'a',title:'A',updatedAt:11000},
  ]);
  assert.deepEqual(await session.state('b'), {username:'member', memory:'old',history});
  assert.equal(await session.create(), 'c');
  assert.deepEqual(await session.send('c','hi'), history);
  await session.memory('new');
  await session.logout();
  await assert.rejects(session.threads());
  assert.deepEqual(calls, [
    ['/login',{username:'member',password:'example'}], ['/threads',{}], ['/state',{id:'b'}],
    ['/new',{}], ['/chat',{id:'c',message:'hi'}], ['/memory',{memory:'new'}], ['/logout',{}],
  ]);
});

for (const status of [200, 401]) {
  test(`password status ${status} invalidates the session`, async (t) => {
    const paths: string[] = [];
    t.mock.method(globalThis, 'fetch', async (url: string, init: RequestInit) => {
      paths.push(url);
      if (url === '/login') return Response.json({token:'fixture', role:'standard'});
      assert.deepEqual(JSON.parse(String(init.body)), {password:'fixture-change'});
      return Response.json({ok:true}, {status});
    });
    const session = await standardSession('member', 'example');
    if (status === 401) await assert.rejects(session.password('fixture-change'), /expired/);
    else await session.password('fixture-change');
    await assert.rejects(session.threads(), /Sign in again/);
    assert.deepEqual(paths, ['/login', '/password']);
  });
}
