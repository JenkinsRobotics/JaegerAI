/**
 * Studio chat bridge onto the canonical `/v1/rpc/ws` JSON-RPC WebSocket client.
 *
 * Activated ONLY when `isStudioCanonicalWsEnabled()` is explicitly true.
 * Handles the full Stage 2 canonical chat contract:
 * - Session lifecycle (`session.list`, `session.create`, `session.resume`) + active-session persistence
 * - Durable submission (`prompt.submit` with files/images/model + lost-ACK journal retry)
 * - Generation-fenced per-session control (`prompt.steer`, `prompt.stop` with zero `/api/stop` fallback)
 * - Live & reconnect/reload approval recovery (`request.open`, `request.cancel`, `open_requests`, `request.respond`)
 * - Translates canonical `jaeger-gateway-v1` frames into Studio's `GatewayStreamCallbacks` + `GatewayActivityEvent`
 */

import {
  BrowserStorageSubmissionJournal,
  JaegerWsClient,
  type ApprovalDecision,
  type ClientHelloResult,
  type ExecutionState,
  type JsonRpcEventFrame,
  type MessageCompletePayload,
  type MessageDeltaPayload,
  type PendingPromptEntry,
  type PromptAttachment,
  type PromptControlResult,
  type RequestCancelPayload,
  type RequestOpenPayload,
  type RequestRespondResult,
  type SessionHandle,
  type SessionSnapshotResult,
  type StoredMessageRecord,
  type SubmissionJournal,
  type ToolCompletePayload,
  type ToolStartPayload,
  type TurnStatePayload,
  type WebSocketLike,
  type WsConnectionState,
} from "@jaeger/ui-protocol";
import type { GatewayActivityEvent, GatewayStreamCallbacks } from "../gatewayStreamManager";
import type { ChatMedia, Turn } from "../types";
import { resolveStudioGatewayWsToken, resolveStudioGatewayWsUrl } from "./wsTransportFlag";

export const STUDIO_WS_ACTIVE_SESSION_KEY = "jaeger.studio.ws_active_session";

export interface StudioWsSubmitOptions {
  studioSessionId: string;
  prompt: string;
  images?: string[];
  attachments?: PromptAttachment[];
  model?: string | null;
}

export interface StudioWsSubmitResult {
  admitted: boolean;
  pendingRetry: boolean;
  requestId: string;
  executionGeneration: number;
  queued: boolean;
  replayed: boolean;
}

export interface StudioWsSteerResult {
  delivery: "steered" | "queued";
  requestId?: string;
}

export interface StudioWsStateSnapshot {
  connectionState: WsConnectionState;
  helloCompleted: boolean;
  reconnectCount: number;
  replayedAckCount: number;
  pendingSubmissionCount: number;
}

export interface StudioWsBridgeOptions {
  urlResolver?: () => string;
  tokenResolver?: () => string | undefined;
  journal?: SubmissionJournal;
  webSocketFactory?: (url: string) => WebSocketLike;
  maxReconnectDelayMs?: number;
  connectTimeoutMs?: number;
}

interface AttachedSession {
  studioSessionId: string;
  gwSid: string;
  cb: GatewayStreamCallbacks;
  emitActivity: (ev: GatewayActivityEvent) => void;
  generation: number;
  executionState: ExecutionState;
  activeRequestId: string;
}

