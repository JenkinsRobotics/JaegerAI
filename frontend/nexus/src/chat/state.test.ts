import { test } from 'node:test';
import assert from 'node:assert/strict';
import { emptyState, reduce, retryPrompt, isStreaming, type ChatState } from './state.ts';

const open = (sessionId = 's1'): ChatState => ({ ...emptyState(), sessionId, connection: 'open' });
const replay = (start: ChatState, ...actions: Parameters<typeof reduce>[1][]): ChatState => actions.reduce(reduce, start);

test('deltas join in order, and reasoning and answer stay separate', () => {
  const s = replay(
    open(),
    { type: 'request.open', requestId: 'r1', kind: 'chat', prompt: 'Hi' },
    { type: 'message.delta', channel: 'answer', delta: 'Hello', requestId: 'r1' },
    { type: 'message.delta', channel: 'reasoning', delta: 'The user ', requestId: 'r1' },
    { type: 'message.delta', channel: 'answer', delta: ' there', requestId: 'r1' },
    { type: 'message.delta', channel: 'reasoning', delta: 'greets.', requestId: 'r1' },
  );
  assert.equal(s.pending?.answer, 'Hello there');
  assert.equal(s.pending?.reasoning, 'The user greets.');
  assert.equal(s.pending?.requestId, 'r1');
  assert.equal(s.pending?.prompt, 'Hi');
});

test('deltas that arrive before any request.open still open a reply for that request', () => {
  const s = reduce(open(), { type: 'message.delta', channel: 'answer', delta: 'Early', requestId: 'r7' });
  assert.equal(s.pending?.answer, 'Early');
  assert.equal(s.pending?.requestId, 'r7');
});

test('a tool start and complete pair up into one card', () => {
  const s = replay(
    open(),
    { type: 'request.open', requestId: 'r1', kind: 'chat' },
    { type: 'tool.start', callId: 'c1', tool: 'shell', args: { cmd: 'ls' } },
    { type: 'tool.start', callId: 'c2', tool: 'read', args: { path: 'a.txt' } },
    { type: 'tool.complete', callId: 'c1', tool: 'shell', output: 'a.txt' },
  );
  assert.equal(s.pending?.tools.length, 2);
  assert.deepEqual(s.pending?.tools[0], { callId: 'c1', tool: 'shell', args: { cmd: 'ls' }, status: 'complete', output: 'a.txt', error: undefined });
  assert.equal(s.pending?.tools[1].status, 'running');
  const failed = reduce(s, { type: 'tool.complete', callId: 'c2', tool: 'read', error: 'No such file' });
  assert.equal(failed.pending?.tools.length, 2);
  assert.equal(failed.pending?.tools[1].status, 'error');
  assert.equal(failed.pending?.tools[1].error, 'No such file');
  assert.deepEqual(failed.pending?.tools[1].args, { path: 'a.txt' }); // the arguments survive the pairing
});

test('a tool complete without a start still gets a card', () => {
  const s = reduce(open(), { type: 'tool.complete', callId: 'c9', tool: 'shell', output: 'ok' });
  assert.equal(s.pending?.tools.length, 1);
  assert.equal(s.pending?.tools[0].status, 'complete');
  assert.equal(s.pending?.tools[0].output, 'ok');
});

test('a new request clears the in-progress reply', () => {
  const s = replay(
    open(),
    { type: 'request.open', requestId: 'r1', kind: 'chat', prompt: 'one' },
    { type: 'message.delta', channel: 'answer', delta: 'Partial answer', requestId: 'r1' },
    { type: 'request.open', requestId: 'r2', kind: 'chat', prompt: 'two' },
  );
  assert.equal(s.pending?.requestId, 'r2');
  assert.equal(s.pending?.answer, '');
  assert.equal(s.pending?.reasoning, '');
  assert.deepEqual(s.pending?.tools, []);
  assert.equal(s.pending?.prompt, 'two');
  // the earlier partial reply is closed off in the transcript rather than lost
  assert.equal(s.rows.length, 1);
  assert.equal(s.rows[0].kind, 'reply');
  assert.equal(s.rows[0].kind === 'reply' && s.rows[0].answer, 'Partial answer');
});

