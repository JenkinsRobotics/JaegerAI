import { useCallback, useEffect, useRef, useState } from "react";
import type { ActivityEvent } from "./Activity";
import { api } from "./api";
import {
  loadWsActiveSession,
  saveWsActiveSession,
  storedMessagesToStudioTurns,
  studioWsBridge,
  toStudioSessionId,
} from "./canonical/studioWsBridge";
import { isStudioCanonicalWsEnabled, isStudioOperatorHostAvailable } from "./canonical/wsTransportFlag";
import type { ChatMenu } from "./ChatControls";
import type { MainChatMessage } from "./chat/MainChatPreview";
import type { ConversationSummary } from "./ConversationHistory";
import { parseSafeJson } from "./ErrorBoundary";
import { BOT_DM_PREFIX, MAIN_CHAT_KEY, type BotContact } from "./product/UnifiedChatSidebar";
import { subscribeStudioEvents } from "./sharedEvents";
import {
  adoptBootDraftIfAny,
  appendStreamDelta,
  closeAllGatewayStreams,
  completeActiveTurn,
  configureGatewayStreamCallbacks,
  fetchGatewaySessionHistory,
  getActiveSessionId,
  getBackendSessionId,
  getDeferredSelectSession,
  pushFeedEvent,
  reconcileServerTurns,
  reconnectActiveGatewayStreams,
  replaceStreamAnswer,
  setActiveSession,
  setBackendSession,
  setDeferredSelectSession,
  setSessionStreaming,
  startActiveTurn,
  syncActiveGatewayStreams,
} from "./studioStreamStore";
import type { Conversation, Settings, State } from "./types";

function sameState(a: State, b: State): boolean {
  return (
    a.ready === b.ready &&
    a.status === b.status &&
    a.model === b.model &&
    a.provider === b.provider &&
    a.queued === b.queued &&
    a.voice === b.voice &&
    a.robot_name === b.robot_name &&
    a.session === b.session &&
    a.current_request === b.current_request &&
    a.phase === b.phase &&
    a.error === b.error &&
    (a.chat_queue?.length ?? 0) === (b.chat_queue?.length ?? 0) &&
    JSON.stringify(a.chat_queue) === JSON.stringify(b.chat_queue)
  );
}

