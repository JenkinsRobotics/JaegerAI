import { useCallback, useEffect, useState } from "react";
import {
  Bookmark,
  Check,
  CheckCheck,
  Compass,
  ExternalLink,
  Play,
  Plus,
  RefreshCw,
  Rss,
  Sparkles,
  Trash2,
} from "lucide-react";
import { ResearchPage } from "../ResearchPage";
import { EmptyState, PageHeader, SectionCard, StatGrid, StatusBadge } from "./WorkspaceChrome";

export interface FeedSource {
  source_id: string;
  kind: string;
  title: string;
  url: string;
  feed_url: string;
  filter_shorts: boolean;
  enabled: boolean;
  last_fetched_at: number;
  last_error?: string;
}

export interface FeedItem {
  item_id: string;
  source_id: string;
  source_title: string;
  kind: string;
  title: string;
  url: string;
  author: string;
  thumbnail_url?: string;
  summary?: string;
  published_at: number;
  seen: boolean;
  saved: boolean;
  ai_digest?: string;
}

function relativeTime(ts: number): string {
  if (!ts) return "";
  const diff = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (diff < 60) return "just now";
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  if (diff < 86400 * 14) return `${Math.floor(diff / 86400)}d ago`;
  return new Date(ts * 1000).toLocaleDateString();
}

function openInSidebarBrowser(url: string) {
  try {
    if (window.parent && window.parent !== window) {
      window.parent.postMessage({ type: "jaeger.open_browser", url }, "*");
      return;
    }
  } catch {
    // fall through
  }
  window.open(url, "_blank", "noopener,noreferrer");
}

