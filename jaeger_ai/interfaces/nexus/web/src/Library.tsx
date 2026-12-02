import { useEffect, useMemo, useState } from 'react';
import { ExternalLink, FileCode2, FileText, Film, Image as ImageIcon, Music, RefreshCw, Search } from 'lucide-react';

type ArtifactItem = {
  id: string;
  name: string;
  filename: string;
  path: string;
  rel_path: string;
  category: 'video' | 'image' | 'audio' | 'report' | 'document' | 'data' | string;
  ext: string;
  size_bytes: number;
  mtime: number;
  source: string;
  bot_id?: string;
  goal_id?: string;
  preview_url: string;
};

const CATEGORIES = [
  { id: '', label: 'All' },
  { id: 'video', label: 'Video' },
  { id: 'image', label: 'Images' },
  { id: 'audio', label: 'Audio' },
  { id: 'report', label: 'Reports & Docs' },
  { id: 'data', label: 'Data' },
];

function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function fmtDate(ts: number): string {
  try {
    return new Date(ts * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  } catch {
    return '';
  }
}

function CategoryIcon({ category }: { category: string }) {
  if (category === 'video') return <Film size={16} aria-hidden="true" />;
  if (category === 'image') return <ImageIcon size={16} aria-hidden="true" />;
  if (category === 'audio') return <Music size={16} aria-hidden="true" />;
  if (category === 'data') return <FileCode2 size={16} aria-hidden="true" />;
  return <FileText size={16} aria-hidden="true" />;
}

export function Library() {
  const [items, setItems] = useState<ArtifactItem[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [category, setCategory] = useState('');
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = async () => {
    setLoading(true);
    try {
      const r = await fetch('/v1/artifacts?limit=150');
      const d = await r.json();
      if (!r.ok || !d?.ok) {
        setError(d?.error || 'Could not load artifacts');
        return;
      }
      setItems(Array.isArray(d.artifacts) ? d.artifacts : []);
      setCounts(d.counts || {});
      setError('');
    } catch (e) {
      setError((e as Error).message || 'Network error');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return items.filter(it => {
      if (category === 'report') {
        if (it.category !== 'report' && it.category !== 'document') return false;
      } else if (category && it.category !== category) {
        return false;
      }
      if (!q) return true;
      return (
        it.name.toLowerCase().includes(q) ||
        it.rel_path.toLowerCase().includes(q) ||
        (it.bot_id || '').toLowerCase().includes(q) ||
        it.source.toLowerCase().includes(q)
      );
    });
  }, [items, category, query]);

  return (
    <div className="library-page">
      <header className="library-head">
        <div>
          <h2>Library &amp; Deliverables</h2>
          <p className="dim">Videos, renders, audio, reports, and artifacts created by Jaeger and your specialist bots.</p>
        </div>
        <div className="library-controls">
          <label className="library-search">
            <Search size={14} aria-hidden="true" />
            <input value={query} onChange={e => setQuery(e.target.value)} placeholder="Filter by filename, bot, folder…" />
          </label>
          <button type="button" className="ghost" onClick={() => void load()} disabled={loading}>
            <RefreshCw size={14} aria-hidden="true" />
            <span>{loading ? 'Refreshing…' : 'Refresh'}</span>
          </button>
        </div>
      </header>

      <nav className="library-cats" aria-label="Artifact categories">
        {CATEGORIES.map(c => {
          const n = c.id === ''
            ? items.length
            : c.id === 'report'
              ? (counts.report || 0) + (counts.document || 0)
              : (counts[c.id] || 0);
          return (
            <button
              key={c.id || 'all'}
              type="button"
              className={category === c.id ? 'active' : ''}
              onClick={() => setCategory(c.id)}
            >
              <span>{c.label}</span>
              <small>{n}</small>
            </button>
          );
        })}
      </nav>

      {error ? <div className="bot-dm-error">{error}</div> : null}

      {!loading && filtered.length === 0 ? (
        <div className="bot-dm-empty">
          <h4>No matching deliverables yet</h4>
          <p>Videos, images, reports, and files produced by your team automatically appear here.</p>
        </div>
      ) : (
        <div className="library-grid">
          {filtered.map(it => (
            <article key={it.id} className="lib-card">
              <div className="lib-preview">
                {it.category === 'video' ? (
                  <video src={it.preview_url} controls preload="metadata" />
                ) : it.category === 'image' ? (
                  <img src={it.preview_url} alt={it.name} loading="lazy" />
                ) : it.category === 'audio' ? (
                  <div className="lib-audio-wrap">
                    <Music size={26} aria-hidden="true" />
                    <audio src={it.preview_url} controls preload="metadata" />
                  </div>
                ) : (
                  <div className="lib-doc-thumb">
                    <CategoryIcon category={it.category} />
                    <span>.{it.ext || 'file'}</span>
                  </div>
                )}
              </div>
              <div className="lib-meta">
                <div className="lib-title" title={it.name}>{it.name}</div>
                <div className="lib-path" title={it.rel_path}>{it.rel_path}</div>
                <div className="lib-foot">
                  <span>{fmtBytes(it.size_bytes)} · {fmtDate(it.mtime)}</span>
                  <div className="lib-tags">
                    {it.bot_id ? <span className="lib-tag">@{it.bot_id}</span> : null}
                    <span className="lib-tag">{it.source}</span>
                    <a className="lib-open" href={it.preview_url} target="_blank" rel="noreferrer" title="Open file">
                      <ExternalLink size={13} aria-hidden="true" />
                    </a>
                  </div>
                </div>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
