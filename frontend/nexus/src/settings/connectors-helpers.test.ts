import test from 'node:test';
import assert from 'node:assert/strict';
import {
  authStateBadge,
  diffToolPermissions,
  formatOAuthSummary,
  permissionLabel,
  summarizeToolPermissions,
  supportsOAuth,
} from './connectors-helpers.ts';
import type { McpOAuthPublicToken, McpServerTool } from '../gateway/types.ts';

test('authStateBadge maps all normalized MCP auth states', () => {
  assert.deepEqual(authStateBadge('connected'), { label: 'Connected', tone: 'ok' });
  assert.deepEqual(authStateBadge('needs_auth'), { label: 'Needs auth', tone: 'warn' });
  assert.deepEqual(authStateBadge('pending'), { label: 'Auth pending', tone: 'info' });
  assert.deepEqual(authStateBadge('failed'), { label: 'Failed', tone: 'error' });
  assert.deepEqual(authStateBadge('disabled'), { label: 'Disabled', tone: 'muted' });
  assert.deepEqual(authStateBadge('unknown'), { label: 'Unknown', tone: 'muted' });
});

test('supportsOAuth detects HTTP/SSE endpoints and existing OAuth tokens', () => {
  assert.equal(supportsOAuth({ transport: 'stdio' }), false);
  assert.equal(supportsOAuth({ transport: 'stdio', url: 'https://mcp.example.com' }), true);
  assert.equal(supportsOAuth({ transport: 'streamable_http' }), true);
  assert.equal(
    supportsOAuth({
      transport: 'stdio',
      oauth: {
        serverName: 'demo',
        mcpUrl: 'https://mcp.example.com',
        issuer: '',
        clientId: '',
        hasAccessToken: true,
        hasRefreshToken: false,
        scope: '',
        expiresAt: 0,
        expiresInS: null,
        expired: false,
        updatedAt: 0,
      },
    }),
    true,
  );
});

test('formatOAuthSummary formats active, expired, refreshable, and scoped tokens', () => {
  const active: McpOAuthPublicToken = {
    serverName: 'linear',
    mcpUrl: 'https://mcp.linear.app',
    issuer: 'https://linear.app',
    clientId: 'cid',
    hasAccessToken: true,
    hasRefreshToken: true,
    scope: 'read write',
    expiresAt: 1000,
    expiresInS: 1800,
    expired: false,
    updatedAt: 900,
  };
  assert.equal(formatOAuthSummary(active), 'OAuth active · 30m left · refresh available · scope: read write');

  const expired: McpOAuthPublicToken = { ...active, expired: true, expiresInS: 0 };
  assert.equal(formatOAuthSummary(expired), 'OAuth token expired · refresh available · scope: read write');
  assert.equal(formatOAuthSummary(undefined), '');
});

test('summarizeToolPermissions and diffToolPermissions track allow/ask/block overrides', () => {
  const tools: McpServerTool[] = [
    { name: 'list_issues', agentName: 'mcp__lin__list_issues', description: '', permission: 'allow', readOnly: true, blocked: false },
    { name: 'create_issue', agentName: 'mcp__lin__create_issue', description: '', permission: 'ask', readOnly: false, blocked: false },
    { name: 'delete_issue', agentName: 'mcp__lin__delete_issue', description: '', permission: 'block', readOnly: false, blocked: true },
  ];
  assert.deepEqual(summarizeToolPermissions(tools), { allow: 1, ask: 1, block: 1, total: 3 });
  assert.equal(permissionLabel('allow'), 'Allow');
  assert.equal(permissionLabel('ask'), 'Ask');
  assert.equal(permissionLabel('block'), 'Block');

  const diff = diffToolPermissions(tools, {
    list_issues: 'allow',
    create_issue: 'allow',
    delete_issue: 'ask',
  });
  assert.deepEqual(diff, { create_issue: 'allow', delete_issue: 'ask' });
});
