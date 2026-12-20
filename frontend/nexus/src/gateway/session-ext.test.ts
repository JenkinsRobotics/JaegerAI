import test from 'node:test';
import assert from 'node:assert/strict';
import { RestClient } from './rest.ts';

function fakeFetch(handler: (url: string, init?: RequestInit) => { status?: number; body: unknown }): typeof fetch {
  return (async (input: string | URL | Request, init?: RequestInit) => {
    const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
    const res = handler(url, init);
    const status = res.status ?? 200;
    return new Response(JSON.stringify(res.body), {
      status,
      headers: { 'Content-Type': 'application/json' },
    });
  }) as typeof fetch;
}

test('RestClient.getSessionDiff parses checkpoints and changed files', async () => {
  let seenUrl = '';
  let seenMethod = '';
  const client = new RestClient({
    baseUrl: 'http://127.0.0.1:33418',
    fetchImpl: fakeFetch((url, init) => {
      seenUrl = url;
      seenMethod = init?.method ?? 'GET';
      return {
        body: {
          ok: true,
          session_id: 'sess_1',
          workspace: '/tmp/ws',
          changed_files: ['a.ts', 'b.ts'],
          unified_diff: 'diff --git a/a.ts b/a.ts',
          shadow_diff: '',
          checkpoints: [
            { checkpoint_id: 'cp_1', workspace: '/tmp/ws', label: 'before edit', timestamp: 1734700000 },
            { checkpoint_id: '' },
          ],
        },
      };
    }),
  });

  const info = await client.getSessionDiff('sess_1', 'cp_1');
  assert.equal(seenMethod, 'GET');
  assert.equal(seenUrl, 'http://127.0.0.1:33418/v1/sessions/sess_1/diff?checkpoint_id=cp_1');
  assert.deepEqual(info.changedFiles, ['a.ts', 'b.ts']);
  assert.equal(info.checkpoints.length, 1);
  assert.equal(info.checkpoints[0].checkpointId, 'cp_1');
  assert.equal(info.checkpoints[0].label, 'before edit');
});

test('RestClient.rewindSession posts checkpoint_id and message_id and parses response', async () => {
  let seenBody: unknown = null;
  let seenUrl = '';
  const client = new RestClient({
    baseUrl: 'http://127.0.0.1:33418',
    fetchImpl: fakeFetch((url, init) => {
      seenUrl = url;
      seenBody = init?.body ? JSON.parse(String(init.body)) : null;
      return {
        body: {
          ok: true,
          session_id: 'sess_1',
          workspace: '/tmp/ws',
          restored_to: 'cp_1',
          undo_checkpoint_id: 'cp_undo',
          trimmed_messages: 4,
        },
      };
    }),
  });

  const res = await client.rewindSession('sess_1', { checkpointId: 'cp_1', messageId: 42 });
  assert.equal(seenUrl, 'http://127.0.0.1:33418/v1/sessions/sess_1/rewind');
  assert.deepEqual(seenBody, { checkpoint_id: 'cp_1', message_id: 42 });
  assert.equal(res.ok, true);
  assert.equal(res.restoredTo, 'cp_1');
  assert.equal(res.undoCheckpointId, 'cp_undo');
  assert.equal(res.trimmedMessages, 4);
});

test('RestClient.compressSession posts to /compress and parses compaction metrics', async () => {
  let seenUrl = '';
  const client = new RestClient({
    baseUrl: 'http://127.0.0.1:33418',
    fetchImpl: fakeFetch((url) => {
      seenUrl = url;
      return {
        body: {
          ok: true,
          session_id: 'sess_1',
          compacted: true,
          before_messages: 16,
          before_tokens_est: 9200,
          after_tokens_est: 1100,
          summary: 'Summary text',
        },
      };
    }),
  });

  const res = await client.compressSession('sess_1');
  assert.equal(seenUrl, 'http://127.0.0.1:33418/v1/sessions/sess_1/compress');
  assert.equal(res.ok, true);
  assert.equal(res.compacted, true);
  assert.equal(res.beforeMessages, 16);
  assert.equal(res.beforeTokensEst, 9200);
  assert.equal(res.afterTokensEst, 1100);
  assert.equal(res.summary, 'Summary text');
});
