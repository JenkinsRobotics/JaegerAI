import test from 'node:test';
import assert from 'node:assert/strict';
import { fetchModuleStatus } from './moduleStatus.ts';
import { listProjects, getProjectPlans, createProjectPlan, actOnProjectPlan } from './projectsPlans.ts';
import { getAgentMemory, addAgentMemoryNote, deleteAgentMemoryNote } from './agentMemory.ts';
import { listToolsCatalog, listSkillsCatalog, getExecutionMode, setExecutionMode } from './agentConfig.ts';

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
      summary: { healthy: 1, degraded: 0, failing: 0, stale: 0, unknown: 0 },
      modules: [{ module: 'jaeger-status', maturity: 'unit_tested', health: 'healthy', category: 'core_plumbing', evidence_ids: [], reasons: ['green'], degraded_by: [], last_evidence_at: null, computed_at: 1 }],
    }),
  });
  assert.equal(enabled.enabled, true);
  assert.equal(enabled.modules[0].module, 'jaeger-status');
  assert.equal(enabled.summary.healthy, 1);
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
  const tools = await listToolsCatalog(mockFetch({ ok: true, catalog: [{ name: 'module_status', read_only: true }] }));
  assert.equal(tools[0].name, 'module_status');
  const skills = await listSkillsCatalog(mockFetch({ ok: true, skills: [{ id: 's1', name: 'Canvas' }] }));
  assert.equal(skills[0].id, 's1');
  const mode = await getExecutionMode(mockFetch({ ok: true, mode: 'edits' }));
  assert.equal(mode.mode, 'edits');
  const updated = await setExecutionMode('auto', mockFetch({ ok: true, mode: 'auto' }));
  assert.equal(updated.mode, 'auto');
});
