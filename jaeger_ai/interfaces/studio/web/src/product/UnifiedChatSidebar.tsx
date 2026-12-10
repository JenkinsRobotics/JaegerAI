import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { Icon } from "../app-shell/AppShell";
import { studioWsBridge } from "../canonical/studioWsBridge";
import { isStudioCanonicalWsEnabled } from "../canonical/wsTransportFlag";
import { ChatMenu, type ChatChange, type ChatMenuAnchor } from "../ChatMenu";
import type { ConversationSummary } from "../ConversationHistory";
import { BOT_DM_PREFIX, MAIN_CHAT_KEY, MAIN_CHAT_SESSION_ID } from "./sessionIds";

export { BOT_DM_PREFIX, MAIN_CHAT_KEY, MAIN_CHAT_SESSION_ID };

function isHiddenSystemSession(id: string): boolean {
  const clean = (id || "").replace(/^gateway-/, "");
  return (
    clean === "sess_jaeger_agents" ||
    clean === "sess_jaeger_test" ||
    clean.startsWith("sess_job_")
  );
}

export type BotContact = {
  bot_id: string;
  name: string;
  role: string;
  color: string;
  presence: "idle" | "working" | "waiting" | string;
  status_line: string;
  waiting_count: number;
  message_count: number;
  last_message?: string;
  last_activity_at?: number;
  running_agent_id?: string;
  backend?: string;
  acp_agent?: string;
  model_override?: string;
};

export function sessionKind(session?: string): "main" | "bot" | "focus" {
  if (session === MAIN_CHAT_KEY) return "main";
  if (session?.startsWith(BOT_DM_PREFIX)) return "bot";
  return "focus";
}

export function formatAgentDisplayName(aiName?: string, unitId?: string, fallback = "Jaeger (Main)"): string {
  const ai = String(aiName || "").trim();
  const unit = String(unitId || "").trim();
  if (!ai && !unit) return fallback;
  if (!unit) return ai.toLowerCase() === "jaeger" ? fallback : ai;
  if (!ai) return unit;
  return ai.toLowerCase().includes(unit.toLowerCase()) ? ai : `${unit} ${ai}`;
}

