// The plain HTTP layer against a fake aiohttp-shaped server. Run: npm test (node --test).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http';
import { createGateway, GatewayHttpError } from './index.ts';
import { RestClient, toChatSearchHit, toEstopStatus, toModelInfo, toRoutingInfo, toSessionLineage, toSessionSummary } from './rest.ts';

type Handler = (req: IncomingMessage, res: ServerResponse, body: Record<string, unknown>) => void;

async function startFakeHttp(handler: Handler): Promise<{ origin: string; requests: { method: string; url: string; body: unknown }[]; close(): Promise<void> }> {
  const requests: { method: string; url: string; body: unknown }[] = [];
  const server: Server = createServer((req, res) => {
    let raw = '';
    req.on('data', (chunk) => (raw += chunk));
    req.on('end', () => {
      let body: Record<string, unknown> = {};
      try {
        body = raw ? (JSON.parse(raw) as Record<string, unknown>) : {};
      } catch {
        body = {};
      }
      requests.push({ method: String(req.method), url: String(req.url), body });
      handler(req, res, body);
    });
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const address = server.address();
  const port = typeof address === 'object' && address ? address.port : 0;
  return { origin: `http://127.0.0.1:${port}`, requests, close: () => new Promise<void>((resolve) => server.close(() => resolve())) };
}

const json = (res: ServerResponse, status: number, body: unknown) => {
  res.writeHead(status, { 'content-type': 'application/json' });
  res.end(JSON.stringify(body));
};

const SESSION_ROWS = [
  { session_id: 'sess_a', title: 'First chat', workspace: '', status: 'idle', metadata: {}, created_at: 1700000000, updated_at: 1700000100.25 },
  { session_id: 'sess_b', title: '', workspace: '', status: 'running', metadata: {}, created_at: 1700000200 },
];

test('listSessions, createSession, renameSession and deleteSession use the /v1/sessions routes', async () => {
  const fake = await startFakeHttp((req, res, body) => {
    const url = String(req.url);
    if (req.method === 'GET' && url.startsWith('/v1/sessions')) return json(res, 200, { ok: true, sessions: SESSION_ROWS });
    if (req.method === 'POST' && url === '/v1/sessions') return json(res, 201, { ok: true, session: { ...SESSION_ROWS[0], session_id: 'sess_new', title: body.title } });
    if (req.method === 'PATCH' && !body.title) return json(res, 400, { error: 'Provide a title between 1 and 200 characters' });
    if (req.method === 'PATCH' && url === '/v1/sessions/sess_a') return json(res, 200, { ok: true, session: { ...SESSION_ROWS[0], title: body.title } });
    if (req.method === 'PATCH') return json(res, 400, { error: 'Provide a title between 1 and 200 characters' });
    if (req.method === 'DELETE' && url === '/v1/sessions/sess_b') return json(res, 200, { ok: true, deleted: 'sess_b' });
    if (req.method === 'DELETE') return json(res, 404, { ok: false, error: 'session not found' });
    json(res, 404, { ok: false, error: 'no route' });
  });
  const gateway = createGateway({ url: fake.origin + '/' });
  try {
    const sessions = await gateway.listSessions();
    assert.deepEqual(sessions, [
      { sessionId: 'sess_a', title: 'First chat', updatedAt: 1700000100250, status: 'idle' },
      { sessionId: 'sess_b', title: 'Untitled', updatedAt: 1700000200000, status: 'running' },
    ]);
    assert.equal(fake.requests[0].url, '/v1/sessions?limit=100');

    const created = await gateway.createSession('  Planning  ');
    assert.deepEqual(created, { sessionId: 'sess_new', title: 'Planning', updatedAt: 1700000100250, status: 'idle' });
    assert.deepEqual(fake.requests[1], { method: 'POST', url: '/v1/sessions', body: { title: 'Planning' } });
    assert.deepEqual(await createGateway({ url: fake.origin }).createSession(), { sessionId: 'sess_new', title: 'New Session', updatedAt: 1700000100250, status: 'idle' });

    await gateway.renameSession('sess_a', 'Renamed');
    assert.deepEqual(fake.requests.at(-1), { method: 'PATCH', url: '/v1/sessions/sess_a', body: { title: 'Renamed' } });
    await assert.rejects(gateway.renameSession('sess_a', ''), (error: unknown) => error instanceof GatewayHttpError && error.status === 400 && /title/.test(error.message));

    await gateway.deleteSession('sess_b');
    assert.equal(fake.requests.at(-1)?.method, 'DELETE');
    await assert.rejects(gateway.deleteSession('sess_zz'), /session not found/);
  } finally {
    gateway.close();
    await fake.close();
  }
});

test('listModels keeps chat-capable models, getRouting and setRouting read the routing slots, health reads ok/version/model', async () => {
  const fake = await startFakeHttp((req, res, body) => {
    const url = String(req.url);
    if (url === '/v1/models') {
      return json(res, 200, {
        ok: true, object: 'list', active: 'qwen3.5:9b',
        data: [{ id: 'jaeger', object: 'model' }],
        models: [
          { id: 'qwen3.5:9b', label: 'Qwen 3.5 9B', provider: 'ollama', is_cloud: false, chat_capable: true },
          { id: 'gpt-x', provider: 'openai', is_cloud: true, chat_capable: true },
          { id: 'mlx:tts', label: 'TTS', provider: 'local_mlx', is_cloud: false, chat_capable: false },
        ],
      });
    }
    if (url === '/v1/models/routing' && req.method === 'GET') {
      return json(res, 200, { ok: true, active: '', routing: { primary: '', fallback: 'qwen3.5:9b', reasoning_effort: 'medium', primary_pinned: false }, jev_active: false });
    }
    if (url === '/v1/models/routing' && req.method === 'PUT') {
      return json(res, 200, { ok: true, active: body.primary, routing: { primary: body.primary, fallback: 'qwen3.5:9b', reasoning_effort: 'high', primary_pinned: true } });
    }
    if (url === '/health') return json(res, 200, { ok: true, status: 'ok', service: 'jaeger-gateway', all_green: true, model: 'qwen3.5:9b', version: '0.0.8', uptime_s: 3.2 });
    json(res, 404, { ok: false, error: 'no route' });
  });
  const gateway = createGateway({ url: fake.origin });
  try {
    assert.deepEqual(await gateway.listModels(), [
      { id: 'qwen3.5:9b', label: 'Qwen 3.5 9B', provider: 'ollama', isCloud: false },
      { id: 'gpt-x', label: 'gpt-x', provider: 'openai', isCloud: true },
    ]);
    assert.deepEqual(await gateway.getRouting(), { primary: '', fallback: 'qwen3.5:9b', primaryPinned: false, reasoning_effort: 'medium' });
    assert.deepEqual(await gateway.setRouting({ primary: 'qwen3.5:9b' }), { primary: 'qwen3.5:9b', fallback: 'qwen3.5:9b', primaryPinned: true, reasoning_effort: 'high' });
    assert.deepEqual(fake.requests.at(-1), { method: 'PUT', url: '/v1/models/routing', body: { primary: 'qwen3.5:9b' } });
    assert.deepEqual(await gateway.health(), { ok: true, version: '0.0.8', model: 'qwen3.5:9b' });
  } finally {
    gateway.close();
    await fake.close();
  }
});

test('HTTP failures carry the gateway error text and status', async () => {
  const fake = await startFakeHttp((_req, res) => json(res, 503, { ok: false, error: 'Model routing unavailable.' }));
  const rest = new RestClient({ baseUrl: fake.origin });
  try {
    await assert.rejects(rest.getRouting(), (error: unknown) => error instanceof GatewayHttpError && error.status === 503 && error.message === 'Model routing unavailable.');
    await assert.rejects(rest.health(), /Model routing unavailable/);
  } finally {
    await fake.close();
  }
  const missing = new RestClient({ baseUrl: 'http://127.0.0.1:1' });
  await assert.rejects(missing.listSessions(), TypeError);
});

test('the pure mappers fill the contract fields from gateway rows', () => {
  assert.deepEqual(toSessionSummary({ session_id: 's', title: 't', updated_at: 1.5, status: 'idle' }), { sessionId: 's', title: 't', updatedAt: 1500, status: 'idle' });
  assert.equal(toSessionSummary({ title: 'no id' }), null);
  assert.deepEqual(toModelInfo({ id: 'm', name: 'Name', provider: 'ollama' }), { id: 'm', label: 'Name', provider: 'ollama' });
  assert.deepEqual(toRoutingInfo({ routing: { primary: 'p', fallback: 'f', primary_pinned: true, extra: 1 } }), { primary: 'p', fallback: 'f', primaryPinned: true, extra: 1 });
  assert.deepEqual(toRoutingInfo({ active: 'a' }), { primary: 'a', fallback: '', primaryPinned: false });
});


test('branchSession posts to /fork with idempotency_key; exportSession returns the redacted file and surfaces Gateway errors', async () => {
  const fake = await startFakeHttp((req, res, body) => {
    const url = String(req.url);
    if (req.method === 'POST' && url === '/v1/sessions/sess_a/fork') return json(res, 201, { ok: true, session: { ...SESSION_ROWS[0], session_id: 'sess_c', title: 'First chat #2', metadata: { forked_from: 'sess_a' } }, echo: body });
    if (req.method === 'GET' && url === '/v1/sessions/sess_a/export?format=md') { res.writeHead(200, { 'content-type': 'text/markdown' }); return res.end('# Session: First chat\n'); }
    if (req.method === 'GET' && url === '/v1/sessions/sess_a/export?format=jsonl&only=user-prompts') { res.writeHead(200, { 'content-type': 'application/x-ndjson' }); return res.end('{"content":"hi"}\n'); }
    return json(res, 404, { ok: false, error: 'session not found' });
  });
  try {
    const rest = new RestClient({ baseUrl: fake.origin });
    const child = await rest.branchSession('sess_a', { idempotencyKey: 'k-1', messageId: 7 });
    assert.equal(child.sessionId, 'sess_c');
    assert.equal(child.title, 'First chat #2');
    assert.deepEqual(fake.requests[0], { method: 'POST', url: '/v1/sessions/sess_a/fork', body: { message_id: 7, idempotency_key: 'k-1' } });
    assert.deepEqual(await rest.exportSession('sess_a'), { filename: 'sess_a.md', mime: 'text/markdown', text: '# Session: First chat\n' });
    assert.deepEqual(await rest.exportSession('sess_a', 'jsonl', 'user-prompts'), { filename: 'sess_a-prompts.jsonl', mime: 'application/x-ndjson', text: '{"content":"hi"}\n' });
    await assert.rejects(rest.exportSession('sess_missing'), (e: unknown) => e instanceof GatewayHttpError && e.message === 'session not found');
    await assert.rejects(rest.branchSession('sess_missing'), GatewayHttpError);
  } finally {
    await fake.close();
  }
});

test('searchChats queries /v1/chat/search and maps hits; sessionLineage maps parents and branches', async () => {
  const fake = await startFakeHttp((req, res) => {
    const url = String(req.url);
    if (url.startsWith('/v1/chat/search?')) return json(res, 200, { ok: true, count: 2, results: [
      { id: 41, session_id: 'sess_a', session_title: 'First chat', role: 'user', excerpt: 'the [launch] plan', content: 'the launch plan', created_at: 1700000000.5 },
      { id: 42, session_id: 'sess_b', session_title: '', role: 'assistant', content: 'launch notes without an excerpt', created_at: 1700000001 },
      { session_id: 'sess_bad' },
    ] });
    if (url === '/v1/sessions/sess_c/lineage') return json(res, 200, { ok: true,
      session: { session_id: 'sess_c', title: 'Plan #2', created_at: 1700000300, forked_at_message_id: 7 },
      parent: { session_id: 'sess_a', title: 'Plan', created_at: 1700000000 },
      ancestors: [{ session_id: 'sess_a', title: 'Plan', created_at: 1700000000 }, { session_id: 'sess_gone', missing: true }],
      children: [{ session_id: 'sess_d', title: 'Plan #3', created_at: 1700000400 }] });
    if (url === '/v1/sessions/sess_empty/lineage') return json(res, 200, { ok: true });
    return json(res, 404, { ok: false, error: 'session not found' });
  });
  try {
    const rest = new RestClient({ baseUrl: fake.origin });
    const hits = await rest.searchChats('  launch  ', { limit: 500, sessionId: 'sess_a' });
    assert.deepEqual(hits, [
      { messageId: 41, sessionId: 'sess_a', sessionTitle: 'First chat', role: 'user', excerpt: 'the [launch] plan', createdAt: 1700000000500 },
      { messageId: 42, sessionId: 'sess_b', sessionTitle: 'Untitled', role: 'assistant', excerpt: 'launch notes without an excerpt', createdAt: 1700000001000 },
    ]);
    assert.equal(fake.requests[0].url, '/v1/chat/search?q=launch&limit=50&session_id=sess_a');
    assert.deepEqual(await rest.searchChats('   '), []);
    assert.equal(fake.requests.length, 1);
    const lineage = await rest.sessionLineage('sess_c');
    assert.deepEqual(lineage, {
      session: { sessionId: 'sess_c', title: 'Plan #2', createdAt: 1700000300000, forkedAtMessageId: 7 },
      parent: { sessionId: 'sess_a', title: 'Plan', createdAt: 1700000000000 },
      ancestors: [{ sessionId: 'sess_a', title: 'Plan', createdAt: 1700000000000 }, { sessionId: 'sess_gone', title: 'Deleted chat', createdAt: 0, missing: true }],
      children: [{ sessionId: 'sess_d', title: 'Plan #3', createdAt: 1700000400000 }],
    });
    await assert.rejects(rest.sessionLineage('sess_empty'), GatewayHttpError);
    await assert.rejects(rest.sessionLineage('sess_missing'), (e: unknown) => e instanceof GatewayHttpError && e.message === 'session not found');
    assert.equal(toChatSearchHit(null), null);
    assert.equal(toSessionLineage({ session: {} }), null);
  } finally {
    await fake.close();
  }
});

test('getEstop and setEstop round-trip /v1/system/estop and surface owner-only errors', async () => {
  let state = { active: false, dispatch_paused: false, reason: '' };
  let forbidRelease = false;
  const fake = await startFakeHttp((req, res, body) => {
    if (req.method === 'GET' && req.url === '/v1/system/estop') {
      return json(res, 200, { ok: true, ...state });
    }
    if (req.method === 'POST' && req.url === '/v1/system/estop') {
      if (body.active === false && forbidRelease) {
        return json(res, 403, { ok: false, error: 'E-Stop release requires authenticated owner privileges.' });
      }
      state = {
        active: body.active === true,
        dispatch_paused: body.active === true,
        reason: body.active === true ? String(body.reason || '') : '',
      };
      return json(res, 200, { ok: true, ...state });
    }
    return json(res, 404, { ok: false, error: 'not found' });
  });
  try {
    const rest = new RestClient({ baseUrl: fake.origin });
    assert.deepEqual(await rest.getEstop(), { active: false, dispatchPaused: false, reason: '' });
    assert.deepEqual(await rest.setEstop(true, '  maintenance  '), { active: true, dispatchPaused: true, reason: 'maintenance' });
    assert.deepEqual(await rest.getEstop(), { active: true, dispatchPaused: true, reason: 'maintenance' });
    forbidRelease = true;
    await assert.rejects(rest.setEstop(false), (e: unknown) => e instanceof GatewayHttpError && e.status === 403);
    forbidRelease = false;
    assert.deepEqual(await rest.setEstop(false), { active: false, dispatchPaused: false, reason: '' });
    assert.deepEqual(toEstopStatus({ active: true, reason: 'test' }), { active: true, dispatchPaused: true, reason: 'test' });
    assert.deepEqual(toEstopStatus(null), { active: false, dispatchPaused: false, reason: '' });
  } finally {
    await fake.close();
  }
});
