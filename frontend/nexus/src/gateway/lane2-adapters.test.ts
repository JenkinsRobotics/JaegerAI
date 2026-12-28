
import test from 'node:test';
import assert from 'node:assert/strict';
import { fetchModuleStatus } from './moduleStatus.ts';
import { listProjects, getProjectPlans, createProjectPlan, actOnProjectPlan, visiblePlanActions } from './projectsPlans.ts';
import { getAgentMemory, addAgentMemoryNote, deleteAgentMemoryNote } from './agentMemory.ts';
import {
  listToolsCatalog,
  listSkillsCatalog,
  listSkillImporters,
  runSkillImporter,
  getExecutionMode,
  setExecutionMode,
  AUTONOMY_MODES,
  resolveExecutionModeOptions,
  getAuthorizedSettings,
  updateAuthorizedSettings,
} from './agentConfig.ts';

function mockFetch(payload: unknown, status = 200): typeof fetch {
  return (async (_input: RequestInfo | URL, _init?: RequestInit) =>
    new Response(JSON.stringify(payload), {
      status,
      headers: { 'Content-Type': 'application/json' },
    })) as typeof fetch;
}

test('moduleStatus adapter parses enabled 40-module response and disabled flag response', async () => {
  const disabled = await fetchModuleStatus({
    fetchImpl: mockFetch({ ok: true, enabled: false, flag: 'JAEGER_MODULE_STATUS_ENABLED', total_modules: 0, modules: [], summary: {} }),
  });
  assert.equal(disabled.enabled, false);
  assert.equal(disabled.total_modules, 0);

  const enabled = await fetchModuleStatus({
    fetchImpl: mockFetch({
      ok: true,
      enabled: true,
      flag: 'JAEGER_MODULE_STATUS_ENABLED',
      total_modules: 1,
      summary: { healthy: 1, degraded: 0, failing: 0, stale: 0, disabled: 0, not_installed: 0, unknown: 0 },
      modules: [{ module: 'jaeger-status', maturity: 'unit_tested', health: 'healthy', category: 'core_plumbing', evidence_ids: [], reasons: ['green'], degraded_by: [], last_evidence_at: null, computed_at: 1 }],
    }),
  });
  assert.equal(enabled.enabled, true);
  assert.equal(enabled.modules[0].module, 'jaeger-status');
  assert.equal(enabled.summary.healthy, 1);
});

test('moduleStatus adapter keeps disabled and not_installed summary counters separate from unknown', async () => {
  const data = await fetchModuleStatus({
    fetchImpl: mockFetch({
      ok: true,
      enabled: true,
      flag: 'JAEGER_MODULE_STATUS_ENABLED',
      total_modules: 3,
      summary: { healthy: 0, degraded: 0, failing: 0, stale: 0, disabled: 1, not_installed: 1, unknown: 1 },
      modules: [],
    }),
  });
  assert.equal(data.summary.disabled, 1);
  assert.equal(data.summary.not_installed, 1);
  assert.equal(data.summary.unknown, 1);
});

test('projectsPlans adapter hits /v1/projects and /v1/projects/{id}/plans endpoints', async () => {
  const calls: string[] = [];
  const spy: typeof fetch = (async (url: RequestInfo | URL, init?: RequestInit) => {
    calls.push((init?.method ?? 'GET') + ' ' + String(url));
    if (String(url) === '/v1/projects') return new Response(JSON.stringify({ ok: true, projects: [{ id: 'p1', name: 'Jaeger' }] }));
    if (String(url).endsWith('/action')) return new Response(JSON.stringify({ ok: true, plan: { id: 'pl1', title: 'P', state: 'running' } }));
    if (init?.method === 'POST') return new Response(JSON.stringify({ ok: true, plan: { id: 'pl1', title: 'P' } }));
    return new Response(JSON.stringify({ ok: true, summary: { plans: [{ id: 'pl1', title: 'P' }] } }));
  }) as typeof fetch;

  const projects = await listProjects(spy);
  assert.equal(projects[0].id, 'p1');
  const plans = await getProjectPlans('p1', spy);
  assert.equal(plans.summary.plans?.length, 1);
  await createProjectPlan('p1', { title: 'P', steps: [{ title: 'Step 1' }] }, spy);
  await actOnProjectPlan('p1', 'pl1', 'run', spy);
  assert.deepEqual(calls, [
    'GET /v1/projects',
    'GET /v1/projects/p1/plans',
    'POST /v1/projects/p1/plans',
    'POST /v1/projects/p1/plans/pl1/action',
  ]);
});

