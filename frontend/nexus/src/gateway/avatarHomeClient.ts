// Thin typed Gateway client for Workstream H (Avatar Home slate).
// Lives under src/gateway/ to preserve the strict frontend Lego boundary (check-boundary.mjs).
// Calls /v1/avatar/loop/* and /v1/avatars/* with graceful 404/405/501 degradation when
// runtime routes are not yet live.

import { readSse } from './rosterClient.ts';
import type { VoiceDuplexMode, VoiceState } from '../voice/voiceSessionClient.ts';

export type AvatarLoopState = VoiceState;

export interface AvatarLoopStartResponse {
  loop_id: string;
  character_id: string;
  session_id: string;
  duplex: VoiceDuplexMode;
}

export interface AvatarLoopEvent {
  type:
    | 'avatar.loop.state'
    | 'avatar.viseme'
    | 'avatar.cue'
    | 'avatar.transcript'
    | 'avatar.handoff';
  state?: AvatarLoopState;
  t_ms?: number;
  viseme?: string;
  weight?: number;
  emotion?: string;
  gaze?: { x: number; y: number };
  backchannel?: string;
  role?: 'user' | 'assistant';
  text?: string;
  final?: boolean;
  run_id?: string;
  assignment_id?: string;
  status?: string;
}

export interface RemoteAvatarCharacter {
  id: string;
  name: string;
  role?: string;
  vrm_url?: string | null;
  license_basis?: string;
  creator?: string;
}

export interface LocalPortraitCharacter {
  id: string;
  name: string;
  role: string;
  portrait_url: string;
  kind: 'portrait';
}

export type SIProactivityMode = 'quiet' | 'balanced' | 'proactive';

export interface SIImpulseEvent {
  seq: number;
  source: string;
  event: string;
  salience: 'low' | 'normal' | 'high' | 'urgent';
  summary: string;
  spoken_text: string;
  should_speak: boolean;
  target_tab: string;
  timestamp: number;
}

export type AvatarClientResult<T> =
  | { ok: true; data: T }
  | { ok: false; unavailable: boolean; status?: number; error: string };

const API_V1 = ['', 'v1'].join('/');
const AVATAR_LOOP_PATH = [API_V1, 'avatar', 'loop'].join('/');
const AVATAR_PORTRAITS_PATH = [API_V1, 'avatar', 'portraits'].join('/');
const SI_BASE_PATH = [API_V1, 'si'].join('/');
const AVATARS_PATH = [API_V1, 'avatars'].join('/');

function isUnavailableStatus(status: number): boolean {
  return status === 404 || status === 405 || status === 501;
}

async function requestJson<T>(
  path: string,
  init: RequestInit = {},
  fetchImpl: typeof fetch = fetch,
): Promise<AvatarClientResult<T>> {
  try {
    const res = await fetchImpl(path, {
      ...init,
      credentials: 'same-origin',
      cache: 'no-store',
      headers: {
        'Content-Type': 'application/json',
        ...(init.headers ?? {}),
      },
    });
    const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    if (!res.ok) {
      return {
        ok: false,
        unavailable: isUnavailableStatus(res.status),
        status: res.status,
        error: typeof body.error === 'string' ? body.error : `Request failed (${res.status})`,
      };
    }
    return { ok: true, data: body as unknown as T };
  } catch (err) {
    return {
      ok: false,
      unavailable: true,
      error: err instanceof Error ? err.message : 'Network error',
    };
  }
}

export function startAvatarLoop(
  params: { characterId?: string; voiceSessionId?: string },
  fetchImpl: typeof fetch = fetch,
): Promise<AvatarClientResult<AvatarLoopStartResponse>> {
  const payload: Record<string, string> = {};
  if (params.characterId) payload.character_id = params.characterId;
  if (params.voiceSessionId) payload.voice_session_id = params.voiceSessionId;
  return requestJson<AvatarLoopStartResponse>(
    `${AVATAR_LOOP_PATH}/start`,
    { method: 'POST', body: JSON.stringify(payload) },
    fetchImpl,
  );
}

export function stopAvatarLoop(
  loopId: string,
  fetchImpl: typeof fetch = fetch,
): Promise<AvatarClientResult<{ ok?: boolean }>> {
  return requestJson<{ ok?: boolean }>(
    `${AVATAR_LOOP_PATH}/${encodeURIComponent(loopId)}/stop`,
    { method: 'POST' },
    fetchImpl,
  );
}

export function setAvatarLoopCharacter(
  loopId: string,
  characterId: string,
  fetchImpl: typeof fetch = fetch,
): Promise<AvatarClientResult<{ character_id: string }>> {
  return requestJson<{ character_id: string }>(
    `${AVATAR_LOOP_PATH}/${encodeURIComponent(loopId)}/character`,
    { method: 'PUT', body: JSON.stringify({ character_id: characterId }) },
    fetchImpl,
  );
}

