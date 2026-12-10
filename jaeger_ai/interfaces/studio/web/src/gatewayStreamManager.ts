import { api } from "./api";
import { studioWsBridge } from "./canonical/studioWsBridge";
import { isStudioCanonicalWsEnabled } from "./canonical/wsTransportFlag";
import { parseSafeJson } from "./ErrorBoundary";
import type { ChatMedia, Turn } from "./types";

type RawGatewayMessage = {
  id: number;
  role: string;
  content: string;
  created_at?: number;
  metadata?: { request_id?: string; verdict?: string; status?: string; media?: ChatMedia[] };
};

export function gatewayMessagesToTurns(records: RawGatewayMessage[]): Turn[] {
  const result: Turn[] = [];
  let pendingUsers: RawGatewayMessage[] = [];
  for (const row of records) {
    if (row.role === "user") {
      pendingUsers.push(row);
    } else if (row.role === "assistant") {
      const meta = row.metadata || {};
      if (meta.status === "running" && String(row.content || "").startsWith("Work started on ")) {
        continue;
      }
      const verdict = meta.verdict || "";
      const outcome =
        verdict === "error" || verdict === "failed" || verdict === "budget_exhausted"
          ? "failed"
          : verdict === "loop_halted"
            ? "interrupted"
            : "completed";
      result.push({
        id: row.id,
        user_message_ids: pendingUsers.map(u => u.id),
        request_id: meta.request_id || "",
        user: pendingUsers.map(u => u.content).join("\n\n"),
        answer: row.content || "",
        media: meta.media || [],
        outcome,
      });
      pendingUsers = [];
    }
  }
  return result;
}

export async function fetchGatewayMessages(sessionId: string): Promise<Turn[] | null> {
  if (!sessionId.startsWith("gateway-")) return null;
  const gwSid = sessionId.slice("gateway-".length);
  if (!gwSid) return null;
  try {
    const res = await api<{ ok?: boolean; messages?: RawGatewayMessage[] }>(
      `/v1/sessions/${encodeURIComponent(gwSid)}/messages?page=latest`,
    );
    return Array.isArray(res?.messages) ? gatewayMessagesToTurns(res.messages) : null;
  } catch {
    return null;
  }
}

export interface GatewayStreamCallbacks {
  getLastSeq: (sessionId: string) => number;
  setLastSeq: (sessionId: string, seq: number) => void;
  isStreaming: (sessionId: string) => boolean;
  getActiveSession: () => string;
  onRunStarted: (sessionId: string, requestId: string, prompt: string) => void;
  onTextDelta: (sessionId: string, requestId: string, delta: string) => void;
  onRunFinished: (
    sessionId: string,
    requestId: string,
    opts: { content?: string; outcome: string; error?: string },
  ) => void;
  onBotEvent: () => void;
}

export type GatewayActivityType =
  | "run.started"
  | "thinking.delta"
  | "tool.started"
  | "tool.completed"
  | "tool.failed"
  | "vision.observation"
  | "run.completed"
  | "run.cancelled"
  | "run.failed";

export interface GatewayActivityEvent {
  type: GatewayActivityType;
  sessionId: string;
  payload: Record<string, unknown>;
}

const activityListeners = new Set<(ev: GatewayActivityEvent) => void>();

export function subscribeGatewayActivity(listener: (ev: GatewayActivityEvent) => void): () => void {
  activityListeners.add(listener);
  return () => { activityListeners.delete(listener); };
}

function emitGatewayActivity(ev: GatewayActivityEvent): void {
  for (const fn of [...activityListeners]) {
    try { fn(ev); } catch { /* isolate */ }
  }
}

interface ManagedGatewayStream {
  sessionId: string;
  gwSid: string;
  es: EventSource | null;
  retryTimer: number | null;
  backoffMs: number;
  closed: boolean;
}

const gatewayStreams = new Map<string, ManagedGatewayStream>();

function parseGatewayFrame(ev: Event): Record<string, unknown> {
  const me = ev as MessageEvent;
  const raw = parseSafeJson<Record<string, unknown>>(me.data, {});
  if (!raw || typeof raw !== "object") return {};
  const payload = raw.payload;
  const merged = payload && typeof payload === "object" && !Array.isArray(payload)
    ? { ...raw, ...(payload as Record<string, unknown>) }
    : raw;
  const lastId = Number(me.lastEventId || merged.seq || 0);
  if (Number.isFinite(lastId) && lastId > 0) merged.__seq = lastId;
  return merged;
}

