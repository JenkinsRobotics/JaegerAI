import test from 'node:test';
import assert from 'node:assert/strict';
import { RestClient, toMcpServer } from './rest.ts';

test('toMcpServer normalizes auth_state, oauth public projection, and tool_policy', () => {
  const server = toMcpServer({
    name: 'linear',
    transport: 'streamable_http',
    connected: false,
    enabled: true,
    auth_state: 'needs_auth',
    tools_count: 4,
    error: 'HTTP 401 unauthorized',
    url: 'https://mcp.linear.app',
    oauth: {
      server_name: 'linear',
      mcp_url: 'https://mcp.linear.app',
      has_access_token: true,
      has_refresh_token: true,
      expired: true,
      expires_in_s: 0,
      scope: 'read',
    },
    tool_policy: {
      include: [],
      exclude: ['delete_issue'],
      read_only: ['list_issues'],
      max_tools: 25,
      gated: true,
    },
  });
  assert.ok(server);
  assert.equal(server.authState, 'needs_auth');
  assert.equal(server.oauth?.expired, true);
  assert.equal(server.oauth?.hasRefreshToken, true);
  assert.deepEqual(server.toolPolicy?.exclude, ['delete_issue']);
  assert.deepEqual(server.toolPolicy?.readOnly, ['list_issues']);
});

test('RestClient P2-2 MCP OAuth and per-tool policy endpoints hit expected routes', async () => {
  const calls: Array<{ method: string; url: string; body: string }> = [];
  const fakeFetch: typeof fetch = async (input, init) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    const method = (init?.method ?? 'GET').toUpperCase();
    const body = typeof init?.body === 'string' ? init.body : '';
    calls.push({ method, url, body });

    let payload: unknown = { ok: true };
    if (url.endsWith('/v1/mcp/oauth/start')) {
      payload = {
        ok: true,
        browser_opened: false,
        flow_id: 'oauth_123',
        server_name: 'linear',
        mcp_url: 'https://mcp.linear.app',
        authorization_url: 'https://linear.app/oauth/authorize',
        redirect_uri: 'http://127.0.0.1:9999/callback',
        status: 'pending',
      };
    } else if (url.includes('/v1/mcp/oauth/complete')) {
      payload = {
        ok: true,
        message: 'OAuth completed',
        flow: { flow_id: 'oauth_123', server_name: 'linear', status: 'completed' },
        tokens: {},
        servers: [{ name: 'linear', connected: true, enabled: true, auth_state: 'connected', tools_count: 2 }],
      };
    } else if (method === 'DELETE' && url.endsWith('/v1/mcp/oauth/linear')) {
      payload = {
        ok: true,
        name: 'linear',
        cleared: true,
        tokens: {},
        servers: [{ name: 'linear', connected: false, enabled: true, auth_state: 'needs_auth', tools_count: 0 }],
      };
    } else if (method === 'GET' && url.endsWith('/v1/mcp/servers/linear/tools')) {
      payload = {
        ok: true,
        server: 'linear',
        policy: { include: [], exclude: ['delete_issue'], read_only: ['list_issues'], max_tools: 0, gated: true },
        tools: [
          { name: 'list_issues', agent_name: 'mcp__linear__list_issues', description: 'List issues', permission: 'allow', read_only: true, blocked: false },
          { name: 'delete_issue', agent_name: 'mcp__linear__delete_issue', description: 'Delete issue', permission: 'block', read_only: false, blocked: true },
        ],
      };
    } else if (method === 'PATCH' && url.endsWith('/v1/mcp/servers/linear/policy')) {
      payload = {
        ok: true,
        server: 'linear',
        policy: { include: [], exclude: [], read_only: ['list_issues'], max_tools: 0, gated: true },
        tools: [
          { name: 'list_issues', agent_name: 'mcp__linear__list_issues', description: 'List issues', permission: 'allow', read_only: true, blocked: false },
          { name: 'delete_issue', agent_name: 'mcp__linear__delete_issue', description: 'Delete issue', permission: 'ask', read_only: false, blocked: false },
        ],
        servers: [{ name: 'linear', connected: true, enabled: true, auth_state: 'connected', tools_count: 2 }],
      };
    }

    return new Response(JSON.stringify(payload), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  };

  const rest = new RestClient({ baseUrl: 'http://127.0.0.1:33418', fetchImpl: fakeFetch });

  const started = await rest.startMcpOAuth({ name: 'linear', url: 'https://mcp.linear.app', openBrowser: false });
  assert.equal(started.flow.flowId, 'oauth_123');
  assert.equal(started.browserOpened, false);

  const completed = await rest.completeMcpOAuth({ flowId: 'oauth_123', callbackUrl: 'http://127.0.0.1:9999/callback?code=abc&state=xyz' });
  assert.equal(completed.servers[0]?.authState, 'connected');

  const cleared = await rest.clearMcpOAuth('linear');
  assert.equal(cleared.cleared, true);
  assert.equal(cleared.servers[0]?.authState, 'needs_auth');

  const tools = await rest.listMcpServerTools('linear');
  assert.equal(tools.tools.length, 2);
  assert.equal(tools.tools[0]?.permission, 'allow');
  assert.equal(tools.tools[1]?.permission, 'block');

  const patched = await rest.patchMcpServerPolicy('linear', { permissions: { delete_issue: 'ask' }, connect: false });
  assert.equal(patched.tools[1]?.permission, 'ask');
  assert.equal(calls.length, 5);
});