test('completion moves the reply into the transcript and ends streaming', () => {
  const s = replay(
    open(),
    { type: 'sent', id: 'u1', text: 'Hi' },
    { type: 'request.open', requestId: 'r1', kind: 'chat' },
    { type: 'message.delta', channel: 'reasoning', delta: 'think', requestId: 'r1' },
    { type: 'message.delta', channel: 'answer', delta: 'Hel', requestId: 'r1' },
    { type: 'message.delta', channel: 'answer', delta: 'lo', requestId: 'r1' },
    { type: 'message.complete', requestId: 'r1', content: 'Hello' },
  );
  assert.equal(s.pending, null);
  assert.equal(isStreaming(s), false);
  assert.equal(s.rows.length, 2);
  const reply = s.rows[1];
  assert.equal(reply.kind, 'reply');
  assert.equal(reply.kind === 'reply' && reply.status, 'complete');
  assert.equal(reply.kind === 'reply' && reply.answer, 'Hello');
  assert.equal(reply.kind === 'reply' && reply.reasoning, 'think');
  assert.equal(reply.kind === 'reply' && reply.prompt, 'Hi');
  // the final content wins over the streamed text when they differ
  const fixed = replay(open(), { type: 'request.open', requestId: 'r1', kind: 'chat' }, { type: 'message.delta', channel: 'answer', delta: 'draf', requestId: 'r1' }, { type: 'message.complete', requestId: 'r1', content: 'final' });
  assert.equal(fixed.rows[0].kind === 'reply' && fixed.rows[0].answer, 'final');
});

test('an error sets a retryable failed row', () => {
  const s = replay(
    open(),
    { type: 'sent', id: 'u1', text: 'Hi' },
    { type: 'request.open', requestId: 'r1', kind: 'chat', prompt: 'Hi' },
    { type: 'message.delta', channel: 'answer', delta: 'Half a', requestId: 'r1' },
    { type: 'error', message: 'model unavailable', requestId: 'r1' },
  );
  assert.equal(s.pending, null);
  const row = s.rows[1];
  assert.equal(row.kind, 'reply');
  assert.equal(row.kind === 'reply' && row.status, 'failed');
  assert.equal(row.kind === 'reply' && row.error, 'model unavailable');
  assert.equal(retryPrompt(s, row.id), 'Hi');
  // an error with no request while nothing is streaming becomes a failed row on its own
  const t = reduce(open(), { type: 'error', message: 'gateway restarting' });
  assert.equal(t.rows[0].kind, 'failed');
  assert.equal(t.rows[0].kind === 'failed' && t.rows[0].message, 'gateway restarting');
  // a send that never reached the gateway fails its user row and retries the same text
  const sent = reduce(open(), { type: 'sent', id: 'u9', text: 'Later' });
  // an error for a request with no reply row marks the message just sent as failed and retryable
  const refused = reduce(sent, { type: 'error', message: 'refused', requestId: 'rq' });
  assert.equal(refused.rows[0].kind, 'failed');
  assert.equal(retryPrompt(refused, 'u9'), 'Later');
  const dropped = reduce(sent, { type: 'send.failed', id: 'u9', message: 'socket closed' });
  assert.equal(dropped.rows[0].kind, 'failed');
  assert.equal(retryPrompt(dropped, 'u9'), 'Later');
});

test('history replaces the state', () => {
  const before = replay(
    open(),
    { type: 'sent', id: 'u1', text: 'Hi' },
    { type: 'request.open', requestId: 'r1', kind: 'chat' },
    { type: 'message.delta', channel: 'answer', delta: 'streaming', requestId: 'r1' },
  );
  const s = reduce(before, {
    type: 'history',
    messages: [
      { id: 'b', role: 'assistant', content: 'Second', createdAt: 20, thinking: 'why' },
      { id: 'a', role: 'user', content: 'First', createdAt: 10 },
    ],
  });
  assert.equal(s.pending, null);
  assert.equal(s.rows.length, 2);
  assert.deepEqual(s.rows.map((r) => r.kind === 'message' && r.content), ['First', 'Second']);
  assert.equal(s.rows[1].kind === 'message' && s.rows[1].thinking, 'why');
  assert.equal(s.rows[0].kind === 'message' && s.rows[0].role, 'user');
});

