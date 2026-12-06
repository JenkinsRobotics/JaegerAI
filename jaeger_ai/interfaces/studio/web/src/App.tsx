import { extendSections, productTitles, enginePages } from "./product/registry";
import { ProductPage } from "./product/ProductPage";
import { UnifiedChatSidebar, sessionKind } from "./product/UnifiedChatSidebar";
import { StudioTopicRail } from "./product/StudioTopicRail";
import { StudioLiveWorkCard } from "./product/StudioLiveWorkCard";
import {SettingsSurface} from './settings/SettingsSurface';
import {ApprovalRequests} from './settings/ApprovalRequests';
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode
} from "react";
import { Activity, type ActivityEvent } from "./Activity";
import { DroidPage } from "./DroidPage";
import { AgentMenu } from "./AgentMenu";
import { AgentIcon } from "./AgentIcon";
import { Avatar } from "./Avatar";
import { type ChatMenu } from "./ChatControls";
import { Composer } from "./chat/Composer";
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
  const [changingChat, setChangingChat] = useState(false);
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
  const [avatarVisible, setAvatarVisible] = useState(
    () => !compact && localStorage.getItem("agent-avatar-visible") !== "0" && (typeof window === "undefined" || window.innerWidth >= 960),
  );
  const [draft, updateDraft] = useState("");
  const setDraft = (value: string) => { draftRef.current = value; updateDraft(value); };
  const [chatMenu, setChatMenu] = useState<ChatMenu>("");
  const [editing, setEditing] = useState(false);
  const [sending, setSending] = useState(false);
  const sendingRef = useRef(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [predictions, setPredictions] = useState(() => localStorage.getItem("jaeger.webui.predictions") !== "off");
  const imagesBySession = useRef(new Map<string, { name: string; url: string }[]>());
  const [images, setImages] = useState<{ name: string; url: string }[]>([]);
  const checkpoints = useCheckpoints(state.session, history.at(-1)?.id, !compact && route === "chat", setError);
  const suggestion = useNextPrompt(state.session, history.at(-1)?.answer || "", state.status === "ready" && !pending && route === "chat", predictions);
  const changeImages = (next: typeof images) => {
    if (next.length) imagesBySession.current.set(sessionRef.current, next);
    else imagesBySession.current.delete(sessionRef.current);
    setImages(next);
  };

  const bottom = useRef<HTMLDivElement>(null);
  const liveStartRef = useRef<HTMLDivElement>(null);
  const messagesRef = useRef<HTMLDivElement>(null);
  const studioActiveReqRef = useRef<string>("");
  const foldBySessionRef = useRef<Map<string, number>>(new Map());
  const [foldTurnId, setFoldTurnId] = useState<number>(0);
  const scrolledFoldRef = useRef<string>("");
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
    if (session !== sessionRef.current) {
      const initialDraft = sessionRef.current ? '' : draftRef.current;
      if (sessionRef.current) drafts.current.set(sessionRef.current, draftRef.current);
      sessionRef.current = session;
      setImages(imagesBySession.current.get(session) ?? []);
      setDraft(drafts.current.get(session) ?? initialDraft);
      setPending(null); setEditing(false); setChatMenu(""); setError(""); setNotice("");
      setFoldTurnId(foldBySessionRef.current.get(session) ?? 0);
    }
    if (value.history.length > 0 && !foldBySessionRef.current.has(session)) {
      const latestId = value.history[value.history.length - 1].id;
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
    void load();
    const timer = window.setInterval(
      () =>
        api<State>("/api/state")
          .then(s => s.session !== sessionRef.current ? refresh() : setState(s))
          .catch(() =>
            setState((s) => ({ ...s, status: "offline", ready: false })),
          ),
      2500,
    );
    const es = new EventSource("/events");
    es.onmessage = (message) => {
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
      if (e.event === "queue" || e.event === "user" || e.event === "state") void api<State>('/api/state').then(setState).catch(() => {});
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
    };
    return () => {
      active = false;
      clearTimeout(retry);
      window.clearInterval(timer);
      es.close();
    };
  }, [refresh]);
  // Live Gateway SSE stream: shows voice / Stream Deck / external turns streaming word-by-word in real time
  useEffect(() => {
    const sid = state.session || "";
    if (!sid.startsWith("gateway-")) return;
    const gwSid = sid.slice("gateway-".length);
    if (!gwSid) return;
    const gwEs = new EventSource(`/v1/sessions/${encodeURIComponent(gwSid)}/events?after_seq=latest`);
    const parse = (ev: Event) => {
      try { return JSON.parse((ev as MessageEvent).data || "{}"); } catch { return {}; }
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
    gwEs.addEventListener("run.completed", finish);
    gwEs.addEventListener("run.cancelled", finish);
    gwEs.addEventListener("run.failed", finish);
    return () => { gwEs.close(); };
  }, [state.session, refresh]);

  const activeFeedCount = state.status === "working" ? feed.length : 0;
  const hasLiveTurns = history.some((t) => t.id > Math.max(commands.hiddenBefore, foldTurnId));
  useEffect(() => {
    const sid = state.session || "";
    if (!hasLiveTurns && !pending && foldTurnId > 0 && scrolledFoldRef.current !== sid) {
      scrolledFoldRef.current = sid;
      requestAnimationFrame(() => {
        liveStartRef.current?.scrollIntoView?.({ block: "start" });
      });
      return;
    }
    if (hasLiveTurns || pending || activeFeedCount > 0) {
      bottom.current?.scrollIntoView?.({ block: "end" });
    }
  }, [state.session, history, pending, activeFeedCount, foldTurnId, hasLiveTurns]);

  const send = (steer?: boolean) => {
    if(parseCommand(draft)){void commands.run(draft);return;}
    if (sendingRef.current || (!draft.trim() && !images.length) || !["ready", "working"].includes(state.status)) return;
    sendingRef.current = true; setSending(true);
    const text = draft;
    void act(async () => {
      const steering = !images.length && (steer ?? (state.status==='working' && commands.busyMode==='steer'));
      const result = await api<{ delivery?: string }>(images.length ? '/api/chat/attachments' : steering ? '/api/chat/steer' : '/api/chat', {
        text: messageText(text), session: state.session,
        ...(images.length ? { images: images.map(image => image.url.split(",", 2)[1]) } : {}),
      });
      commands.remember(text);
      if (sessionRef.current === state.session) {
        if (draftRef.current === text) setDraft("");
        if (images.length) changeImages([]);
      }
      setEditing(false);
      if (steering && result.delivery === 'queued') setNotice('The active turn ended; your message is queued as a follow-up.');
      await refresh();
    }).finally(() => { sendingRef.current = false; setSending(false); });
  };
  const updateQueue = async (id: string, action: string, text?: string) => {
    await api('/api/chat/queue', { id, action, text, session: state.session });
    await refresh();
  };
  const chatBusy = changingChat || state.queued > 0 || ["working", "starting", "switching", "connecting", "offline"].includes(state.status);
  const changeChat = (session?: string) => act(async () => {
    setChangingChat(true);
    try {
      await api(session ? "/api/conversation/select" : "/api/topic", session ? { session } : {});
      await refresh();
    } finally { setChangingChat(false); }
  });
  const openMainChat = () => act(async () => {
    setChangingChat(true);
    try {
      await api("/api/chat/main", {});
      if (!compact) { location.hash = "chat"; setPage("chat"); }
      await refresh();
    } finally { setChangingChat(false); }
  });
  const openBotDm = (botId: string) => act(async () => {
    setChangingChat(true);
    try {
      await api("/api/chat/bot-dm", { bot_id: botId });
      if (!compact) { location.hash = "chat"; setPage("chat"); }
      await refresh();
    } finally { setChangingChat(false); }
  });
  const freshTopic = async () => {
    await api("/api/chat/fresh-topic", { session: state.session });
    await refresh();
  };
  const chatKind = sessionKind(state.session);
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
  const { tabs, closeTab } = useChatTabs(conversations, state.session, chatBusy, id => void changeChat(id));
  const commands = useCommands({session:state.session,refresh,
    consume:text=>{if(draftRef.current===text)setDraft('');},
    controls:(menu,next)=>{setSettings(next);setChatMenu(menu);},
    navigate:id=>{if(compact)openMain(id);else{location.hash=id;setPage(id);}},
    saved:(next,current)=>{setSettings(next);setState(current);},
  });
  let content: ReactNode = null;
  if (page === "chat")
    content = (() => {
      const chat = (<>
        <GatewayBrowser key={state.session} session={state.session || ''} />
        {compact ? null : <ChatTabs open={tabs} conversations={conversations} selected={state.session} busy={chatBusy}
          onSelect={id => { if (id !== state.session) void changeChat(id); }} onClose={closeTab} onNew={() => void changeChat()} />}
        <section className="card conversation">
          <div className="conversation-actions">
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
                onTogglePin={mid => void checkpoints.change("pin", mid)}
                onRefresh={() => void checkpoints.change("refresh")}
              />
            )}
            <div className="messages" ref={messagesRef} role="log" aria-label="Conversation">
              {(() => {
                const visible = history.filter((t) => t.id > commands.hiddenBefore);
                const earlier = foldTurnId > 0 ? visible.filter((t) => t.id <= foldTurnId) : [];
                const current = foldTurnId > 0 ? visible.filter((t) => t.id > foldTurnId) : visible;
                const renderTurn = (t: Turn) => {
                  const pinId = t.user_message_ids?.[0];
                  const isPinned = Boolean(pinId && checkpoints.current.some(c => c.message_id === pinId && c.pinned));
                  return (
                    <div key={t.id} id={`studio-turn-${t.id}`} className="exchange">
                      <div className="msg user">{t.user}</div>
                      <div className="user-actions">
                        <MessageActions text={t.user} onEdit={() => { setDraft(t.user); setEditing(true); document.querySelector<HTMLTextAreaElement>('.composer textarea')?.focus(); }} />
                        {!compact && pinId ? (
                          <button
                            className="checkpoint-pin-inline"
                            type="button"
                            disabled={checkpoints.busy}
                            aria-label="Pin checkpoint"
                            aria-pressed={isPinned}
                            title={isPinned ? "Unpin checkpoint" : "Keep this turn as a checkpoint"}
                            onClick={() => void checkpoints.change("pin", pinId)}
                          >
                            {isPinned ? "★ Kept" : "☆ Keep"}
                          </button>
                        ) : null}
                      </div>
                      <InlineActivity events={feed} requestId={t.request_id}/>
                      <div className="msg assistant">
                        <ReplyMarkdown text={t.answer || t.error || "Turn ended without a spoken reply."} streaming={false} />
                        <GatewayMedia items={t.media || []} />
                        {t.outcome !== "completed" && <small>{t.outcome}</small>}
                        <MessageActions text={t.answer || t.error || ""} onRead={state.voice && t.answer ? () => api("/api/read", { text: t.answer }) : undefined} />
                      </div>
                    </div>
                  );
                };
                return (
                  <>
                    {earlier.map(renderTurn)}
                    <div
                      ref={liveStartRef}
                      className="live-session-fold"
                      style={{
                        minHeight: earlier.length ? "calc(100% - 8px)" : undefined,
                        display: "flex",
                        flexDirection: "column",
                        justifyContent: current.length === 0 && !pending ? "space-between" : "flex-start",
                      }}
                    >
                      {earlier.length > 0 ? (
                        <div
                          style={{
                            textAlign: "center",
                            padding: "6px 0 12px",
                            fontSize: 11,
                            color: "var(--aether-color-text-dim)",
                            opacity: 0.72,
                            userSelect: "none",
                          }}
                        >
                          ↑ Scroll up for earlier history ({earlier.length} turns)
                        </div>
                      ) : null}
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
            key={state.session} images={images} onImages={changeImages} suggestion={suggestion} predictions={predictions}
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
      selected={state.session}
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
          onNewChat={() => { close(); newChat(); }} onTasks={() => { close(); visit("tasks"); }} />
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
      <div className="operator-page"><ApprovalRequests/>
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
