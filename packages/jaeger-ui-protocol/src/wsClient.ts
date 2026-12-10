/**
 * Typed bidirectional JSON-RPC WebSocket client for `jaeger-gateway-v1` (`/v1/rpc/ws`).
 *
 * Guarantees:
 * - Single-source typed calls over `gateway-contract.generated.ts`.
 * - Single-round-trip `client.hello` reconnect replay with monotonic seq deduplication.
 * - Durable submission journal: records `input_id` before send, retires only on
 *   authoritative `admitted: true` or explicit refusal, preserving `input_id` on retry.
 * - Bounded reconnect backoff; clean `close()` tears down timers and pending calls.
 */

import {
  JAEGER_GATEWAY_WS_PATH,
  type ClientHelloResult,
  type ClientSource,
  type GatewayEventMap,
  type GatewayReadyPayload,
  type JsonRpcErrorObject,
  type JsonRpcEventFrame,
  type JsonRpcResponseFrame,
  type PromptAdmissionResult,
  type PromptAttachment,
  type PromptSubmitParams,
  type RpcMethods,
} from "./gateway-contract.generated";

export type WsConnectionState = "disconnected" | "connecting" | "connected" | "reconnecting" | "closed";

export interface PendingSubmissionRecord {
  input_id: string;
  session_id: string;
  prompt: string;
  attachments?: PromptAttachment[];
  images?: string[];
  model?: string | null;
  created_at: number;
}

export interface SubmissionJournal {
  load(): PendingSubmissionRecord[];
  save(records: PendingSubmissionRecord[]): void;
}

export class MemorySubmissionJournal implements SubmissionJournal {
  private items: PendingSubmissionRecord[] = [];
  load(): PendingSubmissionRecord[] {
    return [...this.items];
  }
  save(records: PendingSubmissionRecord[]): void {
    this.items = [...records];
  }
}

export class BrowserStorageSubmissionJournal implements SubmissionJournal {
  private readonly key: string;
  constructor(storageKey = "jaeger.ws.pending_submissions.v1") {
    this.key = storageKey;
  }
  load(): PendingSubmissionRecord[] {
    if (typeof localStorage === "undefined") return [];
    try {
      const raw = localStorage.getItem(this.key);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  }
  save(records: PendingSubmissionRecord[]): void {
    if (typeof localStorage === "undefined") return;
    try {
      if (records.length === 0) localStorage.removeItem(this.key);
      else localStorage.setItem(this.key, JSON.stringify(records));
    } catch {
      // Ignore quota errors in restricted WebViews.
    }
  }
}

export class JaegerRpcError extends Error {
  readonly code: number;
  readonly fieldPath?: string;

