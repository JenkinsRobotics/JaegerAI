/**
 * Host-neutral GatewayTransport abstraction across WebUI (HTTP+SSE), macOS (WKWebView), and VS Code.
 */

import {
  decodeSSE,
  type GatewayEventEnvelope,
  type SessionSummary,
} from "@jaeger/ui-protocol";

export interface SubmitRunResponse {
  request_id: string;
  status?: string;
}

export class TransportError extends Error {
  readonly status?: number;
  readonly code: string;

  constructor(message: string, code: string, status?: number) {
    super(message);
    this.name = "TransportError";
    this.code = code;
    this.status = status;
  }
}

export interface ResumableSubscribeOptions {
  sessionId: string;
  getAfterSeq: () => number;
  onEvent: (envelope: GatewayEventEnvelope) => void;
  signal?: AbortSignal;
  onConnected?: () => void;
  onReconnectScheduled?: (attempt: number, delayMs: number, error?: unknown) => void;
  onCursorExpired?: (error: TransportError) => void;
  baseDelayMs?: number;
  maxDelayMs?: number;
}

export interface GatewayTransport {
  readonly kind: "http-sse" | "wkwebview" | "vscode";
  listSessions(): Promise<SessionSummary[]>;
  submitRun(
    sessionId: string,
    prompt: string,
    requestId: string,
    images?: string[],
    files?: { name: string; size: number; data: string }[],
  ): Promise<SubmitRunResponse>;
  resolveApproval(approvalId: string, decision: "approve" | "deny", note?: string): Promise<void>;
  subscribe(
    sessionId: string,
    afterSeq: number,
    onEvent: (envelope: GatewayEventEnvelope) => void,
    signal?: AbortSignal,
  ): Promise<void>;
}

export class HttpSseTransport implements GatewayTransport {
  readonly kind = "http-sse" as const;
  private readonly baseUrl: string;
  private readonly headers: Record<string, string>;

  constructor(options: { baseUrl?: string; token?: string } = {}) {
    this.baseUrl = (options.baseUrl ?? "").replace(/\/+$/, "");
    this.headers = options.token ? { Authorization: `Bearer ${options.token}` } : {};
  }

  async listSessions(): Promise<SessionSummary[]> {
    const res = await fetch(`${this.baseUrl}/v1/sessions`, { headers: this.headers });
    if (!res.ok) throw new Error(`listSessions failed (${res.status})`);
    const body = (await res.json()) as { sessions?: SessionSummary[] };
    return body.sessions ?? [];
  }

  async submitRun(
    sessionId: string,
    prompt: string,
    requestId: string,
    images?: string[],
    files?: { name: string; size: number; data: string }[],
  ): Promise<SubmitRunResponse> {
    const res = await fetch(`${this.baseUrl}/v1/sessions/${encodeURIComponent(sessionId)}/runs`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...this.headers },
      body: JSON.stringify({
        prompt,
        request_id: requestId,
        ...(images?.length ? { images } : {}),
        ...(files?.length ? { files } : {}),
      }),
    });
    if (!res.ok) throw new Error(`submitRun failed (${res.status})`);
    return (await res.json()) as SubmitRunResponse;
  }

  async resolveApproval(approvalId: string, decision: "approve" | "deny", note = ""): Promise<void> {
    const res = await fetch(`${this.baseUrl}/v1/approvals/${encodeURIComponent(approvalId)}/resolve`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...this.headers },
      body: JSON.stringify({ decision, note }),
    });
    if (!res.ok) throw new Error(`resolveApproval failed (${res.status})`);
  }

  async subscribe(
    sessionId: string,
    afterSeq: number,
    onEvent: (envelope: GatewayEventEnvelope) => void,
    signal?: AbortSignal,
  ): Promise<void> {
    const reqHeaders: Record<string, string> = {
      Accept: "text/event-stream",
      "Cache-Control": "no-cache",
      ...this.headers,
    };
    if (afterSeq > 0) reqHeaders["Last-Event-ID"] = String(afterSeq);
    const res = await fetch(
      `${this.baseUrl}/v1/sessions/${encodeURIComponent(sessionId)}/events?after_seq=${afterSeq}`,
      { headers: reqHeaders, signal },
    );
    if (res.status === 410) {
      throw new TransportError("SSE resume cursor expired (410)", "cursor_expired", 410);
    }
    if (!res.ok || !res.body) {
      throw new TransportError(`SSE subscribe failed (${res.status})`, "sse_failed", res.status);
    }
    for await (const frame of decodeSSE(res.body, signal)) {
      const parsedId = frame.id ? Number.parseInt(frame.id, 10) : Number.NaN;
      const payload =
        frame.data && typeof frame.data === "object"
          ? (frame.data as Record<string, unknown>)
          : { value: frame.data };
      const payloadSeq = typeof payload.seq === "number" ? payload.seq : 0;
      const seq = Number.isFinite(parsedId) ? parsedId : payloadSeq;
      onEvent({
        seq,
        event: frame.event || "message",
        session_id: sessionId,
        payload,
      });
    }
  }

  /**
   * Resumable SSE loop preserving cursor across transient drops, `online`, and bfcache `pageshow`.
   */
  subscribeResumable(options: ResumableSubscribeOptions): Promise<void> {
    return subscribeResumableTransport(this, options);
  }
}

