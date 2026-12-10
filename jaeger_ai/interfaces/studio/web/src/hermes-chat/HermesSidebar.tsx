import { useMemo, useState } from "react";
import { PanelLeftClose, Pin, PinOff, Plus, Search, Trash2 } from "lucide-react";
import type { BotContact } from "../product/UnifiedChatSidebar";
import {
  HERMES_MAIN_SID,
  type HermesConnectionState,
  type HermesSessionSlice,
  type HermesSessionSummary,
} from "./hermesChatStore";

interface HermesSidebarProps {
  connection: HermesConnectionState;
  sessions: HermesSessionSummary[];
  bots: BotContact[];
  slices: Record<string, HermesSessionSlice>;
  activeSessionId: string;
  pinnedIds: string[];
  onNewChat: () => void;
  onSelectSession: (sid: string) => void;
  onOpenBot: (botId: string) => void;
  onTogglePin: (sid: string) => void;
  onDeleteSession: (sid: string) => void;
  onCloseSidebar: () => void;
}

function relativeTime(ts: number): string {
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) return "now";
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m`;
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h`;
  const days = Math.floor(diffSec / 86400);
  if (days < 7) return `${days}d`;
  return new Date(ts).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

type RecencyBucket = "Today" | "Yesterday" | "Earlier this week" | "Older";

function recencyBucket(ts: number): RecencyBucket {
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  if (ts >= startOfToday) return "Today";
  if (ts >= startOfToday - 86_400_000) return "Yesterday";
  if (ts >= startOfToday - 7 * 86_400_000) return "Earlier this week";
  return "Older";
}

const BUCKET_ORDER: RecencyBucket[] = ["Today", "Yesterday", "Earlier this week", "Older"];

