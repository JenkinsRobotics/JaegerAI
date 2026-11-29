// The app's server (jaeger_ai/interfaces/nexus/serve.py): the Gateway as the agent, and the Mac shell's actions.
import type { AgentEvent } from './chat.ts';

/** A face the avatar can wear (faces.py + /v1/characters): Jaeger's black-canvas flat face, a 3D VRM, or a 2D portrait. */
export type Face = { id: string; name: string; kind: 'flat' | 'vrm' | 'image'; style?: Record<string, unknown>; card?: string; model?: string; voice?: string };
export type Config = { name: string; title: string; suggestions: string[]; gateway: string; webui: string; company?: string;
  faces: Face[]; worn: string };
export type Health = { ready?: boolean; brain?: string; voice?: string | null; hearing?: string; why?: string; session?: string };
export type Task = { request_id: string; title?: string; step?: string; status?: string; elapsed_s?: number };
export type SysMonSnapshot = {
  timestamp: number;
  platform: string;
  cpu_cores: number;
  cpu_pct: number;
  load_avg: [number, number, number];
  gpu_utilization_pct: number;
  gpu_renderer_pct: number;
  gpu_tiler_pct: number;
  gpu_in_use_gb: number;
  gpu_alloc_gb: number;
  ram_total_gb: number;
  ram_used_gb: number;
  ram_available_gb: number;
  ram_used_pct: number;
  ram_wired_gb: number;
  ram_compressed_gb: number;
  swap_total_gb: number;
  swap_used_gb: number;
  thermal_state: string;
  pressure_level: 'nominal' | 'elevated' | 'high' | 'critical' | string;
  pressure_reasons: string[];
  vrm_recommended_fps: number;
  top_processes: Array<{ pid: number; name: string; cpu_pct: number; rss_mb: number }>;
};
export type SysMonPayload = {
  ok?: boolean;
  current?: SysMonSnapshot;
  history?: Array<{ t: number; cpu: number; gpu: number; ram: number; swap: number }>;
  guard_actions?: Array<{ timestamp: number; level: string; action: string; detail: string }>;
  agent_activity?: {
    thinking: boolean;
    active_runs: number;
    status_label: string;
    active_model: string;
    idle_life_enabled: boolean;
    estop_active: boolean;
  };
};
export type ShellStatus = {
  gateway: string; gateway_up: boolean; webui: string; shell: string; paused: boolean; hotkey: string;
  history_app_names: boolean; headless?: boolean; window_mode?: boolean; login: boolean; droid: string[]; droid_raw: Record<string, unknown>;
  tasks: { state: 'ok' | 'unsupported' | 'unknown'; running: Task[]; recent: Task[] };
  permissions: Record<string, string>;
  sysmon?: SysMonPayload;
};
export type Clip = { state: string; text?: string; max_bytes: number };

// Every POST carries X-Jaeger: the server refuses one without it, so no other web page can drive the agent or the Mac.
const post = (url: string, body: object) => fetch(url, { method: 'POST', headers: { 'X-Jaeger': '1' }, body: JSON.stringify(body) });

export const loadConfig = (): Promise<Config> => fetch('ui/config').then(r => r.json());
export const health = (): Promise<Health | null> => fetch('health').then(r => (r.ok ? r.json() : null), () => null);
export const shellStatus = (): Promise<ShellStatus | null> => fetch('shell/status').then(r => (r.ok ? r.json() : null), () => null);
export const pending = (): Promise<{ destination: { target: string; session_id?: string } | null }> => fetch('shell/pending').then(r => r.json());

/** Every event the agent sends from now on; returns a function that stops listening. */
export function listen(on: (e: AgentEvent) => void): () => void {
  const es = new EventSource('agent/events');
  es.onmessage = m => { try { on(JSON.parse(m.data)); } catch { /* a keep-alive or a line that is not JSON */ } };
  return () => es.close();
}

async function ok(r: Response) {
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `HTTP ${r.status}`);
  return j;
}

export const composerRequest = (action: string, body: object = {}) => post('composer/' + action, body).then(ok);
export const say = (text: string) => post('agent/text', { text }).then(ok);
/** Text plus attached pictures (data URLs); the server sends them to the Gateway's vision model. */
export const sayWithImages = (text: string, images: string[]) => post('agent/message', { text, images }).then(ok);
export const steer = (text: string) => post('agent/steer', {text}).then(ok);
export const interrupt = () => post('agent/interrupt', {}).then(ok);
export async function newTopic(session: string): Promise<number> {
  const path = '/v1/sessions/' + encodeURIComponent(session);
  const state = await fetch(path + '/queue', {cache: 'no-store'}).then(ok);
  if (state.active || state.queue?.length) throw new Error('Wait for the current work to finish before starting a new topic.');
  const result = await fetch(path + '/reset', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({reason: 'ui_new_topic'}),
  }).then(ok);
  if (result.ok !== true || result.session_id !== session ||
      !Number.isSafeInteger(result.context_reset_after_id) || result.context_reset_after_id < 0) {
    throw new Error('The Gateway did not confirm the new topic.');
  }
  return result.context_reset_after_id;
}
/** Wear another face: a pack's persona then rides on each message. */
export const wear = (id: string) => post('agent/face', { id }).then(ok);
/** Synthesize speech using high-quality neural Kokoro 24 kHz TTS (zero low-quality browser TTS). */
export const speakAloud = (text: string, voice?: string): Promise<{ ok: boolean; rate: number; pcm: string; voice?: string; ms?: number }> =>
  post('agent/speak', voice ? { text, voice } : { text }).then(ok);
/** A recorded clip (16 kHz 16-bit mono, base64) for the Gateway's hearing; resolves to what it heard. */
export const hear = (pcm: string): Promise<string> => post('agent/audio', { pcm }).then(ok).then(j => j.heard ?? '');
/** One of the Mac shell's actions (the same names the menu-bar item uses). */
export const act = (name: string, arg?: unknown) => post('shell/action', { name, arg }).then(ok).then(j => j.result);
export const openLink = (link: string) => post('shell/open', { link }).then(ok);