export function FeedPage({
  baseUrl,
  onPromotedToCreator,
}: {
  baseUrl: string;
  onPromotedToCreator?: () => void;
}) {
  const [subTab, setSubTab] = useState<"feed" | "sources" | "research">("feed");
  const [filter, setFilter] = useState<"unread" | "saved" | "all">("unread");
  const [sources, setSources] = useState<FeedSource[]>([]);
  const [items, setItems] = useState<FeedItem[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [savedCount, setSavedCount] = useState(0);
  const [newSource, setNewSource] = useState("");
  const [filterShorts, setFilterShorts] = useState(true);
  const [busy, setBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");

  const loadFeed = useCallback(
    async (view = filter) => {
      try {
        const r = await fetch(`${baseUrl}/v1/feed?view=${encodeURIComponent(view)}&limit=80`);
        if (!r.ok) return;
        const d = await r.json();
        setSources(Array.isArray(d.sources) ? d.sources : []);
        setItems(Array.isArray(d.items) ? d.items : []);
        setUnreadCount(Number(d.unread_count ?? 0));
        setSavedCount(Number(d.saved_count ?? 0));
      } catch {
        // ignore transient network errors
      }
    },
    [baseUrl, filter],
  );

  useEffect(() => {
    void loadFeed(filter);
  }, [loadFeed, filter]);

  const addSource = async (e: React.FormEvent) => {
    e.preventDefault();
    const val = newSource.trim();
    if (!val || busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const r = await fetch(`${baseUrl}/v1/feed/sources`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: val, filter_shorts: filterShorts, fetch_now: true }),
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d.ok) {
        setError(d.error || "Could not follow that source.");
      } else {
        setNewSource("");
        setNotice(
          d.error
            ? `Followed ${d.source?.title || val} (initial fetch note: ${d.error})`
            : `Following ${d.source?.title || val} — pulled ${d.added ?? 0} recent items.`,
        );
        await loadFeed(filter);
      }
    } finally {
      setBusy(false);
    }
  };

  const refreshAll = async () => {
    if (refreshing) return;
    setRefreshing(true);
    setError("");
    setNotice("");
    try {
      const r = await fetch(`${baseUrl}/v1/feed/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      const d = await r.json().catch(() => ({}));
      if (r.ok && d.ok) {
        setNotice(`Checked ${d.refreshed ?? 0} sources · ${d.added ?? 0} new items.`);
        await loadFeed(filter);
      }
    } finally {
      setRefreshing(false);
    }
  };

  const updateItem = async (item: FeedItem, patch: { seen?: boolean; saved?: boolean }) => {
    const r = await fetch(`${baseUrl}/v1/feed/items/${encodeURIComponent(item.item_id)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    if (r.ok) {
      await loadFeed(filter);
    }
  };

  const markCaughtUp = async () => {
    const r = await fetch(`${baseUrl}/v1/feed/caught-up`, { method: "POST" });
    if (r.ok) {
      setNotice("All caught up — enjoy the rest of your day.");
      await loadFeed(filter);
    }
  };

  const promoteToCreator = async (item: FeedItem) => {
    const r = await fetch(`${baseUrl}/v1/feed/items/${encodeURIComponent(item.item_id)}/promote`, {
      method: "POST",
    });
    if (r.ok) {
      setNotice(`Saved "${item.title}" to Creator Pipeline as a new idea.`);
      await loadFeed(filter);
      onPromotedToCreator?.();
    }
  };

  const removeSource = async (sourceId: string) => {
    const r = await fetch(`${baseUrl}/v1/feed/sources/${encodeURIComponent(sourceId)}`, {
      method: "DELETE",
    });
    if (r.ok) {
      await loadFeed(filter);
    }
  };

  return (
    <div className="jg-content jg-workspace-page">
      <PageHeader
        eyebrow="Calm Signal · Zero Algorithms"
        icon={<Rss size={14} />}
        title="Feed & Research"
        subtitle="Your finite, chronological feed across YouTube channels, newsletters, podcasts, and RSS — plus deep cited research briefs."
        actions={
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button
              type="button"
              className="jg-btn-ghost"
              disabled={refreshing || sources.length === 0}
              onClick={() => void refreshAll()}
            >
              <RefreshCw size={14} aria-hidden="true" />
              <span>{refreshing ? "Refreshing…" : "Refresh Feed"}</span>
            </button>
            {unreadCount > 0 && subTab === "feed" && (
              <button type="button" className="jg-btn" onClick={() => void markCaughtUp()}>
                <CheckCheck size={14} aria-hidden="true" />
                <span>Mark Caught Up</span>
              </button>
            )}
          </div>
        }
      />

      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
        <button
          type="button"
          className={subTab === "feed" ? "jg-btn jg-btn-primary" : "jg-btn-ghost"}
          onClick={() => setSubTab("feed")}
        >
          <Rss size={14} aria-hidden="true" />
          <span>Personal Feed{unreadCount > 0 ? ` (${unreadCount})` : ""}</span>
        </button>
        <button
          type="button"
          className={subTab === "sources" ? "jg-btn jg-btn-primary" : "jg-btn-ghost"}
          onClick={() => setSubTab("sources")}
        >
          <Plus size={14} aria-hidden="true" />
          <span>Sources ({sources.length})</span>
        </button>
        <button
          type="button"
          className={subTab === "research" ? "jg-btn jg-btn-primary" : "jg-btn-ghost"}
          onClick={() => setSubTab("research")}
        >
          <Compass size={14} aria-hidden="true" />
          <span>Research Briefs</span>
        </button>
      </div>

      {notice && (
        <div className="jg-card jg-glass-card" style={{ padding: "10px 14px" }}>
          <span className="jg-muted">{notice}</span>
        </div>
      )}
      {error && (
        <div className="jg-card jg-glass-card" style={{ padding: "10px 14px" }}>
          <strong>Could not update feed:</strong> <span className="jg-muted">{error}</span>
        </div>
      )}

      {subTab === "research" ? (
        <ResearchPage baseUrl={baseUrl} />
      ) : (
        <>
          <StatGrid
            items={[
              { label: "Followed Sources", value: sources.length, tone: sources.length > 0 ? "accent" : "default" },
              { label: "Unread", value: unreadCount, tone: unreadCount === 0 ? "ok" : "default" },
              { label: "Saved", value: savedCount, tone: savedCount > 0 ? "ok" : "default" },
            ]}
          />

          <SectionCard
            title="Follow a Channel, Newsletter, or RSS Feed"
            subtitle="Paste any YouTube @handle or channel URL (no API key needed), Substack, Reddit r/community, or RSS/Atom URL."
          >
            <form className="jg-inline-form" onSubmit={(e) => void addSource(e)}>
              <input
                className="jg-input"
                value={newSource}
                placeholder="e.g. @mkbhd, https://www.youtube.com/@veritasium, r/robotics, or https://blog.example.com/feed"
                onChange={(e) => setNewSource(e.target.value)}
              />
              <label style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 12, whiteSpace: "nowrap" }}>
                <input
                  type="checkbox"
                  checked={filterShorts}
                  onChange={(e) => setFilterShorts(e.target.checked)}
                />
                Hide Shorts
              </label>
              <button type="submit" className="jg-btn jg-btn-primary" disabled={busy || !newSource.trim()}>
                <Plus size={14} aria-hidden="true" />
                <span>{busy ? "Adding…" : "Follow"}</span>
              </button>
            </form>
          </SectionCard>

          {subTab === "sources" ? (
            <SectionCard
              title="Your Followed Sources"
              subtitle="100% owner-controlled sources stored locally in SQLite. Nothing is injected by an algorithm."
            >
              {sources.length === 0 ? (
                <EmptyState
                  icon={<Rss size={22} />}
                  title="No sources followed yet"
                  description="Add your first YouTube channel, newsletter, or RSS feed above to build a calm, noise-free feed."
                />
              ) : (
                <div className="jg-list-stack">
                  {sources.map((src) => (
                    <div key={src.source_id} className="jg-list-row">
                      <div className="jg-list-row-copy">
                        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                          <strong>{src.title}</strong>
                          <StatusBadge tone="accent">{src.kind}</StatusBadge>
                          {src.filter_shorts && src.kind === "youtube" && (
                            <StatusBadge tone="ok">Shorts Hidden</StatusBadge>
                          )}
                        </div>
                        <span className="jg-muted">
                          {src.feed_url}
                          {src.last_fetched_at ? ` · Updated ${relativeTime(src.last_fetched_at)}` : ""}
                        </span>
                        {src.last_error && (
                          <span className="jg-muted">Last error: {src.last_error}</span>
                        )}
                      </div>
                      <div className="jg-list-row-actions">
                        <button
                          type="button"
                          className="jg-btn-ghost"
                          onClick={() => openInSidebarBrowser(src.url)}
                        >
                          <ExternalLink size={13} aria-hidden="true" />
                          <span>Open</span>
                        </button>
                        <button
                          type="button"
                          className="jg-btn-ghost"
                          onClick={() => void removeSource(src.source_id)}
                        >
                          <Trash2 size={13} aria-hidden="true" />
                          <span>Unfollow</span>
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </SectionCard>
          ) : (
            <SectionCard
              title="Chronological Stream"
              subtitle="Play YouTube videos right in the sidebar browser, save highlights, or send inspiration to Creator."
              right={
                <div style={{ display: "flex", gap: 6 }}>
                  {(["unread", "saved", "all"] as const).map((v) => (
                    <button
                      key={v}
                      type="button"
                      className={filter === v ? "jg-btn" : "jg-btn-ghost"}
                      onClick={() => setFilter(v)}
                    >
                      {v === "unread" ? `Unread (${unreadCount})` : v === "saved" ? `Saved (${savedCount})` : "All"}
                    </button>
                  ))}
                </div>
              }
            >
              {sources.length === 0 ? (
                <EmptyState
                  icon={<Rss size={22} />}
                  title="Build your calm personal feed"
                  description="Follow a YouTube channel (@handle), Substack, Reddit community, or RSS link above. No algorithmic recommendations, no infinite scroll."
                />
              ) : items.length === 0 ? (
                <EmptyState
                  icon={<CheckCheck size={22} />}
                  title={filter === "unread" ? "You're all caught up" : filter === "saved" ? "No saved items yet" : "No items fetched yet"}
                  description={
                    filter === "unread"
                      ? "That's everything new from your sources. Switch to All or Saved, or close the feed and get back to creating."
                      : "Click Refresh Feed above to pull the latest posts and videos from your followed sources."
                  }
                />
              ) : (
                <div className="jg-list-stack">
                  {items.map((item) => (
                    <div key={item.item_id} className="jg-list-row" style={{ alignItems: "flex-start", gap: 14 }}>
                      {item.thumbnail_url && (
                        <img
                          src={item.thumbnail_url}
                          alt=""
                          style={{
                            width: 112,
                            height: 64,
                            objectFit: "cover",
                            borderRadius: 10,
                            flexShrink: 0,
                          }}
                        />
                      )}
                      <div className="jg-list-row-copy" style={{ flex: 1 }}>
                        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                          <StatusBadge tone={item.kind === "youtube" ? "accent" : "default"}>
                            {item.source_title}
                          </StatusBadge>
                          <span className="jg-muted" style={{ fontSize: 12 }}>
                            {relativeTime(item.published_at)}
                          </span>
                          {item.saved && <StatusBadge tone="ok">Saved</StatusBadge>}
                        </div>
                        <strong style={{ marginTop: 4 }}>{item.title}</strong>
                        {item.summary && (
                          <span className="jg-muted" style={{ fontSize: 12.5 }}>
                            {item.summary}
                          </span>
                        )}
                        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
                          <button
                            type="button"
                            className="jg-btn"
                            onClick={() => {
                              openInSidebarBrowser(item.url);
                              if (!item.seen) void updateItem(item, { seen: true });
                            }}
                          >
                            <Play size={13} aria-hidden="true" />
                            <span>{item.kind === "youtube" ? "Play in Sidebar" : "Open in Sidebar"}</span>
                          </button>
                          <button
                            type="button"
                            className="jg-btn-ghost"
                            onClick={() => void updateItem(item, { saved: !item.saved })}
                          >
                            <Bookmark size={13} aria-hidden="true" />
                            <span>{item.saved ? "Saved" : "Save"}</span>
                          </button>
                          <button
                            type="button"
                            className="jg-btn-ghost"
                            onClick={() => void promoteToCreator(item)}
                          >
                            <Sparkles size={13} aria-hidden="true" />
                            <span>To Creator Idea</span>
                          </button>
                          <button
                            type="button"
                            className="jg-btn-ghost"
                            onClick={() => void updateItem(item, { seen: !item.seen })}
                          >
                            <Check size={13} aria-hidden="true" />
                            <span>{item.seen ? "Mark Unread" : "Done"}</span>
                          </button>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </SectionCard>
          )}
        </>
      )}
    </div>
  );
}
