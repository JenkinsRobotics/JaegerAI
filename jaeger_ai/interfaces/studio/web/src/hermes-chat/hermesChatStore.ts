/**
 * Isolated per-session state store and canonical Gateway transport controller
 * for Jaeger Studio's Hermes-inspired Chat v2 tab.
 *
 * Design principles (adopted from Hermes v1.0.0 SessionView + Jaeger canonical WS):
 * - Every session owns its own completely isolated slice (`Map<string, HermesSessionSlice>`):
 *   a background streaming session can never paint into or mark another open tab busy.
 * - Flat chronological message model (no brittle user/assistant pair merging), explicitly
 *   separating background routine broadcasts (`source === "routine"`) and voice turns.
 * - Uses canonical `/v1/rpc/ws` (`studioWsBridge`) on local/desktop and seamlessly falls back
 *   to same-origin Gateway HTTP/SSE on remote Tailnet HTTPS origins.
 */

import type { ApprovalDecision, PendingPromptEntry, PromptAttachment, StoredMessageRecord } from "@jaeger/ui-protocol";
import { api } from "../api";
import {
  studioWsBridge,
  toGatewaySessionId,
  toStudioSessionId,
  type StudioWsStateSnapshot,
} from "../canonical/studioWsBridge";
import { isStudioCanonicalWsEnabled } from "../canonical/wsTransportFlag";
import type { GatewayActivityEvent, GatewayStreamCallbacks } from "../gatewayStreamManager";
import type { BotContact } from "../product/UnifiedChatSidebar";
import type { ChatMedia, Model } from "../types";

export const HERMES_MAIN_SID = "sess_jaeger_chat";
const PINNED_STORAGE_KEY = "jaeger.hermes_chat.pinned.v1";
const TABS_STORAGE_KEY = "jaeger.hermes_chat.tabs.v1";
const ACTIVE_STORAGE_KEY = "jaeger.hermes_chat.active.v1";
const HIDE_ROUTINES_STORAGE_KEY = "jaeger.hermes_chat.hide_routines.v1";

async function apiMethod<T>(path: string, method: "PUT" | "PATCH" | "DELETE", body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: {
      "Content-Type": "application/json",
      "X-Jaeger-Request": "1",
    },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
  });
  const text = await response.text();
  const value = text ? (JSON.parse(text) as Record<string, unknown>) : {};
  if (!response.ok) {
    throw new Error(String(value.error || `Request failed (${response.status})`));
  }
  return value as T;
}

export type HermesToolStep = {
  callId: string;
  name: string;
  status: "running" | "completed" | "failed";
  summary?: string;
  output?: string;
  error?: string;
  durationMs?: number;
};

export type HermesMessage = {
  id: string;
  dbId?: number;
  role: "user" | "assistant" | "system";
  content: string;
  createdAt: number;
  requestId?: string;
  source?: string;
  botId?: string;
  routineId?: string;
  channel?: string;
  reasoning?: string;
  tools: HermesToolStep[];
  media: ChatMedia[];
  verdict?: string;
  error?: string;
};

export type HermesSessionSummary = {
  sessionId: string;
  title: string;
  updatedAt: number;
  running: boolean;
  isBotDm: boolean;
  botId?: string;
};

export type HermesSessionSlice = {
  sessionId: string;
  title: string;
  loaded: boolean;
  loading: boolean;
  messages: HermesMessage[];
  busy: boolean;
  turnStartedAt: number | null;
  activeRequestId: string;
  streamingText: string;
  streamingReasoning: string;
  streamingTools: HermesToolStep[];
  lastSeq: number;
  draft: string;
  attachments: PromptAttachment[];
  images: Array<{ name: string; url: string }>;
  error: string;
  unread: boolean;
};

export type HermesConnectionState = "ready" | "connecting" | "offline";

export type HermesChatSnapshot = {
  connection: HermesConnectionState;
  transport: "ws" | "http";
  sessions: HermesSessionSummary[];
  bots: BotContact[];
  models: Model[];
  activeModel: string;
  activeProvider: string;
  reasoningEffort: "low" | "medium" | "high";
  openTabs: string[];
  activeSessionId: string;
  pinnedIds: string[];
  hideRoutines: boolean;
  approvals: PendingPromptEntry[];
  slices: Record<string, HermesSessionSlice>;
};

export function isInternalSessionId(sid: string): boolean {
  const clean = sid.trim();
  return (
    clean === "sess_jaeger_agents" ||
    clean === "sess_jaeger_test" ||
    clean.startsWith("sess_job_") ||
    clean.startsWith("sess_subagent_") ||
    clean.startsWith("sess_auto_") ||
    clean.startsWith("sess_agent_")
  );
}

