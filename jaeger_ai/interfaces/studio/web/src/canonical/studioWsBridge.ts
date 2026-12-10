/**
 * Studio chat bridge onto the canonical `/v1/rpc/ws` JSON-RPC WebSocket client.
 *
 * Activated ONLY when `isStudioCanonicalWsEnabled()` is explicitly true.
 * Translates canonical `jaeger-gateway-v1` frames into Studio's existing
 * `GatewayStreamCallbacks` + `GatewayActivityEvent` interfaces while preserving
 * durable `input_id` journaling and gapless reconnect replay.
 */

import {
  BrowserStorageSubmissionJournal,
  JaegerWsClient,
  type ClientHelloResult,
  type JsonRpcEventFrame,
  type MessageCompletePayload,
  type MessageDeltaPayload,
  type PromptAttachment,
  type SubmissionJournal,
  type ToolCompletePayload,
  type ToolStartPayload,
  type TurnStatePayload,
  type WebSocketLike,
} from "@jaeger/ui-protocol";
import type { GatewayActivityEvent, GatewayStreamCallbacks } from "../gatewayStreamManager";
import { resolveStudioGatewayWsToken, resolveStudioGatewayWsUrl } from "./wsTransportFlag";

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

export class StudioWsBridge {
  private readonly urlResolver: () => string;
  private readonly tokenResolver: () => string | undefined;
  private readonly journalFactory: () => SubmissionJournal;
  private readonly webSocketFactory?: (url: string) => WebSocketLike;
  private readonly maxReconnectDelayMs: number;
  private readonly connectTimeoutMs: number;

