import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { emptyState, reduce, type ChatState } from './state.ts';
import { extractToolFiles, formatToolArgs, formatToolDuration, hasDisplayArgs } from './tool-card-model.ts';

const open = (sessionId = 's1'): ChatState => ({ ...emptyState(), sessionId, connection: 'open' });
const replay = (start: ChatState, ...actions: Parameters<typeof reduce>[1][]): ChatState => actions.reduce(reduce, start);

test('BUG-014: run.steered renders a steered user message live and deduplicates across receipt, messageId, and history', () => {
  const s1 = replay(
    open('s1'),
    { type: 'sent', id: 'u1', text: 'Initial prompt' },
    { type: 'request.open', requestId: 'req_1', kind: 'chat', prompt: 'Initial prompt' },
    { type: 'run.steered', prompt: 'Focus on tests first', requestId: 'req_1', receiptId: 'rcpt_1', createdAt: 1700000001 },
  );
  const steeredRows = s1.rows.filter((r) => r.kind === 'message' && r.role === 'user' && r.metadata?.steered === true);
  assert.equal(steeredRows.length, 1);
  assert.equal(steeredRows[0].kind === 'message' ? steeredRows[0].content : '', 'Focus on tests first');
  assert.equal(steeredRows[0].id, 'steer:rcpt_1');

  // Same receipt with canonical DB messageId upgrades id without duplicating.
  const s2 = reduce(s1, {
    type: 'run.steered',
    prompt: 'Focus on tests first',
    requestId: 'req_1',
    receiptId: 'rcpt_1',
    messageId: '42',
    createdAt: 1700000001,
  });
  const steeredRows2 = s2.rows.filter((r) => r.kind === 'message' && r.role === 'user' && r.metadata?.steered === true);
  assert.equal(steeredRows2.length, 1);
  assert.equal(steeredRows2[0].id, '42');

  // Repeating the same event after history reload does not duplicate.
  const s3 = replay(
    s2,
    {
      type: 'history',
      messages: [
        { id: '41', role: 'user', content: 'Initial prompt', createdAt: 1700000000 },
        { id: '42', role: 'user', content: 'Focus on tests first', createdAt: 1700000001, metadata: { steered: true, parent_request_id: 'req_1', receipt_id: 'rcpt_1' } },
      ],
    },
    { type: 'run.steered', prompt: 'Focus on tests first', requestId: 'req_1', receiptId: 'rcpt_1', messageId: '42', createdAt: 1700000001 },
  );
  const steeredRows3 = s3.rows.filter((r) => r.kind === 'message' && r.role === 'user' && r.metadata?.steered === true);
  assert.equal(steeredRows3.length, 1);
  assert.equal(steeredRows3[0].id, '42');
});

test('BUG-016: tool.delta streams argsDelta and is cleanly replaced by tool.start and tool.complete with durationMs', () => {
  const s = replay(
    open('s1'),
    { type: 'request.open', requestId: 'req_2', kind: 'chat' },
    { type: 'tool.delta', step: 1, delta: '{"path":', requestId: 'req_2' },
    { type: 'tool.delta', step: 1, delta: '"src/app.ts"}', requestId: 'req_2' },
  );
  assert.equal(s.pending?.tools.length, 1);
  assert.equal(s.pending?.tools[0].argsDelta, '{"path":"src/app.ts"}');

  const s2 = replay(
    s,
    { type: 'tool.start', callId: 'tc_1', tool: 'read_file', args: { path: 'src/app.ts' } },
    { type: 'tool.complete', callId: 'tc_1', tool: 'read_file', output: 'export const x = 1;', durationMs: 85 },
  );
  assert.equal(s2.pending?.tools.length, 1);
  assert.deepEqual(s2.pending?.tools[0], {
    callId: 'tc_1',
    tool: 'read_file',
    status: 'complete',
    args: { path: 'src/app.ts' },
    output: 'export const x = 1;',
    error: undefined,
    durationMs: 85,
  });
});

test('BUG-017: ToolCard drawer helpers format duration, JSON args, streaming delta fallback, and file chips', () => {
  assert.equal(formatToolDuration(undefined), '');
  assert.equal(formatToolDuration(0), '0ms');
  assert.equal(formatToolDuration(42), '42ms');
  assert.equal(formatToolDuration(1450), '1.45s');
  assert.equal(formatToolDuration(12340), '12.3s');

  assert.equal(hasDisplayArgs({}), false);
  assert.equal(hasDisplayArgs({ path: 'a.ts' }), true);
  assert.equal(formatToolArgs({ path: 'a.ts', lines: 10 }), '{\n  "path": "a.ts",\n  "lines": 10\n}');
  assert.equal(formatToolArgs(undefined, '{"partial":true'), '{"partial":true');

  assert.deepEqual(
    extractToolFiles({ path: 'src/a.ts', target_file: 'src/b.ts', files: ['src/a.ts', 'src/c.ts'] }),
    ['src/a.ts', 'src/b.ts', 'src/c.ts'],
  );
});

test('BUG-013: Composer recaptures queuedAfterRowId when draining with more queued items remaining', () => {
  const src = readFileSync(new URL('./Composer.tsx', import.meta.url), 'utf8');
  assert.ok(src.includes('const hasMore = queue.length > 1;'));
  assert.ok(src.includes("awaiting.current = hasMore ? '__pending__' : null;"));
  assert.ok(src.includes('queuedAfterRowId.current = hasMore ? last.id : null;'));
});