export function extractBotIdFromSession(sid: string): string | undefined {
  const clean = sid.trim();
  if (clean.startsWith("sess_bot_")) {
    return clean.slice("sess_bot_".length) || undefined;
  }
  return undefined;
}

function readJsonStorage<T>(key: string, fallback: T): T {
  if (typeof localStorage === "undefined") return fallback;
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return fallback;
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

function writeJsonStorage(key: string, value: unknown): void {
  if (typeof localStorage === "undefined") return;
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Ignore storage restrictions.
  }
}

function makeEmptySlice(sessionId: string, title = "New chat"): HermesSessionSlice {
  return {
    sessionId,
    title,
    loaded: false,
    loading: false,
    messages: [],
    busy: false,
    turnStartedAt: null,
    activeRequestId: "",
    streamingText: "",
    streamingReasoning: "",
    streamingTools: [],
    lastSeq: 0,
    draft: "",
    attachments: [],
    images: [],
    error: "",
    unread: false,
  };
}

export function storedRecordsToHermesMessages(records: StoredMessageRecord[]): HermesMessage[] {
  const out: HermesMessage[] = [];
  for (const row of records) {
    const role = row.role === "user" ? "user" : row.role === "assistant" ? "assistant" : "system";
    const meta = (row.metadata ?? {}) as Record<string, unknown>;
    if (role === "assistant" && meta.status === "running" && String(row.content || "").startsWith("Work started on ")) {
      continue;
    }
    const presentation = Array.isArray(meta.presentation)
      ? (meta.presentation as Array<Record<string, unknown>>)
      : [];
    const thinkingParts: string[] = [];
    const tools: HermesToolStep[] = [];
    for (const item of presentation) {
      const kind = String(item.type || "");
      if (kind === "thinking" && typeof item.text === "string" && item.text.trim()) {
        thinkingParts.push(item.text.trim());
      } else if (kind === "tool") {
        const name = String(item.name || item.tool || item.tool_name || "tool");
        const statusRaw = String(item.status || "completed").toLowerCase();
        const status: HermesToolStep["status"] =
          statusRaw === "failed" || statusRaw === "error" || item.ok === false
            ? "failed"
            : statusRaw === "running"
              ? "running"
              : "completed";
        tools.push({
          callId: String(item.callId || item.call_id || `${row.id}_${tools.length}`),
          name,
          status,
          summary: typeof item.summary === "string" ? item.summary : undefined,
          output: typeof item.output === "string" ? item.output : typeof item.preview === "string" ? item.preview : undefined,
          error: typeof item.error === "string" ? item.error : undefined,
          durationMs: typeof item.durationMs === "number" ? item.durationMs : typeof item.duration_ms === "number" ? item.duration_ms : undefined,
        });
      }
    }
    const media = Array.isArray(meta.media) ? (meta.media as ChatMedia[]) : [];
    const rawTs = typeof row.created_at === "number" ? row.created_at : 0;
    const createdAt = rawTs > 1_000_000_000_000 ? rawTs : rawTs > 0 ? rawTs * 1000 : Date.now();
    out.push({
      id: `msg_${row.id}`,
      dbId: row.id,
      role,
      content: String(row.content || ""),
      createdAt,
      requestId: String(row.request_id || meta.request_id || "") || undefined,
      source: typeof meta.source === "string" ? meta.source : undefined,
      botId: typeof meta.bot_id === "string" ? meta.bot_id : undefined,
      routineId: typeof meta.routine_id === "string" ? meta.routine_id : undefined,
      channel: typeof meta.channel === "string" ? meta.channel : meta.voice_mode ? "voice" : undefined,
      reasoning: thinkingParts.length ? thinkingParts.join("\n\n") : undefined,
      tools,
      media,
      verdict: typeof meta.verdict === "string" ? meta.verdict : undefined,
      error: typeof meta.error === "string" ? meta.error : undefined,
    });
  }
  return out;
}

class HermesChatController {
  private listeners = new Set<() => void>();
  private mounted = false;
  private unsubWsState: (() => void) | null = null;
  private unsubApprovals: (() => void) | null = null;
  private unsubSnapshot: (() => void) | null = null;
  private attachedSessions = new Set<string>();
  private pollTimer: ReturnType<typeof setInterval> | null = null;

