import test from 'node:test';
import assert from 'node:assert/strict';
import { ChatController } from './controller.ts';
import { translateEvent, type Gateway, type GatewayEvent } from '../gateway/index.ts';

test('BUG-112: translateEvent maps message.complete with cleared=true and session.cleared to empty history', () => {
  const drafts = new Map<string, { answer: string; reasoning: string }>();
  const clearedComplete = translateEvent(
    {
      event: 'message.complete',
      seq: 1,
      session_id: 'sess_1',
      payload: { request_id: 'req_clear', content: 'Cleared local view marker.', cleared: true },
    },
    drafts,
  );
  assert.deepEqual(clearedComplete, [{ type: 'history', messages: [] }]);

  const sessionCleared = translateEvent(
    {
      event: 'session.cleared',
      seq: 2,
      session_id: 'sess_1',
      payload: { cleared: true },
    },
    drafts,
  );
  assert.deepEqual(sessionCleared, [{ type: 'history', messages: [] }]);
});

test('BUG-112: ChatController.send(/clear) clears active view and suppresses marker echo', async () => {
  const listeners = new Set<(e: GatewayEvent) => void>();
  const sent: Array<{ sessionId: string; prompt: string }> = [];
  const gw: Gateway = {
    connect: async () => {},
    close: () => {},
    systemMonitor: async () => ({} as never),
    pendingApprovals: async () => 0,
    onEvent: (fn) => {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    health: async () => ({ ok: true, version: '0.0.9', model: 'm' }),
    listSessions: async () => [{ sessionId: 'sess_1', title: 'Main', updatedAt: 1, isDispatch: true }],
    openSession: async () => [
      { id: 'm1', role: 'user', content: 'hello', createdAt: 1 },
      { id: 'm2', role: 'assistant', content: 'hi there', createdAt: 2 },
    ],
    createSession: async () => ({ sessionId: 'sess_1', title: 'Main', updatedAt: 1 }),
    renameSession: async () => {},
    deleteSession: async () => {},
    listModels: async () => [],
    getRouting: async () => ({ primary: 'm', fallback: '', primaryPinned: false }),
    setRouting: async () => ({ primary: 'm', fallback: '', primaryPinned: false }),
    send: async (sessionId, prompt) => {
      sent.push({ sessionId, prompt });
      for (const fn of listeners) {
        fn({ type: 'message.delta', channel: 'answer', delta: 'Cleared local view marker.', requestId: 'r1' });
        fn({ type: 'message.complete', requestId: 'r1', content: 'Cleared local view marker.' });
      }
      return 'req_clear';
    },
    stop: async () => {},
    respond: async () => {},
  };

  const ctrl = new ChatController(gw, { initialSessionId: 'sess_1', healthIntervalMs: 0 });
  await ctrl.start();
  assert.equal(ctrl.getState().rows.length, 2);

  const ok = await ctrl.send('/clear');
  assert.equal(ok, true);
  assert.equal(sent.length, 1);
  assert.equal(sent[0].prompt, '/clear');
  assert.equal(ctrl.getState().rows.length, 0);
  assert.equal(ctrl.getState().pending, null);

  await ctrl.dispose();
});

function mockGateway(onSend: (sessionId: string, prompt: string, emit: (event: GatewayEvent) => void) => void): {
  gw: Gateway;
  sent: Array<{ sessionId: string; prompt: string }>;
} {
  const listeners = new Set<(e: GatewayEvent) => void>();
  const sent: Array<{ sessionId: string; prompt: string }> = [];
  const emit = (event: GatewayEvent) => {
    for (const fn of listeners) fn(event);
  };
  const gw: Gateway = {
    connect: async () => {},
    close: () => {},
    systemMonitor: async () => ({} as never),
    pendingApprovals: async () => 0,
    onEvent: (fn) => {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    health: async () => ({ ok: true, version: '0.0.9', model: 'm' }),
    listSessions: async () => [{ sessionId: 'sess_1', title: 'Main', updatedAt: 1, isDispatch: true }],
    openSession: async () => [
      { id: 'm1', role: 'user', content: 'hello', createdAt: 1 },
      { id: 'm2', role: 'assistant', content: 'hi there', createdAt: 2 },
    ],
    createSession: async () => ({ sessionId: 'sess_1', title: 'Main', updatedAt: 1 }),
    renameSession: async () => {},
    deleteSession: async () => {},
    listModels: async () => [],
    getRouting: async () => ({ primary: 'm', fallback: '', primaryPinned: false }),
    setRouting: async () => ({ primary: 'm', fallback: '', primaryPinned: false }),
    send: async (sessionId, prompt) => {
      sent.push({ sessionId, prompt });
      onSend(sessionId, prompt, emit);
      return 'req_' + sent.length;
    },
    stop: async () => {},
    respond: async () => {},
  };
  return { gw, sent };
}

function emitTranslated(
  emit: (event: GatewayEvent) => void,
  drafts: Map<string, { answer: string; reasoning: string }>,
  wire: { event: string; seq: number; session_id: string; payload: Record<string, unknown> },
) {
  for (const translated of translateEvent(wire, drafts)) emit(translated);
}

function transcriptText(rows: ReturnType<ChatController['getState']>['rows']): string[] {
  return rows.map((row) => {
    if (row.kind === 'message') return row.role + ':' + row.content;
    if (row.kind === 'reply') return 'assistant:' + (row.answer);
    return row.kind;
  });
}

test('D-1: translated cleared message.complete ends pending clear so the next normal turn is kept', async () => {
  const drafts = new Map<string, { answer: string; reasoning: string }>();
  const { gw } = mockGateway((_sessionId, prompt, emit) => {
    if (prompt === '/clear') {
      emitTranslated(emit, drafts, {
        event: 'message.delta',
        seq: 1,
        session_id: 'sess_1',
        payload: { request_id: 'req_clear', delta: 'Cleared local view marker.' },
      });
      emitTranslated(emit, drafts, {
        event: 'message.complete',
        seq: 2,
        session_id: 'sess_1',
        payload: { request_id: 'req_clear', content: 'Cleared local view marker.', cleared: true },
      });
      return;
    }
    emitTranslated(emit, drafts, {
      event: 'message.delta',
      seq: 3,
      session_id: 'sess_1',
      payload: { request_id: 'req_hello', delta: 'hello back' },
    });
    emitTranslated(emit, drafts, {
      event: 'message.complete',
      seq: 4,
      session_id: 'sess_1',
      payload: { request_id: 'req_hello', content: 'hello back' },
    });
  });

  const ctrl = new ChatController(gw, { initialSessionId: 'sess_1', healthIntervalMs: 0 });
  await ctrl.start();
  assert.equal(ctrl.getState().rows.length, 2);

  await ctrl.send('/clear');
  assert.equal(ctrl.getState().rows.length, 0);

  await ctrl.send('hello after clear');
  const texts = transcriptText(ctrl.getState().rows);
  assert.ok(texts.some((t) => t.includes('hello after clear')), 'follow-up user message missing: ' + JSON.stringify(texts));
  assert.ok(texts.some((t) => t.includes('hello back')), 'follow-up assistant reply missing: ' + JSON.stringify(texts));
  assert.equal(ctrl.getState().rows.length, 2);

  await ctrl.dispose();
});

test('D-1: translated session.cleared ends pending clear so the next normal turn is kept', async () => {
  const drafts = new Map<string, { answer: string; reasoning: string }>();
  const { gw } = mockGateway((_sessionId, prompt, emit) => {
    if (prompt === '/clear') {
      emitTranslated(emit, drafts, {
        event: 'session.cleared',
        seq: 1,
        session_id: 'sess_1',
        payload: { cleared: true },
      });
      return;
    }
    emitTranslated(emit, drafts, {
      event: 'message.delta',
      seq: 2,
      session_id: 'sess_1',
      payload: { request_id: 'req_hello', delta: 'still here' },
    });
    emitTranslated(emit, drafts, {
      event: 'message.complete',
      seq: 3,
      session_id: 'sess_1',
      payload: { request_id: 'req_hello', content: 'still here' },
    });
  });

  const ctrl = new ChatController(gw, { initialSessionId: 'sess_1', healthIntervalMs: 0 });
  await ctrl.start();
  await ctrl.send('/clear');
  assert.equal(ctrl.getState().rows.length, 0);
  await ctrl.send('hello after clear');
  const texts = transcriptText(ctrl.getState().rows);
  assert.ok(texts.some((t) => t.includes('hello after clear')), 'follow-up user message missing: ' + JSON.stringify(texts));
  assert.ok(texts.some((t) => t.includes('still here')), 'follow-up assistant reply missing: ' + JSON.stringify(texts));

  await ctrl.dispose();
});
