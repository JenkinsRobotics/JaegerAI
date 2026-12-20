import test from 'node:test';
import assert from 'node:assert/strict';
import {
  DEFAULT_CONTEXT_WINDOW,
  estimateContextUsage,
  formatTokenCount,
  rewindableMessages,
  summarizeCompressResult,
  summarizeRewindResult,
} from './context-helpers.ts';
import type { ChatRow, ReplyDraft } from './state.ts';

test('formatTokenCount formats small, thousand, ten-thousand, and million counts cleanly', () => {
  assert.equal(formatTokenCount(0), '0');
  assert.equal(formatTokenCount(850), '850');
  assert.equal(formatTokenCount(1460), '1.5k');
  assert.equal(formatTokenCount(32_400), '32k');
  assert.equal(formatTokenCount(1_250_000), '1.3M');
});

test('estimateContextUsage computes token counts, percent, and ok/warn/high thresholds', () => {
  const empty = estimateContextUsage([], null, 100_000);
  assert.equal(empty.usedTokens, 0);
  assert.equal(empty.windowTokens, 100_000);
  assert.equal(empty.knownWindow, true);
  assert.equal(empty.percent, 0);
  assert.equal(empty.level, 'ok');
  assert.equal(empty.label, 'Ctx 0%');

  const bigText = 'a'.repeat(400 * 70); // ~7,000 tokens
  const warnRows: ChatRow[] = [{ kind: 'message', id: '1', role: 'user', content: bigText, createdAt: 1000 }];
  const warn = estimateContextUsage(warnRows, null, 10_000);
  assert.equal(warn.level, 'warn');
  assert.ok(warn.percent >= 65 && warn.percent < 85);

  const pending: ReplyDraft = {
    requestId: 'r1',
    kind: 'chat',
    answer: 'b'.repeat(400 * 25),
    reasoning: '',
    tools: [{ callId: 'c1', tool: 'read', status: 'complete', output: 'ok' }],
  };
  const high = estimateContextUsage(warnRows, pending, 10_000);
  assert.equal(high.level, 'high');
  assert.ok(high.percent >= 85);

  const fallback = estimateContextUsage(warnRows, null);
  assert.equal(fallback.knownWindow, false);
  assert.equal(fallback.windowTokens, DEFAULT_CONTEXT_WINDOW);
  assert.match(fallback.detail, /default/);
});

test('rewindableMessages keeps only server-persisted numeric message rows with normalized previews', () => {
  const rows: ChatRow[] = [
    { kind: 'message', id: '10', role: 'user', content: 'Hello\n   world', createdAt: 1000 },
    { kind: 'message', id: 'local-1', role: 'user', content: 'Unsent local row', createdAt: 1001 },
    { kind: 'reply', id: 'reply:r1', requestId: 'r1', answer: 'Streaming', reasoning: '', tools: [], status: 'complete' },
    { kind: 'message', id: '11', role: 'assistant', content: 'x'.repeat(120), createdAt: 1002 },
    { kind: 'failed', id: 'fail-1', message: 'Network error' },
  ];
  const turns = rewindableMessages(rows);
  assert.equal(turns.length, 2);
  assert.equal(turns[0].messageId, 10);
  assert.equal(turns[0].role, 'user');
  assert.equal(turns[0].preview, 'Hello world');
  assert.equal(turns[1].messageId, 11);
  assert.equal(turns[1].role, 'assistant');
  assert.equal(turns[1].preview.length, 96);
  assert.ok(turns[1].preview.endsWith('…'));
});

test('summarizeCompressResult and summarizeRewindResult produce clear user-facing summaries', () => {
  assert.equal(
    summarizeCompressResult({
      ok: true,
      sessionId: 's1',
      compacted: true,
      beforeMessages: 12,
      beforeTokensEst: 4800,
      afterTokensEst: 620,
      summary: 'short',
    }),
    'Compacted 12 messages (~4.8k → ~620 tokens).',
  );
  assert.equal(
    summarizeCompressResult({
      ok: true,
      sessionId: 's1',
      compacted: false,
      beforeMessages: 2,
      beforeTokensEst: 100,
      afterTokensEst: 100,
      summary: '',
    }),
    'Nothing to compact (2 messages).',
  );
  assert.equal(
    summarizeRewindResult({
      ok: true,
      sessionId: 's1',
      workspace: '/tmp/ws',
      restoredTo: 'cp_001',
      undoCheckpointId: 'cp_undo',
      trimmedMessages: 3,
    }),
    'Restored checkpoint cp_001 · Trimmed 3 messages.',
  );
  assert.equal(
    summarizeRewindResult({
      ok: false,
      sessionId: 's1',
      workspace: '',
      restoredTo: null,
      undoCheckpointId: null,
      trimmedMessages: 0,
      error: 'No shadow checkpoints exist.',
    }),
    'No shadow checkpoints exist.',
  );
});
