// Archive-and-start-fresh uses one confirmed replacement session.
// POST /v1/sessions/:id/archive-home with {} must not fall back to creating a chat.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer, type IncomingMessage, type Server, type ServerResponse } from 'node:http';
import { createGateway, GatewayHttpError } from './index.ts';

type Handler = (req: IncomingMessage, res: ServerResponse, body: unknown) => void;

async function startFakeHttp(handler: Handler): Promise<{ origin: string; requests: { method: string; url: string; body: unknown }[]; close(): Promise<void> }> {
  const requests: { method: string; url: string; body: unknown }[] = [];
  const server: Server = createServer((req, res) => {
    let raw = '';
    req.on('data', (chunk) => { raw += chunk; });
    req.on('end', () => {
      let body: unknown = {};
      try { body = raw ? JSON.parse(raw) : {}; } catch { body = raw; }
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

const replacement = {
  session_id: 'sess_home_next',
  title: 'Jaeger',
  status: 'idle',
  updated_at: 1700000300,
  agent_id: 'jaeger',
  is_home: true,
  is_dispatcher: true,
};

test('archiveHomeSession posts an empty JSON body and returns the replacement primary session', async () => {
  const fake = await startFakeHttp((req, res, body) => {
    if (req.method === 'POST' && req.url === '/v1/sessions/sess_home%2Fcurrent/archive-home') {
      assert.deepEqual(body, {});
      return json(res, 200, { ok: true, session: replacement });
    }
    return json(res, 500, { ok: false, error: 'unexpected route' });
  });
  const gateway = createGateway({ url: fake.origin });
  try {
    const session = await gateway.archiveHomeSession!('sess_home/current');
    assert.equal(session.sessionId, 'sess_home_next');
    assert.equal(session.isHome, true);
    assert.equal(session.isDispatcher, true);
    assert.equal(session.agentId, 'jaeger');
    assert.deepEqual(fake.requests, [{
      method: 'POST',
      url: '/v1/sessions/sess_home%2Fcurrent/archive-home',
      body: {},
    }]);
  } finally {
    gateway.close();
    await fake.close();
  }
});

test('archiveHomeSession rejects an unconfirmed response and does not create a session', async () => {
  let archives = 0;
  const fake = await startFakeHttp((req, res) => {
    const url = String(req.url);
    if (req.method === 'POST' && url.endsWith('/archive-home')) {
      archives += 1;
      if (archives === 1) return json(res, 200, { ok: true });
      return json(res, 409, { ok: false, error: 'archive failed' });
    }
    if (req.method === 'POST' && url === '/v1/sessions') return json(res, 201, { ok: true, session: replacement });
    return json(res, 500, { ok: false, error: 'unexpected route' });
  });
  const gateway = createGateway({ url: fake.origin });
  try {
    await assert.rejects(gateway.archiveHomeSession!('sess_home'), (error: unknown) => error instanceof GatewayHttpError);
    await assert.rejects(gateway.archiveHomeSession!('sess_missing'), /archive failed/);
    assert.equal(fake.requests.some((request) => request.url === '/v1/sessions'), false);
    assert.equal(fake.requests.length, 2);
  } finally {
    gateway.close();
    await fake.close();
  }
});
