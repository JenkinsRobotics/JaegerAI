/**
 * Write-ahead SessionStore combining optimistic message submission,
 * immutable clientKey retention, SeqCursor deduplication, StreamingDeltaBatcher coalescing,
 * and granular useSyncExternalStore leaf subscriptions.
 */

import {
  SeqCursor,
  createInitialSessionState,
  reduceSessionEvent,
  withImmutableClientKey,
  type ApprovalPart,
  type ChatMessage,
  type GatewayEventEnvelope,
  type QueuedPromptItem,
  type RunStatus,
  type SessionStreamState,
} from "@jaeger/ui-protocol";
import { StreamingDeltaBatcher } from "./batcher";
import { subscribeResumableTransport, type GatewayTransport, type TransportError } from "./transport";

export type SessionListener = (state: SessionStreamState) => void;
export type VoidListener = () => void;

export interface SessionMetaSnapshot {
  sessionId: string;
  status: RunStatus;
  lastError: string | null;
  pendingApprovals: ApprovalPart[];
  queuedPrompts: QueuedPromptItem[] | undefined;
}

export interface SessionConnectOptions {
  onConnected?: () => void;
  onReconnecting?: (attempt: number, delayMs: number, error?: unknown) => void;
  onCursorExpired?: (error: TransportError) => void;
  signal?: AbortSignal;
}

const LATEST_ASSISTANT_KEY = "__latest_assistant__";

function isActiveStatus(status: RunStatus): boolean {
  return status === "running" || status === "queued" || status === "awaiting_approval";
}

function selectStreamingLeaf(state: SessionStreamState, requestId?: string): ChatMessage | null {
  const messages = state.messages;
  if (requestId) {
    for (let i = messages.length - 1; i >= 0; i--) {
      const m = messages[i]!;
      if (m.role === "assistant" && m.request_id === requestId) return m;
    }
    return null;
  }
  for (let i = messages.length - 1; i >= 0; i--) {
    const m = messages[i]!;
    if (!m.background && m.role === "assistant") return m;
  }
  return null;
}

function buildMetaSnapshot(state: SessionStreamState): SessionMetaSnapshot {
  return {
    sessionId: state.sessionId,
    status: state.status,
    lastError: state.lastError,
    pendingApprovals: state.pendingApprovals,
    queuedPrompts: state.queuedPrompts,
  };
}

function metaEqual(a: SessionMetaSnapshot, b: SessionStreamState): boolean {
  return (
    a.sessionId === b.sessionId &&
    a.status === b.status &&
    a.lastError === b.lastError &&
    a.pendingApprovals === b.pendingApprovals &&
    a.queuedPrompts === b.queuedPrompts
  );
}

export class SessionStore {
  private state: SessionStreamState;
  private metaSnapshot: SessionMetaSnapshot;
  private readonly cursor: SeqCursor;
  private readonly transport: GatewayTransport;
  private readonly settledHistory = new Set<string>();
  private readonly listeners = new Set<SessionListener>();
  private readonly metaListeners = new Set<VoidListener>();
  private readonly leafListeners = new Map<string, Set<VoidListener>>();
  private readonly batcher: StreamingDeltaBatcher<GatewayEventEnvelope>;

  constructor(sessionId: string, transport: GatewayTransport, initialSeq = 0) {
    this.state = createInitialSessionState(sessionId);
    this.metaSnapshot = buildMetaSnapshot(this.state);
    this.cursor = new SeqCursor(initialSeq);
    this.transport = transport;
    this.batcher = new StreamingDeltaBatcher<GatewayEventEnvelope>((frames) => {
      const prev = this.state;
      let next = prev;
      for (const frame of frames) {
        const res = this.cursor.advance(frame.seq);
        if (frame.seq === 0 || res.accepted) {
          next = this.reduce(next, frame);
        }
      }
      if (next !== prev) {
        this.commitState(prev, next);
      }
    });
  }

