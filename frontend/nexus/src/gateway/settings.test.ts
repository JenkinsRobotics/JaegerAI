import {test} from 'node:test';
import assert from 'node:assert/strict';
import {RestClient} from './rest.ts';

test('settings passes scoped requests and rejects unconfirmed responses', async () => {
  const requests: unknown[] = [];
  const result = {theme:'light', font_size:14, reduced_motion:false};
  const client = new RestClient({baseUrl:'http://localhost', fetchImpl:async (url, init) => {
    requests.push([url, init?.method, JSON.parse(String(init?.body))]);
    return Response.json(requests.length === 1 ? {ok:true, result} : {});
  }});
  assert.deepEqual(await client.settings.save('appearance', {theme:'light'}), result);
  await assert.rejects(client.settings.read('sessions'));
  await assert.rejects(client.settings.action('backup','export'));
  assert.deepEqual(requests, [
    ['http://localhost/v1/settings/save','POST',{tab:'appearance',patch:{theme:'light'}}],
    ['http://localhost/v1/settings/read','POST',{tab:'sessions'}],
    ['http://localhost/v1/settings/action','POST',{tab:'backup',action:'export',input:{}}],
  ]);
});

test('invalid settings and foreign backup data never leave the client', async () => {
  let count = 0;
  const client = new RestClient({baseUrl:'http://localhost', fetchImpl:async () => {
    count++;
    return Response.json({ok:true,result:{other:true}});
  }});
  await assert.rejects(client.settings.action('backup','import',{preferences:{foreign:'unexpected'}}));
  await assert.rejects(client.settings.save('sessions',{start_view:'unexpected'}));
  await assert.rejects(client.settings.action('other','unsupported',{data:'unexpected'}), /Unsupported/);
  assert.equal(count,0);
  await assert.rejects(client.settings.read('sessions'));
  assert.equal(count,1);
});

test('settings supports usage read and analytics action with strict validation', async () => {
  const requests: unknown[] = [];
  const report = {
    available: true,
    period_days: 7,
    agent_id: 'ops',
    totals: { total_sessions: 2, total_api_calls: 5, total_input: 120, total_output: 80, estimated_cost_usd: 0.012 },
    daily: [{ day: '2026-12-19', input_tokens: 120, output_tokens: 80, api_calls: 5, estimated_cost_usd: 0.012, error_count: 0 }],
    by_model: [{ model: 'gpt-5', provider: 'openai', input_tokens: 120, output_tokens: 80, api_calls: 5, estimated_cost_usd: 0.012, avg_latency_ms: 420, error_count: 0 }],
    skills: { top_skills: [{ skill: 'review', total_count: 2 }] },
    tools: { top_tools: [{ tool: 'read_file', total_count: 4 }] },
    activity: { active_days: 1, sessions_per_day: 0.29, peak_day: '2026-12-19', peak_tokens: 200, top_model: 'gpt-5', top_tool: 'read_file' },
  };
  const client = new RestClient({baseUrl:'http://localhost', fetchImpl:async (url, init) => {
    const body = JSON.parse(String(init?.body));
    requests.push([url, init?.method, body]);
    if (body.tab === 'usage' && body.action === 'analytics') {
      return Response.json({ok:true, result: report});
    }
    return Response.json({ok:true, result: { ...report, period_days: 30, agent_id: 'all' }});
  }});

  const readRes = await client.settings.read('usage');
  assert.equal(readRes.period_days, 30);
  const analyticsRes = await client.settings.action('usage', 'analytics', { period_days: 7, agent_id: 'ops' });
  assert.deepEqual(analyticsRes, report);

  await assert.rejects(client.settings.action('usage', 'analytics', { period_days: 0 }), /Invalid usage analytics input/);
  await assert.rejects(client.settings.action('usage', 'analytics', { period_days: 400 }), /Invalid usage analytics input/);
  await assert.rejects(client.settings.action('usage', 'analytics', { agent_id: '' }), /Invalid usage analytics input/);
  await assert.rejects(client.settings.action('usage', 'analytics', { extra: true }), /Invalid usage analytics input/);
  await assert.rejects(client.settings.action('usage', 'reset', {}), /Unsupported settings action/);
  assert.equal(requests.length, 2);
});

test('plugins settings read and actions validate payloads and block sensitive keys', async () => {
  const requests: unknown[] = [];
  const snap = {
    plugins: [{ id: 'audit-trail', key: 'audit-trail', title: 'Audit Trail', settings_schema: [] }],
    profile: 'default',
    profiles: ['default'],
    catalog_count: 4,
  };
  const client = new RestClient({
    baseUrl: 'http://localhost',
    fetchImpl: async (url, init) => {
      const body = JSON.parse(String(init?.body));
      requests.push([url, init?.method, body]);
      if (body.action === 'manage') return Response.json({ ok: true, result: { tab: 'integrations' } });
      if (body.action === 'settings') return Response.json({ ok: true, result: { plugin: { id: 'audit-trail', key: 'audit-trail' } } });
      return Response.json({ ok: true, result: snap });
    },
  });

  assert.deepEqual(await client.settings.read('plugins'), snap);
  assert.deepEqual(await client.settings.action('plugins', 'manage', {}), { tab: 'integrations' });
  assert.deepEqual(await client.settings.action('plugins', 'profile', { profile: 'default' }), snap);
  assert.deepEqual(
    await client.settings.action('plugins', 'settings', { key: 'audit-trail', values: { max_events: 50 } }),
    { plugin: { id: 'audit-trail', key: 'audit-trail' } },
  );

  const before = requests.length;
  await assert.rejects(
    client.settings.action('plugins', 'settings', { key: 'audit-trail', values: { api_key: 'nope' } }),
    /Invalid plugins action input/,
  );
  await assert.rejects(
    client.settings.action('plugins', 'profile', { profile: '' }),
    /Invalid plugins action input/,
  );
  await assert.rejects(
    client.settings.action('plugins', 'unknown', {}),
    /Unsupported settings action/,
  );
  assert.equal(requests.length, before);
});

test('providers settings read and actions validate payloads and block sensitive keys', async () => {
  const requests: unknown[] = [];
  const snap = {
    ok: true,
    providers: [
      { id: 'codex', label: 'OpenAI (ChatGPT OAuth)', connected: true, key_configured: false, flow: 'oauth', split_sign_out: true, quota_remaining_pct: 98.0 },
      { id: 'grok', label: 'xAI Grok (SuperGrok CLI)', connected: true, key_configured: false, flow: 'oauth', split_sign_out: true, quota_remaining_pct: 27.9 },
    ],
    endpoints: [],
  };
  const client = new RestClient({
    baseUrl: 'http://localhost',
    fetchImpl: async (url, init) => {
      const body = JSON.parse(String(init?.body));
      requests.push([url, init?.method, body]);
      if (body.action === 'disconnect') {
        return Response.json({ ok: true, result: { ok: true, action: 'disconnect', provider: 'ollama_cloud', connected: false, revoked: false, endpoints: [] } });
      }
      return Response.json({ ok: true, result: snap });
    },
  });

  assert.deepEqual(await client.settings.read('providers'), snap);
  const disc = await client.settings.action('providers', 'disconnect', { provider: 'ollama_cloud' });
  assert.equal(disc.action, 'disconnect');

  const before = requests.length;
  await assert.rejects(
    client.settings.action('providers', 'connect', { provider: 'openai', api_key: 'sk-nope' }),
    /Invalid providers action input/,
  );
  await assert.rejects(
    client.settings.action('providers', 'bogus', { provider: 'codex' }),
    /Invalid providers action input/,
  );
  assert.equal(requests.length, before);
});
