import { useCallback, useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { teamApi, type LivePage } from "./teamApi";
import "./teamViews.css";

export function LivePagesView({ onAskBot }: { onAskBot?: (prompt: string) => void }) {
  const [pages, setPages] = useState<LivePage[]>([]);
  const [selectedSlug, setSelectedSlug] = useState("");
  const [revisions, setRevisions] = useState<Array<{ version: number; updated_by: string; created_at: number; bytes: number }>>([]);
  const [showEditor, setShowEditor] = useState(false);
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [format, setFormat] = useState<"markdown" | "html">("markdown");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const loadPages = useCallback(async (signal?: AbortSignal) => {
    try {
      const res = await teamApi.listPages(signal);
      setPages(res.pages || []);
      setSelectedSlug((prev) => prev || res.pages?.[0]?.slug || "");
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    const ac = new AbortController();
    void loadPages(ac.signal);
    return () => ac.abort();
  }, [loadPages]);

  const selected = pages.find((p) => p.slug === selectedSlug) || null;

  useEffect(() => {
    if (!selected) {
      setRevisions([]);
      return;
    }
    const ac = new AbortController();
    void teamApi
      .listPageRevisions(selected.slug, ac.signal)
      .then((res) => setRevisions(res.revisions || []))
      .catch(() => setRevisions([]));
    return () => ac.abort();
  }, [selected?.slug, selected?.version]);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim() || !content.trim()) return;
    setBusy(true);
    setError("");
    try {
      const res = await teamApi.upsertPage({
        title: title.trim(),
        content,
        format,
        pinned: true,
      });
      setTitle("");
      setContent("");
      setShowEditor(false);
      await loadPages();
      setSelectedSlug(res.page.slug);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (slug: string) => {
    setBusy(true);
    setError("");
    try {
      await teamApi.deletePage(slug);
      setSelectedSlug("");
      await loadPages();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="jg-team-page" aria-label="Live pages">
      <header className="jg-team-head">
        <div>
          <h2>Bot-Built Live Pages</h2>
          <p>Persistent versioned Markdown &amp; sandboxed HTML dashboards updated in place by your team.</p>
        </div>
        <div className="jg-team-actions">
          <button type="button" className="jg-team-btn primary" onClick={() => setShowEditor((v) => !v)}>
            {showEditor ? "Close" : "+ New Page"}
          </button>
          <button type="button" className="jg-team-btn" onClick={() => void loadPages()}>
            Refresh
          </button>
        </div>
      </header>

      {error ? <div className="banner error" role="alert">{error}</div> : null}

      {showEditor && (
        <form className="jg-team-form" onSubmit={(e) => void handleSave(e)}>
          <input
            aria-label="Page title"
            placeholder="Dashboard title (e.g. Morning Ops Status)"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            required
          />
          <select aria-label="Page format" value={format} onChange={(e) => setFormat(e.target.value as "markdown" | "html")}>
            <option value="markdown">Markdown</option>
            <option value="html">Sandboxed HTML (CSP isolated)</option>
          </select>
          <textarea
            aria-label="Page content"
            rows={7}
            placeholder="# Status\n- All services healthy"
            value={content}
            onChange={(e) => setContent(e.target.value)}
            required
          />
          <button type="submit" className="jg-team-btn primary" disabled={busy}>
            Save Live Page
          </button>
        </form>
      )}

      <div className="jg-team-split">
        <aside className="jg-team-list" aria-label="Live pages list">
          {pages.length === 0 ? (
            <p className="dim">No Live Pages yet. Ask any bot to call `upsert_live_page` or create one above.</p>
          ) : (
            pages.map((pg) => (
              <button
                key={pg.page_id}
                type="button"
                className="jg-team-row"
                aria-current={pg.slug === selectedSlug ? "true" : undefined}
                onClick={() => setSelectedSlug(pg.slug)}
              >
                <span className="jg-team-row-meta">
                  <strong>{pg.pinned ? "📌 " : ""}{pg.title}</strong>
                  <small>@{pg.bot_id} · v{pg.version} · {pg.format}</small>
                </span>
              </button>
            ))
          )}
        </aside>

        <div className="jg-team-detail">
          {selected ? (
            <>
              <div className="jg-team-head">
                <div>
                  <strong>{selected.title}</strong>{" "}
                  <span className="jg-team-pill">v{selected.version}</span>{" "}
                  <span className="jg-team-pill">{selected.format}</span>
                  <p>Updated by @{selected.bot_id} · /{selected.slug}</p>
                </div>
                <div className="jg-team-actions">
                  {onAskBot ? (
                    <button
                      type="button"
                      className="jg-team-btn primary"
                      onClick={() => onAskBot(`Let's review and update the Live Page "${selected.title}" (slug: ${selected.slug}).`)}
                    >
                      Ask Bot About Page
                    </button>
                  ) : null}
                  {selected.format === "html" ? (
                    <a
                      className="jg-team-btn"
                      href={`/v1/pages/${encodeURIComponent(selected.slug)}/render`}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      Open Sandboxed HTML
                    </a>
                  ) : null}
                  <button type="button" className="jg-team-btn danger" disabled={busy} onClick={() => void handleDelete(selected.slug)}>
                    Delete
                  </button>
                </div>
              </div>

              <div className="jg-page-markdown">
                {selected.format === "markdown" ? (
                  <ReactMarkdown remarkPlugins={[remarkGfm]}>{selected.content}</ReactMarkdown>
                ) : (
                  <pre>{selected.content}</pre>
                )}
              </div>

              {revisions.length > 0 ? (
                <div className="jg-team-actions" aria-label="Page revisions">
                  {revisions.slice(0, 6).map((rev) => (
                    <span key={rev.version} className="jg-team-pill">
                      v{rev.version} · @{rev.updated_by} ({rev.bytes} B)
                    </span>
                  ))}
                </div>
              ) : null}
            </>
          ) : (
            <p className="dim">Select a Live Page to view its content and revision history.</p>
          )}
        </div>
      </div>
    </section>
  );
}