  constructor(err: JsonRpcErrorObject) {
    super(err.message);
    this.name = "JaegerRpcError";
    this.code = err.code;
    this.fieldPath = err.field_path;
  }
}

export interface WebSocketLike {
  readonly readyState: number;
  onopen: ((ev: unknown) => void) | null;
  onmessage: ((ev: { data: unknown }) => void) | null;
  onerror: ((ev: unknown) => void) | null;
  onclose: ((ev: unknown) => void) | null;
  send(data: string): void;
  close(code?: number, reason?: string): void;
}

export interface JaegerWsClientOptions {
  /** Base HTTP(S) or WS(S) origin, e.g. `http://127.0.0.1:33418` or full `/v1/rpc/ws` URL. */
  url: string;
  clientId?: string;
  source?: ClientSource;
  token?: string;
  requestTimeoutMs?: number;
  reconnect?: boolean;
  maxReconnectDelayMs?: number;
  journal?: SubmissionJournal;
  webSocketFactory?: (url: string) => WebSocketLike;
}

type EventHandler<E extends keyof GatewayEventMap = keyof GatewayEventMap> = (
  frame: JsonRpcEventFrame<E>,
) => void;

export function buildCanonicalWsUrl(baseUrl: string, token?: string): string {
  const trimmed = baseUrl.trim().replace(/\/+$/, "");
  let wsUrl = trimmed
    .replace(/^http:\/\//i, "ws://")
    .replace(/^https:\/\//i, "wss://");
  if (!wsUrl.endsWith(JAEGER_GATEWAY_WS_PATH)) {
    wsUrl = `${wsUrl}${JAEGER_GATEWAY_WS_PATH}`;
  }
  if (token) {
    const sep = wsUrl.includes("?") ? "&" : "?";
    wsUrl = `${wsUrl}${sep}token=${encodeURIComponent(token)}`;
  }
  return wsUrl;
}

export class JaegerWsClient {
  private readonly wsUrl: string;
  private readonly clientId: string;
  private readonly source: ClientSource;
  private readonly requestTimeoutMs: number;
  private readonly reconnectEnabled: boolean;
  private readonly maxReconnectDelayMs: number;
  private readonly journal: SubmissionJournal;
  private readonly wsFactory: (url: string) => WebSocketLike;

  private socket: WebSocketLike | null = null;
  private state: WsConnectionState = "disconnected";
  private authorityEpoch: number | null = null;
  private instanceId = "";
  private nextReqSeq = 0;
  private reconnectAttempts = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private helloWatchdog: ReturnType<typeof setTimeout> | null = null;
  private watermarks = new Map<string, number>();

  private pendingCalls = new Map<
    string,
    {
      resolve: (value: unknown) => void;
      reject: (reason: unknown) => void;
      timer: ReturnType<typeof setTimeout>;
    }
  >();

  private eventListeners = new Set<EventHandler>();
  private stateListeners = new Set<(state: WsConnectionState) => void>();
  private helloListeners = new Set<(res: ClientHelloResult) => void>();
  private readyListeners = new Set<(ready: GatewayReadyPayload) => void>();
  private snapshotRequiredListeners = new Set<(sessionId: string) => void>();

  constructor(options: JaegerWsClientOptions) {
    this.wsUrl = buildCanonicalWsUrl(options.url, options.token);
    this.clientId = options.clientId || `ui_${Math.random().toString(36).slice(2, 10)}`;
    this.source = options.source || "web";
    this.requestTimeoutMs = Math.max(1000, options.requestTimeoutMs ?? 30_000);
    this.reconnectEnabled = options.reconnect ?? true;
    this.maxReconnectDelayMs = Math.max(1000, options.maxReconnectDelayMs ?? 10_000);
    this.journal = options.journal ?? new BrowserStorageSubmissionJournal();
    this.wsFactory =
      options.webSocketFactory ??
      ((url: string) => new WebSocket(url) as unknown as WebSocketLike);
  }

  get connectionState(): WsConnectionState {
    return this.state;
  }

  get currentAuthorityEpoch(): number | null {
    return this.authorityEpoch;
  }

  get currentInstanceId(): string {
    return this.instanceId;
  }

  getWatermark(sessionId: string): number {
    return this.watermarks.get(sessionId) ?? 0;
  }

  trackSession(sessionId: string, watermark = 0): void {
    const existing = this.watermarks.get(sessionId) ?? 0;
    if (watermark > existing || !this.watermarks.has(sessionId)) {
      this.watermarks.set(sessionId, Math.max(existing, watermark));
    }
  }

  getPendingSubmissions(): PendingSubmissionRecord[] {
    return this.journal.load();
  }

  onEvent(listener: EventHandler): () => void {
    this.eventListeners.add(listener);
    return () => this.eventListeners.delete(listener);
  }

  onStateChange(listener: (state: WsConnectionState) => void): () => void {
    this.stateListeners.add(listener);
    return () => this.stateListeners.delete(listener);
  }

  onHello(listener: (res: ClientHelloResult) => void): () => void {
    this.helloListeners.add(listener);
    return () => this.helloListeners.delete(listener);
  }

  onReady(listener: (ready: GatewayReadyPayload) => void): () => void {
    this.readyListeners.add(listener);
    return () => this.readyListeners.delete(listener);
  }

  onSnapshotRequired(listener: (sessionId: string) => void): () => void {
    this.snapshotRequiredListeners.add(listener);
    return () => this.snapshotRequiredListeners.delete(listener);
  }

  connect(): void {
    if (this.state === "closed") return;
    if (this.socket && (this.state === "connecting" || this.state === "connected")) return;
    this.clearReconnectTimer();
    this.setState(this.reconnectAttempts > 0 ? "reconnecting" : "connecting");

    const ws = this.wsFactory(this.wsUrl);
    this.socket = ws;

    ws.onopen = () => {
      if (this.socket !== ws) return;
      this.reconnectAttempts = 0;
      this.setState("connected");
      this.clearHelloWatchdog();
      // Guard against half-open sockets where gateway.ready / client.hello stalls after TCP connect.
      this.helloWatchdog = setTimeout(() => {
        if (this.socket === ws && this.state === "connected") {
          try {
            ws.close(4000, "hello_timeout");
          } catch {
            // Ignore close errors.
          }
        }
      }, 6000);
    };

    ws.onmessage = (ev) => {
      if (this.socket !== ws) return;
      this.handleRawMessage(String(ev.data ?? ""));
    };

    ws.onerror = () => {
      // Closure follows onerror; handled uniformly in onclose.
    };

    ws.onclose = () => {
      if (this.socket !== ws) return;
      this.clearHelloWatchdog();
      this.socket = null;
      this.rejectAllPending(new Error("WebSocket disconnected"));
      if (this.state === "closed") return;
      this.setState("disconnected");
      if (this.reconnectEnabled) {
        this.scheduleReconnect();
      }
    };
  }

  close(): void {
    this.clearReconnectTimer();
    this.clearHelloWatchdog();
    this.setState("closed");
    const ws = this.socket;
    this.socket = null;
    this.rejectAllPending(new Error("JaegerWsClient closed"));
    if (ws) {
      try {
        ws.close(1000, "client_close");
      } catch {
        // Ignore close errors on already-closed sockets.
      }
    }
  }

  call<M extends keyof RpcMethods>(
    method: M,
    params: RpcMethods[M]["params"],
  ): Promise<RpcMethods[M]["result"]> {
    if (!this.socket || this.state !== "connected") {
      return Promise.reject(new Error(`Cannot call ${String(method)}: socket is ${this.state}`));
    }
    const id = `rpc_${++this.nextReqSeq}`;
    return new Promise<RpcMethods[M]["result"]>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pendingCalls.delete(id);
        reject(new Error(`RPC timeout after ${this.requestTimeoutMs}ms for ${String(method)}`));
      }, this.requestTimeoutMs);

      this.pendingCalls.set(id, {
        resolve: resolve as (v: unknown) => void,
        reject,
        timer,
      });

      try {
        this.socket!.send(
          JSON.stringify({
            jsonrpc: "2.0",
            id,
            method,
            params,
          }),
        );
      } catch (err) {
        clearTimeout(timer);
        this.pendingCalls.delete(id);
        reject(err);
      }
    });
  }

  /**
   * Durable prompt submission: writes `input_id` to the local journal BEFORE
   * sending and retires it upon authoritative `admitted: true` or refusal.
   */
  async submitPrompt(params: PromptSubmitParams): Promise<PromptAdmissionResult> {
    const existing = this.journal.load().filter((item) => item.input_id !== params.input_id);
    existing.push({
      input_id: params.input_id,
      session_id: params.session_id,
      prompt: params.prompt,
      ...(params.attachments?.length ? { attachments: params.attachments } : {}),
      ...(params.images?.length ? { images: params.images } : {}),
      ...(params.model !== undefined ? { model: params.model } : {}),
      created_at: Date.now(),
    });
    this.journal.save(existing);
    this.trackSession(params.session_id, this.getWatermark(params.session_id));

    const res = await this.call("prompt.submit", params);
    // Authoritative admission or explicit refusal retires the durable journal entry.
    this.retireSubmission(params.input_id);
    return res;
  }

  retireSubmission(inputId: string): void {
    const remaining = this.journal.load().filter((item) => item.input_id !== inputId);
    this.journal.save(remaining);
  }

  private setState(next: WsConnectionState): void {
    if (this.state === next) return;
    this.state = next;
    for (const listener of this.stateListeners) {
      listener(next);
    }
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private clearHelloWatchdog(): void {
    if (this.helloWatchdog !== null) {
      clearTimeout(this.helloWatchdog);
      this.helloWatchdog = null;
    }
  }

  private scheduleReconnect(): void {
    this.clearReconnectTimer();
    this.reconnectAttempts += 1;
    const base = Math.min(this.maxReconnectDelayMs, 500 * Math.pow(2, this.reconnectAttempts - 1));
    const delay = Math.round(base * (0.85 + Math.random() * 0.3));
    this.setState("reconnecting");
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, delay);
  }

  private rejectAllPending(err: Error): void {
    for (const [id, entry] of this.pendingCalls) {
      clearTimeout(entry.timer);
      entry.reject(err);
      this.pendingCalls.delete(id);
    }
  }

  private handleRawMessage(raw: string): void {
    let parsed: Record<string, unknown>;
    try {
      parsed = JSON.parse(raw) as Record<string, unknown>;
    } catch {
      return;
    }

    if (typeof parsed.id === "string" && ("result" in parsed || "error" in parsed)) {
      const entry = this.pendingCalls.get(parsed.id);
      if (!entry) return;
      this.pendingCalls.delete(parsed.id);
      clearTimeout(entry.timer);
      const frame = parsed as unknown as JsonRpcResponseFrame;
      if (frame.error) {
        entry.reject(new JaegerRpcError(frame.error));
      } else {
        entry.resolve(frame.result);
      }
      return;
    }

    if (parsed.method === "event" && parsed.params && typeof parsed.params === "object") {
      const frame = parsed as unknown as JsonRpcEventFrame;
      const { event, seq, session_id } = frame.params;

      if (event === "gateway.ready") {
        const ready = frame.params.payload as GatewayReadyPayload;
        const prevEpoch = this.authorityEpoch;
        const prevInstance = this.instanceId;
        const prevWatermarks: Record<string, number> = {};
        for (const [sid, seq] of this.watermarks.entries()) {
          prevWatermarks[sid] = seq;
        }
        const restarted =
          (prevEpoch !== null && prevEpoch !== ready.authority_epoch) ||
          (prevInstance !== "" && prevInstance !== ready.instance_id);
        this.instanceId = ready.instance_id;
        this.authorityEpoch = ready.authority_epoch;
        if (restarted) {
          // New Gateway boot resets in-memory hub sequence numbers to 1; reset watermarks
          // immediately BEFORE accepting new-epoch frames so seq=1..N are never dropped.
          for (const sid of this.watermarks.keys()) {
            this.watermarks.set(sid, 0);
          }
        }
        for (const listener of this.readyListeners) {
          listener(ready);
        }
        void this.sendClientHello(prevEpoch, prevWatermarks, restarted);
      } else if (session_id && seq > 0) {
        const prev = this.watermarks.get(session_id) ?? 0;
        if (seq <= prev) {
          return; // Deduplicate already-seen seq within the same authority epoch.
        }
        this.watermarks.set(session_id, seq);
      }

      for (const listener of this.eventListeners) {
        listener(frame);
      }
    }
  }

  private async sendClientHello(
    previousEpoch: number | null,
    watermarks: Record<string, number>,
    restarted: boolean,
  ): Promise<void> {
    const activeSocket = this.socket;
    try {
      const hello = await this.call("client.hello", {
        client_id: this.clientId,
        source: this.source,
        supports_server_requests: true,
        authority_epoch: previousEpoch,
        watermarks,
      });
      if (this.socket !== activeSocket) return;
      this.authorityEpoch = hello.authority_epoch;
      this.instanceId = hello.instance_id;
      for (const replay of hello.replays ?? []) {
        if (replay.error === "not_found") {
          this.watermarks.delete(replay.session_id);
          continue;
        }
        if (replay.snapshot_required || restarted) {
          for (const listener of this.snapshotRequiredListeners) {
            listener(replay.session_id);
          }
        }
        for (const ev of replay.events ?? []) {
          const prev = this.watermarks.get(replay.session_id) ?? 0;
          if (ev.seq <= prev) continue;
          this.watermarks.set(replay.session_id, ev.seq);
          const synthetic: JsonRpcEventFrame = {
            jsonrpc: "2.0",
            method: "event",
            params: {
              event: ev.event as keyof GatewayEventMap,
              seq: ev.seq,
              authority_epoch: ev.authority_epoch,
              session_id: ev.session_id,
              execution_generation: ev.execution_generation,
              timestamp_ms: ev.timestamp_ms,
              payload: ev.payload as unknown as GatewayEventMap[keyof GatewayEventMap],
            },
          };
          for (const listener of this.eventListeners) {
            listener(synthetic);
          }
        }
        this.trackSession(replay.session_id, replay.latest_seq);
      }
      this.clearHelloWatchdog();
      for (const listener of this.helloListeners) {
        listener(hello);
      }
    } catch {
      // Force-close only THIS socket if its handshake failed so onclose triggers clean reconnect
      // without ever closing a newer replacement socket.
      if (activeSocket && this.socket === activeSocket && this.state === "connected") {
        this.clearHelloWatchdog();
        try {
          activeSocket.close(4000, "hello_failed");
        } catch {
          // Ignore close errors.
        }
      }
    }
  }
}
