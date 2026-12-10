import { useCallback, useEffect, useRef, useState } from "react";
import {
  BrowserStorageSubmissionJournal,
  JaegerRpcError,
  JaegerWsClient,
  type ClientHelloResult,
  type JsonRpcEventFrame,
  type MessageCompletePayload,
  type MessageDeltaPayload,
  type PromptAttachment,
  type StoredMessageRecord,
  type SubmissionJournal,
  type TurnStatePayload,
  type WebSocketLike,
  type WsConnectionState,
} from "@jaeger/ui-protocol";

export interface SessionIdStore {
  load(): string | null;
  save(sessionId: string | null): void;
}

export class BrowserSessionIdStore implements SessionIdStore {
  private readonly key: string;
  constructor(storageKey: string) {
    this.key = `${storageKey}:active_session`;
  }
  load(): string | null {
    if (typeof localStorage === "undefined") return null;
    try {
      const val = localStorage.getItem(this.key);
      return val && val.trim() ? val.trim() : null;
    } catch {
      return null;
    }
  }
  save(sessionId: string | null): void {
    if (typeof localStorage === "undefined") return;
    try {
      if (sessionId && sessionId.trim()) localStorage.setItem(this.key, sessionId.trim());
      else localStorage.removeItem(this.key);
    } catch {
      // Ignore quota / privacy mode errors.
    }
  }
}

export class MemorySessionIdStore implements SessionIdStore {
  private current: string | null = null;
  load(): string | null {
    return this.current;
  }
  save(sessionId: string | null): void {
    this.current = sessionId && sessionId.trim() ? sessionId.trim() : null;
  }
}

export interface CanonicalChatMessage {
  key: string;
  role: "user" | "assistant";
  content: string;
  requestId?: string;
  messageId?: number;
  attachments?: string[];
  status: "sending" | "admitted" | "streaming" | "complete" | "failed";
}

export interface UseCanonicalChatOptions {
  wsUrl: string;
  token?: string;
  initialSessionId?: string | null;
  storageKey?: string;
  journal?: SubmissionJournal;
  sessionStore?: SessionIdStore;
  webSocketFactory?: (url: string) => WebSocketLike;
  maxReconnectDelayMs?: number;
}