test('D1 projectsPlans maps summary plan_id and step item_id and sends move_plan action run', async () => {
  const calls: Array<{ url: string; body?: string }> = [];
  const spy: typeof fetch = (async (url: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(url), body: typeof init?.body === 'string' ? init.body : undefined });
    if (String(url).endsWith('/action')) {
      return new Response(JSON.stringify({ ok: true, plan: { id: 'plan-9', title: 'Ship', state: 'active' } }));
    }
    return new Response(JSON.stringify({
      ok: true,
      summary: {
        project_id: 'p1',
        plans: [{
          plan_id: 'plan-9',
          title: 'Ship',
          state: 'suggested',
          owner: 'owner',
          steps: [{ item_id: 'step-3', title: 'Build', state: 'waiting', owner: 'chief' }],
        }],
      },
    }));
  }) as typeof fetch;

  const plans = await getProjectPlans('p1', spy);
  const plan = plans.summary.plans?.[0];
  assert.equal(plan?.id, 'plan-9');
  assert.equal(plan?.plan_id, 'plan-9');
  assert.equal(plan?.steps?.[0].id, 'step-3');
  assert.equal(plan?.steps?.[0].item_id, 'step-3');

  const acted = await actOnProjectPlan('p1', plan!.id, 'run', spy);
  assert.equal(acted.plan.id, 'plan-9');
  const actionCall = calls.find((c) => c.url.endsWith('/action'));
  assert.equal(actionCall?.url, '/v1/projects/p1/plans/plan-9/action');
  assert.deepEqual(JSON.parse(actionCall?.body ?? '{}'), { action: 'run' });
  await assert.rejects(() => actOnProjectPlan('p1', '', 'run', spy), /Plan id is required/);
});

test('agentMemory adapter lists, adds, and deletes specialist notes via /v1/agent-profiles/{id}/memory', async () => {
  const calls: string[] = [];
  const spy: typeof fetch = (async (url: RequestInfo | URL, init?: RequestInit) => {
    calls.push((init?.method ?? 'GET') + ' ' + String(url));
    if (init?.method === 'POST') return new Response(JSON.stringify({ ok: true, note: { id: 'n1', category: 'note', content: 'Remember X', tags: [] } }), { status: 201 });
    if (init?.method === 'DELETE') return new Response(JSON.stringify({ ok: true, deleted: 'n1' }));
    return new Response(JSON.stringify({ ok: true, agent_id: 'chief', specialist_id: 'chief', notes: [{ id: 'n1', category: 'note', content: 'Remember X', tags: [] }] }));
  }) as typeof fetch;

  const list = await getAgentMemory('chief', { fetchImpl: spy });
  assert.equal(list.notes.length, 1);
  const added = await addAgentMemoryNote('chief', { content: 'Remember X' }, spy);
  assert.equal(added.id, 'n1');
  const del = await deleteAgentMemoryNote('chief', 'n1', spy);
  assert.equal(del.deleted, 'n1');
  assert.deepEqual(calls, [
    'GET /v1/agent-profiles/chief/memory',
    'POST /v1/agent-profiles/chief/memory',
    'DELETE /v1/agent-profiles/chief/memory/n1',
  ]);
});