  private reduce(state: SessionStreamState, event: GatewayEventEnvelope): SessionStreamState {
    const request = event.payload.request_id;
    if (typeof request === "string" && this.settledHistory.has(request)) {
      return { ...state, lastSeq: Math.max(state.lastSeq, event.seq) };
    }
    return reduceSessionEvent(state, event);
  }

  reconcileHistory(messages: ChatMessage[], afterSeq: number): void {
    this.flush();
    const prevState = this.state;

    const byId = new Map<string, ChatMessage>();
    const byRecordId = new Map<number, ChatMessage>();
    const byRequestRole = new Map<string, ChatMessage>();
    for (const m of prevState.messages) {
      const keyed = withImmutableClientKey(m);
      byId.set(keyed.id, keyed);
      if (keyed.record_id !== undefined) byRecordId.set(keyed.record_id, keyed);
      if (keyed.request_id) byRequestRole.set(`${keyed.role}:${keyed.request_id}`, keyed);
    }

    const mergedByClientKey = new Map<string, ChatMessage>();
    const persistedKeys = new Set<string>();

    const findMatch = (message: ChatMessage): ChatMessage | undefined => {
      if (byId.has(message.id)) return byId.get(message.id);
      if (message.record_id !== undefined && byRecordId.has(message.record_id)) {
        return byRecordId.get(message.record_id);
      }
      if (message.request_id) {
        return byRequestRole.get(`${message.role}:${message.request_id}`);
      }
      return undefined;
    };

    for (const incoming of messages) {
      if (incoming.role === "assistant" && incoming.request_id) {
        this.settledHistory.add(incoming.request_id);
      }
      const previous = findMatch(incoming);
      let nextMsg: ChatMessage;
      if (
        previous &&
        previous.role === "assistant" &&
        (!incoming.content || previous.content.trimEnd().endsWith(incoming.content.trimEnd()))
      ) {
        nextMsg = withImmutableClientKey(
          {
            ...previous,
            id: incoming.id || previous.id,
            record_id: incoming.record_id ?? previous.record_id,
            created_at: incoming.created_at,
          },
          previous,
        );
      } else {
        nextMsg = withImmutableClientKey(incoming, previous);
      }
      const key = nextMsg.clientKey!;
      persistedKeys.add(key);
      mergedByClientKey.set(key, nextMsg);
    }

    const firstDate = messages[0]?.created_at;
    let firstRecordId: number | undefined;
    for (const m of messages) {
      if (m.record_id !== undefined) {
        firstRecordId = firstRecordId === undefined ? m.record_id : Math.min(firstRecordId, m.record_id);
      }
    }

    let hasInFlight = false;
    for (const existing of prevState.messages) {
      const keyed = withImmutableClientKey(existing);
      const key = keyed.clientKey!;
      if (persistedKeys.has(key)) continue;

      const isOlderPrepended =
        (firstDate !== undefined && keyed.created_at < firstDate) ||
        (firstRecordId !== undefined && keyed.record_id !== undefined && keyed.record_id < firstRecordId);
      const isSettled = keyed.request_id !== undefined && this.settledHistory.has(keyed.request_id);
      const isInFlightTurn =
        Boolean(keyed.optimistic) ||
        (keyed.request_id !== undefined && !this.settledHistory.has(keyed.request_id)) ||
        (isActiveStatus(prevState.status) && keyed.role === "assistant" && !keyed.background && !keyed.request_id);

      if (isInFlightTurn) hasInFlight = true;
      if (isOlderPrepended || isSettled || isInFlightTurn) {
        mergedByClientKey.set(key, keyed);
      }
    }

    const reconciled = [...mergedByClientKey.values()].sort((a, b) => a.created_at - b.created_at);
    const nextSeq = Math.max(this.cursor.lastSeq, afterSeq);
    this.cursor.reset(nextSeq);

    const nextStatus: RunStatus = hasInFlight && isActiveStatus(prevState.status)
      ? prevState.status
      : (prevState.queuedPrompts?.length ?? 0) > 0
        ? "queued"
        : "idle";

    const nextState: SessionStreamState = {
      ...prevState,
      lastSeq: nextSeq,
      status: nextStatus,
      messages: reconciled,
    };
    this.commitState(prevState, nextState);
  }