test('events for another session are dropped', () => {
  const s = replay(
    open('s1'),
    { type: 'sent', sessionId: 's1', id: 'u1', text: 'Hi' },
    { type: 'request.open', sessionId: 's2', requestId: 'r1', kind: 'chat' },
    { type: 'message.delta', sessionId: 's2', channel: 'answer', delta: 'other', requestId: 'r1' },
    { type: 'tool.start', sessionId: 's2', callId: 'c1', tool: 'shell' },
    { type: 'error', sessionId: 's2', message: 'elsewhere' },
    { type: 'history', sessionId: 's2', messages: [] },
  );
  assert.equal(s.rows.length, 1);
  assert.equal(s.pending, null);
  // untagged events belong to the open session and are accepted
  const t = reduce(s, { type: 'request.open', requestId: 'r1', kind: 'chat' });
  assert.equal(t.pending?.requestId, 'r1');
});

test('an open approval or clarification waits for an answer without touching the streaming reply', () => {
  const streaming = replay(open(), { type: 'request.open', requestId: 'r1', kind: 'chat' }, { type: 'message.delta', channel: 'answer', delta: 'Working', requestId: 'r1' });
  const asked = reduce(streaming, { type: 'request.open', requestId: 'p1', kind: 'approval', prompt: 'rm -rf build' });
  assert.deepEqual(asked.openRequest, { requestId: 'p1', kind: 'approval', prompt: 'rm -rf build' });
  assert.equal(asked.pending?.answer, 'Working');
  const answered = reduce(asked, { type: 'request.answered', requestId: 'other' });
  assert.equal(answered.openRequest?.requestId, 'p1');
  const done = reduce(answered, { type: 'request.answered', requestId: 'p1' });
  assert.equal(done.openRequest, null);
  assert.equal(done.pending?.answer, 'Working');
  // switching sessions and a fresh history both clear it
  assert.equal(reduce(asked, { type: 'session.selected', sessionId: 's1' }).openRequest, null);
});

test('connection state, turn state and stop are recorded', () => {
  const s = replay(open(), { type: 'connection', state: 'closed' });
  assert.equal(s.connection, 'closed');
  const t = replay(s, { type: 'request.open', requestId: 'r1', kind: 'chat' }, { type: 'turn.state', state: 'thinking' }, { type: 'message.delta', channel: 'answer', delta: 'x', requestId: 'r1' }, { type: 'stopped' });
  assert.equal(t.turnState, 'thinking');
  assert.equal(t.pending, null);
  assert.equal(t.rows[0].kind === 'reply' && t.rows[0].status, 'stopped');
});

test('a completed reply clears the running label left by an earlier turn.state', () => {
  const s = replay(open(), { type: 'turn.state', state: 'running' }, { type: 'message.complete', requestId: 'open-1', content: 'OK' });
  assert.equal(s.turnState, null);
});

test('tool-first turn without message.delta completes cleanly and keeps tool cards', () => {
  const s = replay(
    open(),
    { type: 'sent', id: 'u1', text: 'Check files' },
    { type: 'tool.start', callId: 'c1', tool: 'shell', args: { cmd: 'ls' } },
    { type: 'tool.complete', callId: 'c1', tool: 'shell', output: 'README.md' },
    { type: 'message.complete', requestId: 'r_tool_only', content: 'Found README.md' },
  );
  assert.equal(s.pending, null);
  assert.equal(isStreaming(s), false);
  assert.equal(s.rows.length, 2);
  const reply = s.rows[1];
  assert.equal(reply.kind, 'reply');
  if (reply.kind === 'reply') {
    assert.equal(reply.requestId, 'r_tool_only');
    assert.equal(reply.answer, 'Found README.md');
    assert.equal(reply.tools.length, 1);
    assert.equal(reply.tools[0].callId, 'c1');
    assert.equal(reply.tools[0].status, 'complete');
  }
});