export function HermesSidebar({
  connection,
  sessions,
  bots,
  slices,
  activeSessionId,
  pinnedIds,
  onNewChat,
  onSelectSession,
  onOpenBot,
  onTogglePin,
  onDeleteSession,
  onCloseSidebar,
}: HermesSidebarProps) {
  const [query, setQuery] = useState("");
  const q = query.trim().toLowerCase();

  const pinnedSet = useMemo(() => new Set(pinnedIds), [pinnedIds]);

  const { pinnedSessions, groupedSessions, filteredBots } = useMemo(() => {
    const byId = new Map<string, HermesSessionSummary>();
    for (const s of sessions) byId.set(s.sessionId, s);
    if (!byId.has(HERMES_MAIN_SID)) {
      byId.set(HERMES_MAIN_SID, {
        sessionId: HERMES_MAIN_SID,
        title: "Jaeger (Main)",
        updatedAt: Date.now(),
        running: Boolean(slices[HERMES_MAIN_SID]?.busy),
        isBotDm: false,
      });
    }

    const pinned: HermesSessionSummary[] = [];
    for (const pid of pinnedIds) {
      const entry = byId.get(pid);
      if (!entry) continue;
      if (q && !entry.title.toLowerCase().includes(q) && !entry.sessionId.toLowerCase().includes(q)) continue;
      pinned.push(entry);
    }

    const buckets: Record<RecencyBucket, HermesSessionSummary[]> = {
      Today: [],
      Yesterday: [],
      "Earlier this week": [],
      Older: [],
    };
    const sorted = [...byId.values()]
      .filter((s) => !pinnedSet.has(s.sessionId) && !s.isBotDm)
      .sort((a, b) => b.updatedAt - a.updatedAt);

    for (const s of sorted) {
      if (q && !s.title.toLowerCase().includes(q) && !s.sessionId.toLowerCase().includes(q)) continue;
      buckets[recencyBucket(s.updatedAt)].push(s);
    }

    const matchingBots = bots.filter((b) => {
      if (!q) return true;
      return `${b.name} ${b.bot_id} ${b.role || ""}`.toLowerCase().includes(q);
    });

    return {
      pinnedSessions: pinned,
      groupedSessions: BUCKET_ORDER.map((label) => ({ label, items: buckets[label] })).filter(
        (g) => g.items.length > 0,
      ),
      filteredBots: matchingBots,
    };
  }, [sessions, bots, slices, pinnedIds, pinnedSet, q]);

  const connLabel = connection === "ready" ? "CONNECTED" : connection === "connecting" ? "SYNCING" : "OFFLINE";

  const renderSessionRow = (item: HermesSessionSummary) => {
    const slice = slices[item.sessionId];
    const running = Boolean(item.running || slice?.busy);
    const unread = Boolean(slice?.unread && activeSessionId !== item.sessionId);
    const pinned = pinnedSet.has(item.sessionId);
    const protectedSession = item.sessionId === HERMES_MAIN_SID || item.isBotDm;

    return (
      <div
        key={item.sessionId}
        className="hc-row"
        role="button"
        tabIndex={0}
        data-active={activeSessionId === item.sessionId ? "true" : "false"}
        onClick={() => onSelectSession(item.sessionId)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            onSelectSession(item.sessionId);
          }
        }}
        title={item.title}
      >
        <span
          className="hc-row-dot"
          data-running={running ? "true" : undefined}
          data-unread={!running && unread ? "true" : undefined}
          aria-hidden="true"
        />
        <span className="hc-row-title">{item.title}</span>
        <span className="hc-row-meta">{running ? "live" : relativeTime(item.updatedAt)}</span>
        <span className="hc-row-actions" onClick={(e) => e.stopPropagation()}>
          {item.sessionId !== HERMES_MAIN_SID && (
            <button
              type="button"
              className="hc-mini-act"
              title={pinned ? "Unpin chat" : "Pin chat"}
              aria-label={pinned ? `Unpin ${item.title}` : `Pin ${item.title}`}
              onClick={() => onTogglePin(item.sessionId)}
            >
              {pinned ? <PinOff size={12} /> : <Pin size={12} />}
            </button>
          )}
          {!protectedSession && (
            <button
              type="button"
              className="hc-mini-act"
              title="Delete chat"
              aria-label={`Delete ${item.title}`}
              onClick={() => onDeleteSession(item.sessionId)}
            >
              <Trash2 size={12} />
            </button>
          )}
        </span>
      </div>
    );
  };

  return (
    <aside className="hc-sidebar" aria-label="Chat v2 navigation">
      <div className="hc-sidebar-head">
        <div className="hc-brand">
          <span className="hc-brand-name">Jaeger</span>
          <span className="hc-brand-sub">CHAT V2 · HERMES</span>
        </div>
        <button
          type="button"
          className="hc-icon-btn"
          title="Hide sidebar"
          aria-label="Hide Chat v2 sidebar"
          onClick={onCloseSidebar}
        >
          <PanelLeftClose size={15} />
        </button>
      </div>

      <button type="button" className="hc-new-btn" onClick={onNewChat}>
        <span style={{ display: "inline-flex", alignItems: "center", gap: 7 }}>
          <Plus size={14} />
          New chat
        </span>
        <span className="hc-kbd">Alt+N</span>
      </button>

      <div className="hc-search-wrap">
        <div style={{ position: "relative" }}>
          <Search
            size={13}
            style={{
              position: "absolute",
              left: 9,
              top: "50%",
              transform: "translateY(-50%)",
              opacity: 0.5,
              pointerEvents: "none",
            }}
          />
          <input
            type="search"
            className="hc-search-input"
            style={{ paddingLeft: 28 }}
            placeholder="Search chats & agents…"
            aria-label="Search chats and agents"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
      </div>

      <div className="hc-sidebar-scroll">
        {pinnedSessions.length > 0 && (
          <section aria-label="Pinned chats">
            <div className="hc-section-label">
              <span>Pinned</span>
            </div>
            <div>{pinnedSessions.map(renderSessionRow)}</div>
          </section>
        )}

        <section aria-label="Agents">
          <div className="hc-section-label">
            <span>Agents</span>
          </div>
          <div className="hc-agent-card">
            <div className="hc-agent-device-head">
              <span style={{ display: "inline-flex", alignItems: "center" }}>
                <span className="hc-dot" data-conn={connection} />
                This device
              </span>
              <span className="hc-conn-tag" data-conn={connection}>
                {connLabel}
              </span>
            </div>
            {filteredBots.length > 0 ? (
              filteredBots.map((bot) => {
                const dmSid = `sess_bot_${bot.bot_id}`;
                const slice = slices[dmSid];
                const isRunning = Boolean(slice?.busy || bot.presence === "working" || bot.running_agent_id);
                const isExternal = Boolean(bot.acp_agent || bot.backend === "acp");
                return (
                  <button
                    key={bot.bot_id}
                    type="button"
                    className="hc-row"
                    data-active={activeSessionId === dmSid ? "true" : "false"}
                    onClick={() => onOpenBot(bot.bot_id)}
                    title={bot.role ? `${bot.name} — ${bot.role}` : bot.name}
                  >
                    <span
                      className="hc-row-dot"
                      style={bot.color && !isRunning ? { background: bot.color } : undefined}
                      data-running={isRunning ? "true" : undefined}
                    />
                    <span className="hc-row-title">{bot.name}</span>
                    <span className="hc-row-meta">{isRunning ? "active" : isExternal ? "ACP" : "bot"}</span>
                  </button>
                );
              })
            ) : (
              <div style={{ padding: "4px 8px 6px", fontSize: 11.5, color: "var(--hc-text-dim)" }}>
                {q ? "No matching agents" : "Local Gateway ready"}
              </div>
            )}
          </div>
        </section>

        <section aria-label="Sessions">
          <div className="hc-section-label">
            <span>Sessions</span>
          </div>
          {groupedSessions.length > 0 ? (
            groupedSessions.map((group) => (
              <div key={group.label} style={{ marginBottom: 8 }}>
                <div
                  style={{
                    fontSize: 10.5,
                    color: "var(--hc-text-dim)",
                    padding: "4px 8px 2px",
                    opacity: 0.85,
                  }}
                >
                  {group.label}
                </div>
                {group.items.map(renderSessionRow)}
              </div>
            ))
          ) : (
            <div style={{ padding: "4px 8px", fontSize: 12, color: "var(--hc-text-dim)" }}>
              {q ? "No matching sessions" : "No focus sessions yet"}
            </div>
          )}
        </section>
      </div>
    </aside>
  );
}