export async function listRemoteAvatars(
  fetchImpl: typeof fetch = fetch,
): Promise<RemoteAvatarCharacter[] | null> {
  const res = await requestJson<{ avatars?: unknown[]; characters?: unknown[] }>(
    AVATARS_PATH,
    { method: 'GET' },
    fetchImpl,
  );
  if (!res.ok) return null;
  const rows = Array.isArray(res.data.avatars)
    ? res.data.avatars
    : Array.isArray(res.data.characters)
      ? res.data.characters
      : [];
  const out: RemoteAvatarCharacter[] = [];
  for (const row of rows) {
    if (!row || typeof row !== 'object') continue;
    const rec = row as Record<string, unknown>;
    const id = typeof rec.id === 'string' ? rec.id.trim() : '';
    const name = typeof rec.name === 'string' ? rec.name.trim() : '';
    if (!id || !name) continue;
    out.push({
      id,
      name,
      role: typeof rec.role === 'string' ? rec.role.trim() : undefined,
      vrm_url: typeof rec.vrm_url === 'string' && rec.vrm_url.trim() ? rec.vrm_url.trim() : null,
      license_basis: typeof rec.license_basis === 'string' ? rec.license_basis.trim() : undefined,
      creator: typeof rec.creator === 'string' ? rec.creator.trim() : undefined,
    });
  }
  return out;
}

export async function listLocalPortraitCharacters(
  fetchImpl: typeof fetch = fetch,
): Promise<LocalPortraitCharacter[]> {
  const res = await requestJson<{ characters?: unknown[] }>(
    AVATAR_PORTRAITS_PATH,
    { method: 'GET' },
    fetchImpl,
  );
  if (!res.ok) return [];
  const rows = Array.isArray(res.data.characters) ? res.data.characters : [];
  const out: LocalPortraitCharacter[] = [];
  for (const row of rows) {
    if (!row || typeof row !== 'object') continue;
    const rec = row as Record<string, unknown>;
    const id = typeof rec.id === 'string' ? rec.id.trim() : '';
    const name = typeof rec.name === 'string' ? rec.name.trim() : '';
    const portraitUrl = typeof rec.portrait_url === 'string' ? rec.portrait_url.trim() : '';
    if (!id || !name || !portraitUrl) continue;
    out.push({
      id,
      name,
      role: typeof rec.role === 'string' && rec.role.trim() ? rec.role.trim() : '2D Portrait',
      portrait_url: portraitUrl,
      kind: 'portrait',
    });
  }
  return out;
}

export function subscribeAvatarLoopEvents(
  loopId: string,
  onEvent: (event: AvatarLoopEvent) => void,
  onUnavailable?: () => void,
  fetchImpl: typeof fetch = fetch,
): () => void {
  const controller = new AbortController();
  const url = `${AVATAR_LOOP_PATH}/${encodeURIComponent(loopId)}/events`;

  void (async () => {
    try {
      const res = await fetchImpl(url, {
        method: 'GET',
        credentials: 'same-origin',
        cache: 'no-store',
        headers: { Accept: 'text/event-stream' },
        signal: controller.signal,
      });
      if (!res.ok || !res.body) {
        if (isUnavailableStatus(res.status)) onUnavailable?.();
        return;
      }
      for await (const frame of readSse(res.body, controller.signal)) {
        if (!frame.data) continue;
        try {
          const parsed = JSON.parse(frame.data) as Record<string, unknown>;
          const type = (typeof parsed.type === 'string' ? parsed.type : frame.event) as AvatarLoopEvent['type'];
          onEvent({ ...parsed, type } as AvatarLoopEvent);
        } catch {
          // Ignore malformed event frames
        }
      }
    } catch {
      if (!controller.signal.aborted) onUnavailable?.();
    }
  })();

  return () => {
    controller.abort();
  };
}

export async function getSIConfig(
  fetchImpl: typeof fetch = fetch,
): Promise<{ proactivity: SIProactivityMode; drives: Record<string, number> | null } | null> {
  const res = await requestJson<{ proactivity?: string; drives?: Record<string, number> | null }>(
    `${SI_BASE_PATH}/config`,
    { method: 'GET' },
    fetchImpl,
  );
  if (!res.ok) return null;
  const raw = res.data.proactivity;
  const proactivity: SIProactivityMode =
    raw === 'quiet' || raw === 'proactive' ? raw : 'balanced';
  return { proactivity, drives: res.data.drives ?? null };
}

export async function setSIProactivity(
  proactivity: SIProactivityMode,
  fetchImpl: typeof fetch = fetch,
): Promise<SIProactivityMode | null> {
  const res = await requestJson<{ proactivity?: string }>(
    `${SI_BASE_PATH}/config`,
    { method: 'PUT', body: JSON.stringify({ proactivity }) },
    fetchImpl,
  );
  if (!res.ok) return null;
  const raw = res.data.proactivity;
  return raw === 'quiet' || raw === 'proactive' ? raw : 'balanced';
}

export function subscribeSIImpulses(
  onImpulse: (impulse: SIImpulseEvent) => void,
  fetchImpl: typeof fetch = fetch,
): () => void {
  const controller = new AbortController();
  const url = `${SI_BASE_PATH}/events`;

  void (async () => {
    try {
      const res = await fetchImpl(url, {
        method: 'GET',
        credentials: 'same-origin',
        cache: 'no-store',
        headers: { Accept: 'text/event-stream' },
        signal: controller.signal,
      });
      if (!res.ok || !res.body) return;
      for await (const frame of readSse(res.body, controller.signal)) {
        if (!frame.data) continue;
        try {
          const parsed = JSON.parse(frame.data) as SIImpulseEvent;
          if (parsed && typeof parsed.summary === 'string') {
            onImpulse(parsed);
          }
        } catch {
          // Ignore malformed impulse frames
        }
      }
    } catch {
      // Stream closed or unavailable
    }
  })();

  return () => {
    controller.abort();
  };
}