  private state: HermesChatSnapshot = {
    connection: "connecting",
    transport: "ws",
    sessions: [],
    bots: [],
    models: [],
    activeModel: "",
    activeProvider: "",
    reasoningEffort: "medium",
    openTabs: [],
    activeSessionId: "",
    pinnedIds: [HERMES_MAIN_SID],
    hideRoutines: false,
    approvals: [],
    slices: {},
  };

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getSnapshot = (): HermesChatSnapshot => this.state;

  private emit(): void {
    this.state = { ...this.state, slices: { ...this.state.slices } };
    for (const fn of [...this.listeners]) {
      try {
        fn();
      } catch {
        // Isolate subscriber exceptions.
      }
    }
  }

  private mutateSlice(sid: string, fn: (slice: HermesSessionSlice) => HermesSessionSlice): void {
    const cur = this.state.slices[sid] ?? makeEmptySlice(sid);
    this.state.slices = { ...this.state.slices, [sid]: fn(cur) };
    this.emit();
  }

  private persistUiState(): void {
    writeJsonStorage(PINNED_STORAGE_KEY, this.state.pinnedIds);
    writeJsonStorage(TABS_STORAGE_KEY, this.state.openTabs);
    writeJsonStorage(ACTIVE_STORAGE_KEY, this.state.activeSessionId);
    writeJsonStorage(HIDE_ROUTINES_STORAGE_KEY, this.state.hideRoutines);
  }

  private wsCallbacks(): GatewayStreamCallbacks {
    return {
      getActiveSession: () => (this.state.activeSessionId ? toStudioSessionId(this.state.activeSessionId) : ""),
      isStreaming: (studioSid) => {
        const sid = toGatewaySessionId(studioSid) || studioSid;
        return Boolean(this.state.slices[sid]?.busy);
      },
      getLastSeq: (studioSid) => {
        const sid = toGatewaySessionId(studioSid) || studioSid;
        return this.state.slices[sid]?.lastSeq ?? 0;
      },
      setLastSeq: (studioSid, seq) => {
        const sid = toGatewaySessionId(studioSid) || studioSid;
        const cur = this.state.slices[sid];
        if (cur && seq > cur.lastSeq) {
          this.mutateSlice(sid, (s) => ({ ...s, lastSeq: seq }));
        }
      },
      onRunStarted: (studioSid, requestId, prompt) => {
        const sid = toGatewaySessionId(studioSid) || studioSid;
        this.mutateSlice(sid, (s) => {
          const alreadyHasUser =
            Boolean(requestId && s.messages.some((m) => m.role === "user" && m.requestId === requestId)) ||
            (Boolean(prompt) && s.messages.at(-1)?.role === "user" && s.messages.at(-1)?.content === prompt);
          const nextMsgs =
            prompt && !alreadyHasUser
              ? [
                  ...s.messages,
                  {
                    id: `opt_${requestId || Date.now()}`,
                    role: "user" as const,
                    content: prompt,
                    createdAt: Date.now(),
                    requestId: requestId || undefined,
                    tools: [],
                    media: [],
                  },
                ]
              : s.messages;
          return {
            ...s,
            messages: nextMsgs,
            busy: true,
            turnStartedAt: s.turnStartedAt ?? Date.now(),
            activeRequestId: requestId || s.activeRequestId,
            streamingText: "",
            streamingReasoning: "",
            streamingTools: [],
            error: "",
          };
        });
        this.syncSessionRunningFlag(sid, true);
      },
      onTextDelta: (studioSid, requestId, delta) => {
        if (!delta) return;
        const sid = toGatewaySessionId(studioSid) || studioSid;
        this.mutateSlice(sid, (s) => ({
          ...s,
          busy: true,
          turnStartedAt: s.turnStartedAt ?? Date.now(),
          activeRequestId: requestId || s.activeRequestId,
          streamingText: s.streamingText + delta,
        }));
      },
      onRunFinished: (studioSid, requestId, result) => {
        const sid = toGatewaySessionId(studioSid) || studioSid;
        this.mutateSlice(sid, (s) => {
          const finalText = (result.content ?? s.streamingText ?? "").trim();
          const finalMsg: HermesMessage | null =
            finalText || result.error || s.streamingTools.length > 0
              ? {
                  id: `fin_${requestId || Date.now()}`,
                  role: "assistant",
                  content: finalText,
                  createdAt: Date.now(),
                  requestId: requestId || s.activeRequestId || undefined,
                  reasoning: s.streamingReasoning.trim() || undefined,
                  tools: s.streamingTools.map((t) => (t.status === "running" ? { ...t, status: "completed" as const } : t)),
                  media: [],
                  verdict: result.outcome,
                  error: result.error,
                }
              : null;
          const nextMsgs = finalMsg ? [...s.messages, finalMsg] : s.messages;
          return {
            ...s,
            messages: nextMsgs,
            busy: false,
            turnStartedAt: null,
            activeRequestId: "",
            streamingText: "",
            streamingReasoning: "",
            streamingTools: [],
            unread: this.state.activeSessionId !== sid ? true : s.unread,
          };
        });
        this.syncSessionRunningFlag(sid, false);
        void this.loadSessionMessages(sid).catch(() => undefined);
        void this.refreshSessions().catch(() => undefined);
      },
      onBotEvent: () => {
        void this.refreshBots().catch(() => undefined);
      },
    };
  }