  prependHistory(messages: ChatMessage[]): void {
    const prevState = this.state;
    const knownIds = new Set(prevState.messages.map((m) => m.id));
    const knownRecordIds = new Set(
      prevState.messages.map((m) => m.record_id).filter((id): id is number => id !== undefined),
    );
    const knownKeys = new Set(prevState.messages.map((m) => withImmutableClientKey(m).clientKey!));

    const prepended: ChatMessage[] = [];
    for (const raw of messages) {
      if (raw.role === "assistant" && raw.request_id) this.settledHistory.add(raw.request_id);
      const keyed = withImmutableClientKey(raw);
      if (
        knownIds.has(keyed.id) ||
        knownKeys.has(keyed.clientKey!) ||
        (keyed.record_id !== undefined && knownRecordIds.has(keyed.record_id))
      ) {
        continue;
      }
      knownIds.add(keyed.id);
      knownKeys.add(keyed.clientKey!);
      if (keyed.record_id !== undefined) knownRecordIds.add(keyed.record_id);
      prepended.push(keyed);
    }
    if (!prepended.length) return;
    this.commitState(prevState, {
      ...prevState,
      messages: [...prepended, ...prevState.messages],
    });
  }

  mergeExternalHistory(messages: ChatMessage[]): void {
    const prevState = this.state;
    const knownIds = new Set(prevState.messages.map((m) => m.id));
    const knownRecordIds = new Set(
      prevState.messages.map((m) => m.record_id).filter((id): id is number => id !== undefined),
    );
    const added: ChatMessage[] = [];
    for (const raw of messages) {
      if (knownIds.has(raw.id)) continue;
      if (raw.record_id !== undefined && knownRecordIds.has(raw.record_id)) continue;
      const keyed = withImmutableClientKey(raw);
      knownIds.add(keyed.id);
      if (keyed.record_id !== undefined) knownRecordIds.add(keyed.record_id);
      added.push(keyed);
    }
    if (!added.length) return;
    this.commitState(prevState, {
      ...prevState,
      messages: [...prevState.messages, ...added].sort((a, b) => a.created_at - b.created_at),
    });
  }

  getSnapshot(): SessionStreamState {
    return this.state;
  }

  getSessionMetaSnapshot(): SessionMetaSnapshot {
    return this.metaSnapshot;
  }

  getStreamingSnapshot(requestId?: string): ChatMessage | null {
    return selectStreamingLeaf(this.state, requestId);
  }

  get lastSeq(): number {
    return this.cursor.lastSeq;
  }

