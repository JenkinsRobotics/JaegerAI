import { openRawWakeSocket, voiceFetchJson } from '../gateway/voiceTransport.ts';

export type VoiceDoor =
  | 'wake'
  | 'composer'
  | 'mac_hotkey'
  | 'mac_menubar'
  | 'ios_action_button'
  | 'ios_siri'
  | 'ios_lock_widget';

export type VoiceState = 'off' | 'listening' | 'thinking' | 'speaking' | 'working';
export type VoiceDuplexMode = 'full_duplex' | 'half_duplex';

export interface VoiceSessionRecord {
  voice_session_id: string;
  session_id: string;
  generation: number;
  agent_id: string;
  teammate_id?: string | null;
  duplex: VoiceDuplexMode;
  state: VoiceState;
  joined?: boolean;
  active_doors?: VoiceDoor[];
}

export interface WakeDetectedEvent {
  type: 'wake_detected';
  keyword: string;
  confidence: number;
  backend: string;
  latency_ms?: number;
  voice_session_id?: string;
  session_id?: string;
  generation?: number;
}

export interface VoiceSessionTransport {
  openSession(door: VoiceDoor, sessionId?: string): Promise<VoiceSessionRecord>;
  addressTeammate(voiceSessionId: string, teammateId: string): Promise<VoiceSessionRecord>;
  closeSession(voiceSessionId: string): Promise<void>;
  getWakeStatus(): Promise<{ available: boolean; backend: string; phrases: string[] }>;
}

export const defaultVoiceSessionTransport: VoiceSessionTransport = {
  openSession(door, sessionId) {
    return voiceFetchJson<VoiceSessionRecord>('/v1/voice/session/open', {
      method: 'POST',
      body: JSON.stringify(sessionId ? { door, session_id: sessionId } : { door }),
    });
  },
  addressTeammate(voiceSessionId, teammateId) {
    return voiceFetchJson<VoiceSessionRecord>(`/v1/voice/session/${encodeURIComponent(voiceSessionId)}/address`, {
      method: 'POST',
      body: JSON.stringify({ teammate_id: teammateId }),
    });
  },
  async closeSession(voiceSessionId) {
    await voiceFetchJson(`/v1/voice/session/${encodeURIComponent(voiceSessionId)}/close`, { method: 'POST' });
  },
  getWakeStatus() {
    return voiceFetchJson<{ available: boolean; backend: string; phrases: string[] }>('/api/audio/wake/status');
  },
};

export interface WakeStreamHandle {
  sendPcm16(chunk: ArrayBuffer | Uint8Array): void;
  close(): void;
}

export function openWakeStream(
  onWake: (ev: WakeDetectedEvent) => void,
  onError?: (err: Error) => void,
): WakeStreamHandle {
  const sock = openRawWakeSocket((raw) => {
    try {
      const parsed = JSON.parse(raw) as { type?: string };
      if (parsed.type === 'wake_detected') {
        onWake(parsed as WakeDetectedEvent);
      }
    } catch {
      // Ignore malformed non-JSON control frames
    }
  }, onError);
  return {
    sendPcm16(chunk) {
      sock.send(chunk);
    },
    close() {
      sock.close();
    },
  };
}