  private handleActivity = (ev: GatewayActivityEvent): void => {
    const sid = toGatewaySessionId(ev.sessionId) || ev.sessionId;
    if (!sid) return;
    if (ev.type === "thinking.delta") {
      const delta = String(ev.payload.delta || "");
      if (!delta) return;
      this.mutateSlice(sid, (s) => ({
        ...s,
        busy: true,
        turnStartedAt: s.turnStartedAt ?? Date.now(),
        streamingReasoning: s.streamingReasoning + delta,
      }));
      return;
    }
    if (ev.type === "tool.started") {
      const callId = String(ev.payload.call_id || `tool_${Date.now()}`);
      const name = String(ev.payload.tool_name || ev.payload.tool || "tool");
      const summary = typeof ev.payload.summary === "string" ? ev.payload.summary : undefined;
      this.mutateSlice(sid, (s) => {
        const exists = s.streamingTools.some((t) => t.callId === callId);
        const nextTools = exists
          ? s.streamingTools
          : [...s.streamingTools, { callId, name, status: "running" as const, summary }];
        return { ...s, busy: true, turnStartedAt: s.turnStartedAt ?? Date.now(), streamingTools: nextTools };
      });
      return;
    }
    if (ev.type === "tool.completed" || ev.type === "tool.failed") {
      const callId = String(ev.payload.call_id || "");
      const name = String(ev.payload.tool_name || ev.payload.tool || "tool");
      const failed = ev.type === "tool.failed" || ev.payload.ok === false || Boolean(ev.payload.error);
      this.mutateSlice(sid, (s) => {
        let matched = false;
        const nextTools = s.streamingTools.map((t) => {
          if ((callId && t.callId === callId) || (!callId && t.name === name && t.status === "running")) {
            matched = true;
            return {
              ...t,
              status: failed ? ("failed" as const) : ("completed" as const),
              output: typeof ev.payload.output === "string" ? ev.payload.output : t.output,
              error: typeof ev.payload.error === "string" ? ev.payload.error : t.error,
              durationMs: typeof ev.payload.duration_ms === "number" ? ev.payload.duration_ms : t.durationMs,
            };
          }
          return t;
        });
        if (!matched) {
          nextTools.push({
            callId: callId || `tool_${Date.now()}`,
            name,
            status: failed ? "failed" : "completed",
            output: typeof ev.payload.output === "string" ? ev.payload.output : undefined,
            error: typeof ev.payload.error === "string" ? ev.payload.error : undefined,
            durationMs: typeof ev.payload.duration_ms === "number" ? ev.payload.duration_ms : undefined,
          });
        }
        return { ...s, streamingTools: nextTools };
      });
    }
  };

  private syncSessionRunningFlag(sid: string, running: boolean): void {
    const idx = this.state.sessions.findIndex((s) => s.sessionId === sid);
    if (idx < 0 || this.state.sessions[idx]!.running === running) return;
    const next = [...this.state.sessions];
    next[idx] = { ...next[idx]!, running };
    this.state.sessions = next;
    this.emit();
  }

  private applyWsState = (snap: StudioWsStateSnapshot): void => {
    const conn: HermesConnectionState =
      snap.helloCompleted && snap.connectionState === "connected"
        ? "ready"
        : snap.connectionState === "connecting" ||
            snap.connectionState === "reconnecting" ||
            snap.connectionState === "connected"
          ? "connecting"
          : "offline";
    if (this.state.connection !== conn) {
      this.state.connection = conn;
      this.emit();
    }
  };

  private ensureAttached(sid: string): void {
    if (!isStudioCanonicalWsEnabled()) return;
    if (this.attachedSessions.has(sid)) return;
    this.attachedSessions.add(sid);
    studioWsBridge.attachSession(toStudioSessionId(sid), this.wsCallbacks(), this.handleActivity);
  }

