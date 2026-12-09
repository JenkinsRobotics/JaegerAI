import { subscribeStudioEvents } from "./sharedEvents";
import { extendSections, productTitles, enginePages } from "./product/registry";
import { ProductPage } from "./product/ProductPage";
import { BOT_DM_PREFIX, MAIN_CHAT_KEY, UnifiedChatSidebar, sessionKind, type BotContact } from "./product/UnifiedChatSidebar";
import { MainChatPreview, type MainChatMessage } from "./chat/MainChatPreview";
import { StudioTopicRail } from "./product/StudioTopicRail";
import { StudioLiveWorkCard } from "./product/StudioLiveWorkCard";
import {SettingsSurface} from './settings/SettingsSurface';
import {ApprovalRequests} from './settings/ApprovalRequests';
import {
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode
} from "react";
import { flushSync } from "react-dom";
import { Activity, type ActivityEvent } from "./Activity";
import { DroidPage } from "./DroidPage";
import { AgentMenu } from "./AgentMenu";
import { AgentIcon } from "./AgentIcon";
import { Avatar } from "./Avatar";
import { type ChatMenu } from "./ChatControls";
import { Composer, type DraftImage } from "./chat/Composer";
import { useCheckpoints, useNextPrompt } from "./chat/useChatParity";
import { ChatWelcome } from "./chat/ChatWelcome";
import { BodySession } from "./robot/BodySession";
import type { Config as BodyConfig } from "./robot/agent";
import { LiveWork } from "./chat/LiveWork";
import { InlineActivity } from './chat/InlineActivity';
import { Efficiency } from './work/Efficiency';
import { ChatTabs } from "./ChatTabs";
import { ContextMenu, ContextRing, contextUsed } from "./ContextMenu";
import type { ConversationSummary } from "./ConversationHistory";
import { MessageActions } from "./MessageActions";
import { Panes } from "./Panes";
import { ReplyMarkdown } from "./ReplyMarkdown";
import { Scheduled } from "./Scheduled";
import { Workspace } from "./Workspace";
import { WorkCenter } from "./work/WorkCenter";
import { api } from "./api";
import { AppShell, Row, type ShellMenu } from "./app-shell/AppShell";
import "./chat.css";
import { sections as buildSections } from "./navigation";
import { operatorPage } from './operator-pages';
import { TITLES } from './operator-pages/catalog';
import "./panes.css";
import "./robot/app.css";
import { Editors } from "./robot/pages/editors/Editors";
import { PAGES } from "./robot/pages/registry";
import { settingsRoute } from "./settings/SettingsRoutes";
import { SETTINGS_ALIASES, isSettingsRoute, settingsTarget } from "./settings/catalog";
import { usePreferences } from "./settings/preferences";
import type { Conversation, Settings, State, Turn } from './types';
import { useChatTabs } from "./useChatTabs";
import { useCommands } from './commands/useCommands';
import {GatewayMedia} from './product/GatewayMedia';
import {GatewayBrowser} from './product/GatewayBrowser';
import { parseCommand, messageText } from './commands/catalog';
import { CommandResult } from './commands/CommandResult';
export type * from './types';

const ExchangeRow = memo(function ExchangeRow({
  turn,
  compact,
  voiceOn,
  isPinned,
  checkpointBusy,
  feed,
  onEdit,
  onTogglePin,
  onRead,
}: {
  turn: Turn;
  compact: boolean;
  voiceOn: boolean;
  isPinned: boolean;
  checkpointBusy: boolean;
  feed: ActivityEvent[];
  onEdit: (text: string) => void;
  onTogglePin: (mid: number) => void;
  onRead?: (text: string) => Promise<unknown>;
}) {
  const pinId = turn.user_message_ids?.[0];
  return (
    <div id={`studio-turn-${turn.id}`} className="exchange">
      <div className="msg user">{turn.user}</div>
      <div className="user-actions">
        <MessageActions text={turn.user} onEdit={() => onEdit(turn.user)} />
        {!compact && pinId ? (
          <button
            className="checkpoint-pin-inline"
            type="button"
            disabled={checkpointBusy}
            aria-label="Pin checkpoint"
            aria-pressed={isPinned}
            title={isPinned ? "Unpin checkpoint" : "Keep this turn as a checkpoint"}
            onClick={() => onTogglePin(pinId)}
          >
            {isPinned ? "★ Kept" : "☆ Keep"}
          </button>
        ) : null}
      </div>
      <InlineActivity events={feed} requestId={turn.request_id} />
      <div className="msg assistant">
        <ReplyMarkdown text={turn.answer || turn.error || "Turn ended without a spoken reply."} streaming={false} />
        <GatewayMedia items={turn.media || []} />
        {turn.outcome !== "completed" && <small>{turn.outcome}</small>}
        <MessageActions text={turn.answer || turn.error || ""} onRead={voiceOn && turn.answer && onRead ? () => onRead(turn.answer) : undefined} />
      </div>
    </div>
  );
});

export { api } from "./api";


export function App({ compact = false, body }: { compact?: boolean; body?: BodyConfig }) {
  return body ? <BodySession config={body} /> : <OperatorApp compact={compact} />;
}

