import {
  defaultVoiceSessionTransport,
  type VoiceDoor,
  type VoiceDuplexMode,
  type VoiceSessionRecord,
  type VoiceSessionTransport,
  type VoiceState,
} from './voiceSessionClient.ts';

export interface VoiceStateInputs {
  active: boolean;
  voicePhase?: string | null;
  turnState?: string | null;
  activeWorkers?: number;
}

/**
 * Derive truthful VoiceState from real runtime signals (no decorative states):
 *   speaking > thinking > working (only when activeWorkers > 0) > listening > off.
 */
export function deriveVoiceState(inputs: VoiceStateInputs): VoiceState {
  if (!inputs.active) return 'off';
  const phase = (inputs.voicePhase ?? '').toLowerCase();
  const turn = (inputs.turnState ?? '').toLowerCase();

  if (phase === 'speaking') return 'speaking';
  if (phase === 'thinking' || phase === 'transcribing' || turn === 'thinking' || turn === 'streaming') {
    return 'thinking';
  }
  if ((inputs.activeWorkers ?? 0) > 0 || turn === 'working') {
    return 'working';
  }
  return 'listening';
}

export interface VoiceStoreSnapshot {
  active: boolean;
  state: VoiceState;
  duplex: VoiceDuplexMode;
  session: VoiceSessionRecord | null;
  lastDoor: VoiceDoor | null;
  error: string | null;
}

type Listener = (snap: VoiceStoreSnapshot) => void;

export class VoiceSessionStore {
  private transport: VoiceSessionTransport;
  private listeners = new Set<Listener>();
  private snap: VoiceStoreSnapshot = {
    active: false,
    state: 'off',
    duplex: 'half_duplex',
    session: null,
    lastDoor: null,
    error: null,
  };
  private connection = 0;
  private closed = true;
  private voicePhase = '';
  private turnState = '';
  private activeWorkers = 0;

  constructor(transport: VoiceSessionTransport = defaultVoiceSessionTransport) {
    this.transport = transport;
  }

  getSnapshot(): VoiceStoreSnapshot {
    return this.snap;
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  private emit(next: Partial<VoiceStoreSnapshot>): void {
    const merged: VoiceStoreSnapshot = { ...this.snap, ...next };
    merged.state = deriveVoiceState({
      active: merged.active,
      voicePhase: this.voicePhase,
      turnState: this.turnState,
      activeWorkers: this.activeWorkers,
    });
    this.snap = merged;
    for (const fn of this.listeners) fn(this.snap);
  }

  updateSignals(signals: { voicePhase?: string; turnState?: string; activeWorkers?: number }): void {
    if (signals.voicePhase !== undefined) this.voicePhase = signals.voicePhase;
    if (signals.turnState !== undefined) this.turnState = signals.turnState;
    if (signals.activeWorkers !== undefined) this.activeWorkers = Math.max(0, signals.activeWorkers);
    this.emit({});
  }

  async openDoor(door: VoiceDoor, sessionId?: string): Promise<VoiceSessionRecord | null> {
    const connection = ++this.connection;
    this.closed = false;
    try {
      const rec = await this.transport.openSession(door, sessionId);
      if (connection !== this.connection) {
        // Multiple doors may share one backend session. A new open owns it now.
        if (this.closed) await this.transport.closeSession(rec.voice_session_id).catch(() => undefined);
        return null;
      }
      this.emit({
        active: true,
        duplex: rec.duplex,
        session: rec,
        lastDoor: door,
        error: null,
      });
      return rec;
    } catch (err) {
      if (connection !== this.connection) return null;
      const message = err instanceof Error ? err.message : 'Unable to open voice session';
      this.emit({ error: message });
      return null;
    }
  }

  async addressTeammate(teammateId: string): Promise<VoiceSessionRecord | null> {
    const cur = this.snap.session;
    if (!cur) return null;
    const rec = await this.transport.addressTeammate(cur.voice_session_id, teammateId);
    if (this.snap.session !== cur) return null;
    this.emit({ session: rec, error: null });
    return rec;
  }

  async close(): Promise<void> {
    this.connection += 1;
    this.closed = true;
    const cur = this.snap.session;
    this.voicePhase = '';
    this.emit({ active: false, session: null, state: 'off', error: null });
    if (cur) {
      await this.transport.closeSession(cur.voice_session_id).catch(() => undefined);
    }
  }
}

export const voiceSessionStore = new VoiceSessionStore();

export interface VoiceDoorEventTarget {
  addEventListener(type: string, listener: EventListener): void;
  removeEventListener(type: string, listener: EventListener): void;
}

/**
 * Register app-wide listeners for native iOS and macOS voice-open events so
 * opening voice works from any destination, even when the chat composer is unmounted.
 */
export function installGlobalVoiceDoorListeners(
  store: VoiceSessionStore = voiceSessionStore,
  target: VoiceDoorEventTarget | undefined = typeof window !== 'undefined' ? window : undefined,
): () => void {
  if (!target) return () => {};

  const onIOSVoice: EventListener = (event) => {
    const detail = ((event as CustomEvent<{ door?: VoiceDoor; sessionId?: string }>).detail ?? {});
    const door: VoiceDoor = detail.door ?? 'ios_action_button';
    void store.openDoor(door, detail.sessionId);
  };

  const onMacVoice: EventListener = (event) => {
    event.preventDefault();
    const detail = ((event as CustomEvent<{ door?: VoiceDoor; sessionId?: string }>).detail ?? {});
    const door: VoiceDoor = detail.door ?? 'mac_hotkey';
    void store.openDoor(door, detail.sessionId);
  };

  target.addEventListener('jaeger:ios-open-voice', onIOSVoice);
  target.addEventListener('jaeger:mac-open-voice', onMacVoice);
  return () => {
    target.removeEventListener('jaeger:ios-open-voice', onIOSVoice);
    target.removeEventListener('jaeger:mac-open-voice', onMacVoice);
  };
}