export function UnifiedChatSidebar({
  conversations,
  bots,
  selected,
  hasDraft,
  busy: _busy = false,
  streamingIds,
  ready = true,
  onSelect,
  onOpenMain,
  onOpenBot,
  onFreshTopic,
  onNew,
  onClose,
  onChanged,
  floating = true,
}: {
  conversations: ConversationSummary[];
  bots: BotContact[];
  selected?: string;
  hasDraft?: (id: string) => boolean;
  busy?: boolean;
  streamingIds?: ReadonlySet<string>;
  ready?: boolean;
  onSelect: (id: string) => void;
  onOpenMain: () => void;
  onOpenBot: (botId: string) => void;
  onFreshTopic: () => Promise<void> | void;
  onNew: () => void;
  onClose: () => void;
  onChanged?: (conversations: ConversationSummary[]) => void;
  floating?: boolean;
}) {
  const [query, setQuery] = useState("");
  const [primaryLabel, setPrimaryLabel] = useState("Jaeger (Main)");
  const [focusOpen, setFocusOpen] = useState(true);
  const [menu, setMenu] = useState<({ id: string } & ChatMenuAnchor) | null>(null);
  const [renaming, setRenaming] = useState<{ id: string; name: string } | null>(null);
  const [error, setError] = useState("");
  const [topicNote, setTopicNote] = useState("");
  const [syncBadges, setSyncBadges] = useState<Record<string, { dot?: string; waiting?: number; unread?: number }>>({});
  const close = useRef(onClose);
  close.current = onClose;
  const busyMenu = useRef(false);
  busyMenu.current = !!menu || !!renaming;

  useEffect(() => {
    if (!floating) return;
    const previous = document.querySelector<HTMLButtonElement>('button[aria-controls="conversation-history"]');
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busyMenu.current) {
        event.preventDefault();
        close.current();
      }
    };
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("keydown", escape);
      previous?.focus();
    };
  }, [floating]);

  useEffect(() => {
    let active = true;
    const loadIdentity = async () => {
      try {
        const res = await api<{ identity?: { ai_name?: string; unit_id?: string }; ai_name?: string; unit_id?: string }>("/v1/identity");
        const ident = res?.identity || res;
        const label = formatAgentDisplayName(ident?.ai_name, ident?.unit_id, "");
        if (active && label) {
          setPrimaryLabel(label);
        }
      } catch {
        // default fallback label
      }
    };
    void loadIdentity();
    const onIdentityUpdated = () => { void loadIdentity(); };
    window.addEventListener("focus", loadIdentity);
    window.addEventListener("jaeger:identity-updated", onIdentityUpdated);
    const ac = new AbortController();
    fetch("/v1/sync/badges", { signal: ac.signal })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (active && data && typeof data.badges === "object" && data.badges) {
          setSyncBadges(data.badges as Record<string, { dot?: string; waiting?: number; unread?: number }>);
        }
      })
      .catch(() => undefined);
    return () => {
      active = false;
      ac.abort();
      window.removeEventListener("focus", loadIdentity);
      window.removeEventListener("jaeger:identity-updated", onIdentityUpdated);
    };
  }, []);

  const send = (path: string, body: object) => {
    if (isStudioCanonicalWsEnabled()) {
      const payload = body as { id?: string; name?: string; archived?: boolean };
      const targetId = String(payload.id || "");
      if (targetId.startsWith("gateway-") && (path === "/api/conversation/update" || path === "/api/conversation/delete")) {
        const patch =
          path === "/api/conversation/delete"
            ? { archived: true }
            : {
                ...(typeof payload.name === "string" ? { title: payload.name } : {}),
                ...(typeof payload.archived === "boolean" ? { archived: payload.archived } : {}),
              };
        return studioWsBridge
          .mutateSession(targetId, patch)
          .then(
            (handle) => {
              setError("");
              const next =
                path === "/api/conversation/delete"
                  ? conversations.filter((item) => item.id !== targetId)
                  : conversations.map((item) =>
                      item.id === targetId ? { ...item, title: handle.title || item.title } : item,
                    );
              onChanged?.(next);
            },
            (e) => setError((e as Error).message),
          );
      }
    }
    return api<{ conversations: ConversationSummary[] }>(path, body).then(
      result => {
        setError("");
        onChanged?.(result.conversations);
      },
      e => setError((e as Error).message),
    );
  };
  const change = (id: string, values: ChatChange) => send("/api/conversation/update", { id, ...values });

  const q = query.trim().toLowerCase();
  const focusChats = conversations.filter(
    c =>
      c.id !== MAIN_CHAT_KEY &&
      !c.id.startsWith(BOT_DM_PREFIX) &&
      !isHiddenSystemSession(c.id) &&
      !(
        c.turns === 0 &&
        !c.pinned &&
        !hasDraft?.(c.id) &&
        /^(new chat|new session|new conversation)$/i.test((c.title || "").trim()) &&
        c.id !== selected
      ),
  );
  const foundFocus = focusChats.filter(c => c.title.toLowerCase().includes(q));
  const foundBots = bots.filter(
    b => !q || b.name.toLowerCase().includes(q) || b.bot_id.toLowerCase().includes(q) || b.role.toLowerCase().includes(q),
  );
  const folders = [...new Set(focusChats.map(c => c.folder || "").filter(Boolean))].sort();
  const groups = [
    { id: "pinned", caption: "Pinned", rows: foundFocus.filter(c => c.pinned), change: { pinned: true } },
    ...folders.map(name => ({
      id: `folder:${name}`,
      caption: name,
      rows: foundFocus.filter(c => !c.pinned && c.folder === name),
      change: { pinned: false, folder: name },
    })),
    { id: "recent", caption: "Recent", rows: foundFocus.filter(c => !c.pinned && !c.folder), change: { pinned: false, folder: "" } },
  ].filter(g => g.rows.length > 0 || g.id === "recent");

  const open = menu && focusChats.find(c => c.id === menu.id);
  const mainSelected = selected === MAIN_CHAT_KEY;

  const triggerFreshTopic = async () => {
    setError("");
    setTopicNote("");
    try {
      await onFreshTopic();
      setTopicNote("Fresh topic started — full scrollback preserved.");
      window.setTimeout(() => setTopicNote(""), 3500);
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <aside className="conversation-history unified-chat-sidebar" id="conversation-history" aria-label="Conversation history">
      {/* 1. Pinned continuous Main Thread (Muse / Grok Bot style) */}
      <div className="ucs-section ucs-main-section" data-section="main">
        <div className="ucs-section-head">
          <span className="history-caption">Primary</span>
          <button
            type="button"
            className="ucs-mini-btn"
            title="Start a fresh topic inside Main Chat without losing scrollback"
            onClick={() => void triggerFreshTopic()}
          >
            Fresh topic
          </button>
        </div>
        <div className={`history-row ucs-main-row${mainSelected ? " is-active" : ""}`}>
          <button
            type="button"
            className="history-open ucs-main-open"
            aria-current={mainSelected ? "page" : undefined}
            onClick={onOpenMain}
          >
            <span className={`ucs-dot${streamingIds?.has(MAIN_CHAT_KEY) ? " working" : ready ? " live" : ""}`} aria-hidden="true" />
            <span className="ucs-label-col">
              <strong>{primaryLabel}</strong>
              <small>Continuous thread · schedules &amp; memory</small>
            </span>
          </button>
        </div>
        {topicNote ? <p className="dim ucs-note" role="status">{topicNote}</p> : null}
      </div>

      {/* 2. Specialist Agents (Grok-Bot Direct Messages) */}
      {foundBots.length > 0 && (
        <div className="ucs-section ucs-agents-section" data-section="agents">
          <div className="ucs-section-head">
            <span className="history-caption">Agents (Direct)</span>
            <a
              href="#routines"
              className="ucs-mini-btn"
              title="Customize specialist bots, local oMLX/Ollama models, and ACP agents"
            >
              Configure
            </a>
          </div>
          <div className="ucs-bot-list" role="list" aria-label="Agent direct messages">
            {foundBots.map(bot => {
              const botKey = `${BOT_DM_PREFIX}${bot.bot_id}`;
              const isSelected = selected === botKey;
              const syncDot = syncBadges[bot.bot_id]?.dot;
              const badge =
                bot.waiting_count > 0
                  ? `${bot.waiting_count} needs you`
                  : bot.presence === "working"
                    ? "Working"
                    : syncDot === "amber"
                      ? "Waiting"
                      : syncDot === "white"
                        ? "Unread"
                        : "Idle";
              return (
                <div key={bot.bot_id} className="history-row ucs-bot-row" role="listitem">
                  <button
                    type="button"
                    className="history-open ucs-bot-open"
                    aria-current={isSelected ? "page" : undefined}
                    title={`${bot.name} — ${bot.status_line || bot.role}${bot.backend === "acp" ? ` [ACP: ${bot.acp_agent || "auto"}]` : bot.model_override ? ` [${bot.model_override}]` : ""}`}
                    onClick={() => onOpenBot(bot.bot_id)}
                  >
                    <span
                      className={`ucs-dot${bot.presence === "working" ? " working" : ""}${bot.waiting_count > 0 ? " waiting" : ""}`}
                      style={{ background: bot.waiting_count > 0 ? "#f59e0b" : bot.color || "#6366f1" }}
                      aria-hidden="true"
                    />
                    <span className="ucs-bot-name">{bot.name}</span>
                    <small className={`ucs-bot-badge${bot.waiting_count > 0 ? " alert" : bot.presence === "working" ? " active" : ""}`}>
                      {badge}
                    </small>
                  </button>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* 3. Optional Focus Threads (isolated sessions) */}
      <div className="ucs-section ucs-focus-section" data-section="focus">
        <div className="ucs-section-head">
          <button
            type="button"
            className="ucs-collapse-btn"
            aria-expanded={focusOpen}
            onClick={() => setFocusOpen(v => !v)}
          >
            <span className="history-caption">Focus threads ({focusChats.length})</span>
            <small>{focusOpen ? "▾" : "▸"}</small>
          </button>
          <button
            type="button"
            className="history-new ucs-new-focus"
            aria-label="New focus chat"
            title="Start an isolated focus thread"
            onClick={onNew}
          >
            <Icon name="edit" />
            <span>New</span>
          </button>
        </div>

        <input
          type="search"
          autoFocus={floating}
          aria-label="Search conversations"
          placeholder="Search agents & focus chats"
          value={query}
          onChange={e => setQuery(e.target.value)}
        />
        {error ? <p className="dim" role="alert">{error}</p> : null}

        {focusOpen && (
          <nav aria-label="Focus threads">
            {groups.map(({ id: groupId, caption, rows, change: values }) => (
              <div
                key={groupId}
                className="history-group"
                data-group={groupId}
                onDragOver={e => e.preventDefault()}
                onDrop={e => {
                  e.preventDefault();
                  const id = e.dataTransfer.getData("text/chat");
                  if (focusChats.some(c => c.id === id)) void change(id, values);
                }}
              >
                {groups.length > 1 && <span className="history-caption">{caption}</span>}
                {rows.map(c => (
                  <div
                    key={c.id}
                    className="history-row"
                    draggable={!renaming}
                    onDragStart={e => e.dataTransfer.setData("text/chat", c.id)}
                    onContextMenu={e => {
                      e.preventDefault();
                      const trigger = e.currentTarget.querySelector<HTMLButtonElement>(".history-open");
                      setMenu({ id: c.id, x: e.clientX, y: e.clientY, trigger });
                    }}
                  >
                    {renaming?.id === c.id ? (
                      <form
                        onSubmit={e => {
                          e.preventDefault();
                          void change(c.id, { name: renaming.name });
                          setRenaming(null);
                        }}
                      >
                        <input
                          autoFocus
                          aria-label="Chat name"
                          value={renaming.name}
                          maxLength={100}
                          onChange={e => setRenaming({ id: c.id, name: e.target.value })}
                          onBlur={() => setRenaming(null)}
                          onKeyDown={e => {
                            if (e.key === "Escape") {
                              e.stopPropagation();
                              setRenaming(null);
                            }
                          }}
                        />
                      </form>
                    ) : (
                      <button
                        className="history-open"
                        aria-current={selected === c.id ? "page" : undefined}
                        title={c.title}
                        onClick={() => onSelect(c.id)}
                      >
                        {streamingIds?.has(c.id) ? <span className="chat-tab-live-dot" aria-label="Streaming" /> : null}
                        <span>{c.title}</span>
                        <small>{new Date(c.updated * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" })}</small>
                      </button>
                    )}
                    <button
                      className="history-more"
                      aria-label={`Options for ${c.title}`}
                      aria-haspopup="menu"
                      aria-expanded={menu?.id === c.id}
                      onClick={e => {
                        const trigger = e.currentTarget;
                        const r = trigger.getBoundingClientRect();
                        if (menu?.id === c.id) trigger.focus();
                        setMenu(menu?.id === c.id ? null : { id: c.id, x: r.left, y: r.bottom + 4, trigger });
                      }}
                    >
                      ⋯
                    </button>
                  </div>
                ))}
              </div>
            ))}
            {!foundFocus.length && (
              <p className="dim">
                {query ? "No matching focus threads" : "Use Focus threads for isolated side topics."}
              </p>
            )}
          </nav>
        )}
      </div>

      {open && menu ? (
        <ChatMenu
          chat={open}
          folders={folders}
          at={menu}
          onClose={() => setMenu(null)}
          onChange={values => void change(open.id, values)}
          onRename={() => setRenaming({ id: open.id, name: open.title })}
          onDelete={() => void send("/api/conversation/delete", { id: open.id })}
        />
      ) : null}
    </aside>
  );
}
