import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { PromptAttachment } from "@jaeger/ui-protocol";
import { api } from "./api";
import {
  saveWsActiveSession,
  storedMessagesToStudioTurns,
  studioWsBridge,
  toStudioSessionId,
} from "./canonical/studioWsBridge";
import { isStudioCanonicalWsEnabled, isStudioOperatorHostAvailable } from "./canonical/wsTransportFlag";
import type { ChatMenu } from "./ChatControls";
import type { DraftImage } from "./chat/Composer";
import type { MainChatMessage } from "./chat/MainChatPreview";
import { useCheckpoints, useNextPrompt } from "./chat/useChatParity";
import { messageText, parseCommand } from "./commands/catalog";
import { useCommands } from "./commands/useCommands";
import { TITLES } from "./operator-pages/catalog";
import { productTitles } from "./product/registry";
import { BOT_DM_PREFIX, MAIN_CHAT_KEY, sessionKind } from "./product/UnifiedChatSidebar";
import { SETTINGS_ALIASES } from "./settings/catalog";
import { usePreferences } from "./settings/preferences";
import {
  fetchGatewaySessionHistory,
  getActiveSessionId,
  getBackendSessionId,
  getOrCreateSlice,
  reconcileServerTurns,
  saveScrollForSession,
  setActiveSession,
  setDeferredSelectSession,
  setDraftForSession,
  setSessionStreaming,
  startActiveTurn,
  updateAttachmentsForSession,
  updateImagesForSession,
  useStudioStore,
} from "./studioStreamStore";
import { useChatTabs } from "./useChatTabs";
import { useStickToBottom, type ScrollSnapshot } from "./useStickToBottom";
import { useStudioEventStream } from "./useStudioEventStream";