  subscribe(listener: SessionListener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  subscribeSession(listener: VoidListener): () => void {
    const wrapped: SessionListener = () => listener();
    this.listeners.add(wrapped);
    return () => {
      this.listeners.delete(wrapped);
    };
  }

  subscribeSessionMeta(listener: VoidListener): () => void {
    this.metaListeners.add(listener);
    return () => {
      this.metaListeners.delete(listener);
    };
  }

  subscribeStreamingLeaf(requestId: string | undefined, listener: VoidListener): () => void {
    const key = requestId || LATEST_ASSISTANT_KEY;
    let bucket = this.leafListeners.get(key);
    if (!bucket) {
      bucket = new Set();
      this.leafListeners.set(key, bucket);
    }
    bucket.add(listener);
    return () => {
      const current = this.leafListeners.get(key);
      if (!current) return;
      current.delete(listener);
      if (current.size === 0) this.leafListeners.delete(key);
    };
  }

  applyEvent(envelope: GatewayEventEnvelope, immediate = false): void {
    if (immediate) {
      this.flush();
      const res = this.cursor.advance(envelope.seq);
      if (envelope.seq === 0 || res.accepted) {
        const prev = this.state;
        const next = this.reduce(prev, envelope);
        if (next !== prev) {
          this.commitState(prev, next);
        }
      }
      return;
    }
    this.batcher.push(envelope);
  }

  flush(): void {
    this.batcher.flushNow();
  }

  /**
   * Open a single resumable stream for this session anchored to `this.cursor.lastSeq`.
   * Reconnects automatically on transient errors and `pageshow` bfcache restores without dropping state.
   */
  connect(options: SessionConnectOptions = {}): () => void {
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    const onExternalAbort = () => controller?.abort();
    options.signal?.addEventListener("abort", onExternalAbort, { once: true });
    const activeSignal = controller?.signal ?? options.signal;

    void subscribeResumableTransport(this.transport, {
      sessionId: this.state.sessionId,
      getAfterSeq: () => this.cursor.lastSeq,
      onEvent: (envelope) => this.applyEvent(envelope),
      signal: activeSignal,
      onConnected: options.onConnected,
      onReconnectScheduled: options.onReconnecting,
      onCursorExpired: options.onCursorExpired,
    }).catch(() => {
      /* handled via callbacks / signal */
    });

    return () => {
      options.signal?.removeEventListener("abort", onExternalAbort);
      controller?.abort();
    };
  }

  /**
   * Write-ahead optimistic prompt submission with single-ID rollback on transport failure.
   */
  async sendPrompt(
    prompt: string,
    requestId?: string,
    images?: string[],
    files?: { name: string; size: number; data: string }[],
  ): Promise<string> {
    const rid =
      requestId ||
      (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
        ? `req_${crypto.randomUUID().replace(/-/g, "").slice(0, 12)}`
        : `req_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`);

    const optimisticMsg: ChatMessage = {
      id: `opt_${rid}`,
      clientKey: `cli_${rid}`,
      session_id: this.state.sessionId,
      role: "user",
      content: prompt,
      parts: [{ type: "text", text: prompt }],
      created_at: Date.now() / 1000,
      request_id: rid,
      optimistic: true,
    };

    const prevState = this.state;
    const wasActive = isActiveStatus(prevState.status);
    this.commitState(prevState, {
      ...prevState,
      status: wasActive ? prevState.status : "queued",
      lastError: null,
      messages: [...prevState.messages, optimisticMsg],
    });

    try {
      await this.transport.submitRun(this.state.sessionId, prompt, rid, images, files);
      const current = this.state;
      this.commitState(current, {
        ...current,
        messages: current.messages.map((m) =>
          m.id === optimisticMsg.id ? withImmutableClientKey({ ...m, optimistic: false }, m) : m,
        ),
      });
      return rid;
    } catch (err) {
      const current = this.state;
      const stillRunning = current.messages.some(
        (m) => m.role === "assistant" && m.request_id !== rid && isActiveStatus(current.status),
      );
      this.commitState(current, {
        ...current,
        status: stillRunning ? current.status : "failed",
        lastError: err instanceof Error ? err.message : String(err),
        messages: current.messages.filter((m) => m.id !== optimisticMsg.id),
      });
      throw err;
    }
  }

  dispose(): void {
    this.batcher.dispose();
    this.listeners.clear();
    this.metaListeners.clear();
    this.leafListeners.clear();
  }

  private commitState(prevState: SessionStreamState, nextState: SessionStreamState): void {
    this.state = nextState;
    const metaChanged = !metaEqual(this.metaSnapshot, nextState);
    if (metaChanged) {
      this.metaSnapshot = buildMetaSnapshot(nextState);
    }

    for (const listener of this.listeners) {
      listener(nextState);
    }
    if (metaChanged) {
      for (const listener of this.metaListeners) {
        listener();
      }
    }
    if (this.leafListeners.size > 0) {
      for (const [key, bucket] of this.leafListeners) {
        const reqId = key === LATEST_ASSISTANT_KEY ? undefined : key;
        const prevLeaf = selectStreamingLeaf(prevState, reqId);
        const nextLeaf = selectStreamingLeaf(nextState, reqId);
        if (!Object.is(prevLeaf, nextLeaf)) {
          for (const listener of bucket) {
            listener();
          }
        }
      }
    }
  }
}