test('running and recovering turnState count as streaming and clear on stop', () => {
  const running = reduce(open(), { type: 'turn.state', state: 'running' });
  assert.equal(isStreaming(running), true);
  const stopped = reduce(running, { type: 'stopped' });
  assert.equal(stopped.turnState, null);
  assert.equal(isStreaming(stopped), false);
});

test('history preserves tool cards on MessageRow for reload parity', () => {
  const s = reduce(open(), {
    type: 'history',
    messages: [
      {
        id: 'm1',
        role: 'assistant',
        content: 'Checked.',
        createdAt: 100,
        tools: [{ callId: 'tc_1', tool: 'read_file', status: 'complete', output: 'ok' }],
      },
    ],
  });
  assert.equal(s.rows.length, 1);
  assert.equal(s.rows[0].kind, 'message');
  if (s.rows[0].kind === 'message') {
    assert.equal(s.rows[0].tools?.length, 1);
    assert.equal(s.rows[0].tools?.[0].tool, 'read_file');
  }
});

test('Composer queue re-arms queuedAfterRowId when setting __pending__ for item 2+', async () => {
  const fs = await import('node:fs');
  const src = fs.readFileSync(new URL('./Composer.tsx', import.meta.url), 'utf8');
  assert.match(
    src,
    /else if \(streaming && !paused && !awaiting\.current\) \{\s*awaiting\.current = '__pending__';\s*queuedAfterRowId\.current = last\?\.id \?\? null;\s*\}/,
  );
});

test('a late denied tool after Stop updates one card and does not reopen the stopped turn', () => {
  const s = replay(open(),
    { type:'tool.start', requestId:'r', callId:'a', tool:'write_file', args:{path:'demo'} },
    { type:'request.open', requestId:'p', kind:'approval' },
    { type:'stopped', sessionId:'s1' },
    { type:'tool.complete', requestId:'r', callId:'a', tool:'write_file', error:'denied' },
    { type:'message.complete', requestId:'r', content:'Aborted: Stopped by owner' });
  assert.equal(s.rows.length, 1);
  assert.equal(s.pending, null);
  assert.equal(s.openRequest, null);
  const row = s.rows[0];
  assert.ok(row.kind === 'reply');
  assert.equal(row.status, 'stopped');
  assert.equal(row.tools.length, 1);
  assert.equal(row.tools[0].status, 'error');
  assert.equal(row.tools[0].error, 'denied');
  assert.deepEqual(row.tools[0].args, {path:'demo'});
});

test('split browser requests stay in their session and stale decisions cannot consume newer URLs', () => {
  const event = { type: 'browser.open', sessionId: 's1', actionId: 'one', requestId: 'r', url: 'https://example.org/' } as const;
  assert.equal(reduce(open('s2'), event).browserRequest, undefined);
  const current = replay(open(), event, { ...event, url: 'https://example.com/', actionId: 'two' });
  assert.equal(current.browserRequest?.url, 'https://example.com/');
  const handled = { type: 'browser.handled', sessionId: 's1', actionId: 'two' } as const;
  assert.equal(reduce(current, { ...handled, sessionId: 's2' }), current);
  assert.equal(reduce(current, { ...handled, actionId: 'one' }), current);
  assert.equal(reduce(current, handled).browserRequest, undefined);
  assert.equal(reduce(current, { type: 'session.selected', sessionId: 's2' }).browserRequest, undefined);
});

test('a monthly limit cannot resend through the reply, draft, or user fallback', () => {
  const sent = reduce(open(), { type: 'sent', id: 'u', text: 'Hello', sessionId: 's1' });
  const draft = reduce(sent, { type: 'request.open', requestId: 'q', kind: 'chat', prompt: 'Hello' });
  const complete = reduce(draft, { type: 'message.complete', requestId: 'q', content: 'Allowance exhausted' });
  for (const before of [sent, draft, complete]) {
    for (const retryable of [false, true]) {
      const after = reduce(before, { type: 'error', requestId: 'q', message: 'Allowance exhausted', retryable });
      const row = after.rows.at(-1)!;
      assert.ok(row.kind === 'reply' || row.kind === 'failed');
      assert.equal(row.retryable, retryable);
      assert.equal(retryPrompt(after, row.id), retryable ? 'Hello' : undefined);
    }
  }
});
