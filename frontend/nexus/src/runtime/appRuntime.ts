// Jaeger Application Runtime: owns cross-cutting application state, event routing,
// safety/E-Stop status, media/voice/avatar state, and extension fault isolation
// independently of mounted pages or dockable panels.

import { CORE_DESTINATIONS } from '../registry/destinations.ts';
import type { Gateway, GatewayEvent } from '../gateway/index.ts';
import type { AvatarAffectEvent } from '../avatarDriver.ts';
import type { PillBotHudKind, PillBotHudOverlay } from '../face/pillbot.ts';
import type { VoicePhase } from '../voiceConversation.ts';
import type {
  CameraState,
  ConnectionStatus,
  EStopSnapshot,
  RuntimeSnapshot,
  VisionObservation,
} from './types.ts';

export type RuntimeListener = () => void;

export function initialRuntimeSnapshot(): RuntimeSnapshot {
  return {
    activePage: 'chat',
    previousPage: 'chat',
    activeSessionId: null,
    connection: 'connecting',
    estop: { active: false },
    pendingApprovals: 0,
    mood: 'neutral',
    avatarAction: null,
    avatarAffect: null,
    avatarHud: null,
    cameraState: null,
    visionObs: null,
    liveVoice: false,
    voicePhase: 'off',
    voiceMuted: false,
    voiceLevel: 0,
    voiceError: '',
    micActive: false,
    browserUrl: null,
    browserRequestSeq: 0,
    revealPath: null,
    activity: [],
    failedExtensions: {},
  };
}

const pageKey = 'jaeger.view.page';

function initialPage(): string {
  try {
    const { location, performance, sessionStorage } = window;
    const entry = performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming;
    if (entry?.type === 'reload' && !location.hash && !new URLSearchParams(location.search).has('welcome')) {
      const saved = sessionStorage.getItem(pageKey);
      if (saved === 'settings' || CORE_DESTINATIONS.some(item => item.id === saved)) return saved || 'chat';
    }
  } catch { /* Window storage is optional. */ }
  return 'chat';
}

function rememberPage(page: string) {
  try { window.sessionStorage.setItem(pageKey, page); } catch { /* Keep in memory only. */ }
}

export class JaegerAppRuntime {
  readonly gateway: Gateway;
  private state: RuntimeSnapshot = initialRuntimeSnapshot();
  private listeners = new Set<RuntimeListener>();
  private unsubGateway: (() => void) | null = null;
  private actionSeq = 0;
  private seenEventKeys = new Set<string>();
  private seenEventQueue: string[] = [];
  private started = false;

  constructor(gateway: Gateway) {
    this.gateway = gateway;
    this.state.activePage = initialPage();
    rememberPage(this.state.activePage);
  }

  getSnapshot = (): RuntimeSnapshot => this.state;

  subscribe = (listener: RuntimeListener): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  private update(patch: Partial<RuntimeSnapshot>): void {
    let changed = false;
    for (const k of Object.keys(patch) as (keyof RuntimeSnapshot)[]) {
      if (this.state[k] !== patch[k]) {
        changed = true;
        break;
      }
    }
    if (!changed) return;
    this.state = { ...this.state, ...patch };
    for (const listener of this.listeners) listener();
  }

  /** Idempotent start: attaches a single authoritative Gateway event listener. */
  start(): void {
    if (this.started) return;
    this.started = true;
    this.unsubGateway = this.gateway.onEvent((event) => this.ingestGatewayEvent(event));
  }

  dispose(): void {
    if (!this.started) return;
    this.started = false;
    this.unsubGateway?.();
    this.unsubGateway = null;
  }