test('agentConfig adapter reads tools, skills, and updates execution mode', async () => {
  const tools = await listToolsCatalog(mockFetch({
    sources: [{ path: 'packages/jaeger-tools/src/jaeger_tools/module_status.py', label: 'Module status' }],
    slash_commands: [{ name: 'status', usage: '/status', description: 'Show status', category: 'system', surface: 'Chat & WebUI' }],
  }));
  assert.equal(tools.length, 2);
  assert.equal(tools[0].name, 'Module status');
  assert.equal(tools[1].name, '/status');
  const skills = await listSkillsCatalog(mockFetch({ ok: true, skills: [{ id: 's1', name: 'Canvas' }] }));
  assert.equal(skills[0].id, 's1');
  const mode = await getExecutionMode(mockFetch({ ok: true, autonomy_mode: 'ask_on_write', elevated: false }));
  assert.equal(mode.autonomy_mode, 'ask_on_write');
  const updated = await setExecutionMode('full_access', mockFetch({ ok: true, autonomy_mode: 'full_access' }));
  assert.equal(updated.autonomy_mode, 'full_access');
});

test('D2 execution mode reads autonomy_mode and PUT sends {autonomy_mode} canonical enum', async () => {
  const bodies: unknown[] = [];
  const spy: typeof fetch = (async (_url: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === 'PUT') {
      bodies.push(JSON.parse(String(init.body)));
      return new Response(JSON.stringify({ ok: true, autonomy_mode: 'workspace_sandbox', elevated: false }));
    }
    return new Response(JSON.stringify({
      ok: true,
      autonomy_mode: 'auto_accept_edits',
      elevated: false,
      modes: [
        { id: 'ask_on_write', label: 'Ask for approval', description: 'Ask' },
        { id: 'auto_accept_edits', label: 'Auto-approve edits', description: 'Edits' },
        { id: 'workspace_sandbox', label: 'Auto-approve workspace', description: 'Sandbox' },
        { id: 'full_access', label: 'Full access', description: 'Full' },
      ],
    }));
  }) as typeof fetch;

  const current = await getExecutionMode(spy);
  assert.equal(current.autonomy_mode, 'auto_accept_edits');
  assert.equal(current.mode, 'auto_accept_edits');
  assert.deepEqual(current.options?.map((o) => o.id), [
    'ask_on_write',
    'auto_accept_edits',
    'workspace_sandbox',
    'full_access',
  ]);
  const saved = await setExecutionMode('workspace_sandbox', spy);
  assert.equal(saved.autonomy_mode, 'workspace_sandbox');
  assert.deepEqual(bodies, [{ autonomy_mode: 'workspace_sandbox' }]);
});

test('D3 skill importers read data.sources and POST {source, dry_run}', async () => {
  const posts: unknown[] = [];
  const spy: typeof fetch = (async (url: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === 'POST') {
      posts.push({ url: String(url), body: JSON.parse(String(init.body)) });
      return new Response(JSON.stringify({ ok: true, imported: 2, dry_run: false }));
    }
    return new Response(JSON.stringify({
      ok: true,
      sources: [{ source: 'claude', path: '/Users/me/.claude', docs: ['CLAUDE.md'], skill_count: 4 }],
      count: 1,
    }));
  }) as typeof fetch;

  const importers = await listSkillImporters(spy);
  assert.equal(importers.length, 1);
  assert.equal(importers[0].id, 'claude');
  assert.equal(importers[0].source, 'claude');
  assert.equal(importers[0].skill_count, 4);
  assert.equal(importers[0].path, '/Users/me/.claude');
  await runSkillImporter(importers[0].source, { dryRun: false, fetchImpl: spy });
  assert.deepEqual(posts, [{ url: '/v1/skills/import', body: { source: 'claude', dry_run: false } }]);
});