  private client: JaegerWsClient | null = null;
  private clientUrl = "";
  private helloCompleted = false;
  private readyWaiters = new Set<() => void>();
  private flushingPending = false;
  private sessions = new Map<string, AttachedSession>();
  private promptByRequestId = new Map<string, string>();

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
      if (state !== "connected") {
        this.helloCompleted = false;
      }
    });

    client.onEvent((frame) => {
      this.handleEventFrame(frame);
    });

    client.onHello((hello) => {
      this.helloCompleted = true;
      for (const resolve of [...this.readyWaiters]) {
        this.readyWaiters.delete(resolve);
        resolve();
      }
      void this.reconcileAfterHello(client, hello);
    });

    client.connect();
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

  private async resumeSession(client: JaegerWsClient, entry: AttachedSession): Promise<void> {
    try {
      const snap = await client.call("session.resume", {
        session_id: entry.gwSid,
        after_seq: entry.cb.getLastSeq(entry.studioSessionId),
        include_messages: false,
      });
      entry.generation = Math.max(entry.generation, snap.handle.execution_generation);
      client.trackSession(entry.gwSid, snap.latest_seq);
      if (snap.latest_seq > entry.cb.getLastSeq(entry.studioSessionId)) {
        entry.cb.setLastSeq(entry.studioSessionId, snap.latest_seq);
      }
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
          entry.cb.onBotEvent();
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
            if (entry) {
              entry.generation = Math.max(entry.generation, res.execution_generation);
              entry.activeRequestId = res.request_id || item.input_id;
            }
          } else if (entry) {
            entry.cb.onRunFinished(entry.studioSessionId, item.input_id, {
              outcome: "failed",
              error: res.refusal_reason || "Gateway refused this message.",
            });
          }
        } catch {
          // Socket dropped again before ACK; keep journal intact for the next reconnect.
          break;
        }
      }
    } finally {
      this.flushingPending = false;
    }
  }

  private handleEventFrame(frame: JsonRpcEventFrame): void {
    const gwSid = frame.params.session_id;
    if (!gwSid) return;
    const entry = this.sessions.get(gwSid);
    if (!entry) return;

    if (frame.params.seq > 0 && frame.params.seq > entry.cb.getLastSeq(entry.studioSessionId)) {
      entry.cb.setLastSeq(entry.studioSessionId, frame.params.seq);
    }

    const ev = frame.params.event;
    if (ev === "turn.state") {
      const payload = frame.params.payload as TurnStatePayload;
      if (payload.execution_generation > 0) {
        entry.generation = Math.max(entry.generation, payload.execution_generation);
      }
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
      return;
    }

    if (ev === "message.delta") {
      const payload = frame.params.payload as MessageDeltaPayload;
      if (payload.execution_generation > 0) {
        entry.generation = Math.max(entry.generation, payload.execution_generation);
      }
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
      const verdict = payload.verdict || "";
      const outcome =
        verdict === "cancelled" || verdict === "aborted" || verdict === "loop_halted"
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
      generation: 0,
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
    if (this.sessions.size === 0 && this.client) {
      this.closeAll();
    }
  }

  syncSessions(
    viewedSession: string,
    onChatRoute: boolean,
    cb: GatewayStreamCallbacks,
    emitActivity: (ev: GatewayActivityEvent) => void,
  ): void {
    for (const entry of [...this.sessions.values()]) {
      const keepForView = onChatRoute && entry.studioSessionId === viewedSession;
      const keepForBackground = cb.isStreaming(entry.studioSessionId);
      if (!keepForView && !keepForBackground) {
        this.sessions.delete(entry.gwSid);
      }
    }
    if (onChatRoute && viewedSession.startsWith("gateway-")) {
      this.attachSession(viewedSession, cb, emitActivity);
    } else if (this.sessions.size === 0 && this.client) {
      this.closeAll();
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
    this.promptByRequestId.clear();
    this.helloCompleted = false;
    this.readyWaiters.clear();
    if (this.client) {
      this.client.close();
      this.client = null;
    }
  }

  async submitTurn(options: StudioWsSubmitOptions): Promise<StudioWsSubmitResult> {
    const gwSid = toGatewaySessionId(options.studioSessionId);
    if (!gwSid) {
      throw new Error(`Invalid Gateway session id: ${options.studioSessionId}`);
    }
    const client = this.ensureClient();
    await this.waitForReady(client);

    const inputId = makeStudioInputId();
    const cleanedPrompt = options.prompt.trim();
    const images = options.images ?? [];
    const attachments = options.attachments ?? [];
    const model = options.model && options.model.trim() ? options.model.trim() : null;
    if (cleanedPrompt) {
      this.promptByRequestId.set(inputId, cleanedPrompt);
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
      if (!res.admitted) {
        this.promptByRequestId.delete(inputId);
        throw new Error(res.refusal_reason || "Gateway refused this message.");
      }
      const entry = this.sessions.get(gwSid);
      if (entry) {
        entry.generation = Math.max(entry.generation, res.execution_generation);
        if (!res.queued) {
          entry.activeRequestId = res.request_id || inputId;
        }
      }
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
      throw err instanceof Error ? err : new Error(String(err));
    }
  }

  async steerTurn(studioSessionId: string, text: string): Promise<StudioWsSteerResult> {
    const gwSid = toGatewaySessionId(studioSessionId);
    if (!gwSid) {
      throw new Error(`Invalid Gateway session id: ${studioSessionId}`);
    }
    const client = this.ensureClient();
    await this.waitForReady(client);

    const entry = this.sessions.get(gwSid);
    let generation = entry?.generation ?? 0;
    if (generation < 1) {
      const snap = await client.call("session.resume", {
        session_id: gwSid,
        include_messages: false,
      });
      generation = snap.handle.execution_state === "running" ? snap.handle.execution_generation : 0;
      if (entry) entry.generation = Math.max(entry.generation, snap.handle.execution_generation);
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

  async stopTurn(studioSessionId: string): Promise<boolean> {
    const gwSid = toGatewaySessionId(studioSessionId);
    if (!gwSid || !this.client || !this.helloCompleted) return false;
    const entry = this.sessions.get(gwSid);
    const generation = entry?.generation ?? 0;
    if (generation < 1) return false;
    const res = await this.client.call("prompt.stop", {
      session_id: gwSid,
      execution_generation: generation,
    });
    return Boolean(res.ok);
  }
}

export const studioWsBridge = new StudioWsBridge();