export function useStudioSession(compact: boolean) {
  const [route, setPage] = useState(() =>
    !compact && location.hash.slice(1) in { ...TITLES, ...productTitles } ? location.hash.slice(1) : "chat",
  );
  useEffect(() => {
    if (compact) return;
    const change = () =>
      setPage(location.hash.slice(1) in { ...TITLES, ...productTitles } ? location.hash.slice(1) : "chat");
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, [compact]);
  const page = SETTINGS_ALIASES[route] || route;

  const { activeSession, activeSlice, streamingSessions } = useStudioStore();
  const history = activeSlice.turns;
  const activeTurn = activeSlice.activeTurn;
  const feed = activeSlice.feed;
  const feedByRequest = activeSlice.feedByRequest;
  const draft = activeSlice.draft;
  const images = activeSlice.images;
  const attachments = activeSlice.attachments;
  const foldTurnId = activeSlice.foldTurnId;
  const earlierShown = activeSlice.earlierShown;
  const wsMode = isStudioCanonicalWsEnabled();

  const [changingChat, setChangingChat] = useState(false);
  const [mainPreview, setMainPreview] = useState<{ messages: MainChatMessage[]; draft: string }>();
  const [avatarVisible, setAvatarVisible] = useState(() => {
    if (compact) return false;
    const saved = localStorage.getItem("agent-avatar-visible");
    return saved === null ? window.innerWidth >= 960 : saved === "1";
  });
  const [activityVisible, setActivityVisible] = useState(() => localStorage.getItem("agent-activity-visible") === "1");
  const [trayOpen, setTrayOpen] = useState(() => localStorage.getItem("agent-tray-open") === "1");
  const [workspaceVisible, setWorkspaceVisible] = useState(() => localStorage.getItem("agent-workspace-visible") === "1");
  const [chatMenu, setChatMenu] = useState<ChatMenu>("");
  const [editing, setEditing] = useState(false);
  const [sending, setSending] = useState(false);
  const sendingRef = useRef(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [predictions, setPredictions] = useState(() => localStorage.getItem("jaeger.webui.predictions") !== "off");

  const activeSessionRef = useRef(activeSession);
  const draftRef = useRef(draft);
  draftRef.current = draft;

  const stream = useStudioEventStream({
    compact,
    page,
    currentSession: activeSession,
    setEditing,
    setChatMenu,
    setError,
    setNotice,
  });
  const { state, setState, settings, setSettings, conversations, setConversations, bots, lastMainHistory, refresh } = stream;

  const currentSession = activeSession || state.session || "";
  activeSessionRef.current = currentSession;

  usePreferences(settings?.app);
  useEffect(() => {
    const t = settings?.app?.theme;
    if (t) { try { localStorage.setItem("jaeger.theme", t); } catch { /* ignore */ } }
  }, [settings?.app?.theme]);
  useEffect(() => {
    const onThemeChange = (e: Event) => {
      const detail = (e as CustomEvent<{ mode?: string; theme?: "dark" | "light" }>).detail;
      const raw = detail?.theme ?? detail?.mode;
      const nextTheme: "dark" | "light" =
        raw === "light" || raw === "dark"
          ? raw
          : window.matchMedia?.("(prefers-color-scheme: light)").matches
            ? "light"
            : "dark";
      document.documentElement.dataset.theme = nextTheme;
      try { localStorage.setItem("jaeger.theme", nextTheme); } catch { /* ignore */ }
      setSettings((prev) => (prev?.app ? { ...prev, app: { ...prev.app, theme: nextTheme } } : prev));
    };
    window.addEventListener("jaeger-ai-theme-change", onThemeChange);
    return () => window.removeEventListener("jaeger-ai-theme-change", onThemeChange);
  }, [setSettings]);

  const setDraft = useCallback((value: string) => {
    draftRef.current = value;
    setDraftForSession(activeSessionRef.current, value);
  }, []);

  const changeImages = useCallback((session: string, update: (current: DraftImage[]) => DraftImage[]) => {
    updateImagesForSession(session, update);
  }, []);

  const changeAttachments = useCallback((session: string, update: (current: PromptAttachment[]) => PromptAttachment[]) => {
    updateAttachmentsForSession(session, update);
  }, []);

  const currentTabStreaming = Boolean(
    activeTurn ||
      streamingSessions.has(currentSession) ||
      (wsMode && currentSession && studioWsBridge.isSessionRunning(currentSession)),
  );
  const effectiveState = useMemo(() => {
    if (!wsMode) return state;
    return {
      ...state,
      session: currentSession || state.session,
      status: state.ready ? (currentTabStreaming ? "working" : "ready") : state.status,
    };
  }, [wsMode, state, currentSession, currentTabStreaming]);

  const checkpoints = useCheckpoints(currentSession, history.at(-1)?.id, !wsMode && !compact && route === "chat", setError);
  const suggestion = useNextPrompt(
    currentSession, history.at(-1)?.answer || "", !wsMode && effectiveState.status === "ready" && !activeTurn && route === "chat", predictions,
  );

  const stick = useStickToBottom({
    thresholdPx: 24,
    initialPinned: true,
    onScrollStateChange: useCallback((snap: ScrollSnapshot) => {
      if (activeSessionRef.current) saveScrollForSession(activeSessionRef.current, snap);
    }, []),
  });

  const act = useCallback(async (fn: () => Promise<unknown>, message = "") => {
    setError("");
    setNotice("");
    try {
      await fn();
      if (message) setNotice(message);
    } catch (e) {
      setError(String((e as Error).message));
    }
  }, []);

  const operatorWorking = ["working", "starting", "switching"].includes(effectiveState.status);
  const showingMainPreview = Boolean(mainPreview && currentSession !== MAIN_CHAT_KEY);
  useEffect(() => {
    if (currentSession === MAIN_CHAT_KEY || ["error", "offline", "stopped"].includes(effectiveState.status)) setMainPreview(undefined);
  }, [currentSession, effectiveState.status]);

  const chatBusy = showingMainPreview || changingChat || effectiveState.queued > 0 || ["working", "starting", "switching", "connecting", "offline"].includes(effectiveState.status);

  const switchClientTab = useCallback((targetId: string) => {
    const prev = getActiveSessionId();
    if (prev && prev !== targetId) saveScrollForSession(prev, stick.saveScrollSnapshot());
    setActiveSession(targetId);
    setEditing(false);
    setChatMenu("");
    setError("");
    setNotice("");
  }, [stick]);

  const resumeTabsRef = useRef<() => void>(() => {});

  const changeChat = useCallback((session?: string) => act(async () => {
    if (session && session === getActiveSessionId()) { resumeTabsRef.current(); return; }
    if (wsMode) {
      if (session) {
        switchClientTab(session);
        saveWsActiveSession(session);
        resumeTabsRef.current();
        if (session.startsWith("gateway-")) {
          const snap = await studioWsBridge.resumeSessionWithMessages(session, 200);
          reconcileServerTurns(session, storedMessagesToStudioTurns(snap.messages ?? []), {
            isMainChat: session === MAIN_CHAT_KEY,
          });
          setSessionStreaming(
            session,
            snap.handle.execution_state === "running" ||
              snap.handle.execution_state === "waiting_approval" ||
              snap.handle.execution_state === "recovering",
          );
        }
        return;
      }
      const created = await studioWsBridge.createSession("New chat");
      const key = toStudioSessionId(created.handle.session_id);
      const now = Math.floor(created.handle.updated_at || Date.now() / 1000);
      setConversations(prev => [
        { id: key, title: created.handle.title || "New chat", created: now, updated: now, turns: 0 },
        ...prev.filter(item => item.id !== key),
      ]);
      reconcileServerTurns(key, storedMessagesToStudioTurns(created.messages ?? []), {
        isMainChat: key === MAIN_CHAT_KEY,
      });
      switchClientTab(key);
      saveWsActiveSession(key);
      resumeTabsRef.current();
      return;
    }
    if (operatorWorking) {
      if (session) {
        switchClientTab(session);
        setDeferredSelectSession(session);
        resumeTabsRef.current();
        if (session.startsWith("gateway-") && !getOrCreateSlice(session).historyLoaded) void fetchGatewaySessionHistory(session);
        return;
      }
      const created = await api<{ session?: { session_id?: string } }>("/v1/sessions", { title: "New chat" });
      const newSid = created?.session?.session_id;
      if (newSid) {
        const key = `gateway-${newSid}`;
        setConversations(prev => [{ id: key, title: "New chat", created: Math.floor(Date.now() / 1000), updated: Math.floor(Date.now() / 1000), turns: 0 }, ...prev]);
        switchClientTab(key);
        setDeferredSelectSession(key);
        resumeTabsRef.current();
      }
      return;
    }
    setChangingChat(true);
    try {
      if (session) switchClientTab(session);
      setDeferredSelectSession("");
      await api(session ? "/api/conversation/select" : "/api/topic", session ? { session } : {});
      resumeTabsRef.current();
      await refresh();
    } finally { setChangingChat(false); }
  }), [act, operatorWorking, refresh, setConversations, switchClientTab, wsMode]);

  const { tabs, closeTab, closeAllTabs, allClosed, resumeTabs } = useChatTabs(
    conversations, currentSession, changingChat, id => void changeChat(id),
  );
  resumeTabsRef.current = resumeTabs;

  const openMainChat = useCallback((stayInView = false) => act(async () => {
    if (!compact && !stayInView) { location.hash = "chat"; setPage("chat"); }
    resumeTabs();
    if (getActiveSessionId() === MAIN_CHAT_KEY) return;
    if (wsMode) {
      const snap = await studioWsBridge.ensureMainSession();
      const key = toStudioSessionId(snap.handle.session_id);
      const now = Math.floor(snap.handle.updated_at || Date.now() / 1000);
      setConversations(prev => [
        { id: key, title: snap.handle.title || "Jaeger (Main)", created: now, updated: now, turns: 0 },
        ...prev.filter(item => item.id !== key),
      ]);
      reconcileServerTurns(key, storedMessagesToStudioTurns(snap.messages ?? []), { isMainChat: true });
      setSessionStreaming(
        key,
        snap.handle.execution_state === "running" ||
          snap.handle.execution_state === "waiting_approval" ||
          snap.handle.execution_state === "recovering",
      );
      switchClientTab(key);
      saveWsActiveSession(key);
      resumeTabs();
      return;
    }
    if (operatorWorking) {
      switchClientTab(MAIN_CHAT_KEY);
      setDeferredSelectSession(MAIN_CHAT_KEY);
      if (!getOrCreateSlice(MAIN_CHAT_KEY).historyLoaded) void fetchGatewaySessionHistory(MAIN_CHAT_KEY);
      return;
    }
    const cachedDraft = getOrCreateSlice(MAIN_CHAT_KEY).draft;
    setMainPreview({ messages: lastMainHistory.current, draft: cachedDraft });
    setChangingChat(true);
    void api<{ messages: MainChatMessage[] }>(`/v1/sessions/${MAIN_CHAT_KEY.slice("gateway-".length)}/messages?page=latest`)
      .then(({ messages }) => setMainPreview(current => current && { ...current, messages }))
      .catch(() => {});
    try {
      setDeferredSelectSession("");
      await api("/api/chat/main", {});
      switchClientTab(MAIN_CHAT_KEY);
      await refresh();
    } catch (err) {
      setMainPreview(undefined);
      throw err;
    } finally { setChangingChat(false); }
  }), [act, changeChat, compact, lastMainHistory, operatorWorking, refresh, resumeTabs, switchClientTab, wsMode]);

  const openBotDm = useCallback((botId: string) => act(async () => {
    if (!compact) { location.hash = "chat"; setPage("chat"); }
    const targetKey = `gateway-sess_bot_${botId}`;
    if (getActiveSessionId() === targetKey) { resumeTabs(); return; }
    if (wsMode) {
      const botMeta = bots.find(b => b.bot_id === botId);
      const snap = await studioWsBridge.ensureBotSession(
        botId,
        botMeta ? `Direct Chat · ${botMeta.name}` : `Direct Chat · @${botId}`,
      );
      const key = toStudioSessionId(snap.handle.session_id);
      const now = Math.floor(snap.handle.updated_at || Date.now() / 1000);
      setConversations(prev => [
        { id: key, title: snap.handle.title || `Direct Chat · @${botId}`, created: now, updated: now, turns: 0 },
        ...prev.filter(item => item.id !== key),
      ]);
      reconcileServerTurns(key, storedMessagesToStudioTurns(snap.messages ?? []), { isMainChat: false });
      setSessionStreaming(
        key,
        snap.handle.execution_state === "running" ||
          snap.handle.execution_state === "waiting_approval" ||
          snap.handle.execution_state === "recovering",
      );
      switchClientTab(key);
      saveWsActiveSession(key);
      resumeTabs();
      return;
    }
    if (operatorWorking) {
      switchClientTab(targetKey);
      setDeferredSelectSession(targetKey);
      return;
    }
    setChangingChat(true);
    try {
      setDeferredSelectSession("");
      await api("/api/chat/bot-dm", { bot_id: botId });
      switchClientTab(targetKey);
      resumeTabs();
      await refresh();
    } finally { setChangingChat(false); }
  }), [act, bots, compact, operatorWorking, refresh, resumeTabs, setConversations, switchClientTab, wsMode]);

  const freshTopic = useCallback(async () => {
    if (wsMode && !isStudioOperatorHostAvailable()) {
      await changeChat();
      return;
    }
    await api("/api/chat/fresh-topic", { session: MAIN_CHAT_KEY });
    await refresh();
  }, [changeChat, refresh, wsMode]);

  const openMain = useCallback((targetPage: string) => {
    const bridge = (window as unknown as { pywebview?: { api?: { open_page: (page: string) => Promise<void> } } }).pywebview?.api;
    if (bridge) void bridge.open_page(targetPage).catch(e => setError(String(e)));
    else window.open(`/#${targetPage}`, "jaeger-agent");
  }, []);

  const commands = useCommands({
    session: currentSession,
    refresh,
    consume: text => { if (draftRef.current === text) setDraft(""); },
    controls: (menu, next) => { setSettings(next); setChatMenu(menu); },
    navigate: id => { if (compact) openMain(id); else { location.hash = id; setPage(id); } },
    saved: (next, current) => { setSettings(next); setState(current); },
  });

  const send = (steer?: boolean) => {
    if (changingChat || (mainPreview && currentSession !== MAIN_CHAT_KEY)) return;
    if (parseCommand(draft)) { void commands.run(draft); return; }
    const hasFiles = wsMode && attachments.length > 0;
    if (sendingRef.current || (!draft.trim() && !images.length && !hasFiles) || !["ready", "working"].includes(effectiveState.status)) return;
    sendingRef.current = true;
    setSending(true);
    const text = draft;
    const filesToSend = hasFiles ? [...attachments] : [];
    const session = currentSession;
    const isGatewayChat = wsMode
      ? session.startsWith("gateway-")
      : session.startsWith("gateway-") && !session.startsWith(BOT_DM_PREFIX);
    const clientSwitchedWhileBusy = operatorWorking && session !== getBackendSessionId() && isGatewayChat;
    void act(async () => {
      if (wsMode && isGatewayChat) {
        const promptText = messageText(text);
        const steering = !images.length && !filesToSend.length && (steer ?? (effectiveState.status === "working" && commands.busyMode === "steer"));
        if (steering) {
          const steerRes = await studioWsBridge.steerTurn(session, promptText);
          commands.remember(text);
          if (getActiveSessionId() === session) {
            if (draftRef.current === text) setDraft("");
            setEditing(false);
            if (steerRes.delivery === "queued") {
              setNotice("The active turn ended; your message is queued as a follow-up.");
            }
          } else {
            setDraftForSession(session, "");
          }
          return;
        }
        const imagePayloads = images.map(image => image.url.split(",", 2)[1]).filter(Boolean);
        const submitRes = await studioWsBridge.submitTurn({
          studioSessionId: session,
          prompt: promptText,
          images: imagePayloads,
          attachments: filesToSend,
        });
        commands.remember(text);
        if (images.length) changeImages(session, current => current.filter(image => !images.includes(image)));
        if (filesToSend.length) changeAttachments(session, current => current.filter(file => !filesToSend.includes(file)));
        if (!submitRes.queued) {
          const displayUserText = promptText || `Attached ${filesToSend.map(file => file.name).join(", ")}`;
          startActiveTurn(session, submitRes.requestId, displayUserText);
        }
        if (getActiveSessionId() === session) {
          if (draftRef.current === text) setDraft("");
          setEditing(false);
          if (submitRes.pendingRetry) {
            setNotice("Connection interrupted while confirming send; retrying automatically on reconnect.");
          } else if (submitRes.queued) {
            setNotice("Message queued behind the active turn.");
          }
        } else {
          setDraftForSession(session, "");
        }
        return;
      }
      if (clientSwitchedWhileBusy) {
        const gwSid = session.slice("gateway-".length);
        const runRes = await api<{ ok?: boolean; request_id?: string; error?: string }>(`/v1/sessions/${encodeURIComponent(gwSid)}/runs`, {
          prompt: messageText(text),
        });
        if (!runRes?.request_id) throw new Error(runRes?.error || "Studio could not confirm this message was sent.");
        startActiveTurn(session, runRes.request_id, messageText(text));
        if (getActiveSessionId() === session && draftRef.current === text) setDraft("");
        else setDraftForSession(session, "");
        setEditing(false);
        return;
      }
      const steering = !images.length && (steer ?? (state.status === "working" && commands.busyMode === "steer"));
      const result = await api<{ ok?: boolean; request_id?: string; delivery?: string; error?: string }>(
        images.length ? "/api/chat/attachments" : steering ? "/api/chat/steer" : "/api/chat",
        {
          text: messageText(text),
          session,
          ...(images.length ? { images: images.map(image => image.url.split(",", 2)[1]) } : {}),
        },
      );
      if (result?.ok !== true || typeof result.request_id !== "string" || !result.request_id.trim()) {
        throw new Error(result?.error || "Studio could not confirm this message was sent. Check the chat before retrying.");
      }
      commands.remember(text);
      if (images.length) changeImages(session, current => current.filter(image => !images.includes(image)));
      if (session.startsWith("gateway-") && !session.startsWith(BOT_DM_PREFIX) && !steering) {
        startActiveTurn(session, result.request_id, messageText(text));
      }
      if (getActiveSessionId() === session) {
        if (draftRef.current === text) setDraft("");
        setEditing(false);
        if (steering && result.delivery === "queued") setNotice("The active turn ended; your message is queued as a follow-up.");
      } else {
        setDraftForSession(session, "");
      }
      await refresh();
    }).finally(() => { sendingRef.current = false; setSending(false); });
  };

  const updateQueue = async (id: string, action: string, text?: string) => {
    await api("/api/chat/queue", { id, action, text, session: currentSession });
    await refresh();
  };

  const chatKind = sessionKind(currentSession);
  const selectedBot = chatKind === "bot" ? bots.find(bot => `${BOT_DM_PREFIX}${bot.bot_id}` === currentSession) : undefined;
  const botUpdate = selectedBot && [selectedBot.presence, selectedBot.message_count, selectedBot.last_activity_at, selectedBot.running_agent_id].join(":");
  useEffect(() => {
    if (botUpdate && currentSession === getBackendSessionId() && !operatorWorking) {
      void refresh().catch(() => {});
    }
  }, [botUpdate, currentSession, operatorWorking, refresh]);

  const changeChatRef = useRef(changeChat);
  changeChatRef.current = changeChat;
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey)) return;
      if (e.key === ",") { e.preventDefault(); location.hash = "settings-home"; }
      if (e.shiftKey && e.key.toLowerCase() === "n") { e.preventDefault(); void changeChatRef.current(); }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);

  const handleEditTurn = useCallback((text: string) => {
    setDraft(text);
    setEditing(true);
    document.querySelector<HTMLTextAreaElement>(".composer textarea")?.focus();
  }, [setDraft]);

  const handleTogglePin = useCallback((mid: number) => {
    void checkpoints.change("pin", mid);
  }, [checkpoints]);

  const handleReadTurn = useCallback((text: string) => api("/api/read", { text }), []);
  const handleShowActivityDetails = useCallback(() => {
    setActivityVisible(true);
    localStorage.setItem("agent-activity-visible", "1");
  }, []);

  const pinnedIds = useMemo(() => {
    const s = new Set<number>();
    for (const c of checkpoints.current) if (c.pinned) s.add(c.message_id);
    return s;
  }, [checkpoints.current]);

  const chatTitle = conversations.find(c => c.id === currentSession)?.title || (chatKind === "main" ? "Jaeger (Main)" : "New chat");
  const avatarShown = Boolean(avatarVisible && settings && (settings.avatar.enabled || localStorage.getItem("agent-avatar-visible") === "1"));
  const toggleAvatar = () => { const next = !avatarShown; setAvatarVisible(next); localStorage.setItem("agent-avatar-visible", next ? "1" : "0"); };
  const toggleTray = () => { setTrayOpen(!trayOpen); localStorage.setItem("agent-tray-open", trayOpen ? "0" : "1"); };
  const toggleWorkspace = () => { setWorkspaceVisible(!workspaceVisible); localStorage.setItem("agent-workspace-visible", workspaceVisible ? "0" : "1"); };
  const toggleActivity = () => { setActivityVisible(!activityVisible); localStorage.setItem("agent-activity-visible", activityVisible ? "0" : "1"); };

  const navigateProduct = useCallback((target: string, text?: string) => {
    if (text) setDraft(draftRef.current ? draftRef.current + "\n\n" + text : text);
    location.hash = target;
    setPage(target);
  }, [setDraft]);

  return {
    route, page, setPage, state: effectiveState, setState, settings, setSettings,
    currentSession, history, activeTurn, feed, feedByRequest, draft, setDraft, images, changeImages,
    attachments, changeAttachments,
    foldTurnId, earlierShown, conversations, setConversations, bots, changingChat,
    mainPreview, setMainPreview, showingMainPreview, chatBusy, streamingSessions,
    avatarShown, toggleAvatar, activityVisible, toggleActivity, trayOpen, toggleTray, workspaceVisible, toggleWorkspace,
    chatMenu, setChatMenu, editing, setEditing, sending, notice, setNotice, error, setError,
    predictions, setPredictions, checkpoints, suggestion, stick, act, refresh,
    send, updateQueue, changeChat, openMainChat, openBotDm, freshTopic,
    handleEditTurn, handleTogglePin, handleReadTurn, handleShowActivityDetails, pinnedIds,
    chatTitle, chatKind, selectedBot, tabs, closeTab, closeAllTabs, allClosed, commands, openMain, navigateProduct,
  };
}

export type StudioSessionController = ReturnType<typeof useStudioSession>;
