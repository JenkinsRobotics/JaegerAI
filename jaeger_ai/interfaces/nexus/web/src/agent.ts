// The app's server (jaeger_ai/interfaces/nexus/serve.py): the Gateway as the agent, and the Mac shell's actions.
import type { AgentEvent } from './chat.ts';

/** A face the avatar can wear (faces.py + /v1/characters): Core procedural, 3D VRM, or Living video/portrait. */
export type AvatarCategory = 'core' | 'vrm' | 'living';
export type Face = { id: string; name: string; kind: 'flat' | 'vrm' | 'image' | 'video'; category?: AvatarCategory; adapter?: string; style?: Record<string, unknown>; card?: string; video?: string; model?: string; voice?: string };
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
  history_app_names: boolean; headless?: boolean; show_dock_icon?: boolean; tailnet_enabled?: boolean;
  supervisor?: { gateway_supervised?: boolean; gateway_pid?: number | null; tailnet_configured?: boolean; tailnet_enabled?: boolean; tailnet_running?: boolean; tailnet_url?: string };
  window_mode?: boolean; login: boolean; droid: string[]; droid_raw: Record<string, unknown>;
  tasks: { state: 'ok' | 'unsupported' | 'unknown'; running: Task[]; recent: Task[] };
  permissions: Record<string, string>;
  sysmon?: SysMonPayload;
};
export type Clip = { state: string; text?: string; max_bytes: number };
export type SpellSegment = { text: string; kind: 'same' | 'add' | 'fix' | 'swap' };
export type SpellOption = { word: string; tip: string; segments: SpellSegment[] };
export type SpellIssue = {
  word: string;
  start: number;
  end: number;
  suggestions: string[];
  options?: SpellOption[];
  tip: string;
  segments: SpellSegment[];
};
export type SpellCheckResult = { ok: boolean; engine: string; issues: SpellIssue[] };
export type SmartCheckpoint = {
  id: string;
  message_id: number;
  title: string;
  project: string;
  summary: string;
  turns: number;
  pinned: boolean;
  auto: boolean;
  created_at?: number;
};
export type DroidPose = { pan_deg?: number; tilt_deg?: number; zoom?: number; tracking?: boolean; scanning?: boolean };
export type DroidStatus = {
  ok?: boolean;
  awake?: boolean;
  sleeping?: boolean;
  camera?: string;
  estop_latched?: boolean;
  estop_active?: boolean;
  pose?: DroidPose;
  devices?: { gimbal_camera?: { name?: string } | null; cameras?: Array<{ name?: string }> };
};
export type CameraStateEvent = {
  action?: string;
  awake?: boolean | null;
  sleeping?: boolean;
  camera?: string;
  estopLatched?: boolean;
  tracking?: boolean;
  scanning?: boolean;
  liveVision?: boolean;
  pose?: DroidPose;
  ts?: number;
};
export type VisionObservation = { label: string; frameId?: number; question?: string; ts?: number };
export type CheckpointsResponse = {
  ok: boolean;
  active_project: string;
  checkpoints: SmartCheckpoint[];
  total_messages?: number;
  mode?: string;
};