export async function subscribeResumableTransport(
  transport: GatewayTransport,
  options: ResumableSubscribeOptions,
): Promise<void> {
  const {
    sessionId,
    getAfterSeq,
    onEvent,
    signal,
    onConnected,
    onReconnectScheduled,
    onCursorExpired,
    baseDelayMs = 250,
    maxDelayMs = 4000,
  } = options;
  let attempt = 0;
  while (!signal?.aborted) {
    let attemptController: AbortController | null =
      typeof AbortController !== "undefined" ? new AbortController() : null;
    const onParentAbort = () => attemptController?.abort();
    signal?.addEventListener("abort", onParentAbort, { once: true });

    const onPageShow = (event: Event) => {
      if ((event as { persisted?: boolean }).persisted) {
        attempt = 0;
        attemptController?.abort();
      }
    };
    const hasWindow = typeof window !== "undefined" && typeof window.addEventListener === "function";
    if (hasWindow) window.addEventListener("pageshow", onPageShow);

    try {
      onConnected?.();
      await transport.subscribe(
        sessionId,
        getAfterSeq(),
        (envelope) => {
          attempt = 0;
          onEvent(envelope);
        },
        attemptController?.signal ?? signal,
      );
    } catch (err) {
      if (signal?.aborted) return;
      if (err instanceof TransportError && err.code === "cursor_expired") {
        onCursorExpired?.(err);
        throw err;
      }
      if (attemptController?.signal.aborted && !signal?.aborted) {
        continue;
      }
      attempt += 1;
      const delayMs = Math.min(maxDelayMs, baseDelayMs * 2 ** Math.min(attempt - 1, 5));
      onReconnectScheduled?.(attempt, delayMs, err);
      await waitWithAbortAndWake(delayMs, signal);
      continue;
    } finally {
      signal?.removeEventListener("abort", onParentAbort);
      if (hasWindow) window.removeEventListener("pageshow", onPageShow);
      attemptController = null;
    }

    if (signal?.aborted) return;
    attempt += 1;
    const delayMs = Math.min(maxDelayMs, baseDelayMs * 2 ** Math.min(attempt - 1, 5));
    onReconnectScheduled?.(attempt, delayMs);
    await waitWithAbortAndWake(delayMs, signal);
  }
}

function waitWithAbortAndWake(ms: number, signal?: AbortSignal): Promise<void> {
  if (signal?.aborted) return Promise.resolve();
  return new Promise<void>((resolve) => {
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      signal?.removeEventListener("abort", finish);
      if (hasWindow) {
        window.removeEventListener("pageshow", onWake);
        window.removeEventListener("online", onWake);
      }
      resolve();
    };
    const onWake = (event?: Event) => {
      if (!event || event.type !== "pageshow" || (event as { persisted?: boolean }).persisted) {
        finish();
      }
    };
    const timer = setTimeout(finish, ms);
    signal?.addEventListener("abort", finish, { once: true });
    const hasWindow = typeof window !== "undefined" && typeof window.addEventListener === "function";
    if (hasWindow) {
      window.addEventListener("pageshow", onWake);
      window.addEventListener("online", onWake);
    }
  });
}

