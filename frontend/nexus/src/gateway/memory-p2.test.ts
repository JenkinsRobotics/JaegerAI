import test from 'node:test';
import assert from 'node:assert/strict';
import { RestClient, toMemoryExplanation, toMemoryRecord, toProjectMemoryScope } from './rest.ts';

test('toMemoryRecord and toMemoryExplanation normalize P2-6 memory transparency payloads', () => {
  const rec = toMemoryRecord({
    id: 'fact:user:editor',
    kind: 'user',
    key: 'editor',
    text: 'Prefers VS Code over Cursor',
    scope: 'project',
    project_id: 'jaeger-ai',
    source_session_id: 'sess_1',
    source_turn_id: 'turn_9',
    created_at: 1700000000,
    updated_at: 1700000123,
    reason: 'User stated preference directly',
    category: 'tooling',
    tags: ['ide', 'prefs'],
  });
  assert.ok(rec);
  assert.equal(rec.id, 'fact:user:editor');
  assert.equal(rec.kind, 'user');
  assert.equal(rec.scope, 'project');
  assert.equal(rec.project_id, 'jaeger-ai');
  assert.deepEqual(rec.tags, ['ide', 'prefs']);

  const exp = toMemoryExplanation({
    record: rec,
    reason: 'Explicitly told by user',
    source_session_id: 'sess_1',
    source_turn_id: 'turn_9',
    source_excerpt: 'Use VS Code for code command',
    origin_store: 'sqlite_state_memory',
    recall_count: 4,
    parent_ids: ['learning:l_1'],
  });
  assert.ok(exp);
  assert.equal(exp.origin_store, 'sqlite_state_memory');
  assert.equal(exp.recall_count, 4);
  assert.deepEqual(exp.parent_ids, ['learning:l_1']);

  const scope = toProjectMemoryScope({ project_id: 'jaeger-ai', mode: 'project_only', updated_at: 1700000500 });
  assert.equal(scope.mode, 'project_only');
  assert.equal(scope.updated_at, 1700000500);
});

test('RestClient P2-6 memory transparency endpoints hit expected routes and encode record IDs', async () => {
  const calls: Array<{ method: string; url: string; body: string }> = [];
  const sampleRecord = {
    id: 'wiki:notes/arch.md',
    kind: 'wiki',
    key: 'notes/arch.md',
    text: 'Gateway runs on loopback',
    scope: 'global',
    project_id: null,
    source_session_id: null,
    source_turn_id: null,
    created_at: 100,
    updated_at: 200,
    reason: 'Wiki note',
    category: null,
    tags: [],
  };

  const fakeFetch: typeof fetch = async (input, init) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    const method = (init?.method ?? 'GET').toUpperCase();
    const body = typeof init?.body === 'string' ? init.body : '';
    calls.push({ method, url, body });

    let payload: unknown = { ok: true };
    if (method === 'GET' && url.includes('/v1/memory/records?')) {
      payload = { ok: true, records: [sampleRecord], count: 1 };
    } else if (method === 'GET' && url.endsWith('/why')) {
      payload = {
        ok: true,
        explanation: {
          record: sampleRecord,
          reason: 'Saved in local wiki',
          source_session_id: null,
          source_turn_id: null,
          source_excerpt: null,
          origin_store: 'wiki',
          recall_count: 2,
          parent_ids: [],
        },
      };
    } else if (method === 'GET' && url.includes('/v1/memory/records/')) {
      payload = { ok: true, record: sampleRecord };
    } else if (method === 'PATCH') {
      payload = { ok: true, record: { ...sampleRecord, text: 'Updated text', scope: 'project', project_id: 'p1' } };
    } else if (method === 'DELETE') {
      payload = { ok: true, removed: ['wiki:notes/arch.md'], count: 1, cascade: false };
    } else if (method === 'POST' && url.endsWith('/v1/memory/citations')) {
      payload = { ok: true, records: ['wiki:notes/arch.md'], turn_id: 't1', session_id: 's1' };
    } else if (url.includes('/memory-scope')) {
      payload = { ok: true, project_id: 'p1', mode: method === 'PUT' ? 'off' : 'default', updated_at: 300 };
    }

    return new Response(JSON.stringify(payload), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  };

  const client = new RestClient({ baseUrl: 'http://127.0.0.1:33418', fetchImpl: fakeFetch });

  const listed = await client.listMemoryRecords({ kind: 'wiki', scope: 'global', q: 'loopback', respect_project_mode: true, limit: 25 });
  assert.equal(listed.count, 1);
  assert.equal(listed.records[0]?.id, 'wiki:notes/arch.md');

  const fetched = await client.getMemoryRecord('wiki:notes/arch.md');
  assert.equal(fetched?.id, 'wiki:notes/arch.md');

  const explained = await client.explainMemoryRecord('wiki:notes/arch.md');
  assert.equal(explained.origin_store, 'wiki');
  assert.equal(explained.recall_count, 2);

  const updated = await client.updateMemoryRecord('wiki:notes/arch.md', { text: 'Updated text', scope: 'project', project_id: 'p1' });
  assert.equal(updated.text, 'Updated text');
  assert.equal(updated.scope, 'project');

  const forgotten = await client.forgetMemoryRecord('wiki:notes/arch.md', { cascade: false, session_id: 's1' });
  assert.deepEqual(forgotten.removed, ['wiki:notes/arch.md']);
  assert.equal(forgotten.cascade, false);

  const cited = await client.recordMemoryCitations({ records: ['wiki:notes/arch.md'], turn_id: 't1', session_id: 's1' });
  assert.deepEqual(cited.records, ['wiki:notes/arch.md']);
  assert.equal(cited.turn_id, 't1');

  const scopeBefore = await client.getProjectMemoryScope('p1');
  assert.equal(scopeBefore.mode, 'default');

  const scopeAfter = await client.setProjectMemoryScope('p1', 'off');
  assert.equal(scopeAfter.mode, 'off');

  assert.equal(calls.length, 8);
  assert.ok(calls[0]?.url.includes('/v1/memory/records?'));
  assert.ok(calls[0]?.url.includes('kind=wiki'));
  assert.ok(calls[0]?.url.includes('respect_project_mode=true'));
  assert.ok(calls[1]?.url.endsWith('/v1/memory/records/wiki%3Anotes%2Farch.md'));
  assert.ok(calls[2]?.url.endsWith('/v1/memory/records/wiki%3Anotes%2Farch.md/why'));
  assert.equal(calls[3]?.method, 'PATCH');
  assert.equal(calls[4]?.method, 'DELETE');
  assert.ok(calls[4]?.url.includes('cascade=false'));
  assert.equal(calls[5]?.method, 'POST');
  assert.equal(calls[6]?.method, 'GET');
  assert.ok(calls[6]?.url.endsWith('/v1/projects/p1/memory-scope'));
  assert.equal(calls[7]?.method, 'PUT');
});
