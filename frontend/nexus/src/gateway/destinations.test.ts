import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createGateway } from './index.ts';
import { RestClient } from './rest.ts';

test('public gateway posts scoped navigation requests through the configured origin', async t => {
  const calls: unknown[] = [];
  t.mock.method(globalThis, 'fetch', async (url: string, init: RequestInit) => {
    calls.push([url, init.method, JSON.parse(String(init.body))]);
    return Response.json({ ok: true, count: 0 });
  });
  const api = createGateway({ url: 'https://test.invalid/' }).destinations;
  assert.ok(api);
  assert.deepEqual(await api.read('inbox', { unread: false }), { ok: true, count: 0 });
  await api.action('inbox', 'mark', { id: 'one' });
  await api.read('account');
  await api.action('notifications', 'clear');
  const base = 'https://test.invalid/v1/navigation/';
  assert.deepEqual(calls, [
    [base + 'read', 'POST', { id: 'inbox', params: { unread: false } }],
    [base + 'action', 'POST', { id: 'inbox', action: 'mark', input: { id: 'one' } }],
    [base + 'read', 'POST', { id: 'account', params: {} }],
    [base + 'action', 'POST', { id: 'notifications', action: 'clear', input: {} }],
  ]);
});

function client(response: () => Response) {
  return new RestClient({ baseUrl: 'https://test.invalid', fetchImpl: async () => response() }).destinations;
}

test('missing routes and explicit unsupported replies reject distinctly', async () => {
  for (const status of [404, 405, 501]) {
    await assert.rejects(client(() => new Response(null, { status })).read('inbox'),
      { name: 'DestinationUnsupportedError', status });
  }
  for (const body of [{ supported: false }, { ok: true, unsupported: true }, { ok: false, error: 'unsupported' }]) {
    await assert.rejects(client(() => Response.json(body)).action('inbox', 'clear'),
      { name: 'DestinationUnsupportedError' });
  }
});

test('invalid, refused, and unconfirmed responses never confirm a write', async () => {
  for (const body of [null, [], {}, { ok: false }, { ok: true, error: 'denied' }, { ok: 'yes' }]) {
    await assert.rejects(client(() => Response.json(body)).action('inbox', 'clear'));
  }
  await assert.rejects(client(() => new Response('bad JSON')).read('account'));
  await assert.rejects(client(() => new Response(null, { status: 403 })).read('account'),
    { name: 'GatewayHttpError', status: 403 });
  await assert.rejects(client(() => { throw Error('offline'); }).read('account'), /offline/);
});