function makeStudioInputId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `in_${crypto.randomUUID().replace(/-/g, "").slice(0, 16)}`;
  }
  return `in_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
}

export function toGatewaySessionId(studioSessionId: string): string | null {
  if (!studioSessionId.startsWith("gateway-")) return null;
  const gwSid = studioSessionId.slice("gateway-".length).trim();
  return gwSid || null;
}

export function toStudioSessionId(gwSid: string): string {
  const clean = gwSid.trim();
  return clean.startsWith("gateway-") ? clean : `gateway-${clean}`;
}

export function saveWsActiveSession(studioSessionId: string | null): void {
  if (typeof localStorage === "undefined") return;
  try {
    if (studioSessionId && studioSessionId.trim()) {
      localStorage.setItem(STUDIO_WS_ACTIVE_SESSION_KEY, studioSessionId.trim());
    } else {
      localStorage.removeItem(STUDIO_WS_ACTIVE_SESSION_KEY);
    }
  } catch {
    // Ignore storage quota/privacy restrictions.
  }
}

export function loadWsActiveSession(): string | null {
  if (typeof localStorage === "undefined") return null;
  try {
    const raw = localStorage.getItem(STUDIO_WS_ACTIVE_SESSION_KEY);
    return raw && raw.trim() ? raw.trim() : null;
  } catch {
    return null;
  }
}

export function storedMessagesToStudioTurns(records: StoredMessageRecord[]): Turn[] {
  const result: Turn[] = [];
  let pendingUsers: StoredMessageRecord[] = [];
  for (const row of records) {
    if (row.role === "user") {
      pendingUsers.push(row);
    } else if (row.role === "assistant") {
      const meta = (row.metadata ?? {}) as {
        request_id?: string;
        verdict?: string;
        status?: string;
        error?: string;
        media?: ChatMedia[];
      };
      if (meta.status === "running" && String(row.content || "").startsWith("Work started on ")) {
        continue;
      }
      const verdict = String(meta.verdict || "");
      const outcome =
        verdict === "error" || verdict === "failed" || verdict === "budget_exhausted"
          ? "failed"
          : verdict === "cancelled" || verdict === "aborted" || verdict === "loop_halted" || verdict === "interrupted"
            ? "interrupted"
            : "completed";
      result.push({
        id: row.id,
        user_message_ids: pendingUsers.map((u) => u.id),
        request_id: String(row.request_id || meta.request_id || ""),
        user: pendingUsers.map((u) => u.content).join("\n\n"),
        answer: row.content || "",
        media: Array.isArray(meta.media) ? meta.media : [],
        outcome,
        ...(meta.error ? { error: String(meta.error) } : {}),
      });
      pendingUsers = [];
    }
  }
  return result;
}

export class StudioWsBridge {
  private readonly urlResolver: () => string;
  private readonly tokenResolver: () => string | undefined;
  private readonly journalFactory: () => SubmissionJournal;
  private readonly webSocketFactory?: (url: string) => WebSocketLike;
  private readonly maxReconnectDelayMs: number;
  private readonly connectTimeoutMs: number;

  private client: JaegerWsClient | null = null;
  private clientUrl = "";
  private connectionState: WsConnectionState = "disconnected";
  private helloCompleted = false;
  private hadConnectedOnce = false;
  private reconnectCount = 0;
  private replayedAckCount = 0;
  private readyWaiters = new Set<() => void>();
  private flushingPending = false;
  private sessions = new Map<string, AttachedSession>();
  private generationBySession = new Map<string, number>();
  private execStateBySession = new Map<string, ExecutionState>();
  private promptByRequestId = new Map<string, string>();
  private pendingApprovals = new Map<string, PendingPromptEntry>();
  private stateListeners = new Set<(snap: StudioWsStateSnapshot) => void>();
  private approvalListeners = new Set<(rows: PendingPromptEntry[]) => void>();
  private snapshotListeners = new Set<(studioSessionId: string) => void>();

  constructor(options: StudioWsBridgeOptions = {}) {
    this.urlResolver = options.urlResolver ?? (() => resolveStudioGatewayWsUrl());
    this.tokenResolver = options.tokenResolver ?? (() => resolveStudioGatewayWsToken());
    this.journalFactory = options.journal
      ? () => options.journal!
      : () => new BrowserStorageSubmissionJournal("jaeger.studio.ws_pending.v1");
    this.webSocketFactory = options.webSocketFactory;
    this.maxReconnectDelayMs = options.maxReconnectDelayMs ?? 1500;
    this.connectTimeoutMs = options.connectTimeoutMs ?? 5000;
  }

  getStateSnapshot(): StudioWsStateSnapshot {
    return {
      connectionState: this.connectionState,
      helloCompleted: this.helloCompleted,
      reconnectCount: this.reconnectCount,
      replayedAckCount: this.replayedAckCount,
      pendingSubmissionCount: this.client ? this.client.getPendingSubmissions().length : 0,
    };
  }

  subscribeState(listener: (snap: StudioWsStateSnapshot) => void): () => void {
    this.stateListeners.add(listener);
    return () => {
      this.stateListeners.delete(listener);
    };
  }

  subscribeApprovals(listener: (rows: PendingPromptEntry[]) => void): () => void {
    this.approvalListeners.add(listener);
    return () => {
      this.approvalListeners.delete(listener);
    };
  }

  onSnapshotRequired(listener: (studioSessionId: string) => void): () => void {
    this.snapshotListeners.add(listener);
    return () => {
      this.snapshotListeners.delete(listener);
    };
  }

  getPendingApprovals(studioSessionId?: string): PendingPromptEntry[] {
    const all = [...this.pendingApprovals.values()].sort((a, b) => a.created_at - b.created_at);
    if (!studioSessionId) return all;
    const gwSid = toGatewaySessionId(studioSessionId);
    if (!gwSid) return all;
    const mine = all.filter((item) => item.session_id === gwSid);
    const others = all.filter((item) => item.session_id !== gwSid);
    return [...mine, ...others];
  }

  getSessionGeneration(studioSessionId: string): number {
    const gwSid = toGatewaySessionId(studioSessionId);
    if (!gwSid) return 0;
    return this.sessions.get(gwSid)?.generation ?? this.generationBySession.get(gwSid) ?? 0;
  }

  isSessionRunning(studioSessionId: string): boolean {
    const gwSid = toGatewaySessionId(studioSessionId);
    if (!gwSid) return false;
    const st = this.sessions.get(gwSid)?.executionState ?? this.execStateBySession.get(gwSid) ?? "idle";
    return st === "running" || st === "waiting_approval" || st === "recovering";
  }

  private emitState(): void {
    const snap = this.getStateSnapshot();
    for (const fn of [...this.stateListeners]) {
      try {
        fn(snap);
      } catch {
        // Isolate subscriber exceptions.
      }
    }
  }

  private emitApprovals(): void {
    const rows = this.getPendingApprovals();
    for (const fn of [...this.approvalListeners]) {
      try {
        fn(rows);
      } catch {
        // Isolate subscriber exceptions.
      }
    }
  }

  private mergeOpenRequests(entries: PendingPromptEntry[] | undefined, replaceSessionId?: string): void {
    let changed = false;
    const incomingIds = new Set((entries ?? []).map((e) => e.prompt_id));
    if (replaceSessionId) {
      for (const [pid, existing] of [...this.pendingApprovals.entries()]) {
        if (existing.session_id === replaceSessionId && !incomingIds.has(pid)) {
          this.pendingApprovals.delete(pid);
          changed = true;
        }
      }
    }
    for (const item of entries ?? []) {
      if (!item?.prompt_id) continue;
      const prev = this.pendingApprovals.get(item.prompt_id);
      if (
        !prev ||
        prev.execution_generation !== item.execution_generation ||
        prev.session_id !== item.session_id
      ) {
        this.pendingApprovals.set(item.prompt_id, item);
        changed = true;
      }
    }
    if (changed) this.emitApprovals();
  }

  private recordSessionState(gwSid: string, generation: number, state: ExecutionState): void {
    if (generation > 0) {
      const prevGen = this.generationBySession.get(gwSid) ?? 0;
      this.generationBySession.set(gwSid, Math.max(prevGen, generation));
    }
    this.execStateBySession.set(gwSid, state);
    const entry = this.sessions.get(gwSid);
    if (entry) {
      if (generation > 0) entry.generation = Math.max(entry.generation, generation);
      entry.executionState = state;
    }
  }

  private ensureClient(): JaegerWsClient {
    const targetUrl = this.urlResolver();
    if (this.client && this.client.connectionState !== "closed" && this.clientUrl === targetUrl) {
      return this.client;
    }
    if (this.client) {
      this.client.close();
      this.client = null;
    }
    this.helloCompleted = false;
    this.clientUrl = targetUrl;
    const client = new JaegerWsClient({
      url: targetUrl,
      token: this.tokenResolver(),
      source: "web",
      reconnect: true,
      maxReconnectDelayMs: this.maxReconnectDelayMs,
      journal: this.journalFactory(),
      webSocketFactory: this.webSocketFactory,
    });
    this.client = client;

    client.onStateChange((state) => {
      this.connectionState = state;
      if (state === "connected") {
        if (this.hadConnectedOnce) {
          this.reconnectCount += 1;
        } else {
          this.hadConnectedOnce = true;
        }
      } else {
        this.helloCompleted = false;
      }
      this.emitState();
    });

    client.onEvent((frame) => {
      this.handleEventFrame(frame);
    });

    client.onHello((hello) => {
      this.helloCompleted = true;
      this.mergeOpenRequests(hello.open_requests);
      for (const resolve of [...this.readyWaiters]) {
        this.readyWaiters.delete(resolve);
        resolve();
      }
      this.emitState();
      void this.reconcileAfterHello(client, hello);
    });

    client.connect();
    return client;
  }

  async ensureReady(): Promise<JaegerWsClient> {
    const client = this.ensureClient();
    await this.waitForReady(client);
    return client;
  }

  private async waitForReady(client: JaegerWsClient): Promise<void> {
    if (this.helloCompleted && client.connectionState === "connected") return;
    await new Promise<void>((resolve, reject) => {
      let settled = false;
      const onReady = () => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        resolve();
      };
      const timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        this.readyWaiters.delete(onReady);
        reject(new Error("Canonical WebSocket could not connect to Gateway."));
      }, this.connectTimeoutMs);
      this.readyWaiters.add(onReady);
    });
  }

  async listSessions(limit = 100): Promise<SessionHandle[]> {
    const client = await this.ensureReady();
    const res = await client.call("session.list", { include_archived: false, limit });
    const handles = res.sessions ?? [];
    for (const h of handles) {
      this.recordSessionState(h.session_id, h.execution_generation, h.execution_state);
    }
    return handles;
  }

  async createSession(title = "New chat", sessionId?: string): Promise<SessionSnapshotResult> {
    const client = await this.ensureReady();
    const snap = await client.call("session.create", {
      title,
      source: "web",
      ...(sessionId ? { session_id: sessionId } : {}),
    });
    this.recordSessionState(
      snap.handle.session_id,
      snap.handle.execution_generation,
      snap.handle.execution_state,
    );
    client.trackSession(snap.handle.session_id, snap.latest_seq);
    this.mergeOpenRequests(snap.open_requests, snap.handle.session_id);
    this.emitState();
    return snap;
  }

  async ensureBotSession(botId: string, title?: string): Promise<SessionSnapshotResult> {
    const cleanId = botId.trim().toLowerCase().replace(/[^a-z0-9._-]+/g, "_");
    const gwSid = `sess_bot_${cleanId}`;
    const studioSid = toStudioSessionId(gwSid);
    try {
      return await this.resumeSessionWithMessages(studioSid, 200);
    } catch {
      return this.createSession(title || `Direct Chat · @${cleanId}`, gwSid);
    }
  }

  async ensureMainSession(title = "Jaeger (Main)"): Promise<SessionSnapshotResult> {
    const gwSid = "sess_jaeger_chat";
    const studioSid = toStudioSessionId(gwSid);
    try {
      return await this.resumeSessionWithMessages(studioSid, 200);
    } catch {
      return this.createSession(title, gwSid);
    }
  }

  async mutateSession(
    studioSessionId: string,
    patch: { title?: string | null; model?: string | null; workspace?: string | null; archived?: boolean | null },
  ): Promise<SessionHandle> {
    const gwSid = toGatewaySessionId(studioSessionId);
    if (!gwSid) {
      throw new Error(`Invalid Gateway session id: ${studioSessionId}`);
    }
    const client = await this.ensureReady();
    return client.call("session.mutate", {
      session_id: gwSid,
      ...patch,
    });
  }

  async resumeSessionWithMessages(
    studioSessionId: string,
    messageLimit = 200,
  ): Promise<SessionSnapshotResult> {
    const gwSid = toGatewaySessionId(studioSessionId);
    if (!gwSid) {
      throw new Error(`Invalid Gateway session id: ${studioSessionId}`);
    }
    const client = await this.ensureReady();
    const entry = this.sessions.get(gwSid);
    const afterSeq = entry ? entry.cb.getLastSeq(studioSessionId) : 0;
    const snap = await client.call("session.resume", {
      session_id: gwSid,
      after_seq: afterSeq,
      include_messages: true,
      message_limit: messageLimit,
    });
    this.recordSessionState(
      snap.handle.session_id,
      snap.handle.execution_generation,
      snap.handle.execution_state,
    );
    client.trackSession(gwSid, snap.latest_seq);
    if (entry && snap.latest_seq > entry.cb.getLastSeq(studioSessionId)) {
      entry.cb.setLastSeq(studioSessionId, snap.latest_seq);
    }
    this.mergeOpenRequests(snap.open_requests, gwSid);
    this.emitState();
    return snap;
  }

  private async resumeSession(client: JaegerWsClient, entry: AttachedSession): Promise<void> {
    try {
      const snap = await client.call("session.resume", {
        session_id: entry.gwSid,
        after_seq: entry.cb.getLastSeq(entry.studioSessionId),
        include_messages: false,
      });
      this.recordSessionState(
        snap.handle.session_id,
        snap.handle.execution_generation,
        snap.handle.execution_state,
      );
      client.trackSession(entry.gwSid, snap.latest_seq);
      if (snap.latest_seq > entry.cb.getLastSeq(entry.studioSessionId)) {
        entry.cb.setLastSeq(entry.studioSessionId, snap.latest_seq);
      }
      this.mergeOpenRequests(snap.open_requests, entry.gwSid);
      this.emitState();
    } catch {
      // Session may not be materialized yet or socket may have dropped mid-resume.
    }
  }

  private async reconcileAfterHello(client: JaegerWsClient, hello: ClientHelloResult): Promise<void> {
    const replays = new Map((hello.replays ?? []).map((r) => [r.session_id, r]));
    for (const entry of [...this.sessions.values()]) {
      const replay = replays.get(entry.gwSid);
      if (!replay || replay.snapshot_required) {
        await this.resumeSession(client, entry);
        if (replay?.snapshot_required) {
          for (const listener of [...this.snapshotListeners]) {
            try {
              listener(entry.studioSessionId);
            } catch {
              // Isolate subscriber errors.
            }
          }
        }
      }
    }
    await this.flushPendingSubmissions(client);
  }

  private async flushPendingSubmissions(client: JaegerWsClient): Promise<void> {
    if (this.flushingPending) return;
    const pending = client.getPendingSubmissions();
    if (pending.length === 0) return;
    this.flushingPending = true;
    try {
      for (const item of pending) {
        const entry = this.sessions.get(item.session_id);
        try {
          const res = await client.submitPrompt({
            session_id: item.session_id,
            input_id: item.input_id,
            prompt: item.prompt,
            attachments: item.attachments ?? [],
            images: item.images ?? [],
            model: item.model ?? null,
          });
          if (res.admitted) {
            if (res.replayed) this.replayedAckCount += 1;
            this.recordSessionState(item.session_id, res.execution_generation, "running");
            if (entry) {
              entry.activeRequestId = res.request_id || item.input_id;
            }
          } else if (entry) {
            this.recordSessionState(item.session_id, res.execution_generation, "idle");
            entry.cb.onRunFinished(entry.studioSessionId, item.input_id, {
              outcome: "failed",
              error: res.refusal_reason || "Gateway refused this message.",
            });
          }
          this.emitState();
        } catch {
          // Socket dropped again before ACK; keep journal intact for the next reconnect.
          this.emitState();
          break;
        }
      }
    } finally {
      this.flushingPending = false;
    }
  }

  private handleEventFrame(frame: JsonRpcEventFrame): void {
    const ev = frame.params.event;

    if (ev === "request.open") {
      const payload = frame.params.payload as RequestOpenPayload;
      if (payload?.prompt?.prompt_id) {
        this.pendingApprovals.set(payload.prompt.prompt_id, payload.prompt);
        this.recordSessionState(
          payload.prompt.session_id,
          payload.prompt.execution_generation,
          "waiting_approval",
        );
        this.emitApprovals();
        this.emitState();
      }
      return;
    }

    if (ev === "request.cancel") {
      const payload = frame.params.payload as RequestCancelPayload;
      if (payload?.prompt_id && this.pendingApprovals.delete(payload.prompt_id)) {
        this.emitApprovals();
      }
      if (payload?.session_id) {
        const stillWaiting = [...this.pendingApprovals.values()].some(
          (item) => item.session_id === payload.session_id,
        );
        if (!stillWaiting && this.execStateBySession.get(payload.session_id) === "waiting_approval") {
          this.recordSessionState(payload.session_id, payload.execution_generation, "running");
          this.emitState();
        }
      }
      return;
    }

    const gwSid = frame.params.session_id;
    if (!gwSid) return;
    const entry = this.sessions.get(gwSid);
    if (!entry) return;

    if (frame.params.seq > 0 && frame.params.seq > entry.cb.getLastSeq(entry.studioSessionId)) {
      entry.cb.setLastSeq(entry.studioSessionId, frame.params.seq);
    }

    if (ev === "turn.state") {
      const payload = frame.params.payload as TurnStatePayload;
      this.recordSessionState(gwSid, payload.execution_generation, payload.state);
      if (payload.state === "running" && payload.phase === "run.started") {
        const rid = payload.request_id || entry.activeRequestId || "";
        entry.activeRequestId = rid;
        const prompt = (rid && this.promptByRequestId.get(rid)) || "";
        entry.cb.onRunStarted(entry.studioSessionId, rid, prompt);
        entry.emitActivity({
          type: "run.started",
          sessionId: entry.studioSessionId,
          payload: payload as unknown as Record<string, unknown>,
        });
      }
      this.emitState();
      return;
    }

    if (ev === "message.delta") {
      const payload = frame.params.payload as MessageDeltaPayload;
      this.recordSessionState(gwSid, payload.execution_generation, "running");
      const rid = payload.request_id || entry.activeRequestId || "";
      if (rid) entry.activeRequestId = rid;
      if (payload.channel === "reasoning") {
        entry.emitActivity({
          type: "thinking.delta",
          sessionId: entry.studioSessionId,
          payload: {
            request_id: rid,
            delta: payload.delta,
            execution_generation: payload.execution_generation,
          },
        });
      } else if (payload.delta) {
        entry.cb.onTextDelta(entry.studioSessionId, rid, payload.delta);
      }
      return;
    }

    if (ev === "tool.start") {
      const payload = frame.params.payload as ToolStartPayload;
      entry.emitActivity({
        type: "tool.started",
        sessionId: entry.studioSessionId,
        payload: {
          request_id: payload.request_id,
          call_id: payload.call_id,
          tool: payload.tool_name,
          tool_name: payload.tool_name,
          step: payload.step,
          summary: payload.summary,
          arguments: payload.arguments,
        },
      });
      return;
    }

    if (ev === "tool.complete") {
      const payload = frame.params.payload as ToolCompletePayload;
      const ok = payload.ok !== false && !payload.error;
      entry.emitActivity({
        type: ok ? "tool.completed" : "tool.failed",
        sessionId: entry.studioSessionId,
        payload: {
          request_id: payload.request_id,
          call_id: payload.call_id,
          tool: payload.tool_name,
          tool_name: payload.tool_name,
          step: payload.step,
          ok,
          output: payload.output_preview,
          error: payload.error,
          duration_ms: payload.duration_ms,
        },
      });
      return;
    }

    if (ev === "message.complete") {
      const payload = frame.params.payload as MessageCompletePayload;
      const rid = payload.request_id || entry.activeRequestId || "";
      if (rid) this.promptByRequestId.delete(rid);
      this.recordSessionState(gwSid, payload.execution_generation, "idle");
      const verdict = payload.verdict || "";
      const outcome =
        verdict === "cancelled" || verdict === "aborted" || verdict === "loop_halted" || verdict === "interrupted"
          ? "interrupted"
          : payload.error || verdict === "failed" || verdict === "error" || verdict === "budget_exhausted"
            ? "failed"
            : "completed";
      entry.cb.onRunFinished(entry.studioSessionId, rid, {
        content: payload.content,
        outcome,
        error: payload.error ?? undefined,
      });
      const activityType =
        outcome === "interrupted" ? "run.cancelled" : outcome === "failed" ? "run.failed" : "run.completed";
      entry.emitActivity({
        type: activityType,
        sessionId: entry.studioSessionId,
        payload: payload as unknown as Record<string, unknown>,
      });
      this.emitState();
      if (entry.studioSessionId !== entry.cb.getActiveSession()) {
        this.detachSession(entry.studioSessionId);
      }
    }
  }

  attachSession(
    studioSessionId: string,
    cb: GatewayStreamCallbacks,
    emitActivity: (ev: GatewayActivityEvent) => void,
  ): void {
    const gwSid = toGatewaySessionId(studioSessionId);
    if (!gwSid) return;
    const existing = this.sessions.get(gwSid);
    if (existing) {
      existing.cb = cb;
      existing.emitActivity = emitActivity;
      return;
    }
    const entry: AttachedSession = {
      studioSessionId,
      gwSid,
      cb,
      emitActivity,
      generation: this.generationBySession.get(gwSid) ?? 0,
      executionState: this.execStateBySession.get(gwSid) ?? "idle",
      activeRequestId: "",
    };
    this.sessions.set(gwSid, entry);
    const client = this.ensureClient();
    const lastSeq = cb.getLastSeq(studioSessionId);
    // Only register non-zero watermarks ahead of client.hello so initial cold loads
    // subscribe from the live tail via session.resume instead of replaying old history.
    if (lastSeq > 0) {
      client.trackSession(gwSid, lastSeq);
    }
    if (this.helloCompleted && client.connectionState === "connected") {
      void this.resumeSession(client, entry);
    }
  }

  detachSession(studioSessionId: string): void {
    const gwSid = toGatewaySessionId(studioSessionId);
    if (!gwSid) return;
    this.sessions.delete(gwSid);
  }

  syncSessions(
    viewedSession: string,
    onChatRoute: boolean,
    cb: GatewayStreamCallbacks,
    emitActivity: (ev: GatewayActivityEvent) => void,
  ): void {
    for (const entry of [...this.sessions.values()]) {
      const keepForView = onChatRoute && entry.studioSessionId === viewedSession;
      const keepForBackground = cb.isStreaming(entry.studioSessionId) || this.isSessionRunning(entry.studioSessionId);
      if (!keepForView && !keepForBackground) {
        this.sessions.delete(entry.gwSid);
      }
    }
    if (onChatRoute && viewedSession.startsWith("gateway-")) {
      this.attachSession(viewedSession, cb, emitActivity);
    }
  }

  reconnectAll(): void {
    if (this.sessions.size === 0) return;
    if (this.client) {
      this.client.close();
      this.client = null;
    }
    const client = this.ensureClient();
    for (const entry of this.sessions.values()) {
      const lastSeq = entry.cb.getLastSeq(entry.studioSessionId);
      if (lastSeq > 0) {
        client.trackSession(entry.gwSid, lastSeq);
      }
    }
  }

  closeAll(): void {
    this.sessions.clear();
    this.generationBySession.clear();
    this.execStateBySession.clear();
    this.promptByRequestId.clear();
    this.pendingApprovals.clear();
    this.helloCompleted = false;
    this.connectionState = "disconnected";
    this.readyWaiters.clear();
    if (this.client) {
      this.client.close();
      this.client = null;
    }
    this.emitApprovals();
    this.emitState();
  }

  async submitTurn(options: StudioWsSubmitOptions): Promise<StudioWsSubmitResult> {
    const gwSid = toGatewaySessionId(options.studioSessionId);
    if (!gwSid) {
      throw new Error(`Invalid Gateway session id: ${options.studioSessionId}`);
    }
    const client = await this.ensureReady();

    const inputId = makeStudioInputId();
    const cleanedPrompt = options.prompt.trim();
    const images = options.images ?? [];
    const attachments = options.attachments ?? [];
    const model = options.model && options.model.trim() ? options.model.trim() : null;
    if (cleanedPrompt) {
      this.promptByRequestId.set(inputId, cleanedPrompt);
    } else if (attachments.length > 0) {
      this.promptByRequestId.set(inputId, `Attached ${attachments.map((a) => a.name).join(", ")}`);
    }

    try {
      const res = await client.submitPrompt({
        session_id: gwSid,
        input_id: inputId,
        prompt: cleanedPrompt,
        attachments,
        images,
        model,
      });
      this.emitState();
      if (!res.admitted) {
        this.promptByRequestId.delete(inputId);
        throw new Error(res.refusal_reason || "Gateway refused this message.");
      }
      if (res.replayed) this.replayedAckCount += 1;
      this.recordSessionState(gwSid, res.execution_generation, "running");
      const entry = this.sessions.get(gwSid);
      if (entry && !res.queued) {
        entry.activeRequestId = res.request_id || inputId;
      }
      this.emitState();
      return {
        admitted: true,
        pendingRetry: false,
        requestId: res.request_id || inputId,
        executionGeneration: res.execution_generation,
        queued: Boolean(res.queued),
        replayed: Boolean(res.replayed),
      };
    } catch (err) {
      // If entry is still in durable journal, socket dropped before ACK; reconnect will retry same input_id.
      const stillPending = client.getPendingSubmissions().some((item) => item.input_id === inputId);
      if (stillPending) {
        const entry = this.sessions.get(gwSid);
        if (entry) entry.activeRequestId = inputId;
        this.recordSessionState(gwSid, entry?.generation ?? 0, "recovering");
        this.emitState();
        return {
          admitted: false,
          pendingRetry: true,
          requestId: inputId,
          executionGeneration: 0,
          queued: false,
          replayed: false,
        };
      }
      this.promptByRequestId.delete(inputId);
      this.emitState();
      throw err instanceof Error ? err : new Error(String(err));
    }
  }

  async steerTurn(studioSessionId: string, text: string): Promise<StudioWsSteerResult> {
    const gwSid = toGatewaySessionId(studioSessionId);
    if (!gwSid) {
      throw new Error(`Invalid Gateway session id: ${studioSessionId}`);
    }
    const client = await this.ensureReady();

    let generation = this.getSessionGeneration(studioSessionId);
    if (generation < 1) {
      const snap = await client.call("session.resume", {
        session_id: gwSid,
        include_messages: false,
      });
      this.recordSessionState(gwSid, snap.handle.execution_generation, snap.handle.execution_state);
      generation = snap.handle.execution_state === "running" ? snap.handle.execution_generation : 0;
    }

    if (generation >= 1) {
      const res = await client.call("prompt.steer", {
        session_id: gwSid,
        execution_generation: generation,
        text,
      });
      if (res.ok) {
        return { delivery: "steered" };
      }
    }

    const fallback = await this.submitTurn({ studioSessionId, prompt: text });
    return { delivery: "queued", requestId: fallback.requestId };
  }

  /**
   * Strict generation-fenced stop over canonical `/v1/rpc/ws` `prompt.stop`.
   * Never falls back to legacy `/api/stop` and only stops the targeted session.
   */
  async stopTurn(studioSessionId: string): Promise<PromptControlResult> {
    const gwSid = toGatewaySessionId(studioSessionId);
    if (!gwSid) {
      throw new Error(`Invalid Gateway session id: ${studioSessionId}`);
    }
    const client = await this.ensureReady();

    let generation = this.getSessionGeneration(studioSessionId);
    if (generation < 1) {
      const snap = await client.call("session.resume", {
        session_id: gwSid,
        include_messages: false,
      });
      this.recordSessionState(gwSid, snap.handle.execution_generation, snap.handle.execution_state);
      generation = snap.handle.execution_generation;
    }
    if (generation < 1) {
      return { ok: false, session_id: gwSid, execution_generation: 0, detail: "no_active_run" };
    }

    return client.call("prompt.stop", {
      session_id: gwSid,
      execution_generation: generation,
    });
  }

  async respondApproval(
    promptId: string,
    decision: ApprovalDecision,
    note?: string,
  ): Promise<RequestRespondResult> {
    const entry = this.pendingApprovals.get(promptId);
    if (!entry) {
      throw new Error(`Approval request is no longer pending: ${promptId}`);
    }
    const client = await this.ensureReady();
    const res = await client.call("request.respond", {
      prompt_id: entry.prompt_id,
      session_id: entry.session_id,
      execution_generation: entry.execution_generation,
      payload: {
        decision,
        ...(note ? { note } : {}),
      },
    });
    if (!res.ok) {
      throw new Error(`Approval response failed: ${res.status}`);
    }
    this.pendingApprovals.delete(promptId);
    this.emitApprovals();
    return res;
  }
}

export const studioWsBridge = new StudioWsBridge();
