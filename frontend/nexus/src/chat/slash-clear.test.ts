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