// Every POST carries X-Jaeger: the server refuses one without it, so no other web page can drive the agent or the Mac.
const post = (url: string, body: object) =>
  fetch(url, {
    method: 'POST',
    headers: { 'X-Jaeger': '1', 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });

export const loadConfig = (): Promise<Config> => fetch('ui/config').then(r => r.json());
export const health = (): Promise<Health | null> => fetch('health').then(r => (r.ok ? r.json() : null), () => null);
export const shellStatus = (): Promise<ShellStatus | null> => fetch('shell/status').then(r => (r.ok ? r.json() : null), () => null);
export const pending = (): Promise<{ destination: { target: string; session_id?: string } | null }> => fetch('shell/pending').then(r => r.json());

/**
 * Every event the agent sends from now on; returns a function that stops listening.
 * Includes a heartbeat watchdog + mobile Safari / Tailscale resume reconnect so waking
 * a phone or returning from another app immediately catches up with new replies without reload.
 */
export function listen(on: (e: AgentEvent) => void): () => void {
  let closed = false;
  let es: EventSource | null = null;
  let lastActivity = Date.now();
  let hiddenAt = 0;

  const connect = () => {
    if (closed) return;
    if (es) {
      try { es.close(); } catch { /* ignore */ }
      es = null;
    }
    lastActivity = Date.now();
    const next = new EventSource('agent/events');
    es = next;
    next.onopen = () => { lastActivity = Date.now(); };
    next.onmessage = m => {
      lastActivity = Date.now();
      try {
        const parsed = JSON.parse(m.data);
        if (parsed?.event === 'ping') return;
        on(parsed);
      } catch { /* ignore malformed line */ }
    };
  };

  connect();

  const onVisibility = () => {
    if (document.visibilityState === 'hidden') {
      hiddenAt = Date.now();
      return;
    }
    const awayMs = hiddenAt ? Date.now() - hiddenAt : 0;
    hiddenAt = 0;
    if (!es || es.readyState === EventSource.CLOSED || awayMs >= 4_000 || Date.now() - lastActivity >= 12_000) {
      connect();
    }
  };
  const onPageShow = (ev: PageTransitionEvent) => {
    if (ev.persisted || !es || es.readyState === EventSource.CLOSED || Date.now() - lastActivity >= 12_000) {
      connect();
    }
  };
  const onOnline = () => connect();
  const onFocus = () => {
    if (!es || es.readyState === EventSource.CLOSED || Date.now() - lastActivity >= 15_000) {
      connect();
    }
  };

  const watchdog = window.setInterval(() => {
    if (closed || document.visibilityState === 'hidden') return;
    if (!es || es.readyState === EventSource.CLOSED || Date.now() - lastActivity >= 25_000) {
      connect();
    }
  }, 5_000);

  const onPageHide = () => {
    if (es) { try { es.close(); } catch { /* ignore */ } es = null; }
  };

  document.addEventListener('visibilitychange', onVisibility);
  window.addEventListener('pageshow', onPageShow);
  window.addEventListener('pagehide', onPageHide);
  window.addEventListener('beforeunload', onPageHide);
  window.addEventListener('online', onOnline);
  window.addEventListener('focus', onFocus);

  return () => {
    closed = true;
    window.clearInterval(watchdog);
    document.removeEventListener('visibilitychange', onVisibility);
    window.removeEventListener('pageshow', onPageShow);
    window.removeEventListener('pagehide', onPageHide);
    window.removeEventListener('beforeunload', onPageHide);
    window.removeEventListener('online', onOnline);
    window.removeEventListener('focus', onFocus);
    if (es) { try { es.close(); } catch { /* ignore */ } }
  };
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
export const steer = (text: string, existingOnly = true) => post('agent/steer', {text, existing_only: existingOnly}).then(ok);
export const interrupt = (): Promise<{ ok?: boolean; cancelled?: boolean; generation?: number }> => post('agent/interrupt', {}).then(ok);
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
/** Synthesize speech using high-quality neural Kokoro 24 kHz TTS (generation-guarded against stale barge-in audio). */
export const speakAloud = (
  text: string,
  voice?: string,
  generation?: number,
): Promise<{ ok: boolean; cancelled?: boolean; rate: number; pcm: string; voice?: string; ms?: number; generation?: number }> =>
  post('agent/speak', { text, ...(voice ? { voice } : {}), ...(typeof generation === 'number' ? { generation } : {}) }).then(ok);
/** A recorded clip (16 kHz 16-bit mono, base64) for the Gateway's hearing; resolves to what it heard. */
export const hearWithMeta = (pcm: string): Promise<{ heard: string; generation?: number }> =>
  post('agent/audio', { pcm }).then(ok).then(j => ({ heard: j.heard ?? '', generation: j.generation }));
export const hear = (pcm: string): Promise<string> => hearWithMeta(pcm).then(r => r.heard);
export const transcribeOnly = (pcm: string): Promise<string> =>
  post('agent/transcribe', { pcm }).then(ok).then(j => j.heard ?? '');
export const checkVoiceTurn = (pcm: string, trailing_silence_ms: number): Promise<{ complete: boolean; mode: string }> =>
  post('agent/turn-check', { pcm, trailing_silence_ms }).then(ok);
/** One of the Mac shell's actions (the same names the menu-bar item uses). */
export const act = (name: string, arg?: unknown) => post('shell/action', { name, arg }).then(ok).then(j => j.result);
export const openLink = (link: string) => post('shell/open', { link }).then(ok);
/** Local macOS NSSpellChecker spelling coach: returns highlighted letter diffs and tips. */
export const spellcheck = (text: string): Promise<SpellCheckResult> => post('shell/spellcheck', { text }).then(ok);
/** Teach macOS's personal dictionary a custom word so it is no longer flagged. */
export const learnWord = (word: string): Promise<{ ok: boolean; learned: boolean; word: string }> =>
  post('shell/spellcheck/learn', { word }).then(ok);
/** Fetch the next older page of master chat history directly from Gateway SQLite. */
export const loadOlderHistory = (beforeId: number): Promise<{ ok: boolean; messages: import('./chat.ts').Message[]; hasOlder: boolean; oldestId: number | null }> =>
  fetch(`agent/history?before_id=${encodeURIComponent(String(beforeId))}`, { cache: 'no-store' }).then(ok);
/** Fetch persisted smart dynamic checkpoints for a session. */
export const getCheckpoints = (session: string): Promise<CheckpointsResponse> =>
  fetch(`/v1/sessions/${encodeURIComponent(session)}/checkpoints`, { cache: 'no-store' }).then(ok);
/** Trigger dynamic AI/smart checkpoint grouping for a session (preserves pinned checkpoints). */
export const syncCheckpoints = (session: string, ai = true): Promise<CheckpointsResponse> =>
  fetch(`/v1/sessions/${encodeURIComponent(session)}/checkpoints/sync`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ai }),
  }).then(ok);