  /** Deduplicated event ingestion for Gateway events. */
  ingestGatewayEvent(event: GatewayEvent): void {
    const raw = event as Record<string, unknown>;
    const isAvatar = event.type === 'avatar.action';
    if ((event.type === 'browser.open' || isAvatar) && event.sessionId !== this.state.activeSessionId) return;
    const seqKey = isAvatar ? event.sessionId + ':' + event.type + ':' + event.seq : event.type === 'browser.open' ? event.actionId : typeof raw.seq === 'number' ? `${event.type}:${raw.seq}` : null;
    if (seqKey) {
      if (this.seenEventKeys.has(seqKey)) return;
      this.seenEventKeys.add(seqKey);
      this.seenEventQueue.push(seqKey);
      if (this.seenEventQueue.length > 500) {
        const oldest = this.seenEventQueue.shift();
        if (oldest) this.seenEventKeys.delete(oldest);
      }
    }

    if (isAvatar) {
      const { gesture, move, emotion } = event.payload;
      this.ingestMediaEvent({ event: 'avatar', gesture, move, emotion });
      if (emotion) this.ingestMediaEvent({ ...event.payload, event: 'affect' });
      return;
    }
    if (event.type === 'browser.open') {
      this.openBrowserUrl(event.url);
      return;
    }
    if (event.type === 'connection') {
      const s = event.state;
      const connection: ConnectionStatus =
        s === 'open' ? 'connected' : s === 'connecting' ? 'connecting' : 'offline';
      this.update({ connection });
      return;
    }

    if (event.type === 'request.open') {
      this.update({ pendingApprovals: this.state.pendingApprovals + 1 });
      this.recordActivity('approval', 'Approval requested');
      return;
    }

    if (event.type === 'message.complete') {
      if (this.state.pendingApprovals > 0) {
        this.update({ pendingApprovals: Math.max(0, this.state.pendingApprovals - 1) });
      }
      return;
    }

    if (event.type === 'tool.start' || event.type === 'tool.complete') {
      const toolName = typeof raw.tool === 'string' ? raw.tool : 'tool';
      this.recordActivity(event.type, toolName);
      return;
    }

    if (event.type === 'turn.state') {
      const stateText = typeof raw.state === 'string' ? raw.state : '';
      if (stateText) this.recordActivity('turn', stateText);
    }
  }

  /**
   * Ingest non-chat media/hardware/avatar events (from Gateway WS or legacy SSE bridge)
   * into the single authoritative runtime store so unmounting panels never loses state.
   */
  ingestMediaEvent(e: Record<string, unknown>): void {
    const kind = typeof e.event === 'string' ? e.event : typeof e.type === 'string' ? e.type : '';
    if (!kind) return;

    if (kind === 'avatar') {
      const id = ++this.actionSeq;
      const emotion = typeof e.emotion === 'string' ? e.emotion : undefined;
      this.update({
        avatarAction: {
          id,
          move: typeof e.move === 'string' ? e.move : undefined,
          gesture: typeof e.gesture === 'string' ? e.gesture : undefined,
          emotion,
          clip: typeof e.clip === 'string' ? e.clip : undefined,
        },
        ...(emotion ? { mood: emotion } : {}),
      });
      return;
    }

    if (kind === 'avatar_hud' && e.value !== undefined && e.value !== null) {
      const id = ++this.actionSeq;
      const rawKind = String(e.kind || 'status');
      const hudKind: PillBotHudKind =
        rawKind === 'clock' || rawKind === 'metric' || rawKind === 'timer' || rawKind === 'checkpoint'
          ? rawKind
          : 'status';
      const accent = Array.isArray(e.accent) && e.accent.length >= 3
        ? [Number(e.accent[0]), Number(e.accent[1]), Number(e.accent[2])] as [number, number, number]
        : undefined;
      const hud: PillBotHudOverlay = {
        id,
        kind: hudKind,
        title: typeof e.title === 'string' ? e.title : '',
        value: String(e.value),
        unit: typeof e.unit === 'string' ? e.unit : '',
        detail: typeof e.detail === 'string' ? e.detail : '',
        accent,
        startedAt: typeof performance !== 'undefined' ? performance.now() : Date.now(),
        durationMs: Math.max(1500, Math.min(15000, Number(e.durationMs || 5200))),
      };
      this.update({ avatarHud: hud });
      return;
    }

    if (kind === 'affect') {
      const id = ++this.actionSeq;
      const affect: AvatarAffectEvent = {
        id,
        valence: typeof e.valence === 'number' ? e.valence : undefined,
        arousal: typeof e.arousal === 'number' ? e.arousal : undefined,
        certainty: typeof e.certainty === 'number' ? e.certainty : undefined,
        objective: typeof e.objective === 'string' ? e.objective : undefined,
        emotion: typeof e.emotion === 'string' ? e.emotion : undefined,
        eyebrow_flash: typeof e.eyebrow_flash === 'boolean' ? e.eyebrow_flash : undefined,
        micro_expression: typeof e.micro_expression === 'string' ? e.micro_expression : undefined,
        head_tilt: typeof e.head_tilt === 'number' ? e.head_tilt : undefined,
        nod: typeof e.nod === 'boolean' ? e.nod : undefined,
        eye_contact_lock: typeof e.eye_contact_lock === 'boolean' ? e.eye_contact_lock : undefined,
      };
      this.update({ avatarAffect: affect });
      return;
    }

    if (kind === 'camera_state') {
      const cameraState: CameraState = {
        action: typeof e.action === 'string' ? e.action : undefined,
        awake: typeof e.awake === 'boolean' ? e.awake : null,
        sleeping: typeof e.sleeping === 'boolean' ? e.sleeping : undefined,
        camera: typeof e.camera === 'string' ? e.camera : undefined,
        estopLatched: typeof e.estopLatched === 'boolean' ? e.estopLatched : undefined,
        tracking: typeof e.tracking === 'boolean' ? e.tracking : undefined,
        scanning: typeof e.scanning === 'boolean' ? e.scanning : undefined,
        liveVision: typeof e.liveVision === 'boolean' ? e.liveVision : undefined,
        pose: typeof e.pose === 'object' && e.pose !== null ? (e.pose as CameraState['pose']) : undefined,
        ts: typeof e.ts === 'number' ? e.ts : Date.now() / 1000,
      };
      const patch: Partial<RuntimeSnapshot> = { cameraState };
      if (typeof e.estopLatched === 'boolean') {
        patch.estop = { ...this.state.estop, active: e.estopLatched, updatedAt: Date.now() };
      }
      this.update(patch);
      return;
    }

    if (kind === 'vision_obs' && typeof e.label === 'string' && e.label) {
      const visionObs: VisionObservation = {
        label: e.label,
        frameId: typeof e.frameId === 'number' ? e.frameId : undefined,
        question: typeof e.question === 'string' ? e.question : undefined,
        ts: typeof e.ts === 'number' ? e.ts : Date.now() / 1000,
      };
      this.update({ visionObs });
      return;
    }

    if (kind === 'browser' && typeof e.url === 'string' && e.url) {
      this.openBrowserUrl(e.url);
      return;
    }

    if (kind === 'estop') {
      this.setEStop({
        active: Boolean(e.active ?? e.latched),
        reason: typeof e.reason === 'string' ? e.reason : undefined,
        updatedAt: Date.now(),
      });
    }
  }