function isInternalGatewaySession(sid: string): boolean {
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

function handlesToConversations(handles: Awaited<ReturnType<typeof studioWsBridge.listSessions>>): ConversationSummary[] {
  return handles
    .filter((h) => !isInternalGatewaySession(h.session_id))
    .map((h) => ({
      id: toStudioSessionId(h.session_id),
      title: h.title || "New chat",
      created: Math.floor(h.updated_at || Date.now() / 1000),
      updated: Math.floor(h.updated_at || Date.now() / 1000),
      turns: 0,
    }));
}

export function useStudioEventStream({
  compact,
  page,
  currentSession,
  setEditing,
  setChatMenu,
  setError,
  setNotice,
}: {
  compact: boolean;
  page: string;
  currentSession: string;
  setEditing: (editing: boolean) => void;
  setChatMenu: (menu: ChatMenu) => void;
  setError: (error: string) => void;
  setNotice: (notice: string) => void;
}) {
  const wsMode = isStudioCanonicalWsEnabled();
  const [state, setState] = useState<State>({
    ready: false,
    status: "connecting",
    model: "",
    provider: "",
    queued: 0,
    voice: false,
    robot_name: "Jaeger",
    product: "jaeger-ai",
  });
  const [settings, setSettings] = useState<Settings | null>(null);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [bots, setBots] = useState<BotContact[]>([]);
  const conversationsSnapRef = useRef("");
  const lastMainHistory = useRef<MainChatMessage[]>([]);
  const readSequence = useRef(0);

  const hydrateWsSession = useCallback(async (studioSid: string) => {
    const snap = await studioWsBridge.resumeSessionWithMessages(studioSid, 200);
    const turns = storedMessagesToStudioTurns(snap.messages ?? []);
    reconcileServerTurns(studioSid, turns, { isMainChat: studioSid === MAIN_CHAT_KEY });
    const running =
      snap.handle.execution_state === "running" ||
      snap.handle.execution_state === "waiting_approval" ||
      snap.handle.execution_state === "recovering";
    setSessionStreaming(studioSid, running);
    return snap;
  }, []);

  const refreshWs = useCallback(async () => {
    const sequence = ++readSequence.current;
    const handles = await studioWsBridge.listSessions(100);
    if (sequence !== readSequence.current) return;

    let convs = handlesToConversations(handles);
    const defaultConvId = convs.find((c) => c.id === MAIN_CHAT_KEY)?.id || convs[0]?.id || "";
    const curActive = getActiveSessionId();
    let targetSid = curActive && curActive.startsWith("gateway-") ? curActive : "";

    if (!targetSid) {
      const urlSid =
        typeof window !== "undefined" ? (new URLSearchParams(window.location.search).get("session") || "").trim() : "";
      const savedSid = loadWsActiveSession();
      const rawDesired = urlSid ? toStudioSessionId(urlSid) : savedSid;
      const desired = rawDesired && rawDesired.startsWith("gateway-") ? rawDesired : "";
      if (desired && convs.some((c) => c.id === desired)) {
        targetSid = desired;
      } else if (desired) {
        try {
          const resumed = await hydrateWsSession(desired);
          targetSid = toStudioSessionId(resumed.handle.session_id);
          if (!convs.some((c) => c.id === targetSid)) {
            convs = [
              {
                id: targetSid,
                title: resumed.handle.title || "New chat",
                created: Math.floor(resumed.handle.updated_at || Date.now() / 1000),
                updated: Math.floor(resumed.handle.updated_at || Date.now() / 1000),
                turns: 0,
              },
              ...convs,
            ];
          }
        } catch {
          if (desired.startsWith(BOT_DM_PREFIX)) {
            try {
              const botId = desired.slice(BOT_DM_PREFIX.length);
              const createdBot = await studioWsBridge.ensureBotSession(botId);
              targetSid = toStudioSessionId(createdBot.handle.session_id);
              reconcileServerTurns(targetSid, storedMessagesToStudioTurns(createdBot.messages ?? []), {
                isMainChat: false,
              });
              if (!convs.some((c) => c.id === targetSid)) {
                convs = [
                  {
                    id: targetSid,
                    title: createdBot.handle.title || `Direct Chat · @${botId}`,
                    created: Math.floor(createdBot.handle.updated_at || Date.now() / 1000),
                    updated: Math.floor(createdBot.handle.updated_at || Date.now() / 1000),
                    turns: 0,
                  },
                  ...convs,
                ];
              }
            } catch {
              targetSid = defaultConvId;
            }
          } else {
            targetSid = defaultConvId;
          }
        }
      } else {
        targetSid = defaultConvId;
      }
    }

    if (!targetSid) {
      const created = await studioWsBridge.createSession("New chat");
      targetSid = toStudioSessionId(created.handle.session_id);
      convs = [
        {
          id: targetSid,
          title: created.handle.title || "New chat",
          created: Math.floor(created.handle.updated_at || Date.now() / 1000),
          updated: Math.floor(created.handle.updated_at || Date.now() / 1000),
          turns: 0,
        },
        ...convs,
      ];
      reconcileServerTurns(targetSid, storedMessagesToStudioTurns(created.messages ?? []), {
        isMainChat: targetSid === MAIN_CHAT_KEY,
      });
    } else {
      try {
        await hydrateWsSession(targetSid);
      } catch {
        // Stale or deleted active session must never trap bootWs in an infinite offline loop.
        if (defaultConvId && defaultConvId !== targetSid) {
          targetSid = defaultConvId;
          await hydrateWsSession(targetSid);
        } else {
          const created = await studioWsBridge.createSession("New chat");
          targetSid = toStudioSessionId(created.handle.session_id);
          convs = [
            {
              id: targetSid,
              title: created.handle.title || "New chat",
              created: Math.floor(created.handle.updated_at || Date.now() / 1000),
              updated: Math.floor(created.handle.updated_at || Date.now() / 1000),
              turns: 0,
            },
            ...convs,
          ];
          reconcileServerTurns(targetSid, storedMessagesToStudioTurns(created.messages ?? []), {
            isMainChat: targetSid === MAIN_CHAT_KEY,
          });
        }
      }
    }

    // Recover pending approvals on any other tab that is currently waiting for approval.
    for (const h of handles) {
      const sid = toStudioSessionId(h.session_id);
      if (sid !== targetSid && h.execution_state === "waiting_approval") {
        void studioWsBridge.resumeSessionWithMessages(sid, 20).catch(() => undefined);
      }
    }

    if (sequence !== readSequence.current) return;

    const convSnap = JSON.stringify(convs);
    if (convSnap !== conversationsSnapRef.current) {
      conversationsSnapRef.current = convSnap;
      setConversations(convs);
    }

    if (!getActiveSessionId()) {
      adoptBootDraftIfAny(targetSid);
    }
    setActiveSession(targetSid);
    setBackendSession(targetSid);
    saveWsActiveSession(targetSid);

    const isRunning = studioWsBridge.isSessionRunning(targetSid);
    setState((prev) => {
      const next: State = {
        ...prev,
        ready: true,
        status: isRunning ? "working" : "ready",
        session: targetSid,
        product: "jaeger-ai",
        error: undefined,
      };
      return sameState(prev, next) ? prev : next;
    });
  }, [hydrateWsSession]);

  const refreshLegacy = useCallback(async () => {
    const sequence = ++readSequence.current;
    const value = await api<Conversation>("/api/conversation");
    if (sequence !== readSequence.current) return;
    const serverSession = value.state.session || "robot";
    const prevBackend = getBackendSessionId();
    if (serverSession === MAIN_CHAT_KEY && !value.state.error) {
      lastMainHistory.current = value.history.slice(-30).flatMap(turn => [
        ...(turn.user ? [{ id: turn.id * 2, role: "user", content: turn.user }] : []),
        { id: turn.id * 2 + 1, role: "assistant", content: turn.answer || turn.error || "Turn ended without a spoken reply." },
      ]);
    }
    setBackendSession(serverSession);
    reconcileServerTurns(serverSession, value.history, {
      feed: value.activity,
      isMainChat: serverSession === MAIN_CHAT_KEY,
    });

    const curActive = getActiveSessionId();
    const deferred = getDeferredSelectSession();
    if (!curActive) {
      adoptBootDraftIfAny(serverSession);
      setActiveSession(serverSession);
    } else if (serverSession !== prevBackend && !deferred) {
      setActiveSession(serverSession);
      setEditing(false);
      setChatMenu("");
      setError("");
      setNotice("");
    }

    setState(prev => (sameState(prev, value.state) ? prev : value.state));
    const convSnap = JSON.stringify(value.conversations);
    if (convSnap !== conversationsSnapRef.current) {
      conversationsSnapRef.current = convSnap;
      setConversations(value.conversations);
    }
    const isGwNormal = serverSession.startsWith("gateway-") && !serverSession.startsWith(BOT_DM_PREFIX);
    if (!isGwNormal && value.state.status === "working") {
      const activeUser = value.activity.find(e => e.request_id === value.state.current_request && e.event === "user");
      if (activeUser?.request_id) startActiveTurn(serverSession, activeUser.request_id, activeUser.text || "");
    }
  }, [setChatMenu, setEditing, setError, setNotice]);

  const refresh = wsMode ? refreshWs : refreshLegacy;

  useEffect(() => {
    configureGatewayStreamCallbacks({
      onComplete: (completedSession) => {
        if (wsMode) {
          void hydrateWsSession(completedSession).catch(() => undefined);
          return;
        }
        if (completedSession === getBackendSessionId()) void refresh().catch(() => undefined);
        else void fetchGatewaySessionHistory(completedSession);
      },
      onBotEvent: () => {
        if (wsMode) return;
        void refresh().catch(() => undefined);
        void api<{ bots: BotContact[] }>("/v1/bots")
          .then(({ bots: contacts }) => { if (Array.isArray(contacts)) setBots(contacts); })
          .catch(() => undefined);
      },
    });
  }, [hydrateWsSession, refresh, wsMode]);

  useEffect(() => {
    if (wsMode) {
      let active = true;
      let retry: ReturnType<typeof setTimeout>;
      const offWsState = studioWsBridge.subscribeState((snap) => {
        if (!active) return;
        const sid = getActiveSessionId();
        const isRunning = sid ? studioWsBridge.isSessionRunning(sid) : false;
        setState((prev) => {
          const next: State = {
            ...prev,
            ready: snap.helloCompleted && snap.connectionState === "connected",
            status:
              snap.helloCompleted && snap.connectionState === "connected"
                ? isRunning
                  ? "working"
                  : "ready"
                : snap.connectionState === "connecting" ||
                    snap.connectionState === "reconnecting" ||
                    snap.connectionState === "connected"
                  ? "connecting"
                  : "offline",
            session: sid || prev.session,
            product: "jaeger-ai",
          };
          return sameState(prev, next) ? prev : next;
        });
      });

      const offSnapshot = studioWsBridge.onSnapshotRequired((studioSid) => {
        if (!active) return;
        void hydrateWsSession(studioSid).catch(() => undefined);
      });

      const bootWs = () => {
        void refreshWs().catch(() => {
          if (active) {
            setState((s) => (s.status === "offline" && !s.ready ? s : { ...s, status: "offline", ready: false }));
            retry = setTimeout(bootWs, 1500);
          }
        });
      };
      bootWs();

      const onRecover = () => {
        if (!active || (typeof document !== "undefined" && document.hidden)) return;
        const snap = studioWsBridge.getStateSnapshot();
        if (!snap.helloCompleted || snap.connectionState !== "connected") {
          clearTimeout(retry);
          bootWs();
        }
      };
      window.addEventListener("online", onRecover);
      document.addEventListener("visibilitychange", onRecover);

      // Populate active model metadata from canonical Gateway `/v1/models` (zero legacy `/api/*` traffic).
      void api<{
        active?: string;
        active_model?: string;
        primary?: string;
        provider?: string;
        routing?: { primary?: string };
        models?: Array<{ id?: string; provider?: string }>;
      }>("/v1/models")
        .then((m) => {
          if (!active || !m) return;
          const mod = String(m.active || m.active_model || m.primary || m.routing?.primary || "").trim();
          const matchedRow = (m.models || []).find((row) => row.id === mod);
          const prov = String(matchedRow?.provider || m.provider || "").trim();
          if (mod || prov) {
            setState((prev) => ({ ...prev, model: mod || prev.model, provider: prov || prev.provider }));
          }
        })
        .catch(() => undefined);

      // Only load operator host `/api/settings` when hosted behind Studio host (`:8798`), never on bare Gateway.
      if (isStudioOperatorHostAvailable()) {
        void api<Settings>("/api/settings")
          .then((nextSettings) => {
            if (active && nextSettings) setSettings(nextSettings);
          })
          .catch(() => undefined);
      }

      return () => {
        active = false;
        clearTimeout(retry);
        window.removeEventListener("online", onRecover);
        document.removeEventListener("visibilitychange", onRecover);
        offWsState();
        offSnapshot();
      };
    }

    let active = true;
    let retry: ReturnType<typeof setTimeout>;
    const load = () => Promise.all([api<Settings>("/api/settings"), refresh()])
      .then(([nextSettings]) => { if (active) setSettings(nextSettings); })
      .catch(() => {
        if (active) {
          setState(s => (s.status === "offline" && !s.ready ? s : { ...s, status: "offline", ready: false }));
          retry = setTimeout(load, 2500);
        }
      });
    const readState = () => api<State>("/api/state").then(next => {
      if (!active) return;
      if (next.session && next.session !== getBackendSessionId()) return refresh();
      setState(prev => (sameState(prev, next) ? prev : next));
    });
    void load();
    const timer = window.setInterval(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      readState().catch(() => setState(s => (s.status === "offline" && !s.ready ? s : { ...s, status: "offline", ready: false })));
    }, 2500);
    const onVisible = () => {
      if (typeof document !== "undefined" && !document.hidden) void readState().catch(() => undefined);
    };
    document.addEventListener("visibilitychange", onVisible);

    const unsubEvents = subscribeStudioEvents((message) => {
      const e = parseSafeJson<Record<string, any>>(message.data);
      if (!e) return;
      if (e.event === "resync" || e.event === "conversation") { void load(); return; }
      const evSession = String(e.session || getBackendSessionId() || getActiveSessionId() || "robot");
      const isGwStreamed = evSession.startsWith("gateway-") && !evSession.startsWith(BOT_DM_PREFIX);

      if (!isGwStreamed) {
        if (e.event === "user") startActiveTurn(evSession, String(e.request_id || e.data?.request_id || ""), String(e.text || ""));
        else if (e.event === "delta") appendStreamDelta(evSession, String(e.request_id || e.data?.request_id || ""), String(e.text || ""));
        else if (e.event === "assistant") replaceStreamAnswer(evSession, String(e.request_id || e.data?.request_id || ""), String(e.text || ""));
        else if (e.event === "done") {
          completeActiveTurn(evSession, String(e.request_id || e.data?.request_id || ""), {});
          void refresh().catch(err => setError(err.message));
        }
      } else if (e.event === "done") {
        void refresh().catch(() => undefined);
      }

      if (e.event === "error") setError(String(e.text || ""));
      if (e.event === "queue" || e.event === "user" || e.event === "state") void readState().catch(() => {});
      if (e.event === "settings" || e.event === "appearance") void api<Settings>("/api/settings").then(setSettings).catch(() => {});
      if (e.request_id && ["user", "assistant", "thinking", "model_step", "tool", "helper", "steer", "error", "done"].includes(e.event)) {
        pushFeedEvent(evSession, e as ActivityEvent);
      }
    });

    return () => {
      active = false;
      clearTimeout(retry);
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
      unsubEvents();
    };
  }, [hydrateWsSession, refresh, refreshWs, setError, wsMode]);

  useEffect(() => {
    syncActiveGatewayStreams(currentSession, page === "chat" || page === "droid" || compact);
  }, [page, compact, currentSession]);

  useEffect(() => {
    const onPageShow = (ev: PageTransitionEvent) => { if (ev.persisted) reconnectActiveGatewayStreams(); };
    const onUnload = () => closeAllGatewayStreams();
    window.addEventListener("pageshow", onPageShow);
    window.addEventListener("pagehide", onUnload);
    window.addEventListener("beforeunload", onUnload);
    return () => {
      window.removeEventListener("pageshow", onPageShow);
      window.removeEventListener("pagehide", onUnload);
      window.removeEventListener("beforeunload", onUnload);
      closeAllGatewayStreams();
    };
  }, []);

  useEffect(() => {
    if (wsMode) return;
    const deferred = getDeferredSelectSession();
    if (!deferred || ["working", "starting", "switching"].includes(state.status)) return;
    setDeferredSelectSession("");
    if (deferred === getActiveSessionId() && deferred !== getBackendSessionId()) {
      void api("/api/conversation/select", { session: deferred }).then(() => refresh()).catch(() => undefined);
    }
  }, [state.status, refresh, wsMode]);

  useEffect(() => {
    if (page !== "chat") return;
    let active = true;
    let timer: number | undefined;
    let previous = "";
    const poll = async () => {
      let nextDelay = 5000;
      if (typeof document === "undefined" || !document.hidden) {
        try {
          const { bots: contacts } = await api<{ bots: BotContact[] }>("/v1/bots");
          if (active && Array.isArray(contacts)) {
            if (contacts.some(b => b.presence === "working")) nextDelay = 2000;
            const snapshot = JSON.stringify(contacts);
            if (snapshot !== previous) {
              previous = snapshot;
              setBots(contacts);
            }
          }
        } catch { /* keep last confirmed status */ }
      }
      if (active) timer = window.setTimeout(poll, nextDelay);
    };
    void poll();
    return () => { active = false; window.clearTimeout(timer); };
  }, [page]);

  return {
    state,
    setState,
    settings,
    setSettings,
    conversations,
    setConversations,
    bots,
    lastMainHistory,
    refresh,
  };
}