function OperatorApp({ compact = false }: { compact?: boolean }) {
  const [route, setPage] = useState(() =>
    !compact && location.hash.slice(1) in { ...TITLES, ...productTitles } ? location.hash.slice(1) : "chat",
  );
  useEffect(() => {
    if (compact) return;
    const change = () =>
      setPage(
        location.hash.slice(1) in { ...TITLES, ...productTitles } ? location.hash.slice(1) : "chat",
      );
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);
  const page = SETTINGS_ALIASES[route] || route;
  const [state, setState] = useState<State>({
    ready: false,
    status: "connecting",
    model: "",
    provider: "",
    queued: 0,
    voice: false,
    robot_name: "Jaeger",
  });
  const [settings, setSettings] = useState<Settings | null>(null);
  usePreferences(settings?.app);
  const [history, setHistory] = useState<Turn[]>([]);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [bots, setBots] = useState<BotContact[]>([]);
  const [changingChat, setChangingChat] = useState(false);
  const [mainPreview, setMainPreview] = useState<{ messages: MainChatMessage[]; draft: string }>();
  const lastMainHistory = useRef<MainChatMessage[]>([]);
  const sessionRef = useRef("");
  const drafts = useRef(new Map<string, string>());
  const draftRef = useRef("");
  const readSequence = useRef(0);
  const [pending, setPending] = useState<{
    id: string;
    user: string;
    answer: string;
  } | null>(null);
  const [feed, setFeed] = useState<ActivityEvent[]>([]);
  const [avatarVisible, setAvatarVisible] = useState(() => {
    if (compact) return false;
    const saved = localStorage.getItem("agent-avatar-visible");
    return saved === null ? window.innerWidth >= 960 : saved === "1";
  });
  const [draft, updateDraft] = useState("");
  const setDraft = (value: string) => { draftRef.current = value; updateDraft(value); };
  const [chatMenu, setChatMenu] = useState<ChatMenu>("");
  const [editing, setEditing] = useState(false);
  const [sending, setSending] = useState(false);
  const sendingRef = useRef(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [predictions, setPredictions] = useState(() => localStorage.getItem("jaeger.webui.predictions") !== "off");
  const imagesBySession = useRef(new Map<string, DraftImage[]>());
  const [images, setImages] = useState<DraftImage[]>([]);
  const checkpoints = useCheckpoints(state.session, history.at(-1)?.id, !compact && route === "chat", setError);
  const suggestion = useNextPrompt(state.session, history.at(-1)?.answer || "", state.status === "ready" && !pending && route === "chat", predictions);
  const changeImages = (session: string, update: (current: DraftImage[]) => DraftImage[]) => {
    const next = update(imagesBySession.current.get(session) ?? []);
    if (next.length) imagesBySession.current.set(session, next);
    else imagesBySession.current.delete(session);
    if (session === sessionRef.current) setImages(next);
  };

  const bottom = useRef<HTMLDivElement>(null);
  const liveStartRef = useRef<HTMLDivElement>(null);
  const messagesRef = useRef<HTMLDivElement>(null);
  const studioActiveReqRef = useRef<string>("");
  const foldBySessionRef = useRef<Map<string, number>>(new Map());
  const [foldTurnId, setFoldTurnId] = useState<number>(0);
  const [earlierShown, setEarlierShown] = useState<number>(0);
  const scrolledFoldRef = useRef<string>("");
  useEffect(() => { setEarlierShown(0); }, [state.session]);
  const act = async (fn: () => Promise<unknown>, message = "") => {
    setError("");
    setNotice("");
    try {
      await fn();
      if (message) setNotice(message);
    } catch (e) {
      setError(String((e as Error).message));
    }
  };
  const refresh = useCallback(async () => {
    const sequence = ++readSequence.current;
    const value = await api<Conversation>("/api/conversation");
    if (sequence !== readSequence.current) return;
    const session = value.state.session || "robot";
    if (session === MAIN_CHAT_KEY && !value.state.error) {
      lastMainHistory.current = value.history.slice(-30).flatMap(turn => [
        ...(turn.user ? [{ id: turn.id * 2, role: "user", content: turn.user }] : []),
        { id: turn.id * 2 + 1, role: "assistant", content: turn.answer || turn.error || "Turn ended without a spoken reply." },
      ]);
    }
    if (session !== sessionRef.current) {
      const initialDraft = sessionRef.current ? '' : draftRef.current;
      if (sessionRef.current) drafts.current.set(sessionRef.current, draftRef.current);
      sessionRef.current = session;
      setImages(imagesBySession.current.get(session) ?? []);
      setDraft(drafts.current.get(session) ?? initialDraft);
      setPending(null); setEditing(false); setChatMenu(""); setError(""); setNotice("");
      setFoldTurnId(foldBySessionRef.current.get(session) ?? 0);
    }
    if (!foldBySessionRef.current.has(session)) {
      const latestId = session === MAIN_CHAT_KEY ? (value.history.at(-1)?.id ?? 0) : 0;
      foldBySessionRef.current.set(session, latestId);
      setFoldTurnId(latestId);
    }
    setState(value.state); setHistory(value.history);
    setFeed(value.activity); setConversations(value.conversations);
    const activeUser = value.activity.find(e => e.request_id === value.state.current_request && e.event === 'user');
    if (activeUser && value.state.status === 'working') setPending(p => p?.id === activeUser.request_id ? p : { id: activeUser.request_id!, user: activeUser.text || '', answer: '' });
  }, []);
  useEffect(() => {
    let active = true;
    let retry: ReturnType<typeof setTimeout>;
    const load = () => Promise.all([
      api<Settings>("/api/settings"), refresh(),
    ]).then(([settings]) => {
      if (active) setSettings(settings);
    }).catch(() => {
      if (active) { setState(s => ({ ...s, status: "offline", ready: false })); retry = setTimeout(load, 2500); }
    });
    const readState = () => api<State>("/api/state").then(next => {
      if (!active) return;
      if (next.session !== sessionRef.current) return refresh();
      setState(next);
    });
    void load();
    const timer = window.setInterval(
      () => readState().catch(() => setState((s) => ({ ...s, status: "offline", ready: false }))),
      2500,
    );
    const unsubEvents = subscribeStudioEvents((message) => {
      const e = JSON.parse(message.data);
      if (e.event === "resync" || e.event === "conversation") {
        void load();
        return;
      }
      if (e.session && e.session !== sessionRef.current) { void refresh(); return; }
      if (e.event === "user") {
        const rid = e.request_id || e.data?.request_id || "";
        if (rid) studioActiveReqRef.current = rid;
        setPending({ id: rid, user: e.text, answer: "" });
      }
      if (e.event === "delta")
        setPending((p) => (p ? { ...p, answer: p.answer + e.text } : p));
      if (e.event === "assistant")
        setPending((p) => (p ? { ...p, answer: e.text } : p));
      if (e.event === "error") setError(e.text);
      if (e.event === "queue" || e.event === "user" || e.event === "state") void readState().catch(() => {});
      if (e.event === "settings" || e.event === "appearance") void api<Settings>("/api/settings").then(setSettings).catch(() => { });
      if (e.event === "done") {
        const doneId = e.request_id || e.data?.request_id;
        if (!doneId || studioActiveReqRef.current === doneId) studioActiveReqRef.current = "";
        void refresh()
          .then(() =>
            setPending((p) =>
              !doneId || p?.id === doneId ? null : p,
            ),
          )
          .catch((err) => setError(err.message));
      }
      if (
        e.request_id &&
        [
          "user",
          "assistant",
          "thinking",
          "model_step",
          "tool",
          "helper",
          "steer",
          "error",
          "done",
        ].includes(e.event)
      )
        setFeed((f) => {
          const prev = f[f.length - 1];
          if (e.event === "thinking" && prev?.event === "thinking" && prev.request_id === e.request_id) {
            const chunk = e.text || "";
            const merged = chunk.trim() === "Thinking…" ? prev.text || chunk : (prev.text === "Thinking…" ? chunk : `${prev.text || ""}${chunk}`);
            return [...f.slice(0, -1), { ...prev, text: merged }];
          }
          return [...f, e].slice(-500);
        });
    });
    return () => {
      active = false;
      clearTimeout(retry);
      window.clearInterval(timer);
      unsubEvents();
    };
  }, [refresh]);
  // Live Gateway SSE stream: only attach on Chat view so non-chat pages & iframes never starve HTTP/1.1 sockets.
  useEffect(() => {
    if (page !== "chat" && !compact) return;
    const sid = state.session || "";
    if (!sid.startsWith("gateway-")) return;
    const gwSid = sid.slice("gateway-".length);
    if (!gwSid) return;
    const gwEs = new EventSource(`/v1/sessions/${encodeURIComponent(gwSid)}/events?after_seq=latest`);
    const closeGw = () => { gwEs.close(); };
    window.addEventListener("pagehide", closeGw);
    window.addEventListener("beforeunload", closeGw);
    const parse = (ev: Event) => {
      try {
        const raw = JSON.parse((ev as MessageEvent).data || "{}");
        if (raw && typeof raw === "object" && raw.payload && typeof raw.payload === "object") {
          return { ...raw, ...raw.payload };
        }
        return raw;
      } catch {
        return {};
      }
    };
    gwEs.addEventListener("run.started", (ev) => {
      const d = parse(ev);
      const rid = String(d.request_id || "");
      if (rid && studioActiveReqRef.current === rid) return;
      setPending({ id: rid, user: String(d.prompt || ""), answer: "" });
    });
    gwEs.addEventListener("text.delta", (ev) => {
      const d = parse(ev);
      const rid = String(d.request_id || "");
      const delta = String(d.delta || "");
      if (!delta || (rid && studioActiveReqRef.current === rid)) return;
      setPending((p) => (p ? { ...p, answer: p.answer + delta } : { id: rid, user: "", answer: delta }));
    });
    const finish = (ev: Event) => {
      const d = parse(ev);
      const rid = String(d.request_id || "");
      if (rid && studioActiveReqRef.current === rid) return;
      void refresh()
        .then(() => setPending((p) => (!rid || p?.id === rid ? null : p)))
        .catch(() => undefined);
    };
    const refreshLive = () => {
      void refresh().catch(() => undefined);
      void api<{ bots: BotContact[] }>("/v1/bots")
        .then(({ bots: contacts }) => { if (Array.isArray(contacts)) setBots(contacts); })
        .catch(() => undefined);
    };
    gwEs.addEventListener("run.completed", finish);
    gwEs.addEventListener("run.cancelled", finish);
    gwEs.addEventListener("run.failed", finish);
    gwEs.addEventListener("bot.dm", refreshLive);
    gwEs.addEventListener("subagent.completed", refreshLive);
    return () => {
      window.removeEventListener("pagehide", closeGw);
      window.removeEventListener("beforeunload", closeGw);
      gwEs.close();
    };
  }, [page, compact, state.session, refresh]);

  const activeFeedCount = state.status === "working" ? feed.length : 0;
  const hasLiveTurns = history.some((t) => t.id > foldTurnId);
  useEffect(() => {
    const sid = state.session || "";
    if (!hasLiveTurns && !pending && foldTurnId > 0 && scrolledFoldRef.current !== sid) {
      scrolledFoldRef.current = sid;
      requestAnimationFrame(() => {
        if (earlierShown > 0) {
          liveStartRef.current?.scrollIntoView?.({ block: "start" });
        } else if (messagesRef.current) {
          messagesRef.current.scrollTop = 0;
        }
      });
      return;
    }
    if (hasLiveTurns || pending || activeFeedCount > 0) {
      bottom.current?.scrollIntoView?.({ block: "end" });
    }
  }, [state.session, history, pending, activeFeedCount, foldTurnId, hasLiveTurns, earlierShown]);

  const send = (steer?: boolean) => {
    if (changingChat || state.session !== sessionRef.current || (mainPreview && state.session !== MAIN_CHAT_KEY)) return;
    if(parseCommand(draft)){void commands.run(draft);return;}
    if (sendingRef.current || (!draft.trim() && !images.length) || !["ready", "working"].includes(state.status)) return;
    sendingRef.current = true; setSending(true);
    const text = draft;
    const session = state.session;
    void act(async () => {
      const steering = !images.length && (steer ?? (state.status==='working' && commands.busyMode==='steer'));
      const result = await api<{ ok?: boolean; request_id?: string; delivery?: string; error?: string }>(images.length ? '/api/chat/attachments' : steering ? '/api/chat/steer' : '/api/chat', {
        text: messageText(text), session,
        ...(images.length ? { images: images.map(image => image.url.split(",", 2)[1]) } : {}),
      });
      if (result?.ok !== true || typeof result.request_id !== 'string' || !result.request_id.trim()) {
        throw new Error(result?.error || 'Studio could not confirm this message was sent. Check the chat before retrying.');
      }
      commands.remember(text);
      if (images.length) changeImages(session, current => current.filter(image => !images.includes(image)));
      if (sessionRef.current === session) {
        if (draftRef.current === text) setDraft("");
        setEditing(false);
        if (steering && result.delivery === 'queued') setNotice('The active turn ended; your message is queued as a follow-up.');
      } else {
        if (drafts.current.get(session) === text) drafts.current.delete(session);
      }
      await refresh();
    }).finally(() => { sendingRef.current = false; setSending(false); });
  };
  const updateQueue = async (id: string, action: string, text?: string) => {
    await api('/api/chat/queue', { id, action, text, session: state.session });
    await refresh();
  };
  const showingMainPreview = Boolean(mainPreview && state.session !== MAIN_CHAT_KEY);
  useEffect(() => {
    if (state.session === MAIN_CHAT_KEY || ["error", "offline", "stopped"].includes(state.status)) setMainPreview(undefined);
  }, [state.session, state.status]);
  const chatBusy = showingMainPreview || changingChat || state.queued > 0 || ["working", "starting", "switching", "connecting", "offline"].includes(state.status);
  const changeChat = (session?: string) => act(async () => {
    if (session && session === sessionRef.current) { resumeTabs(); return; }
    setChangingChat(true);
    try {
      await api(session ? "/api/conversation/select" : "/api/topic", session ? { session } : {});
      resumeTabs();
      await refresh();
    } finally { setChangingChat(false); }
  });
  const openMainChat = (stayInView = false) => act(async () => {
    if (!compact && !stayInView) { location.hash = "chat"; setPage("chat"); }
    resumeTabs();
    if (sessionRef.current === MAIN_CHAT_KEY) return;
    const cachedDraft = drafts.current.get(MAIN_CHAT_KEY) ?? "";
    setMainPreview({ messages: lastMainHistory.current, draft: cachedDraft });
    setChangingChat(true);
    void api<{ messages: MainChatMessage[] }>(`/v1/sessions/${MAIN_CHAT_KEY.slice("gateway-".length)}/messages?page=latest`)
      .then(({ messages }) => setMainPreview(current => current && { ...current, messages }))
      .catch(() => { /* The selected conversation still loads through its usual path. */ });
    try {
      await api("/api/chat/main", {});
      await refresh();
    } catch (error) {
      setMainPreview(undefined);
      throw error;
    } finally { setChangingChat(false); }
  });
  const openBotDm = (botId: string) => act(async () => {
    if (!compact) { location.hash = "chat"; setPage("chat"); }
    if (sessionRef.current === `gateway-sess_bot_${botId}`) { resumeTabs(); return; }
    setChangingChat(true);
    try {
      await api("/api/chat/bot-dm", { bot_id: botId });
      resumeTabs();
      await refresh();
    } finally { setChangingChat(false); }
  });
  const freshTopic = async () => {
    await api("/api/chat/fresh-topic", { session: MAIN_CHAT_KEY });
    await refresh();
  };
  const chatKind = sessionKind(state.session);
  const selectedBot = chatKind === "bot" ? bots.find(bot => `${BOT_DM_PREFIX}${bot.bot_id}` === state.session) : undefined;
  const botUpdate = selectedBot && [selectedBot.presence, selectedBot.message_count, selectedBot.last_activity_at, selectedBot.running_agent_id].join(":");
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
        } catch { /* Keep the last confirmed Gateway status during a transient failure. */ }
      }
      if (active) timer = window.setTimeout(poll, nextDelay);
    };
    void poll();
    return () => { active = false; window.clearTimeout(timer); };
  }, [page]);
  useEffect(() => {
    if (botUpdate && state.session === sessionRef.current) void refresh().catch(() => {});
  }, [botUpdate, state.session, refresh]);
  const handleEditTurn = useCallback((text: string) => {
    setDraft(text);
    setEditing(true);
    document.querySelector<HTMLTextAreaElement>('.composer textarea')?.focus();
  }, []);
  const handleTogglePin = useCallback((mid: number) => {
    void checkpoints.change("pin", mid);
  }, [checkpoints]);
  const handleReadTurn = useCallback((text: string) => api("/api/read", { text }), []);
  const pinnedIds = useMemo(() => {
    const s = new Set<number>();
    for (const c of checkpoints.current) if (c.pinned) s.add(c.message_id);
    return s;
  }, [checkpoints.current]);
  const emptyFeed = useMemo<ActivityEvent[]>(() => [], []);
  const feedByRequest = useMemo(() => {
    const map = new Map<string, ActivityEvent[]>();
    for (const ev of feed) {
      const rid = ev.request_id;
      if (!rid) continue;
      let arr = map.get(rid);
      if (!arr) { arr = []; map.set(rid, arr); }
      arr.push(ev);
    }
    return map;
  }, [feed]);
  const chatTitle = conversations.find(c => c.id === state.session)?.title || (chatKind === "main" ? "Jaeger (Main)" : "New chat");
  const avatarShown = Boolean(
    avatarVisible &&
    settings &&
    (settings.avatar.enabled || localStorage.getItem("agent-avatar-visible") === "1"),
  );
  const toggleAvatar = () => {
    const next = !avatarShown;
    setAvatarVisible(next);
    localStorage.setItem("agent-avatar-visible", next ? "1" : "0");
  };
  // The header's right-panel toggle: the activity panel beside the conversation.
  const [activityVisible, setActivityVisible] = useState(() => localStorage.getItem("agent-activity-visible") === "1");
  const [trayOpen, setTrayOpen] = useState(() => localStorage.getItem("agent-tray-open") === "1");
  const toggleTray = () => { setTrayOpen(!trayOpen); localStorage.setItem("agent-tray-open", trayOpen ? "0" : "1"); };
  const [workspaceVisible, setWorkspaceVisible] = useState(() => localStorage.getItem("agent-workspace-visible") === "1");
  const toggleWorkspace = () => { setWorkspaceVisible(!workspaceVisible); localStorage.setItem("agent-workspace-visible", workspaceVisible ? "0" : "1"); };
  const toggleActivity = () => { setActivityVisible(!activityVisible); localStorage.setItem("agent-activity-visible", activityVisible ? "0" : "1"); };
  const openMain = (page: string) => {
    const bridge = (window as unknown as { pywebview?: { api?: { open_page: (page: string) => Promise<void> } } }).pywebview?.api;
    if (bridge) void bridge.open_page(page).catch(e => setError(String(e)));
    else window.open(`/#${page}`, "jaeger-agent");
  };
  const { tabs, closeTab, closeAllTabs, allClosed, resumeTabs } = useChatTabs(conversations, state.session, chatBusy, id => void changeChat(id));
  const commands = useCommands({session:state.session,refresh,
    consume:text=>{if(draftRef.current===text)setDraft('');},
    controls:(menu,next)=>{setSettings(next);setChatMenu(menu);},
    navigate:id=>{if(compact)openMain(id);else{location.hash=id;setPage(id);}},
    saved:(next,current)=>{setSettings(next);setState(current);},
  });
  let content: ReactNode = null;
  if (page === "chat" && showingMainPreview && mainPreview) {
    content = <Panes id={compact ? "chat-window" : "chat"} panes={[{ id: "chat", title: "Conversation", content: <>
      {!compact && <ChatTabs open={tabs.includes(MAIN_CHAT_KEY) ? tabs : [...tabs, MAIN_CHAT_KEY]} conversations={conversations}
        selected={MAIN_CHAT_KEY} busy onSelect={() => {}} onClose={closeTab} onNew={() => {}} />}
      <MainChatPreview messages={mainPreview.messages} draft={mainPreview.draft} onDraft={draft => {
        drafts.current.set(MAIN_CHAT_KEY, draft);
        setMainPreview(current => current && { ...current, draft });
      }} />
    </> }]} />;
  } else if (page === "chat" && !compact && allClosed) {
    content = <Panes id="chat" panes={[{ id: "chat", title: "Conversation", content: <div className="empty">
      <h2>No chats open</h2>
      <p>Open a saved conversation from the left sidebar.</p>
      <button type="button" disabled={chatBusy && state.session !== MAIN_CHAT_KEY} onClick={() => void openMainChat(true)}>Open Main Chat</button>
    </div> }]} />;
  } else if (page === "chat")
    content = (() => {
      const chat = (<>
        <GatewayBrowser key={state.session} session={state.session || ''} />
        {compact ? null : <ChatTabs open={tabs} conversations={conversations} selected={state.session} busy={chatBusy}
          onSelect={id => { if (id !== state.session) void (id === MAIN_CHAT_KEY ? openMainChat(true) : changeChat(id)); }} onClose={closeTab} onNew={() => void changeChat()} />}
        <section className="card conversation" data-chat-session={state.session}>
          <div className="conversation-actions">
            {selectedBot && <div className="dim" role="status" aria-label={`${selectedBot.name} work status`}>
              {selectedBot.name} · {selectedBot.presence === "working" ? "Working" : selectedBot.presence === "waiting" ? "Waiting on you" : "Idle"}
              {selectedBot.presence !== "idle" && selectedBot.status_line ? ` · ${selectedBot.status_line}` : ""}
            </div>}
            {state.status === "stopped" && <button onClick={() => act(() => api("/api/start", {}))}>Start agent</button>}
          </div>
          <div className="studio-log-viewport">
            {!compact && (
              <StudioTopicRail
                history={history}
                hiddenBefore={commands.hiddenBefore}
                checkpoints={checkpoints.current}
                syncing={checkpoints.busy}
                list={messagesRef}
                onRevealTurn={turnId => {
                  const earlier = history.filter(turn => turn.id > commands.hiddenBefore && turn.id <= foldTurnId);
                  const index = earlier.findIndex(turn => turn.id === turnId);
                  if (index >= 0) flushSync(() => setEarlierShown(count => Math.max(count, earlier.length - index)));
                }}
                onTogglePin={mid => void checkpoints.change("pin", mid)}
                onRefresh={() => void checkpoints.change("refresh")}
              />
            )}
            <div className="messages" ref={messagesRef} role="log" aria-label="Conversation">
              {(() => {
                const visible = history.filter((t) => t.id > commands.hiddenBefore);
                const earlier = foldTurnId > 0 ? visible.filter((t) => t.id <= foldTurnId) : [];
                const current = foldTurnId > 0 ? visible.filter((t) => t.id > foldTurnId) : visible;
                const shownEarlier = earlierShown > 0 ? earlier.slice(-earlierShown) : [];
                const hiddenEarlierCount = Math.max(0, earlier.length - shownEarlier.length);
                const renderTurn = (t: Turn) => {
                  const pinId = t.user_message_ids?.[0];
                  const isPinned = Boolean(pinId && pinnedIds.has(pinId));
                  return (
                    <ExchangeRow
                      key={t.id}
                      turn={t}
                      compact={compact}
                      voiceOn={Boolean(state.voice)}
                      isPinned={isPinned}
                      checkpointBusy={checkpoints.busy}
                      feed={(t.request_id && feedByRequest.get(t.request_id)) || emptyFeed}
                      onEdit={handleEditTurn}
                      onTogglePin={handleTogglePin}
                      onRead={handleReadTurn}
                    />
                  );
                };
                return (
                  <>
                    {hiddenEarlierCount > 0 ? (
                      <div style={{ textAlign: "center", padding: "8px 0 6px" }}>
                        <button
                          type="button"
                          onClick={() => setEarlierShown(n => Math.min(earlier.length, n + 20))}
                          style={{
                            fontSize: 11.5,
                            padding: "5px 12px",
                            borderRadius: 999,
                            border: "1px solid var(--aether-color-border-subtle, rgba(255,255,255,0.14))",
                            background: "transparent",
                            color: "var(--aether-color-text-dim)",
                            cursor: "pointer",
                          }}
                        >
                          ↑ Show earlier history ({hiddenEarlierCount} {hiddenEarlierCount === 1 ? "turn" : "turns"})
                        </button>
                      </div>
                    ) : null}
                    {shownEarlier.map(renderTurn)}
                    <div
                      ref={liveStartRef}
                      className="live-session-fold"
                      style={{
                        minHeight: shownEarlier.length ? "100%" : undefined,
                        display: "flex",
                        flexDirection: "column",
                        justifyContent: current.length === 0 && !pending ? "space-between" : "flex-start",
                      }}
                    >
                      {current.length === 0 && !pending ? <ChatWelcome /> : null}
                      {current.map(renderTurn)}
                      {pending && (
                        <div className="exchange">
                          {pending.user ? <div className="msg user">{pending.user}</div> : null}
                          <div className="msg assistant">
                            <StudioLiveWorkCard
                              state={state}
                              events={feed}
                              requestId={pending.id || state.current_request}
                              hasAnswer={Boolean(pending.answer)}
                              onDetails={() => { setActivityVisible(true); localStorage.setItem('agent-activity-visible', '1'); }}
                            />
                            {pending.answer && <ReplyMarkdown text={pending.answer} streaming />}
                          </div>
                        </div>
                      )}
                      {!pending && state.status === "working" && (
                        <div className="exchange">
                          <div className="msg assistant">
                            <StudioLiveWorkCard
                              state={state}
                              events={feed}
                              requestId={state.current_request}
                              hasAnswer={false}
                              onDetails={() => { setActivityVisible(true); localStorage.setItem('agent-activity-visible', '1'); }}
                            />
                          </div>
                        </div>
                      )}
                      <div ref={bottom} />
                    </div>
                  </>
                );
              })()}
            </div>
          </div>
          <CommandResult result={commands.result} busy={commands.busy} onAction={commands.action} onClose={commands.dismiss}/>
          <LiveWork state={state} events={feed} onQueue={updateQueue} onDetails={() => { setActivityVisible(true); localStorage.setItem('agent-activity-visible', '1'); }} />
          <Composer draft={draft} setDraft={setDraft} editing={editing} cancelEdit={() => { setEditing(false); setDraft(''); }}
            key={state.session} targetLabel={selectedBot?.name} images={images}
            onImages={update => changeImages(state.session || "robot", update)} suggestion={suggestion} predictions={predictions}
            togglePredictions={() => { localStorage.setItem("jaeger.webui.predictions", predictions ? "off" : "on"); setPredictions(!predictions); }}
            state={state} settings={settings} menu={chatMenu} setMenu={setChatMenu} busy={chatBusy} sending={sending} send={send}
            commandBusy={commands.busy} busyMode={commands.busyMode} recall={commands.recall}
            stop={() => void act(() => api('/api/stop', {}))} onSaved={(next, current) => { setSettings(next); setState(current); }}
            onPage={id => { if (compact) openMain(id); else { location.hash = id; setPage(id); } }} onError={setError} />
        </section>
      </>);
      // The page's views, side by side. The conversation stays centered; Avatar and other views open to its right.
      return <Panes id={compact ? "chat-window" : "chat"} panes={[
        { id: "chat", title: "Conversation", content: chat },
        ...(avatarShown && settings ? [{
          id: "avatar", title: "Avatar", content:
            <Avatar settings={settings.avatar} onSettings={(avatar) => setSettings({ ...settings, avatar })} onClose={toggleAvatar} />
        }] : []),
        ...(!compact && workspaceVisible ? [{ id: "workspace", title: "Workspace", content: <Workspace tick={`${state.status}${state.queued}`} /> }] : []),
        ...(activityVisible ? [{ id: "activity", title: "Activity", content: <Activity events={feed} /> }] : []),
      ]} />;
    })();
  if (page === "workspace") content = <Panes id="workspace" panes={[{ id: "workspace", title: "Workspace", content: <Workspace tick={`${state.status}${state.queued}`} /> }]} />;
  if (page === 'efficiency') content = <Efficiency/>;

  if (page === "tasks") content = <Panes id="tasks" panes={[{ id: "tasks", title: "Tasks", content: <Workspace key="tasks" tick={`${state.status}${state.queued}`} initialTab="tasks" /> }]} />;
  if (page === "board" || page === "subagents" || page === "cadence" || page === "proposals") content = <WorkCenter view={page} tick={`${state.status}${state.queued}`} />;

  if (settings) content = operatorPage(page, { settings, setSettings, state, act, refresh, setError }) || content;
  const extra = PAGES.find(p => p.id === page);
  if (extra) content = <div className="robot-ui"><extra.Page go={id => { const raw = id === "home" ? "chat" : id; const target = isSettingsRoute(route) ? settingsTarget(raw) : raw; location.hash = target; setPage(target); }} /></div>;
  if (page === "goals") content = <Workspace key="goals" tick={`${state.status}${state.queued}`} initialTab="goals" />;
  if (page === "droid") content = <DroidPage onNavigate={target => { location.hash = target; setPage(target); }} />;
  if (page === "scheduled") content = <Scheduled />;
  if (["scenes", "sequences", "bitmaps"].includes(page)) content = <div className="robot-ui"><Editors key={page} initialKind={page === "scenes" ? "scene" : page === "bitmaps" ? "bitmap" : "mscript"} go={id => { location.hash = id === "home" ? "perform" : id; }} /></div>;
  content = settingsRoute(page) || content;
  if (isSettingsRoute(route)) content = <SettingsSurface>{content}</SettingsSurface>;
  const sections = extendSections(buildSections((close, floating) => (
    <UnifiedChatSidebar
      conversations={conversations}
      bots={bots}
      selected={allClosed && !compact ? undefined : state.session}
      hasDraft={id => Boolean(
        (id === state.session ? draft : drafts.current.get(id))?.trim() || imagesBySession.current.get(id)?.length
      )}
      busy={chatBusy}
      ready={state.ready}
      floating={floating}
      onChanged={setConversations}
      onOpenMain={() => { close(); void openMainChat(); }}
      onOpenBot={botId => { close(); void openBotDm(botId); }}
      onFreshTopic={freshTopic}
      onSelect={id => { close(); if (!compact) { location.hash = "chat"; setPage("chat"); } void changeChat(id); }}
      onNew={() => { close(); if (!compact) { location.hash = "chat"; setPage("chat"); } void changeChat(); }}
      onClose={close}
    />
  )));
  const navigateProduct = (target: string, text?: string) => {
    if (text) setDraft(draftRef.current ? draftRef.current + '\n\n' + text : text);
    location.hash = target;
    setPage(target);
  };
  if (page in enginePages) content = <ProductPage page={enginePages[page]} theme={settings?.app?.theme} onNavigate={navigateProduct} />;
  if (page in productTitles) content = <ProductPage page={page} theme={settings?.app?.theme} onNavigate={navigateProduct} />;
  const brand = { name: "Jaeger", suffix: "AI", mark: `/api/identity/app.png?icon=${settings?.appearance.app_icon || "legacy"}` };
  const newChat = () => { if (!chatBusy) void changeChat(); };
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey)) return;
      if (e.key === ",") { e.preventDefault(); location.hash = "settings-home"; }
      if (e.shiftKey && e.key.toLowerCase() === "n" && !chatBusy) { e.preventDefault(); newChat(); }
    }; window.addEventListener("keydown", key); return () => window.removeEventListener("keydown", key);
  }, [chatBusy]);
  // The foot of the rail: what the agent is connected to, and the robot's own avatar (it is the "user" of this app).
  const visit = (id: string) => { if (compact) openMain(id); else { location.hash = id; setPage(id as typeof page); } };
  const menus: ShellMenu[] = [
    {
      id: "context", label: "Context", icon: <ContextRing used={contextUsed(state, settings)} />, content: close => settings
        ? <ContextMenu state={state} settings={settings} busy={chatBusy} onSaved={(next, current) => { setSettings(next); setState(current); }}
          onNewChat={() => { close(); visit("chat"); newChat(); }} onTasks={() => { close(); visit("tasks"); }} />
        : <div className="nx-pop-head">Loading…</div>
    },
    {
      id: "avatar-menu", label: state.robot_name || "Agent", icon: <AgentIcon name={state.robot_name || "Agent"} avatar={settings?.avatar} pack={settings?.appearance.agent_icon_pack} />, content: () => settings
        ? <AgentMenu state={state} settings={settings} onSaved={(next, current) => { setSettings(next); if (current) setState(current); }} />
        : <div className="nx-pop-head">Loading…</div>
    },
  ];
  if (compact) return (
    <AppShell id="jaeger-agent-chat" brand={brand} sections={sections} menus={menus} current="chat" defaultDocked={false} categoryClick="panel"
      onSelect={id => { if (id !== "chat") openMain(id); }}
      header={{
        newLabel: "New chat", onNew: newChat,
        title: <>
          <span className="chat-title" title={chatTitle}>{chatTitle}</span>
          <span className="chat-mode-pill" data-kind={chatKind}>{chatKind === "main" ? "Main" : chatKind === "bot" ? "Agent DM" : "Focus"}</span>
          <span className="chat-status" role="status"><i data-ready={state.ready} />{state.status}</span>
        </>
      }}>
      <div className="operator-page quick-chat"><ApprovalRequests/>
        {(error || state.error) && <div className="banner error" role="alert">{error || state.error}</div>}
        <div className="page-body chat-body">{content}</div>
      </div>
    </AppShell>
  );
  return (
    <AppShell
      id="jaeger-agent"
      brand={brand}
      sections={sections}
      current={route}
      onSelect={(id) => {
        location.hash = id;
        setPage(id);
      }}
      header={{
        newLabel: "New chat or view",
        newMenu: close => <>
          <Row item={{ id: "main-chat", label: "Jaeger (Main)", icon: "chat", disabled: chatBusy, onSelect: () => { close(); void openMainChat(); } }} />
          <Row item={{ id: "new-chat", label: "New focus chat", icon: "edit", disabled: chatBusy, onSelect: () => { close(); location.hash = "chat"; setPage("chat"); newChat(); } }} />
          {!!tabs.length && <Row item={{ id: "close-chat-tabs", label: "Close all chat tabs", icon: "close", disabled: changingChat || showingMainPreview, onSelect: () => { close(); closeAllTabs(); } }} />}
          <span className="nx-sep" />
          <div className="nx-pop-head">Views beside the conversation</div>
          <Row item={{ id: "view-avatar", label: "Avatar", icon: "character", pressed: avatarShown, onSelect: () => { location.hash = "chat"; setPage("chat"); toggleAvatar(); } }} />
          <Row item={{ id: "view-workspace", label: "Workspace", icon: "folder", pressed: workspaceVisible, onSelect: () => { location.hash = "chat"; setPage("chat"); toggleWorkspace(); } }} />
          <Row item={{ id: "view-activity", label: "Activity", icon: "workflow", pressed: activityVisible, onSelect: () => { location.hash = "chat"; setPage("chat"); toggleActivity(); } }} />
        </>,
        bottom: { open: trayOpen, onToggle: toggleTray, label: trayOpen ? "Hide the bottom tray" : "Show the bottom tray" },
        right: page === "chat" ? { open: activityVisible, onToggle: toggleActivity, label: activityVisible ? "Hide activity" : "Show activity" } : undefined,
      }}
      menus={menus}
      tray={<p className="tray-empty">The bottom tray. Nothing uses it yet.</p>}
    >
      <div className="operator-page" data-studio-route={route}><ApprovalRequests/>
        <h1 className="sr-only">{productTitles[page] || TITLES[page]}</h1>
        {(error || state.error) && (
          <div role="alert" className="banner error">
            {error || state.error}
            <button
              aria-label="Dismiss error"
              onClick={() => {
                setError("");
                setState((s) => ({ ...s, error: undefined }));
              }}
            >
              ×
            </button>
          </div>
        )}
        {notice && (
          <div role="status" className="banner">
            {notice}
            <button aria-label="Dismiss notice" onClick={() => setNotice("")}>
              ×
            </button>
          </div>
        )}
        <div className={page === "chat" ? "page-body chat-body" : "page-body"}>
          {content}
        </div>
      </div>
    </AppShell>
  );
}