/** Pin/keep or unpin a checkpoint on the side navigation rail. */
export const pinCheckpoint = (
  session: string,
  payload: { message_id: number; title?: string; project?: string; summary?: string; pinned?: boolean },
): Promise<CheckpointsResponse> =>
  fetch(`/v1/sessions/${encodeURIComponent(session)}/checkpoints/pin`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  }).then(ok);
/** Live Droid gimbal camera, tracking, and visual identification controls. */
export const droidStatus = (): Promise<DroidStatus> => fetch('/v1/droid/status', { cache: 'no-store' }).then(ok);
export const droidAct = (action: string, params: Record<string, unknown> = {}): Promise<Record<string, unknown>> =>
  fetch('/v1/droid/act', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, ...params }),
  }).then(ok);
export const droidLook = (question?: string): Promise<{ ok: boolean; observation?: string; frame_id?: number; error?: string }> =>
  fetch('/v1/droid/look', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(question ? { question } : {}),
  }).then(ok);
export const liveVisionStatus = (): Promise<{ ok: boolean; status?: { running?: boolean; last_label?: string; labels_emitted?: number } }> =>
  fetch('/v1/droid/live-vision', { cache: 'no-store' }).then(ok);
export const liveVisionStart = (params: Record<string, unknown> = {}): Promise<{ ok: boolean; status?: { running?: boolean } }> =>
  fetch('/v1/droid/live-vision/start', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(params),
  }).then(ok);
export const liveVisionStop = (): Promise<{ ok: boolean; status?: { running?: boolean } }> =>
  fetch('/v1/droid/live-vision/stop', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reason: 'owner_request' }),
  }).then(ok);
