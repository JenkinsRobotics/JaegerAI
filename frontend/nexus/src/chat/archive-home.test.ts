// Primary persistent chat: archive keeps history on the server and selects the replacement.
// A failed archive must not create or open another chat.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { Gateway, HistoryMessage, SessionSummary } from '../gateway/index.ts';
import { ChatController } from './controller.ts';

const IDENTITY = {
  identity: { ai_name: 'Jaeger', owner_name: 'Owner', mission: '', personality: '', custom_instructions: '' },
  compiled_prompt: 'jaeger',
};

function harness(archive: (sessionId: string) => Promise<SessionSummary>) {
  const calls: { method: string; args: unknown[] }[] = [];
  const note = (method: string, args: unknown[] = []) => { calls.push({ method, args }); };
  const sessions: SessionSummary[] = [{
    sessionId: 'sess_home',
    title: 'Jaeger',
    updatedAt: 20,
    isHome: true,
    isDispatcher: true,
    agentId: 'jaeger',
  }, {
    sessionId: 'sess_child',
    title: 'Side chat',
    updatedAt: 10,
    agentId: 'jaeger',
  }];
  const history: Record<string, HistoryMessage[]> = {
    sess_home: [{ id: 'm1', role: 'user', content: 'preserved history', createdAt: 1 }],
    sess_child: [],
  };
  const gateway = {
    connect: async () => { note('connect'); },
    close() {},
    onEvent: () => () => {},
    openSession: async (sessionId: string) => {
      note('openSession', [sessionId]);
      return [...(history[sessionId] ?? [])];
    },
    send: async () => 'request',
    stop: async () => {},
    respond: async () => {},
    listSessions: async () => {
      note('listSessions');
      return sessions.map((session) => ({ ...session }));
    },
    createSession: async (title?: string) => {
      note('createSession', [title]);
      throw new Error('must not create a session');
    },
    renameSession: async () => {},
    deleteSession: async () => { note('deleteSession'); },
    listModels: async () => [],
    getRouting: async () => ({ primary: 'auto', fallback: 'local', primaryPinned: false }),
    setRouting: async () => ({ primary: 'auto', fallback: 'local', primaryPinned: false }),
    health: async () => ({ ok: true, version: 'test', model: 'local' }),
    systemMonitor: async () => null,
    pendingApprovals: async () => 0,
    archiveHomeSession: async (sessionId: string) => {
      note('archiveHomeSession', [sessionId]);
      return archive(sessionId);
    },
    getIdentity: async () => {
      note('getIdentity');
      return IDENTITY;
    },
    navigation: {
      status: async () => ({}),
      agents: async () => {
        note('agents');
        return [{ id: 'jaeger', name: 'Jaeger', callsign: 'Jaeger' }];
      },
      createAgent: async () => {
        note('createAgent');
        throw new Error('must not create an agent');
      },
      createGroup: async () => {
        note('createGroup');
        throw new Error('must not create a group');
      },
      chat: async () => {
        note('chat');
        throw new Error('must not open a non-persistent chat');
      },
      openPersistent: async () => {
        note('openPersistent');
        throw new Error('must not create a persistent chat');
      },
    },
  } as Gateway;
  return { gateway, calls, sessions, history, note };
}

const callsTo = (calls: { method: string; args: unknown[] }[], method: string) => calls.filter((call) => call.method === method);

async function started(gateway: Gateway): Promise<ChatController> {
  const controller = new ChatController(gateway, { healthIntervalMs: 0 });
  await controller.start();
  await new Promise((resolve) => setTimeout(resolve, 0));
  return controller;
}

test('successful archive selects the replacement primary and refreshes identities without creating a chat', async () => {
  const { gateway, calls, sessions, history } = harness(async (sessionId) => {
    assert.equal(sessionId, 'sess_home');
    const current = sessions.find((session) => session.sessionId === sessionId);
    if (current) {
      current.archived = true;
      current.isHome = false;
      current.isDispatcher = false;
    }
    const next: SessionSummary = {
      sessionId: 'sess_home_next',
      title: 'Jaeger',
      updatedAt: 30,
      isHome: true,
      isDispatcher: true,
      agentId: 'jaeger',
    };
    sessions.unshift(next);
    history[next.sessionId] = [];
    return next;
  });
  const controller = await started(gateway);
  assert.equal(controller.getState().sessionId, 'sess_home');
  const createdBefore = callsTo(calls, 'createSession').length;
  try {
    const next = await controller.archivePrimaryHome('sess_home');
    assert.equal(next?.sessionId, 'sess_home_next');
    assert.equal(controller.getState().sessionId, 'sess_home_next');
    assert.equal(controller.getState().sessions.find((session) => session.sessionId === 'sess_home')?.archived, true);
    assert.equal(controller.getState().sessions.find((session) => session.sessionId === 'sess_home_next')?.isHome, true);
    assert.deepEqual(callsTo(calls, 'archiveHomeSession').at(-1)?.args, ['sess_home']);
    assert.equal(callsTo(calls, 'getIdentity').length > 0, true);
    assert.equal(callsTo(calls, 'agents').length > 0, true);
    assert.equal(callsTo(calls, 'createSession').length, createdBefore);
    assert.equal(callsTo(calls, 'openPersistent').length, 0);
    assert.equal(callsTo(calls, 'chat').length, 0);
    assert.equal(callsTo(calls, 'deleteSession').length, 0);
  } finally {
    await controller.dispose();
  }
});

test('failed archive leaves the current primary selected and creates nothing', async () => {
  const { gateway, calls } = harness(async () => {
    throw new Error('archive failed');
  });
  const controller = await started(gateway);
  const selected = controller.getState().sessionId;
  const createdBefore = callsTo(calls, 'createSession').length;
  const identitiesBefore = callsTo(calls, 'getIdentity').length;
  try {
    const next = await controller.archivePrimaryHome('sess_home');
    assert.equal(next, null);
    assert.equal(controller.getState().sessionId, selected);
    assert.equal(controller.getState().rows.some((row) => row.kind === 'message' && row.content === 'preserved history'), true);
    assert.equal(callsTo(calls, 'createSession').length, createdBefore);
    assert.equal(callsTo(calls, 'openPersistent').length, 0);
    assert.equal(callsTo(calls, 'chat').length, 0);
    assert.equal(callsTo(calls, 'deleteSession').length, 0);
    assert.equal(callsTo(calls, 'getIdentity').length, identitiesBefore);
    assert.ok(controller.getState().rows.some((row) => row.kind === 'failed' && /archive/i.test(row.message)));
  } finally {
    await controller.dispose();
  }
});
