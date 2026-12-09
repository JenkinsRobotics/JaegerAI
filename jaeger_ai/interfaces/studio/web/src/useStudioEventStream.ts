import { useCallback, useEffect, useRef, useState } from "react";
import type { ActivityEvent } from "./Activity";
import { api } from "./api";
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
  const [state, setState] = useState<State>({
    ready: false, status: "connecting", model: "", provider: "", queued: 0, voice: false, robot_name: "Jaeger",
  });
  const [settings, setSettings] = useState<Settings | null>(null);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [bots, setBots] = useState<BotContact[]>([]);
  const conversationsSnapRef = useRef("");
  const lastMainHistory = useRef<MainChatMessage[]>([]);
  const readSequence = useRef(0);

  const refresh = useCallback(async () => {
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

  useEffect(() => {
    configureGatewayStreamCallbacks({
      onComplete: (completedSession) => {
        if (completedSession === getBackendSessionId()) void refresh().catch(() => undefined);
        else void fetchGatewaySessionHistory(completedSession);
      },
      onBotEvent: () => {
        void refresh().catch(() => undefined);
        void api<{ bots: BotContact[] }>("/v1/bots")
          .then(({ bots: contacts }) => { if (Array.isArray(contacts)) setBots(contacts); })
          .catch(() => undefined);
      },
    });
  }, [refresh]);

  useEffect(() => {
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
  }, [refresh, setError]);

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
    const deferred = getDeferredSelectSession();
    if (!deferred || ["working", "starting", "switching"].includes(state.status)) return;
    setDeferredSelectSession("");
    if (deferred === getActiveSessionId() && deferred !== getBackendSessionId()) {
      void api("/api/conversation/select", { session: deferred }).then(() => refresh()).catch(() => undefined);
    }
  }, [state.status, refresh]);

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