function makeInputId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `in_${crypto.randomUUID().replace(/-/g, "").slice(0, 16)}`;
  }
  return `in_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
}

export function mergeSnapshotMessages(
  existing: CanonicalChatMessage[],
  stored: StoredMessageRecord[],
): CanonicalChatMessage[] {
  const next = [...existing];
  for (const row of stored) {
    if (row.role !== "user" && row.role !== "assistant") continue;
    const reqId = row.request_id || undefined;
    const matchIdx = next.findIndex(
      (item) =>
        item.role === row.role &&
        ((reqId && item.requestId === reqId) || (row.id > 0 && item.messageId === row.id)),
    );
    const hydrated: CanonicalChatMessage = {
      key: reqId ? `${row.role[0]}_${reqId}` : `db_${row.role}_${row.id}`,
      role: row.role,
      content: row.content,
      requestId: reqId,
      messageId: row.id > 0 ? row.id : undefined,
      attachments: matchIdx >= 0 ? next[matchIdx]!.attachments : undefined,
      status: "complete",
    };
    if (matchIdx >= 0) {
      next[matchIdx] = hydrated;
    } else {
      next.push(hydrated);
    }
  }
  return next;
}

export function useCanonicalChat(options: UseCanonicalChatOptions) {
  const [connectionState, setConnectionState] = useState<WsConnectionState>("disconnected");
  const [sessionId, setSessionId] = useState<string | null>(options.initialSessionId ?? null);
  const [messages, setMessages] = useState<CanonicalChatMessage[]>([]);
  const [running, setRunning] = useState(false);
  const [executionGeneration, setExecutionGeneration] = useState(0);
  const [pendingCount, setPendingCount] = useState(0);
  const [replayedAckCount, setReplayedAckCount] = useState(0);
  const [reconnectCount, setReconnectCount] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const clientRef = useRef<JaegerWsClient | null>(null);
  const sessionStoreRef = useRef<SessionIdStore | null>(null);
  const sessionIdRef = useRef<string | null>(options.initialSessionId ?? null);
  const hydratedRef = useRef(false);
  const flushingRef = useRef(false);
  const hadConnectedOnceRef = useRef(false);

  const syncPendingCount = useCallback(() => {
    const client = clientRef.current;
    setPendingCount(client ? client.getPendingSubmissions().length : 0);
  }, []);

  const hydrateSession = useCallback(async (client: JaegerWsClient, sid: string) => {
    const snap = await client.call("session.resume", {
      session_id: sid,
      include_messages: true,
      message_limit: 200,
    });
    sessionIdRef.current = snap.handle.session_id;
    sessionStoreRef.current?.save(snap.handle.session_id);
    setSessionId(snap.handle.session_id);
    setExecutionGeneration((prev) => Math.max(prev, snap.handle.execution_generation));
    setRunning(snap.handle.execution_state === "running");
    client.trackSession(snap.handle.session_id, snap.latest_seq);
    setMessages((prev) => mergeSnapshotMessages(prev, snap.messages ?? []));
  }, []);

  const createFreshSession = useCallback(async (client: JaegerWsClient) => {
    const created = await client.call("session.create", { title: "Canonical Chat" });
    const activeSid = created.handle.session_id;
    sessionIdRef.current = activeSid;
    sessionStoreRef.current?.save(activeSid);
    setSessionId(activeSid);
    setExecutionGeneration(created.handle.execution_generation);
    setRunning(created.handle.execution_state === "running");
    client.trackSession(activeSid, created.latest_seq);
    setMessages((prev) => mergeSnapshotMessages(prev, created.messages ?? []));
    return activeSid;
  }, []);

  const flushPendingSubmissions = useCallback(
    async (client: JaegerWsClient, activeSid: string) => {
      if (flushingRef.current) return;
      const pending = client.getPendingSubmissions().filter((item) => item.session_id === activeSid);
      if (pending.length === 0) return;
      flushingRef.current = true;
      try {
        for (const item of pending) {
          try {
            const res = await client.submitPrompt({
              session_id: item.session_id,
              input_id: item.input_id,
              prompt: item.prompt,
              attachments: item.attachments ?? [],
              images: item.images ?? [],
              model: item.model ?? null,
            });
            syncPendingCount();
            if (res.admitted) {
              setError(null);
              if (res.replayed) {
                setReplayedAckCount((c) => c + 1);
              }
              setExecutionGeneration((prev) => Math.max(prev, res.execution_generation));
              setMessages((prev) =>
                prev.map((m) =>
                  m.role === "user" && m.requestId === item.input_id ? { ...m, status: "admitted" } : m,
                ),
              );
            } else {
              const reason = res.refusal_reason || "Submission refused";
              setError(reason);
              setMessages((prev) =>
                prev.map((m) =>
                  m.role === "user" && m.requestId === item.input_id ? { ...m, status: "failed" } : m,
                ),
              );
            }
          } catch {
            // Socket dropped again before ACK; journal entry stays persisted for the next reconnect.
            syncPendingCount();
            break;
          }
        }
      } finally {
        flushingRef.current = false;
      }
    },
    [syncPendingCount],
  );

  useEffect(() => {
    const storageKey = options.storageKey || "jaeger.ws.pending_submissions.v1";
    const journal = options.journal ?? new BrowserStorageSubmissionJournal(storageKey);
    const sessionStore =
      options.sessionStore ??
      (options.journal ? new MemorySessionIdStore() : new BrowserSessionIdStore(storageKey));
    sessionStoreRef.current = sessionStore;
    const client = new JaegerWsClient({
      url: options.wsUrl,
      token: options.token,
      source: "web",
      reconnect: true,
      maxReconnectDelayMs: options.maxReconnectDelayMs ?? 1500,
      journal,
      webSocketFactory: options.webSocketFactory,
    });
    clientRef.current = client;
    syncPendingCount();

    const offState = client.onStateChange((nextState) => {
      setConnectionState(nextState);
      if (nextState === "connected") {
        if (hadConnectedOnceRef.current) {
          setReconnectCount((c) => c + 1);
        } else {
          hadConnectedOnceRef.current = true;
        }
      }
    });

    const offEvent = client.onEvent((frame: JsonRpcEventFrame) => {
      const ev = frame.params.event;
      if (ev === "turn.state") {
        const payload = frame.params.payload as TurnStatePayload;
        if (sessionIdRef.current && payload.session_id !== sessionIdRef.current) return;
        setRunning(payload.state === "running");
        if (payload.execution_generation > 0) {
          setExecutionGeneration((prev) => Math.max(prev, payload.execution_generation));
        }
        return;
      }
      if (ev === "message.delta") {
        const payload = frame.params.payload as MessageDeltaPayload;
        if (sessionIdRef.current && payload.session_id !== sessionIdRef.current) return;
        if (payload.channel !== "answer") return;
        const reqId = payload.request_id || `gen_${payload.execution_generation}`;
        if (payload.execution_generation > 0) {
          setExecutionGeneration((prev) => Math.max(prev, payload.execution_generation));
        }
        setRunning(true);
        setMessages((prev) => {
          const idx = prev.findIndex((m) => m.role === "assistant" && m.requestId === reqId);
          if (idx >= 0) {
            const cur = prev[idx]!;
            if (cur.status === "complete") return prev;
            const copy = [...prev];
            copy[idx] = { ...cur, content: cur.content + payload.delta, status: "streaming" };
            return copy;
          }
          return [
            ...prev,
            {
              key: `a_${reqId}`,
              role: "assistant",
              content: payload.delta,
              requestId: reqId,
              status: "streaming",
            },
          ];
        });
        return;
      }
      if (ev === "message.complete") {
        const payload = frame.params.payload as MessageCompletePayload;
        if (sessionIdRef.current && payload.session_id !== sessionIdRef.current) return;
        const reqId = payload.request_id || `gen_${payload.execution_generation}`;
        setRunning(false);
        setMessages((prev) => {
          const idx = prev.findIndex(
            (m) =>
              m.role === "assistant" &&
              (m.requestId === reqId || (payload.message_id != null && m.messageId === payload.message_id)),
          );
          const finalized: CanonicalChatMessage = {
            key: `a_${reqId}`,
            role: "assistant",
            content: payload.content,
            requestId: reqId,
            messageId: payload.message_id ?? undefined,
            status: payload.error ? "failed" : "complete",
          };
          if (idx >= 0) {
            const copy = [...prev];
            copy[idx] = finalized;
            return copy;
          }
          return [...prev, finalized];
        });
      }
    });

    const offHello = client.onHello((hello: ClientHelloResult) => {
      void (async () => {
        try {
          let activeSid = sessionIdRef.current;
          if (!hydratedRef.current) {
            const targetSid = options.initialSessionId || sessionStore.load();
            if (targetSid) {
              try {
                await hydrateSession(client, targetSid);
                activeSid = sessionIdRef.current;
              } catch (err) {
                if (err instanceof JaegerRpcError && err.code === 4004) {
                  sessionStore.save(null);
                  activeSid = await createFreshSession(client);
                } else {
                  throw err;
                }
              }
            } else {
              activeSid = await createFreshSession(client);
            }
            hydratedRef.current = true;
          } else if (activeSid) {
            const replay = (hello.replays ?? []).find((r) => r.session_id === activeSid);
            if (!replay || replay.snapshot_required) {
              await hydrateSession(client, activeSid);
            }
          }
          if (activeSid) {
            await flushPendingSubmissions(client, activeSid);
          }
        } catch (err) {
          setError(err instanceof Error ? err.message : String(err));
        }
      })();
    });

    client.connect();

    return () => {
      hydratedRef.current = false;
      offState();
      offEvent();
      offHello();
      client.close();
      clientRef.current = null;
    };
  }, [
    options.wsUrl,
    options.token,
    options.initialSessionId,
    options.storageKey,
    options.journal,
    options.sessionStore,
    options.webSocketFactory,
    options.maxReconnectDelayMs,
    createFreshSession,
    hydrateSession,
    flushPendingSubmissions,
    syncPendingCount,
  ]);

  const sendPrompt = useCallback(
    async (
      rawPrompt: string,
      attachments: PromptAttachment[] = [],
      model?: string | null,
    ): Promise<boolean> => {
      const client = clientRef.current;
      const sid = sessionIdRef.current;
      const cleanedPrompt = rawPrompt.trim();
      if (!client || !sid) {
        setError("Session is not ready yet.");
        return false;
      }
      if (!cleanedPrompt && attachments.length === 0) {
        return false;
      }

      const inputId = makeInputId();
      const cleanedModel = model && model.trim() ? model.trim() : null;
      setError(null);
      setMessages((prev) => [
        ...prev,
        {
          key: `u_${inputId}`,
          role: "user",
          content: cleanedPrompt || `Attached ${attachments.map((a) => a.name).join(", ")}`,
          requestId: inputId,
          attachments: attachments.map((a) => a.name),
          status: "sending",
        },
      ]);

      try {
        const promise = client.submitPrompt({
          session_id: sid,
          input_id: inputId,
          prompt: cleanedPrompt,
          attachments,
          images: [],
          model: cleanedModel,
        });
        syncPendingCount();
        const res = await promise;
        syncPendingCount();
        if (res.admitted) {
          if (res.replayed) {
            setReplayedAckCount((c) => c + 1);
          }
          setExecutionGeneration((prev) => Math.max(prev, res.execution_generation));
          setMessages((prev) =>
            prev.map((m) =>
              m.role === "user" && m.requestId === inputId ? { ...m, status: "admitted" } : m,
            ),
          );
          return true;
        }
        const reason = res.refusal_reason || "Submission refused";
        setError(reason);
        setMessages((prev) =>
          prev.map((m) => (m.role === "user" && m.requestId === inputId ? { ...m, status: "failed" } : m)),
        );
        return false;
      } catch {
        // Disconnected before ACK: keep the durable journal record so reconnect retries with the same input_id.
        syncPendingCount();
        return false;
      }
    },
    [syncPendingCount],
  );

  const stopTurn = useCallback(async () => {
    const client = clientRef.current;
    const sid = sessionIdRef.current;
    if (!client || !sid || executionGeneration < 1) return;
    try {
      await client.call("prompt.stop", {
        session_id: sid,
        execution_generation: executionGeneration,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [executionGeneration]);

  const startNewSession = useCallback(async () => {
    const client = clientRef.current;
    if (!client) return;
    setError(null);
    setMessages([]);
    setRunning(false);
    setExecutionGeneration(0);
    try {
      await createFreshSession(client);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [createFreshSession]);

  return {
    connectionState,
    sessionId,
    messages,
    running,
    executionGeneration,
    pendingCount,
    replayedAckCount,
    reconnectCount,
    error,
    sendPrompt,
    stopTurn,
    startNewSession,
  };
}
