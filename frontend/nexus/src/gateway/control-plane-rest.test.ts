// Control Plane REST helpers against a fake loopback HTTP server. Run: npm test (node --test).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer, type Server } from 'node:http';
import { createGateway, GatewayHttpError } from './index.ts';
import { RestClient } from './rest.ts';

async function startFake(routes: Record<string, { status?: number; body: unknown }>) {
  const seen: string[] = [];
  const server: Server = createServer((req, res) => {
    seen.push(req.method + ' ' + req.url);
    const hit = routes[(req.method + ' ' + (req.url ?? '').split('?')[0])];
    res.statusCode = hit ? hit.status ?? 200 : 404;
    res.setHeader('Content-Type', 'application/json');
    res.end(JSON.stringify(hit ? hit.body : { ok: false, error: 'not found' }));
  });
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve));
  const addr = server.address();
  const port = typeof addr === 'object' && addr ? addr.port : 0;
  return { origin: 'http://127.0.0.1:' + port, seen, close: () => new Promise<void>(resolve => server.close(() => resolve())) };
}

test('control plane reads hit the documented routes and return the raw bodies', async () => {
  const fake = await startFake({
    'GET /v1/models/providers': { body: { ok: true, providers: [{ id: 'ollama', connected: true }] } },
    'GET /v1/models/rests': { body: { ok: true, rests: [{ provider_key: 'anthropic', until: 5 }], count: 1 } },
    'GET /v1/models/telemetry': { body: { ok: true, ledger: { models: [] } } },
    'GET /v1/business/team': { body: { ok: true, team: [], budgets: { daily_cap_usd: 10 } } },
    'GET /v1/system/efficiency': { body: { ok: true, cloud_spend_24h_usd: 0.25 } },
  });
  try {
    const rest = new RestClient({ baseUrl: fake.origin });
    assert.deepEqual((await rest.getModelProviders()).providers, [{ id: 'ollama', connected: true }]);
    assert.equal((await rest.getModelRests()).count, 1);
    assert.deepEqual((await rest.getModelTelemetry(1)).ledger, { models: [] });
    assert.deepEqual((await rest.getBusinessTeam()).budgets, { daily_cap_usd: 10 });
    assert.equal((await rest.getSystemEfficiency()).cloud_spend_24h_usd, 0.25);
    assert.deepEqual(fake.seen, [
      'GET /v1/models/providers', 'GET /v1/models/rests', 'GET /v1/models/telemetry?window_days=1', 'GET /v1/business/team', 'GET /v1/system/efficiency',
    ]);
    const gw = createGateway({ url: fake.origin }) as unknown as Record<string, unknown>;
    for (const name of ['getModelProviders', 'getModelRests', 'getModelTelemetry', 'getBusinessTeam', 'getSystemEfficiency']) assert.equal(typeof gw[name], 'function', name);
  } finally { await fake.close(); }
});

test('control plane reads surface gateway errors (e.g. telemetry unavailable 501)', async () => {
  const fake = await startFake({ 'GET /v1/models/telemetry': { status: 501, body: { ok: false, error: 'model telemetry unavailable' } } });
  try {
    const rest = new RestClient({ baseUrl: fake.origin });
    await assert.rejects(rest.getModelTelemetry(), (e: unknown) => e instanceof GatewayHttpError && e.status === 501 && /telemetry unavailable/.test(e.message));
  } finally { await fake.close(); }
});
