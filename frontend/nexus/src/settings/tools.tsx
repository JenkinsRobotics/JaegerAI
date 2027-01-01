import { useEffect, useMemo, useState } from 'react';
import type { TabProps } from './shared.ts';
import { Glyph } from './Glyph.tsx';
import {
  listActiveTools,
  listToolsCatalog,
  type ToolCatalogEntry,
} from '../gateway/agentConfig.ts';

export default function Tools({ open }: TabProps) {
  const [tools, setTools] = useState<ToolCatalogEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [limit, setLimit] = useState(120);

  async function load() {
    setLoading(true);
    setError(null);
    try {
      const [catalog, active] = await Promise.allSettled([listToolsCatalog(), listActiveTools()]);
      const merged: ToolCatalogEntry[] = [];
      const seen = new Set<string>();
      for (const group of [active, catalog]) {
        if (group.status !== 'fulfilled') continue;
        for (const entry of group.value) {
          const key = (entry.kind ?? 'tool') + ':' + entry.name;
          if (!entry.name || seen.has(key)) continue;
          seen.add(key);
          merged.push(entry);
        }
      }
      setTools(merged);
      if (catalog.status === 'rejected' && active.status === 'rejected') {
        setError('Unable to load tools from Gateway.');
      }
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return tools;
    return tools.filter(
      (t) =>
        t.name.toLowerCase().includes(q) ||
        (t.description ?? '').toLowerCase().includes(q) ||
        (t.category ?? '').toLowerCase().includes(q) ||
        (t.source ?? '').toLowerCase().includes(q),
    );
  }, [tools, query]);

  return (
    <section>
      <h2>Tool Governance</h2>
      <div className="ns-card">
        <button type="button" className="ns-row" onClick={() => open('permissions')}>
          <Glyph name="settings-cog" />
          <span><strong>Permission Rules</strong><small>Allow, ask, or deny rules per tool and argument pattern</small></span>
          <Glyph name="chevron-right" />
        </button>
        <button type="button" className="ns-row" onClick={() => open('approvals')}>
          <Glyph name="zap" />
          <span><strong>Approvals &amp; Auto-Review</strong><small>Configure auto-review policy and unattended approval behavior</small></span>
          <Glyph name="chevron-right" />
        </button>
        <button type="button" className="ns-row" onClick={() => open('connectors')}>
          <Glyph name="plug" />
          <span><strong>MCP Tool Policies</strong><small>Enable or restrict tools provided by external MCP servers</small></span>
          <Glyph name="chevron-right" />
        </button>
      </div>

      <h2>Registered Tools ({tools.length})</h2>
      <div style={{ display: 'flex', gap: 8, marginBottom: 10 }}>
        <input
          type="search"
          placeholder="Filter tools by name, source, or description…"
          value={query}
          aria-label="Filter registered tools"
          onChange={(e) => { setQuery(e.target.value); setLimit(120); }}
          style={{ flex: 1, padding: '6px 10px' }}
        />
        <button type="button" onClick={() => void load()} disabled={loading}>Refresh</button>
      </div>
      {error ? <p role="alert">{error}</p> : null}
      <div className="ns-card">
        {loading && tools.length === 0 ? (
          <div className="ns-line">Loading registered tools…</div>
        ) : filtered.length === 0 ? (
          <div className="ns-line">No tools match the current filter.</div>
        ) : (
          filtered.slice(0, limit).map((t) => (
            <div className="ns-line" key={(t.kind ?? 'tool') + ':' + t.name} style={{ display: 'flex', justifyContent: 'space-between', gap: 12 }}>
              <div style={{ minWidth: 0 }}>
                <strong style={{ fontFamily: 'var(--jg-font-mono, monospace)', fontSize: 12.5 }}>{t.name}</strong>
                {t.description ? <div style={{ fontSize: 12, opacity: 0.75 }}>{t.description}</div> : null}
              </div>
              <span style={{ fontSize: 11, opacity: 0.7, overflowWrap: 'anywhere' }}>
                {t.kind === 'slash_command' ? 'slash command' : t.kind === 'source' ? 'tool source' : t.read_only ? 'read-only' : 'action'}
                {t.source ? ' · ' + t.source : ''}
              </span>
            </div>
          ))
        )}
      </div>
      {filtered.length > limit && (
        <button type="button" onClick={() => setLimit(n => n + 120)}>
          Show more tools ({limit} of {filtered.length} shown)
        </button>
      )}
    </section>
  );
}