  mount(): void {
    if (this.mounted) return;
    this.mounted = true;

    const savedPinned = readJsonStorage<string[]>(PINNED_STORAGE_KEY, [HERMES_MAIN_SID]);
    const savedTabs = readJsonStorage<string[]>(TABS_STORAGE_KEY, []);
    const savedActive = readJsonStorage<string>(ACTIVE_STORAGE_KEY, "");
    const savedHideRoutines = readJsonStorage<boolean>(HIDE_ROUTINES_STORAGE_KEY, false);
    const wsMode = isStudioCanonicalWsEnabled();

    this.state = {
      ...this.state,
      transport: wsMode ? "ws" : "http",
      pinnedIds: Array.from(new Set([HERMES_MAIN_SID, ...savedPinned.filter((id) => typeof id === "string" && id.trim())])),
      openTabs: savedTabs.filter((id) => typeof id === "string" && id.trim() && !isInternalSessionId(id)),
      activeSessionId: savedActive && !isInternalSessionId(savedActive) ? savedActive : "",
      hideRoutines: Boolean(savedHideRoutines),
      approvals: studioWsBridge.getPendingApprovals(),
    };

    if (wsMode) {
      this.applyWsState(studioWsBridge.getStateSnapshot());
      this.unsubWsState = studioWsBridge.subscribeState(this.applyWsState);
      this.unsubApprovals = studioWsBridge.subscribeApprovals((rows) => {
        this.state.approvals = rows;
        this.emit();
      });
      this.unsubSnapshot = studioWsBridge.onSnapshotRequired((studioSid) => {
        const sid = toGatewaySessionId(studioSid) || studioSid;
        if (sid && this.state.slices[sid]) {
          void this.loadSessionMessages(sid).catch(() => undefined);
        }
      });
    }

    this.emit();
    void this.bootstrap();

    this.pollTimer = setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      void this.refreshBots().catch(() => undefined);
    }, 12_000);
  }

  unmount(): void {
    if (!this.mounted) return;
    this.mounted = false;
    this.unsubWsState?.();
    this.unsubWsState = null;
    this.unsubApprovals?.();
    this.unsubApprovals = null;
    this.unsubSnapshot?.();
    this.unsubSnapshot = null;
    if (this.pollTimer !== null) {
      clearInterval(this.pollTimer);
      this.pollTimer = null;
    }
    for (const sid of [...this.attachedSessions]) {
      studioWsBridge.detachSession(toStudioSessionId(sid));
    }
    this.attachedSessions.clear();
  }

  async bootstrap(): Promise<void> {
    await Promise.allSettled([this.refreshModels(), this.refreshBots(), this.refreshSessions()]);

    let target = this.state.activeSessionId;
    if (!target || !this.state.sessions.some((s) => s.sessionId === target)) {
      const main = this.state.sessions.find((s) => s.sessionId === HERMES_MAIN_SID);
      target = main?.sessionId || this.state.sessions[0]?.sessionId || "";
    }
    if (!target) {
      await this.createNewChat();
      return;
    }
    await this.selectSession(target);
  }

  async refreshModels(): Promise<void> {
    const res = await api<{
      active?: string;
      routing?: { primary?: string; reasoning_effort?: string };
      models?: Model[];
    }>("/v1/models");
    const list = (res.models || []).map((row) => ({ ...row, source: row.provider || row.source || "Gateway" }));
    const active = String(res.active || res.routing?.primary || "").trim();
    const matched = list.find((m) => m.id === active);
    const effort = res.routing?.reasoning_effort;
    this.state.models = list;
    this.state.activeModel = active || this.state.activeModel;
    this.state.activeProvider = String(matched?.provider || this.state.activeProvider || "");
    if (effort === "low" || effort === "medium" || effort === "high") {
      this.state.reasoningEffort = effort;
    }
    this.emit();
  }

  async selectModel(modelId: string): Promise<void> {
    const clean = modelId.trim();
    if (!clean) return;
    const res = await api<{ active?: string; routing?: { primary?: string } }>("/v1/models/select", { model: clean });
    const nextModel = String(res.active || res.routing?.primary || clean).trim();
    const matched = this.state.models.find((m) => m.id === nextModel);
    this.state.activeModel = nextModel;
    this.state.activeProvider = String(matched?.provider || this.state.activeProvider || "");
    this.emit();
  }

  async setReasoningEffort(effort: "low" | "medium" | "high"): Promise<void> {
    this.state.reasoningEffort = effort;
    this.emit();
    try {
      await apiMethod("/v1/models/routing", "PUT", { reasoning_effort: effort });
    } catch {
      await this.refreshModels().catch(() => undefined);
    }
  }

  async refreshBots(): Promise<void> {
    const res = await api<{ bots?: BotContact[] }>("/v1/bots");
    if (Array.isArray(res.bots)) {
      this.state.bots = res.bots;
      this.emit();
    }
  }

  async refreshSessions(): Promise<void> {
    const wsMode = isStudioCanonicalWsEnabled();
    if (wsMode) {
      try {
        const handles = await studioWsBridge.listSessions(100);
        const mapped: HermesSessionSummary[] = handles
          .filter((h) => !isInternalSessionId(h.session_id))
          .map((h) => {
            const botId = extractBotIdFromSession(h.session_id);
            const rawUpdated = typeof h.updated_at === "number" ? h.updated_at : Date.now() / 1000;
            return {
              sessionId: h.session_id,
              title: h.session_id === HERMES_MAIN_SID ? "Jaeger (Main)" : h.title || "New chat",
              updatedAt: rawUpdated > 1_000_000_000_000 ? rawUpdated : rawUpdated * 1000,
              running:
                h.execution_state === "running" ||
                h.execution_state === "waiting_approval" ||
                h.execution_state === "recovering",
              isBotDm: Boolean(botId),
              botId,
            };
          });
        this.state.sessions = mapped;
        this.state.connection = "ready";
        this.emit();
        return;
      } catch {
        this.state.connection = "offline";
        this.emit();
        return;
      }
    }

    try {
      const res = await api<{ sessions?: Array<{ session_id: string; title?: string; updated_at?: number }> }>(
        "/v1/sessions?limit=100",
      );
      const mapped: HermesSessionSummary[] = (res.sessions || [])
        .filter((s) => s.session_id && !isInternalSessionId(s.session_id))
        .map((s) => {
          const botId = extractBotIdFromSession(s.session_id);
          const ts = Number(s.updated_at || Date.now() / 1000);
          return {
            sessionId: s.session_id,
            title: s.session_id === HERMES_MAIN_SID ? "Jaeger (Main)" : s.title || "New chat",
            updatedAt: ts > 1_000_000_000_000 ? ts : ts * 1000,
            running: false,
            isBotDm: Boolean(botId),
            botId,
          };
        });
      this.state.sessions = mapped;
      this.state.connection = "ready";
      this.emit();
    } catch {
      this.state.connection = "offline";
      this.emit();
    }
  }

  async loadSessionMessages(sid: string): Promise<void> {
    const clean = sid.trim();
    if (!clean) return;
    const summary = this.state.sessions.find((s) => s.sessionId === clean);
    this.mutateSlice(clean, (s) => ({
      ...s,
      title: summary?.title || s.title,
      loading: !s.loaded,
      error: "",
    }));

    if (isStudioCanonicalWsEnabled()) {
      this.ensureAttached(clean);
      const snap = await studioWsBridge.resumeSessionWithMessages(toStudioSessionId(clean), 200);
      const messages = storedRecordsToHermesMessages(snap.messages ?? []);
      const running =
        snap.handle.execution_state === "running" ||
        snap.handle.execution_state === "waiting_approval" ||
        snap.handle.execution_state === "recovering";
      this.mutateSlice(clean, (s) => ({
        ...s,
        title: clean === HERMES_MAIN_SID ? "Jaeger (Main)" : snap.handle.title || s.title,
        loaded: true,
        loading: false,
        messages,
        busy: running,
        turnStartedAt: running ? s.turnStartedAt ?? Date.now() : null,
        lastSeq: Math.max(s.lastSeq, snap.latest_seq),
        error: "",
      }));
      this.syncSessionRunningFlag(clean, running);
      return;
    }

    const res = await api<{ messages?: StoredMessageRecord[] }>(
      `/v1/sessions/${encodeURIComponent(clean)}/messages?page=latest&limit=200`,
    );
    const messages = storedRecordsToHermesMessages(res.messages ?? []);
    this.mutateSlice(clean, (s) => ({
      ...s,
      loaded: true,
      loading: false,
      messages,
      error: "",
    }));
  }

  async selectSession(sid: string): Promise<void> {
    const clean = sid.trim();
    if (!clean) return;
    const nextTabs = this.state.openTabs.includes(clean) ? this.state.openTabs : [...this.state.openTabs, clean];
    this.state.openTabs = nextTabs;
    this.state.activeSessionId = clean;
    if (!this.state.slices[clean]) {
      const summary = this.state.sessions.find((s) => s.sessionId === clean);
      this.state.slices[clean] = makeEmptySlice(clean, summary?.title || "New chat");
    } else if (this.state.slices[clean]!.unread) {
      this.state.slices[clean] = { ...this.state.slices[clean]!, unread: false };
    }
    this.persistUiState();
    this.emit();
    try {
      await this.loadSessionMessages(clean);
    } catch (err) {
      this.mutateSlice(clean, (s) => ({ ...s, loading: false, error: (err as Error).message || "Failed to load session." }));
    }
  }

  async createNewChat(title = "New chat"): Promise<string> {
    if (isStudioCanonicalWsEnabled()) {
      const snap = await studioWsBridge.createSession(title);
      const sid = snap.handle.session_id;
      const summary: HermesSessionSummary = {
        sessionId: sid,
        title: snap.handle.title || title,
        updatedAt: Date.now(),
        running: false,
        isBotDm: false,
      };
      this.state.sessions = [summary, ...this.state.sessions.filter((s) => s.sessionId !== sid)];
      this.state.slices[sid] = {
        ...makeEmptySlice(sid, summary.title),
        loaded: true,
        messages: storedRecordsToHermesMessages(snap.messages ?? []),
        lastSeq: snap.latest_seq,
      };
      await this.selectSession(sid);
      return sid;
    }

    const res = await api<{ session?: { session_id?: string; title?: string } }>("/v1/sessions", { title });
    const sid = String(res.session?.session_id || "").trim();
    if (!sid) throw new Error("Gateway did not return a session id.");
    const summary: HermesSessionSummary = {
      sessionId: sid,
      title: res.session?.title || title,
      updatedAt: Date.now(),
      running: false,
      isBotDm: false,
    };
    this.state.sessions = [summary, ...this.state.sessions.filter((s) => s.sessionId !== sid)];
    this.state.slices[sid] = { ...makeEmptySlice(sid, summary.title), loaded: true };
    await this.selectSession(sid);
    return sid;
  }

  async openBotChat(botId: string): Promise<void> {
    const clean = botId.trim().toLowerCase();
    if (!clean) return;
    const bot = this.state.bots.find((b) => b.bot_id === clean);
    const label = bot ? `${bot.name}` : `@${clean}`;
    if (isStudioCanonicalWsEnabled()) {
      const snap = await studioWsBridge.ensureBotSession(clean, `Direct · ${label}`);
      const sid = snap.handle.session_id;
      if (!this.state.sessions.some((s) => s.sessionId === sid)) {
        this.state.sessions = [
          {
            sessionId: sid,
            title: snap.handle.title || `Direct · ${label}`,
            updatedAt: Date.now(),
            running: false,
            isBotDm: true,
            botId: clean,
          },
          ...this.state.sessions,
        ];
      }
      await this.selectSession(sid);
      return;
    }

    const res = await api<{ session_id?: string }>(`/v1/bots/${encodeURIComponent(clean)}/messages?limit=80`);
    const sid = String(res.session_id || `sess_bot_${clean}`);
    await this.refreshSessions();
    await this.selectSession(sid);
  }

  closeTab(sid: string): void {
    const nextTabs = this.state.openTabs.filter((id) => id !== sid);
    this.state.openTabs = nextTabs;
    if (this.state.activeSessionId === sid) {
      const fallback = nextTabs.at(-1) || HERMES_MAIN_SID;
      this.state.activeSessionId = fallback;
      if (!nextTabs.includes(fallback)) {
        this.state.openTabs = [fallback];
      }
      void this.loadSessionMessages(fallback).catch(() => undefined);
    }
    this.persistUiState();
    this.emit();
  }

  togglePin(sid: string): void {
    if (sid === HERMES_MAIN_SID) return;
    const has = this.state.pinnedIds.includes(sid);
    this.state.pinnedIds = has ? this.state.pinnedIds.filter((id) => id !== sid) : [...this.state.pinnedIds, sid];
    this.persistUiState();
    this.emit();
  }

  toggleHideRoutines(): void {
    this.state.hideRoutines = !this.state.hideRoutines;
    this.persistUiState();
    this.emit();
  }

  async deleteSession(sid: string): Promise<void> {
    if (sid === HERMES_MAIN_SID || sid.startsWith("sess_bot_")) return;
    await apiMethod(`/v1/sessions/${encodeURIComponent(sid)}`, "DELETE");
    this.state.sessions = this.state.sessions.filter((s) => s.sessionId !== sid);
    this.state.pinnedIds = this.state.pinnedIds.filter((id) => id !== sid);
    const nextSlices = { ...this.state.slices };
    delete nextSlices[sid];
    this.state.slices = nextSlices;
    this.closeTab(sid);
  }

  dismissError(sid: string): void {
    this.mutateSlice(sid, (s) => ({ ...s, error: "" }));
  }

  setDraft(sid: string, draft: string): void {
    this.mutateSlice(sid, (s) => ({ ...s, draft }));
  }

  addAttachments(sid: string, added: PromptAttachment[]): void {
    if (!added.length) return;
    this.mutateSlice(sid, (s) => ({ ...s, attachments: [...s.attachments, ...added].slice(0, 8) }));
  }

  removeAttachment(sid: string, index: number): void {
    this.mutateSlice(sid, (s) => ({ ...s, attachments: s.attachments.filter((_, i) => i !== index) }));
  }

  addImages(sid: string, added: Array<{ name: string; url: string }>): void {
    if (!added.length) return;
    this.mutateSlice(sid, (s) => ({ ...s, images: [...s.images, ...added].slice(0, 6) }));
  }

  removeImage(sid: string, index: number): void {
    this.mutateSlice(sid, (s) => ({ ...s, images: s.images.filter((_, i) => i !== index) }));
  }

  async sendMessage(sid: string, steer = false): Promise<void> {
    const slice = this.state.slices[sid];
    if (!slice) return;
    const text = slice.draft.trim();
    const files = [...slice.attachments];
    const imgs = [...slice.images];
    if (!text && !files.length && !imgs.length) return;

    const studioSid = toStudioSessionId(sid);
    this.mutateSlice(sid, (s) => ({ ...s, draft: "", attachments: [], images: [], error: "" }));

    if (isStudioCanonicalWsEnabled()) {
      this.ensureAttached(sid);
      try {
        if (steer && slice.busy && !files.length && !imgs.length) {
          await studioWsBridge.steerTurn(studioSid, text);
          return;
        }
        const imagePayloads = imgs.map((img) => img.url.split(",", 2)[1]).filter(Boolean);
        const res = await studioWsBridge.submitTurn({
          studioSessionId: studioSid,
          prompt: text,
          images: imagePayloads,
          attachments: files,
        });
        if (!res.queued) {
          this.mutateSlice(sid, (s) => {
            const exists = s.messages.some((m) => m.role === "user" && m.requestId === res.requestId);
            const userMsg: HermesMessage = {
              id: `opt_${res.requestId}`,
              role: "user",
              content: text || `Attached ${files.map((f) => f.name).join(", ")}`,
              createdAt: Date.now(),
              requestId: res.requestId,
              tools: [],
              media: [],
            };
            return {
              ...s,
              messages: exists ? s.messages : [...s.messages, userMsg],
              busy: true,
              turnStartedAt: s.turnStartedAt ?? Date.now(),
              activeRequestId: res.requestId,
              streamingText: "",
              streamingReasoning: "",
              streamingTools: [],
            };
          });
          this.syncSessionRunningFlag(sid, true);
        }
      } catch (err) {
        this.mutateSlice(sid, (s) => ({
          ...s,
          draft: s.draft || text,
          attachments: s.attachments.length ? s.attachments : files,
          images: s.images.length ? s.images : imgs,
          error: (err as Error).message || "Failed to send message.",
        }));
      }
      return;
    }

    // Remote Tailnet HTTPS fallback via Gateway REST /v1/chat
    const optId = `http_${Date.now()}`;
    this.mutateSlice(sid, (s) => ({
      ...s,
      messages: [
        ...s.messages,
        { id: optId, role: "user", content: text, createdAt: Date.now(), tools: [], media: [] },
      ],
      busy: true,
      turnStartedAt: Date.now(),
      streamingText: "",
      streamingReasoning: "",
      streamingTools: [],
    }));
    try {
      await api("/v1/chat", {
        session_id: sid,
        prompt: text,
        images: imgs.map((i) => i.url.split(",", 2)[1]).filter(Boolean),
      });
      await this.loadSessionMessages(sid);
      this.mutateSlice(sid, (s) => ({ ...s, busy: false, turnStartedAt: null }));
    } catch (err) {
      this.mutateSlice(sid, (s) => ({
        ...s,
        busy: false,
        turnStartedAt: null,
        error: (err as Error).message || "Failed to send message.",
      }));
    }
  }

  async stopTurn(sid: string): Promise<void> {
    if (isStudioCanonicalWsEnabled()) {
      await studioWsBridge.stopTurn(toStudioSessionId(sid));
      return;
    }
    await api(`/v1/sessions/${encodeURIComponent(sid)}/cancel`, {});
    this.mutateSlice(sid, (s) => ({ ...s, busy: false, turnStartedAt: null }));
  }

  async respondApproval(entry: PendingPromptEntry, decision: ApprovalDecision): Promise<void> {
    await studioWsBridge.respondApproval(entry.prompt_id, decision);
  }
}

export const hermesChatStore = new HermesChatController();
