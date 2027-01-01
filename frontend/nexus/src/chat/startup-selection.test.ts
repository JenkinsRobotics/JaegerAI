import test from 'node:test';
import assert from 'node:assert/strict';
import { ChatController } from './controller.ts';
import type { Gateway, SessionSummary } from '../gateway/index.ts';

function fakeSession(overrides: Partial<SessionSummary> & { sessionId: string }): SessionSummary {
  return {
    title: 'Chat',
    updatedAt: 1000,
    isGroup: false,
    isDispatch: false,
    archived: false,
    ...overrides,
  };
}

function makeGateway(sessions: SessionSummary[], startView?: 'new' | 'last'): Gateway {
  return {
    connect: async () => undefined,
    disconnect: () => undefined,
    onEvent: () => () => undefined,
    health: async () => ({ ok: true, version: '0.0.9', model: 'codex:gpt-6.3-astra', workspaceCwd: '/tmp/ws' }),
    listSessions: async () => sessions,
    createSession: async (title?: string) => fakeSession({ sessionId: 'sess_new_1', title: title || 'New Session', updatedAt: 9999 }),
    deleteSession: async () => undefined,
    openSession: async () => [],
    send: async () => undefined,
    stop: async () => undefined,
    respond: async () => undefined,
    listModels: async () => [],
    getRouting: async () => null,
    getSettingsSection: async () => (startView ? { start_view: startView } : {}),
  } as unknown as Gateway;
}

test('startup does not jump into a random specialist chat when dispatch home is absent', async () => {
  const gw = makeGateway([
    fakeSession({ sessionId: 'sess_alpha_99', title: 'Alpha Ops', agentId: 'alpha', updatedAt: 5000 }),
    fakeSession({ sessionId: 'sess_primary_1', title: 'Main Work', updatedAt: 2000 }),
  ]);
  const ctrl = new ChatController(gw, { healthIntervalMs: 0 });
  await ctrl.start();
  assert.equal(ctrl.getState().sessionId, 'sess_primary_1');
  await ctrl.dispose();
});

test('startup honors start_view=new and allows sending immediately on blank New Chat', async () => {
  let sentTo = '';
  const gw = makeGateway(
    [fakeSession({ sessionId: 'sess_old', title: 'Old Chat', updatedAt: 5000, isDispatch: true })],
    'new',
  );
  gw.send = async (sid: string) => { sentTo = sid; return 'req_1'; };
  const ctrl = new ChatController(gw, { healthIntervalMs: 0 });
  await ctrl.start();
  assert.equal(ctrl.getState().sessionId, null);
  assert.equal(ctrl.getState().sessionsLoaded, true);

  const ok = await ctrl.send('Hello from fresh start');
  assert.equal(ok, true);
  assert.equal(sentTo, 'sess_new_1');
  await ctrl.dispose();
});

test('reload resumes only a visible chat and respects explicit blank requests', async () => {
  for (const [id, blank, expected] of [
    ['other', false, 'other'], ['deleted', false, null], ['hidden', false, null], ['other', true, null],
  ] as const) {
    const gw = makeGateway([fakeSession({sessionId:'other',isGroup:true}), fakeSession({sessionId:'hidden',archived:true})], 'new');
    const ctrl = new ChatController(gw, {resumeSessionId:id, startBlank:blank, healthIntervalMs:0});
    await ctrl.start();
    assert.equal(ctrl.getState().sessionId,expected);
    await ctrl.dispose();
  }
});

test('a connection event during startup cannot replace the initial session list before restoration', async () => {
  const gw = makeGateway([], 'new');
  let emit!: Parameters<Gateway['onEvent']>[0];
  gw.onEvent = fn => { emit = fn; return () => {}; };
  const pending: Array<(sessions: SessionSummary[]) => void> = [];
  gw.listSessions = () => new Promise(resolve => pending.push(resolve));
  const ctrl = new ChatController(gw, {resumeSessionId:'saved', healthIntervalMs:0});
  const starting = ctrl.start();
  emit({type:'connection',state:'open'});
  pending[0]([fakeSession({sessionId:'saved'})]);
  await starting;
  assert.equal(ctrl.getState().sessionId, 'saved');
  await ctrl.dispose();
});
