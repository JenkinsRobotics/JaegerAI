import { useCallback, useEffect, useRef, useState } from "react";
import type { ApprovalPart, ChatMessage, QueuedPromptItem, SessionSummary } from "@jaeger/ui-protocol";
import { HttpSseTransport, SessionStore, ThreadStore } from "@jaeger/ui-sdk";
import { notifyRunEvent } from "./userPreferences";
import {
  createSessionCheckpointHelper,
  transcriptMessages,
  type HistoryPage,
} from "./SessionCheckpointHelper";

export { createSessionCheckpointHelper, transcriptMessages, type HistoryPage };

export function useGatewaySessionController({
  baseUrl,
  isEmbeddedNonChat,
  isChatMounted,
  isChatDest,
  onRunSent,
}: {
  baseUrl: string;
  isEmbeddedNonChat: boolean;
  isChatMounted: boolean;
  isChatDest: boolean;
  onRunSent?: () => void;
}) {
  const [activeSessionId, setActiveSessionId] = useState("");
  const [historyState, setHistoryState] = useState<"loading" | "ready" | "reconnecting">("loading");
  const [historyError, setHistoryError] = useState("");
  const [olderCursor, setOlderCursor] = useState<number>();
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [runStatus, setRunStatus] = useState<string>("idle");
  const [queuedPrompts, setQueuedPrompts] = useState<QueuedPromptItem[]>([]);
  const [stopBusy, setStopBusy] = useState(false);
  const [topicNotice, setTopicNotice] = useState("");
  const [topicBusy, setTopicBusy] = useState(false);
  const [scheduleApprovals, setScheduleApprovals] = useState<{ sessionId: string; items: ApprovalPart[] }>();
  const [approvalRefresh, setApprovalRefresh] = useState(0);
  const [approvalError, setApprovalError] = useState("");
  const [decidingApproval, setDecidingApproval] = useState<string>();

  const olderLoadingRef = useRef(false);
  const sendingRef = useRef(false);
  const transportRef = useRef<HttpSseTransport | null>(null);
  const threadStoreRef = useRef<ThreadStore | null>(null);
  const storeRef = useRef<SessionStore | null>(null);

  if (!transportRef.current) {
    transportRef.current = new HttpSseTransport({ baseUrl });
  }
  if (!threadStoreRef.current) {
    threadStoreRef.current = new ThreadStore({
      transport: transportRef.current,
      autoConnect: false,
      maxIdleConnections: 1,
    });
  }

  useEffect(() => {
    if (isEmbeddedNonChat || (!activeSessionId && !isChatMounted)) return;
    const controller = new AbortController();
    let timer: number | undefined;
    async function openChat() {
      try {
        const response = await fetch(`${baseUrl}/v1/chat/session`, { method: "POST", signal: controller.signal });
        if (!response.ok) throw new Error("Conversation unavailable");
        const data = (await response.json()) as { session: SessionSummary };
        if (!controller.signal.aborted) setActiveSessionId(data.session.session_id);
      } catch {
        if (!controller.signal.aborted) {
          setHistoryState("reconnecting");
          timer = window.setTimeout(() => void openChat(), 1500);
        }
      }
    }
    if (!activeSessionId) void openChat();
    return () => {
      controller.abort();
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [baseUrl, activeSessionId, isEmbeddedNonChat, isChatMounted]);

  useEffect(() => {
    if (!activeSessionId || !transportRef.current || !threadStoreRef.current || isEmbeddedNonChat) return;
    const transport = transportRef.current;
    const threadStore = threadStoreRef.current;
    threadStore.openTab(activeSessionId, activeSessionId, true);
    const store = threadStore.getSessionStore(activeSessionId);
    storeRef.current = store;
    setMessages(store.getSnapshot().messages);
    setRunStatus(store.getSnapshot().status);
    setHistoryState("loading");
    setHistoryError("");
    setOlderCursor(undefined);
    setLoadingOlder(false);
    olderLoadingRef.current = false;

    const unsub = store.subscribe((snapshot) => {
      setMessages(snapshot.messages);
      setRunStatus(snapshot.status);
      if (snapshot.queuedPrompts) setQueuedPrompts(snapshot.queuedPrompts);
      if (snapshot.lastError) setHistoryError(snapshot.lastError);
    });
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number | undefined;
    const url = `${baseUrl}/v1/sessions/${encodeURIComponent(activeSessionId)}/messages?page=latest`;
    let initial = true;
    let savedId: number | undefined;
    let syncing = false;

    async function syncOtherSessions() {
      if (document.hidden || savedId === undefined || syncing) return;
      syncing = true;
      try {
        const response = await fetch(`${url}&after_id=${savedId}`, { signal });
        if (!response.ok || signal.aborted) return;
        const page: HistoryPage = await response.json();
        if (signal.aborted || !page.messages.length) return;
        savedId = Math.max(savedId, page.messages[page.messages.length - 1].id);
        store.mergeExternalHistory(transcriptMessages(activeSessionId, page).filter((message) =>
          message.session_id !== activeSessionId));
      } catch {
        // The live connection owns reconnect state.
      } finally {
        syncing = false;
      }
    }

    const syncInterval = window.setInterval(() => void syncOtherSessions(), 4000);

    async function connect() {
      try {
        const response = await fetch(url, { signal });
        if (!response.ok) {
          if (response.status === 404) {
            setActiveSessionId("");
            return;
          }
          throw new Error(`History request failed (${response.status}).`);
        }
        const page: HistoryPage = await response.json();
        if (signal.aborted) return;
        store.reconcileHistory(transcriptMessages(activeSessionId, page), page.after_seq);
        savedId = Math.max(savedId ?? 0, page.messages.at(-1)?.id ?? 0);
        if (initial) setOlderCursor(page.has_older ? page.messages[0]?.id : undefined);
        initial = false;
        setHistoryState("ready");
        setHistoryError("");
        void fetch(`${baseUrl}/v1/sessions/${encodeURIComponent(activeSessionId)}/queue`, { signal })
          .then((r) => (r.ok ? r.json() : null))
          .then((q: { queue?: QueuedPromptItem[]; active?: boolean } | null) => {
            if (signal.aborted || !q) return;
            if (Array.isArray(q.queue)) setQueuedPrompts(q.queue);
            if (q.active) setRunStatus("running");
          })
          .catch(() => undefined);

        await transport.subscribe(activeSessionId, page.after_seq, (event) => {
          const snapshot = store.getSnapshot();
          const alreadyInHistory = event.event === "scheduled.result" && snapshot.messages.some(
            (message) => message.record_id === event.payload?.message_id,
          );
          const fresh = event.seq > snapshot.lastSeq && !alreadyInHistory;
          store.applyEvent(event);
          if (fresh && !(baseUrl === "/workspace-api" && event.event === "approval.requested")) {
            notifyRunEvent(event.event, activeSessionId + ":" + event.seq);
          }
        }, signal);
      } catch {
        if (signal.aborted) return;
      }
      if (!signal.aborted) {
        setHistoryState("reconnecting");
        timer = window.setTimeout(() => void connect(), 1500);
      }
    }
    void connect();
    return () => {
      controller.abort();
      window.clearInterval(syncInterval);
      if (timer !== undefined) window.clearTimeout(timer);
      unsub();
      if (storeRef.current === store) storeRef.current = null;
    };
  }, [activeSessionId, baseUrl, isEmbeddedNonChat]);

  useEffect(() => {
    if (!activeSessionId || !isChatDest) return;
    const controller = new AbortController();
    const sessionId = activeSessionId;
    const url = `${baseUrl}/v1/approvals?session_id=${encodeURIComponent(sessionId)}`;
    async function loadScheduleApprovals() {
      try {
        const response = await fetch(url, { signal: controller.signal });
        if (!response.ok) {
          if (!controller.signal.aborted) setScheduleApprovals({ sessionId, items: [] });
          return;
        }
        const data: { approvals?: Array<{ approval_id: string; session_id: string; tool_name: string; prompt: string }> } = await response.json();
        if (controller.signal.aborted) return;
        const items: ApprovalPart[] = [];
        for (const row of Array.isArray(data.approvals) ? data.approvals : []) {
          if (!row || row.tool_name !== "schedule-proposal" || row.session_id !== sessionId || typeof row.approval_id !== "string") continue;
          try {
            const payload = JSON.parse(row.prompt);
            if (typeof payload?.prompt !== "string" || typeof payload.due_at !== "number" || !Number.isFinite(payload.due_at)) continue;
            const date = new Date(payload.due_at * 1000);
            const start = Number.isNaN(date.getTime()) ? String(payload.due_at) : date.toLocaleString();
            const interval = typeof payload.interval_s === "number" ? ` · Repeats every ${payload.interval_s} seconds` : "";
            items.push({
              type: "approval",
              approvalId: row.approval_id,
              toolName: "Scheduled job",
              prompt: `${payload.prompt} · Starts ${start}${interval}`,
              status: "pending",
            });
          } catch {
            // Ignore malformed proposals
          }
        }
        setScheduleApprovals({ sessionId, items });
      } catch {
        if (!controller.signal.aborted) setScheduleApprovals({ sessionId, items: [] });
      }
    }
    void loadScheduleApprovals();
    return () => controller.abort();
  }, [activeSessionId, approvalRefresh, baseUrl, isChatDest, runStatus]);

  const sending = runStatus === "running" || runStatus === "queued" || runStatus === "awaiting_approval";

  const sendPrompt = useCallback(async ({
    text,
    images,
    files,
    mode = "auto",
    clearComposer,
    restorePrompt,
  }: {
    text: string;
    images: string[];
    files: { name: string; size: number; dataUrl: string }[];
    mode?: "auto" | "queue" | "steer";
    clearComposer?: () => void;
    restorePrompt?: (text: string) => void;
  }): Promise<boolean> => {
    const trimmed = text.trim();
    const hasAttachments = images.length > 0 || files.length > 0;
    if (mode === "steer" && hasAttachments) {
      setTopicNotice("Use Queue to send messages with attachments.");
      return false;
    }
    const isMidRunAction = sending || mode === "queue" || mode === "steer";
    const readyToSubmit = isMidRunAction
      ? historyState !== "loading" && Boolean(activeSessionId)
      : historyState === "ready";
    if ((!trimmed && !hasAttachments) || sendingRef.current || !readyToSubmit) {
      if (restorePrompt && trimmed) restorePrompt(trimmed);
      return false;
    }
    const store = storeRef.current;
    if (!store || !activeSessionId || store.getSnapshot().sessionId !== activeSessionId) {
      setHistoryError("The conversation is still reconnecting.");
      return false;
    }
    sendingRef.current = true;
    try {
      clearComposer?.();
      setHistoryError("");
      setTopicNotice("");

      const filePayload = files.length
        ? files.map((f) => ({ name: f.name, size: f.size, data: f.dataUrl }))
        : undefined;
      const fallbackCaption = files.length
        ? `Attached ${files.map((f) => f.name).join(", ")}`
        : images.length === 1
          ? "Attached 1 image"
          : `Attached ${images.length} images`;
      const effectiveText = trimmed || fallbackCaption;

      if (mode === "steer" && sending) {
        const resp = await fetch(`${baseUrl}/v1/sessions/${encodeURIComponent(activeSessionId)}/steer`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ prompt: effectiveText }),
        });
        const data = (await resp.json().catch(() => ({}))) as Record<string, any>;
        if (!resp.ok || data.ok === false) {
          throw new Error(String(data.error || `Could not steer Jaeger (${resp.status}).`));
        }
        setTopicNotice(data.steered ? "Steered Jaeger live." : "Sent to Jaeger.");
        return true;
      }

      if (sending || mode === "queue") {
        const rid =
          typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
            ? `req_${crypto.randomUUID().replace(/-/g, "").slice(0, 12)}`
            : `req_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
        const resp = await fetch(`${baseUrl}/v1/sessions/${encodeURIComponent(activeSessionId)}/runs`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            prompt: effectiveText,
            request_id: rid,
            multitask_strategy: "enqueue",
            ...(images.length ? { images } : {}),
            ...(filePayload?.length ? { files: filePayload } : {}),
          }),
        });
        const data = (await resp.json().catch(() => ({}))) as Record<string, any>;
        if (!resp.ok || data.ok === false) {
          throw new Error(String(data.error || `Could not queue message (${resp.status}).`));
        }
        if (Array.isArray(data.queue)) {
          setQueuedPrompts(data.queue);
        } else {
          setQueuedPrompts((prev) => [...prev, { request_id: String(data.request_id || rid), prompt: effectiveText }]);
        }
        return true;
      }

      await store.sendPrompt(effectiveText, undefined, images.length ? images : undefined, filePayload);
      onRunSent?.();
      return true;
    } catch (failure) {
      if (restorePrompt && trimmed) restorePrompt(trimmed);
      setHistoryError(failure instanceof Error ? failure.message : "Could not send the message.");
      return false;
    } finally {
      sendingRef.current = false;
    }
  }, [activeSessionId, baseUrl, historyState, onRunSent, sending]);

  const cancelQueuedPrompt = async (requestId: string) => {
    if (!activeSessionId) return;
    setQueuedPrompts((prev) => prev.filter((item) => item.request_id !== requestId));
    try {
      const resp = await fetch(
        `${baseUrl}/v1/sessions/${encodeURIComponent(activeSessionId)}/queue/${encodeURIComponent(requestId)}`,
        { method: "DELETE" },
      );
      if (resp.ok) {
        const data = (await resp.json().catch(() => ({}))) as { queue?: QueuedPromptItem[] };
        if (Array.isArray(data.queue)) setQueuedPrompts(data.queue);
      }
    } catch {
      // SSE queue.updated will reconcile if reachable.
    }
  };

  const promoteQueuedToSteer = async (requestId: string) => {
    if (!activeSessionId) return;
    setQueuedPrompts((prev) => prev.filter((item) => item.request_id !== requestId));
    try {
      const resp = await fetch(
        `${baseUrl}/v1/sessions/${encodeURIComponent(activeSessionId)}/queue/${encodeURIComponent(requestId)}/steer`,
        { method: "POST" },
      );
      if (resp.ok) setTopicNotice("Promoted queued message to steer Jaeger live.");
    } catch {
      setHistoryError("Could not steer Jaeger with the queued message.");
    }
  };

  const stopActiveRun = async () => {
    if (!activeSessionId || stopBusy) return;
    setStopBusy(true);
    setHistoryError("");
    setTopicNotice("");
    try {
      const resp = await fetch(`${baseUrl}/v1/sessions/${encodeURIComponent(activeSessionId)}/cancel`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "Stopped by owner" }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok || data.ok !== true) setHistoryError(data.error || "Could not send stop signal to Jaeger.");
      else if (data.cancelled === false) setTopicNotice(data.message || "No active run.");
      else setTopicNotice("Stop requested — finishing current step cleanly.");
    } catch {
      setHistoryError("Could not send stop signal to Jaeger.");
    } finally {
      setStopBusy(false);
    }
  };

  const handleApproval = async (approvalId: string, decision: "approve" | "deny") => {
    setApprovalError("");
    setDecidingApproval(approvalId);
    try {
      const response = await fetch(`${baseUrl}/v1/approvals/${encodeURIComponent(approvalId)}/resolve`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision }),
      });
      if (!response.ok) throw new Error("Could not record the approval decision.");
      setApprovalRefresh((current) => current + 1);
    } catch {
      setApprovalError("Could not record the approval decision.");
    } finally {
      setDecidingApproval(undefined);
    }
  };

  const startFreshTopic = async () => {
    const sid = activeSessionId || "sess_jaeger_chat";
    if (topicBusy) return;
    setTopicBusy(true);
    setTopicNotice("");
    try {
      const resp = await fetch(`${baseUrl}/v1/sessions/${encodeURIComponent(sid)}/reset`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "ui_new_topic" }),
      });
      if (resp.ok) setTopicNotice("Fresh topic started — full timeline & memory preserved.");
      else setTopicNotice("Could not start a fresh topic right now.");
    } catch {
      setTopicNotice("Could not reach Jaeger Gateway to start a fresh topic.");
    } finally {
      setTopicBusy(false);
    }
  };

  return {
    activeSessionId,
    setActiveSessionId,
    threadStoreRef,
    storeRef,
    messages,
    runStatus,
    sending,
    historyState,
    historyError,
    setHistoryError,
    olderCursor,
    setOlderCursor,
    loadingOlder,
    setLoadingOlder,
    olderLoadingRef,
    queuedPrompts,
    stopBusy,
    topicNotice,
    setTopicNotice,
    topicBusy,
    scheduleApprovals,
    approvalError,
    decidingApproval,
    sendPrompt,
    cancelQueuedPrompt,
    promoteQueuedToSteer,
    stopActiveRun,
    handleApproval,
    startFreshTopic,
  };
}