function openStreamConnection(entry: ManagedGatewayStream, cb: GatewayStreamCallbacks): void {
  if (entry.closed || typeof EventSource === "undefined") return;
  if (entry.es) {
    try { entry.es.close(); } catch { /* ignore */ }
    entry.es = null;
  }
  const lastSeq = cb.getLastSeq(entry.sessionId);
  const after = lastSeq > 0 ? String(lastSeq) : "latest";
  const es = new EventSource(`/v1/sessions/${encodeURIComponent(entry.gwSid)}/events?after_seq=${after}`);
  entry.es = es;

  const acceptSeq = (d: Record<string, unknown>): boolean => {
    const seq = Number(d.__seq || 0);
    if (seq > 0) {
      if (seq <= cb.getLastSeq(entry.sessionId)) return false;
      cb.setLastSeq(entry.sessionId, seq);
    }
    entry.backoffMs = 500;
    return true;
  };

  es.addEventListener("run.started", (ev) => {
    const d = parseGatewayFrame(ev);
    if (!acceptSeq(d)) return;
    cb.onRunStarted(entry.sessionId, String(d.request_id || ""), String(d.prompt || ""));
    emitGatewayActivity({ type: "run.started", sessionId: entry.sessionId, payload: d });
  });

  es.addEventListener("text.delta", (ev) => {
    const d = parseGatewayFrame(ev);
    if (!acceptSeq(d)) return;
    const delta = String(d.delta || "");
    if (delta) cb.onTextDelta(entry.sessionId, String(d.request_id || ""), delta);
  });

  const emitTyped = (type: GatewayActivityType) => (ev: Event) => {
    const d = parseGatewayFrame(ev);
    if (!acceptSeq(d)) return;
    emitGatewayActivity({ type, sessionId: entry.sessionId, payload: d });
  };
  es.addEventListener("thinking.delta", emitTyped("thinking.delta"));
  es.addEventListener("tool.started", emitTyped("tool.started"));
  es.addEventListener("tool.completed", emitTyped("tool.completed"));
  es.addEventListener("tool.failed", emitTyped("tool.failed"));
  es.addEventListener("vision.observation", emitTyped("vision.observation"));

  const handleFinish = (kind: "completed" | "cancelled" | "failed") => (ev: Event) => {
    const d = parseGatewayFrame(ev);
    if (!acceptSeq(d)) return;
    const rid = String(d.request_id || "");
    const content = typeof d.content === "string"
      ? d.content
      : (typeof d.final_text === "string" ? d.final_text : undefined);
    const verdict = typeof d.verdict === "string" ? d.verdict : "";
    const outcome = kind === "cancelled" || verdict === "cancelled" || verdict === "aborted" || verdict === "loop_halted"
      ? "interrupted"
      : kind === "failed" || verdict === "failed" || verdict === "error" || verdict === "budget_exhausted"
        ? "failed"
        : "completed";
    const error = typeof d.error === "string" ? d.error : undefined;
    cb.onRunFinished(entry.sessionId, rid, { content, outcome, error });
    emitGatewayActivity({ type: `run.${kind}`, sessionId: entry.sessionId, payload: d });
    if (entry.sessionId !== cb.getActiveSession()) {
      closeGatewayStream(entry.sessionId);
    }
  };

  es.addEventListener("run.completed", handleFinish("completed"));
  es.addEventListener("run.cancelled", handleFinish("cancelled"));
  es.addEventListener("run.failed", handleFinish("failed"));
  es.addEventListener("bot.dm", () => { cb.onBotEvent(); });
  es.addEventListener("subagent.completed", () => { cb.onBotEvent(); });

  es.onerror = () => {
    try { es.close(); } catch { /* ignore */ }
    if (entry.es === es) entry.es = null;
    if (entry.closed) return;
    if (entry.retryTimer !== null) window.clearTimeout(entry.retryTimer);
    const delay = entry.backoffMs;
    entry.backoffMs = Math.min(entry.backoffMs * 2, 5000);
    entry.retryTimer = window.setTimeout(() => {
      entry.retryTimer = null;
      openStreamConnection(entry, cb);
    }, delay);
  };
}

export function ensureGatewayStream(sessionId: string, cb: GatewayStreamCallbacks): void {
  if (!sessionId.startsWith("gateway-")) return;
  if (isStudioCanonicalWsEnabled()) {
    studioWsBridge.attachSession(sessionId, cb, emitGatewayActivity);
    return;
  }
  const gwSid = sessionId.slice("gateway-".length);
  if (!gwSid) return;
  const existing = gatewayStreams.get(sessionId);
  if (existing && !existing.closed) return;
  const entry: ManagedGatewayStream = {
    sessionId,
    gwSid,
    es: null,
    retryTimer: null,
    backoffMs: 500,
    closed: false,
  };
  gatewayStreams.set(sessionId, entry);
  openStreamConnection(entry, cb);
}

export function closeGatewayStream(sessionId: string): void {
  if (isStudioCanonicalWsEnabled()) {
    studioWsBridge.detachSession(sessionId);
    return;
  }
  const entry = gatewayStreams.get(sessionId);
  if (!entry) return;
  entry.closed = true;
  if (entry.retryTimer !== null) {
    window.clearTimeout(entry.retryTimer);
    entry.retryTimer = null;
  }
  if (entry.es) {
    try { entry.es.close(); } catch { /* ignore */ }
    entry.es = null;
  }
  gatewayStreams.delete(sessionId);
}

export function syncManagedGatewayStreams(
  viewedSession: string,
  onChatRoute: boolean,
  cb: GatewayStreamCallbacks,
): void {
  if (isStudioCanonicalWsEnabled()) {
    studioWsBridge.syncSessions(viewedSession, onChatRoute, cb, emitGatewayActivity);
    return;
  }
  for (const [sid] of gatewayStreams) {
    const keepForView = onChatRoute && sid === viewedSession;
    const keepForBackground = cb.isStreaming(sid);
    if (!keepForView && !keepForBackground) {
      closeGatewayStream(sid);
    }
  }
  if (onChatRoute && viewedSession.startsWith("gateway-")) {
    ensureGatewayStream(viewedSession, cb);
  }
}

export function reconnectManagedGatewayStreams(cb: GatewayStreamCallbacks): void {
  if (isStudioCanonicalWsEnabled()) {
    studioWsBridge.reconnectAll();
    return;
  }
  for (const entry of gatewayStreams.values()) {
    if (!entry.closed) openStreamConnection(entry, cb);
  }
}

export function closeAllManagedGatewayStreams(): void {
  studioWsBridge.closeAll();
  for (const sid of [...gatewayStreams.keys()]) {
    closeGatewayStream(sid);
  }
}
