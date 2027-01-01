import test from 'node:test';
import assert from 'node:assert/strict';
import {
  deriveVoiceState,
  installGlobalVoiceDoorListeners,
  VoiceSessionStore,
} from './voiceSessionStore.ts';
import type { VoiceDoor, VoiceSessionRecord, VoiceSessionTransport } from './voiceSessionClient.ts';

function makeTransport(): { transport: VoiceSessionTransport; calls: VoiceDoor[] } {
  const calls: VoiceDoor[] = [];
  const transport: VoiceSessionTransport = {
    async openSession(door, sessionId): Promise<VoiceSessionRecord> {
      calls.push(door);
      return {
        voice_session_id: 'vs_shared_1',
        session_id: sessionId ?? 'conv-lead',
        generation: 2,
        agent_id: 'jaeger',
        duplex: 'half_duplex',
        state: 'listening',
        joined: calls.length > 1,
        active_doors: [...calls],
      };
    },
    async addressTeammate(vsid, teammateId) {
      return {
        voice_session_id: vsid,
        session_id: 'conv-lead',
        generation: 2,
        agent_id: 'jaeger',
        teammate_id: teammateId,
        duplex: 'half_duplex',
        state: 'listening',
      };
    },
    async closeSession() {},
    async getWakeStatus() {
      return { available: true, backend: 'mlx_keyword', phrases: ['hey jaeger'] };
    },
  };
  return { transport, calls };
}

test('StatusRing derives truthful VoiceState from VoicePhase, turn.state, and active Workers', () => {
  assert.equal(deriveVoiceState({ active: false, voicePhase: 'speaking', activeWorkers: 2 }), 'off');
  assert.equal(deriveVoiceState({ active: true }), 'listening');
  assert.equal(deriveVoiceState({ active: true, activeWorkers: 1 }), 'working');
  assert.equal(deriveVoiceState({ active: true, turnState: 'thinking', activeWorkers: 1 }), 'thinking');
  assert.equal(deriveVoiceState({ active: true, voicePhase: 'speaking', turnState: 'thinking', activeWorkers: 1 }), 'speaking');
  assert.equal(deriveVoiceState({ active: true, activeWorkers: 0 }), 'listening');
});

test('jaeger:ios-open-voice and jaeger:mac-open-voice open the shared session without a mounted composer', async () => {
  const { transport, calls } = makeTransport();
  const store = new VoiceSessionStore(transport);
  const listeners = new Map<string, Set<EventListener>>();
  const target = {
    addEventListener(type: string, fn: EventListener) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type)!.add(fn);
    },
    removeEventListener(type: string, fn: EventListener) {
      listeners.get(type)?.delete(fn);
    },
  };

  const dispose = installGlobalVoiceDoorListeners(store, target);
  let prevented = 0;

  for (const fn of listeners.get('jaeger:ios-open-voice') ?? []) {
    fn({ detail: { door: 'ios_lock_widget' } } as unknown as Event);
  }
  await Promise.resolve();
  assert.deepEqual(calls, ['ios_lock_widget']);
  assert.equal(store.getSnapshot().active, true);
  assert.equal(store.getSnapshot().session?.voice_session_id, 'vs_shared_1');
  assert.equal(store.getSnapshot().state, 'listening');

  for (const fn of listeners.get('jaeger:mac-open-voice') ?? []) {
    fn({ detail: { door: 'mac_hotkey' }, preventDefault: () => { prevented += 1; } } as unknown as Event);
  }
  await Promise.resolve();
  assert.equal(prevented, 1);
  assert.deepEqual(calls, ['ios_lock_widget', 'mac_hotkey']);
  assert.equal(store.getSnapshot().session?.voice_session_id, 'vs_shared_1');

  store.updateSignals({ activeWorkers: 1 });
  assert.equal(store.getSnapshot().state, 'working');
  store.updateSignals({ activeWorkers: 0 });
  assert.equal(store.getSnapshot().state, 'listening');

  dispose();
});

test('Stop while connecting closes a late voice session without returning to listening', async () => {
  const { transport } = makeTransport();
  const closed: string[] = [];
  transport.closeSession = async (id) => { closed.push(id); };
  const store = new VoiceSessionStore(transport);
  const opening = store.openDoor('composer');
  await store.close();
  assert.equal(await opening, null);
  assert.equal(store.getSnapshot().active, false);
  assert.deepEqual(closed, ['vs_shared_1']);
});

test('a late open cannot close a newer connection to the same session', async () => {
  const { transport } = makeTransport();
  const closed: string[] = [];
  transport.closeSession = async (id) => { closed.push(id); };
  const store = new VoiceSessionStore(transport);
  const first = store.openDoor('composer');
  void store.close();
  const second = store.openDoor('mac_hotkey');
  await Promise.all([first, second]);
  assert.equal(store.getSnapshot().active, true);
  assert.equal(store.getSnapshot().lastDoor, 'mac_hotkey');
  assert.deepEqual(closed, []);
});