  private recordActivity(kind: string, text: string): void {
    const prev = this.state.activity[0];
    if (prev && prev.kind === kind && prev.text === text) return;
    const entry = {
      id: ++this.actionSeq,
      at: new Date().toLocaleTimeString(),
      kind,
      text,
    };
    this.update({ activity: [entry, ...this.state.activity].slice(0, 80) });
  }

  navigate(page: string): void {
    if (!page || page === this.state.activePage) return;
    const previousPage = this.state.activePage !== 'settings' ? this.state.activePage : this.state.previousPage;
    rememberPage(page);
    this.update({ activePage: page, previousPage });
  }

  setSession(sessionId: string | null): void {
    if (sessionId !== this.state.activeSessionId) this.update({ activeSessionId: sessionId, browserUrl: null, avatarAction: null, avatarAffect: null, mood: 'neutral' });
  }

  setConnection(connection: ConnectionStatus): void {
    this.update({ connection });
  }

  setEStop(estop: EStopSnapshot): void {
    this.update({ estop });
  }

  setPendingApprovals(count: number): void {
    this.update({ pendingApprovals: Math.max(0, count) });
  }

  setVoiceState(patch: Partial<Pick<RuntimeSnapshot, 'liveVoice' | 'voicePhase' | 'voiceMuted' | 'voiceLevel' | 'voiceError' | 'micActive' | 'mood'>>): void {
    this.update(patch);
  }

  finishBrowserRequest(seq: number): void {
    if (this.state.browserRequestSeq === seq) this.update({ browserUrl: null });
  }

  openBrowserUrl(url: string): void {
    const trimmed = url.trim();
    if (!trimmed) return;
    this.update({
      browserUrl: trimmed,
      browserRequestSeq: this.state.browserRequestSeq + 1,
    });
  }

  revealWorkspacePath(path: string): void {
    const trimmed = path.trim();
    if (!trimmed) return;
    this.update({
      revealPath: { path: trimmed, seq: (this.state.revealPath?.seq ?? 0) + 1 },
    });
  }

  clearRevealPath(): void {
    if (!this.state.revealPath) return;
    this.update({ revealPath: null });
  }

  markExtensionFailed(extensionId: string, errorMessage: string): void {
    this.update({
      failedExtensions: { ...this.state.failedExtensions, [extensionId]: errorMessage },
    });
  }

  clearExtensionFailure(extensionId: string): void {
    if (!(extensionId in this.state.failedExtensions)) return;
    const next = { ...this.state.failedExtensions };
    delete next[extensionId];
    this.update({ failedExtensions: next });
  }
}