export interface BridgeRpcHost {
  invoke<T = unknown>(method: string, params?: Record<string, unknown>): Promise<T>;
  onEvent(listener: (envelope: GatewayEventEnvelope) => void): () => void;
}

export class WkWebViewBridgeTransport implements GatewayTransport {
  readonly kind = "wkwebview" as const;
  private readonly bridge: BridgeRpcHost;

  constructor(bridge: BridgeRpcHost) {
    this.bridge = bridge;
  }

  listSessions(): Promise<SessionSummary[]> {
    return this.bridge.invoke<SessionSummary[]>("sessions.list");
  }

  submitRun(
    sessionId: string,
    prompt: string,
    requestId: string,
    images?: string[],
    files?: { name: string; size: number; data: string }[],
  ): Promise<SubmitRunResponse> {
    return this.bridge.invoke<SubmitRunResponse>("runs.submit", {
      sessionId,
      prompt,
      requestId,
      ...(images?.length ? { images } : {}),
      ...(files?.length ? { files } : {}),
    });
  }

  async resolveApproval(approvalId: string, decision: "approve" | "deny", note = ""): Promise<void> {
    await this.bridge.invoke("approvals.resolve", { approvalId, decision, note });
  }

  async subscribe(
    sessionId: string,
    afterSeq: number,
    onEvent: (envelope: GatewayEventEnvelope) => void,
    signal?: AbortSignal,
  ): Promise<void> {
    await this.bridge.invoke("events.subscribe", { sessionId, afterSeq });
    return new Promise<void>((resolve) => {
      const unsub = this.bridge.onEvent((env) => {
        if (!env.session_id || env.session_id === sessionId) onEvent(env);
      });
      if (signal?.aborted) {
        unsub();
        resolve();
        return;
      }
      signal?.addEventListener(
        "abort",
        () => {
          unsub();
          resolve();
        },
        { once: true },
      );
    });
  }
}

export class VsCodeWebviewTransport implements GatewayTransport {
  readonly kind = "vscode" as const;
  private readonly bridge: BridgeRpcHost;

  constructor(bridge: BridgeRpcHost) {
    this.bridge = bridge;
  }

  listSessions(): Promise<SessionSummary[]> {
    return this.bridge.invoke<SessionSummary[]>("sessions.list");
  }

  submitRun(
    sessionId: string,
    prompt: string,
    requestId: string,
    images?: string[],
    files?: { name: string; size: number; data: string }[],
  ): Promise<SubmitRunResponse> {
    return this.bridge.invoke<SubmitRunResponse>("runs.submit", {
      sessionId,
      prompt,
      requestId,
      ...(images?.length ? { images } : {}),
      ...(files?.length ? { files } : {}),
    });
  }

  async resolveApproval(approvalId: string, decision: "approve" | "deny", note = ""): Promise<void> {
    await this.bridge.invoke("approvals.resolve", { approvalId, decision, note });
  }

  async subscribe(
    sessionId: string,
    afterSeq: number,
    onEvent: (envelope: GatewayEventEnvelope) => void,
    signal?: AbortSignal,
  ): Promise<void> {
    await this.bridge.invoke("events.subscribe", { sessionId, afterSeq });
    return new Promise<void>((resolve) => {
      const unsub = this.bridge.onEvent((env) => {
        if (!env.session_id || env.session_id === sessionId) onEvent(env);
      });
      if (signal?.aborted) {
        unsub();
        resolve();
        return;
      }
      signal?.addEventListener(
        "abort",
        () => {
          unsub();
          resolve();
        },
        { once: true },
      );
    });
  }
}