test('D4 authorized settings read and write direct_chat and owner_autonomy', async () => {
  const puts: unknown[] = [];
  const spy: typeof fetch = (async (_url: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === 'PUT') {
      const body = JSON.parse(String(init.body)) as Record<string, unknown>;
      puts.push(body);
      return new Response(JSON.stringify({
        ok: true,
        settings: {
          direct_chat: typeof body.direct_chat === 'boolean' ? body.direct_chat : true,
          owner_autonomy: typeof body.owner_autonomy === 'boolean' ? body.owner_autonomy : true,
        },
      }));
    }
    return new Response(JSON.stringify({ ok: true, settings: { direct_chat: true, owner_autonomy: false } }));
  }) as typeof fetch;

  const current = await getAuthorizedSettings(spy);
  assert.deepEqual(current, { direct_chat: true, owner_autonomy: false });
  const saved = await updateAuthorizedSettings({ direct_chat: false, owner_autonomy: true }, spy);
  assert.deepEqual(saved, { direct_chat: false, owner_autonomy: true });
  assert.deepEqual(puts, [{ direct_chat: false, owner_autonomy: true }]);
  assert.equal('default_ttl_seconds' in (puts[0] as object), false);
});

test('D5 tools catalog parses sources and slash_commands', async () => {
  const tools = await listToolsCatalog(mockFetch({
    sources: [
      { path: 'packages/jaeger-gateway/src/jaeger_gateway/tool_workspace.py', label: 'Tool workspace' },
    ],
    slash_commands: [
      { name: 'help', usage: '/help', description: 'List commands', category: 'system', surface: 'Chat & WebUI' },
      { name: 'model', description: 'Pick a model', surface: 'Terminal Chat' },
    ],
  }));
  assert.deepEqual(tools.map((t) => ({ name: t.name, kind: t.kind })), [
    { name: 'Tool workspace', kind: 'source' },
    { name: '/help', kind: 'slash_command' },
    { name: '/model', kind: 'slash_command' },
  ]);
  assert.equal(tools[0].source, 'packages/jaeger-gateway/src/jaeger_gateway/tool_workspace.py');
  assert.equal(tools[1].description, 'List commands');
});

test('R1 execution mode options exclude read_only and prefer server modes', () => {
  assert.deepEqual([...AUTONOMY_MODES], [
    'ask_on_write',
    'auto_accept_edits',
    'workspace_sandbox',
    'full_access',
  ]);
  const fromServer = resolveExecutionModeOptions([
    { id: 'read_only', label: 'Legacy', description: 'Should be filtered' },
    { id: 'ask_on_write', label: 'Server Ask', description: 'From server' },
    { id: 'full_access', label: 'Server Full', description: 'Full', disabled: true },
  ]);
  assert.deepEqual(fromServer.map((m) => m.id), ['ask_on_write', 'full_access']);
  assert.equal(fromServer[0]?.label, 'Server Ask');
  assert.equal(fromServer[1]?.disabled, true);
  const fallback = resolveExecutionModeOptions(undefined);
  assert.deepEqual(fallback.map((m) => m.id), [...AUTONOMY_MODES]);
});

test('R2 visiblePlanActions gates Pause to active and Cancel to active/paused', () => {
  assert.deepEqual(visiblePlanActions('suggested'), {
    canRun: true, canDismiss: true, canResume: false, canPause: false, canCancel: false,
  });
  assert.deepEqual(visiblePlanActions('active'), {
    canRun: false, canDismiss: false, canResume: false, canPause: true, canCancel: true,
  });
  assert.deepEqual(visiblePlanActions('paused'), {
    canRun: false, canDismiss: false, canResume: true, canPause: false, canCancel: true,
  });
  assert.deepEqual(visiblePlanActions('completed'), {
    canRun: false, canDismiss: false, canResume: false, canPause: false, canCancel: false,
  });
  assert.deepEqual(visiblePlanActions('cancelled'), {
    canRun: false, canDismiss: false, canResume: false, canPause: false, canCancel: false,
  });
});
