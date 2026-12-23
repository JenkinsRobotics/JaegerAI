// Gateway client module for the modular Worldview geospatial extension.
// All HTTP traffic to `/v1/worldview/*` lives strictly inside `src/gateway/`.

export type WorldviewLocationPrecision = 'exact' | 'approximate' | 'regional' | 'unknown';
export type WorldviewFreshnessStatus = 'fresh' | 'stale' | 'unknown' | 'fixture';
export type WorldviewVerificationStatus = 'verified' | 'unverified' | 'fixture' | 'disputed';

export type WorldviewSource = {
  source_id: string;
  name: string;
  url: string | null;
  kind: string;
  available: boolean;
  license: string;
  attribution: string;
};

export type WorldviewEvent = {
  event_id: string;
  layer_id: string;
  title: string;
  summary: string;
  latitude: number;
  longitude: number;
  altitude_m: number | null;
  location_precision: WorldviewLocationPrecision | string;
  source: WorldviewSource;
  observed_at: string | null;
  published_at: string | null;
  ingested_at: string;
  freshness_status: WorldviewFreshnessStatus | string;
  verification_status: WorldviewVerificationStatus | string;
  attribution: string;
  is_fixture: boolean;
  metadata: Record<string, unknown>;
};

export type WorldviewLayer = {
  layer_id: string;
  label: string;
  description: string;
  visible_by_default: boolean;
  is_fixture: boolean;
  attribution: string;
};

export type WorldviewCameraRef = {
  latitude: number;
  longitude: number;
  altitude_m: number;
  heading_deg: number;
  pitch_deg: number;
};

export type WorldviewCommandReceipt = {
  command_id: string;
  kind: string;
  session_id: string;
  accepted: boolean;
  delivered: boolean;
  applied: boolean;
  client_available: boolean;
  state: string;
  detail: string;
  target_event_id: string | null;
  layer_id: string | null;
  visible: boolean | null;
};

export type WorldviewStateSnapshot = {
  ok: boolean;
  enabled: boolean;
  session_id: string;
  provider_id: string;
  is_live: boolean;
  is_fixture: boolean;
  attribution: string;
  selected_event_id: string | null;
  selected_event: WorldviewEvent | null;
  focus_target_event_id: string | null;
  visible_layers: Record<string, boolean>;
  camera: WorldviewCameraRef | null;
  client_available: boolean;
  attached_clients: number;
  layers: WorldviewLayer[];
  events: WorldviewEvent[];
  updated_at: number;
};

export interface WorldviewAPI {
  getState(sessionId: string): Promise<WorldviewStateSnapshot>;
  selectEvent(sessionId: string, eventId: string | null): Promise<{ ok: boolean; selected_event: WorldviewEvent | null; state: WorldviewStateSnapshot }>;
  dispatchCommand(
    sessionId: string,
    command: 'worldview.focusEvent' | 'worldview.setLayerVisibility',
    payload: Record<string, unknown>,
  ): Promise<{ ok: boolean; receipt: WorldviewCommandReceipt; event: Record<string, unknown> }>;
  ackCommand(
    sessionId: string,
    commandId: string,
    applied: boolean,
    camera?: WorldviewCameraRef | null,
    detail?: string,
  ): Promise<{ ok: boolean; receipt: WorldviewCommandReceipt }>;
  updatePresence(
    sessionId: string,
    clientId: string,
    action: 'attach' | 'detach',
  ): Promise<{ ok: boolean; attached_clients: number; client_available: boolean }>;
}

export function createWorldviewClient(baseUrl: string, authToken?: string): WorldviewAPI {
  const origin = baseUrl.replace(/\/+$/, '');
  const headers = (withJson: boolean): Record<string, string> => {
    const out: Record<string, string> = { 'Sec-Fetch-Site': 'same-origin' };
    if (withJson) out['Content-Type'] = 'application/json';
    if (authToken) out.Authorization = `Bearer ${authToken}`;
    return out;
  };

  async function request<T>(path: string, init: RequestInit): Promise<T> {
    const res = await fetch(`${origin}${path}`, { ...init, cache: 'no-store' });
    const data = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    if (!res.ok) {
      const msg = typeof data.error === 'string' && data.error ? data.error : `Worldview request failed (${res.status})`;
      throw new Error(msg);
    }
    return data as T;
  }

  return {
    getState(sessionId: string) {
      return request<WorldviewStateSnapshot>(`/v1/worldview/state?session_id=${encodeURIComponent(sessionId)}`, {
        method: 'GET',
        headers: headers(false),
      });
    },
    selectEvent(sessionId: string, eventId: string | null) {
      return request<{ ok: boolean; selected_event: WorldviewEvent | null; state: WorldviewStateSnapshot }>('/v1/worldview/select', {
        method: 'POST',
        headers: headers(true),
        body: JSON.stringify({ session_id: sessionId, event_id: eventId }),
      });
    },
    dispatchCommand(sessionId: string, command, payload) {
      return request<{ ok: boolean; receipt: WorldviewCommandReceipt; event: Record<string, unknown> }>('/v1/worldview/command', {
        method: 'POST',
        headers: headers(true),
        body: JSON.stringify({ session_id: sessionId, command, payload }),
      });
    },
    ackCommand(sessionId: string, commandId: string, applied: boolean, camera?: WorldviewCameraRef | null, detail = '') {
      return request<{ ok: boolean; receipt: WorldviewCommandReceipt }>('/v1/worldview/ack', {
        method: 'POST',
        headers: headers(true),
        body: JSON.stringify({ session_id: sessionId, command_id: commandId, applied, camera: camera ?? null, detail }),
      });
    },
    updatePresence(sessionId: string, clientId: string, action: 'attach' | 'detach') {
      return request<{ ok: boolean; attached_clients: number; client_available: boolean }>('/v1/worldview/presence', {
        method: 'POST',
        headers: headers(true),
        body: JSON.stringify({ session_id: sessionId, client_id: clientId, action }),
      });
    },
  };
}
