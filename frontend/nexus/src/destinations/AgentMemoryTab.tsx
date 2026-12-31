import { useEffect, useState } from 'react';
import { Plus, RefreshCw, Trash2 } from 'lucide-react';
import {
  addAgentMemoryNote,
  deleteAgentMemoryNote,
  getAgentMemory,
  type SpecialistMemoryNote,
} from '../gateway/agentMemory.ts';

export interface AgentMemoryTabProps {
  agentId: string;
  agentName?: string;
}

export function AgentMemoryTab({ agentId, agentName }: AgentMemoryTabProps) {
  const [notes, setNotes] = useState<SpecialistMemoryNote[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [query, setQuery] = useState('');

  const [content, setContent] = useState('');
  const [category, setCategory] = useState('note');
  const [tagsText, setTagsText] = useState('');

  async function load(q?: string) {
    setLoading(true);
    setError(null);
    try {
      const res = await getAgentMemory(agentId, { q: q?.trim() || undefined, limit: 100 });
      setNotes(res.notes);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Unable to load Teammate memory');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [agentId]);

  async function handleAdd(e: React.FormEvent) {
    e.preventDefault();
    if (!content.trim()) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const tags = tagsText
        .split(',')
        .map((t) => t.trim())
        .filter(Boolean);
      const created = await addAgentMemoryNote(agentId, {
        content: content.trim(),
        category: category.trim() || 'note',
        tags,
      });
      setNotes((prev) => [created, ...prev]);
      setContent('');
      setTagsText('');
      setNotice('Saved memory note for ' + (agentName || agentId) + '.');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to save memory note');
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete(noteId: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await deleteAgentMemoryNote(agentId, noteId);
      setNotes((prev) => prev.filter((n) => n.id !== noteId));
      setNotice('Deleted memory note.');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to delete memory note');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="jg-agents-form" style={{ minWidth: 0 }}>
      <div className="jg-agents-toolbar" style={{ minWidth: 0 }}>
        <div style={{ minWidth: 0 }}>
          <strong>Teammate Memory</strong>
          <div className="jg-agents-subtitle">
            Persistent notes remembered across sessions
          </div>
        </div>
        <div className="jg-agents-actions" style={{ minWidth: 0, flexWrap: 'wrap' }}>
          <input
            type="search"
            placeholder="Filter notes…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                void load(query);
              }
            }}
            style={{ minWidth: 0, flex: '1 1 120px', maxWidth: '100%' }}
          />
          <button
            type="button"
            className="jg-agents-btn"
            style={{ whiteSpace: 'nowrap', flexShrink: 0 }}
            onClick={() => void load(query)}
            disabled={loading || busy}
          >
            <RefreshCw size={12} /> Refresh
          </button>
        </div>
      </div>

      {notice ? <p role="status" style={{ margin: 0, fontSize: 12 }}>{notice}</p> : null}
      {error ? <p role="alert" style={{ margin: 0, fontSize: 12 }}>{error}</p> : null}

      <form onSubmit={(e) => void handleAdd(e)} className="jg-agents-form">
        <textarea
          rows={3}
          maxLength={4000}
          placeholder={'Add a memory note for ' + (agentName || agentId) + '…'}
          value={content}
          onChange={(e) => setContent(e.target.value)}
          disabled={busy}
          required
        />
        <div className="jg-agents-actions" style={{ flexWrap: 'wrap' }}>
          <select value={category} onChange={(e) => setCategory(e.target.value)} disabled={busy} aria-label="Note category">
            <option value="note">Note</option>
            <option value="preference">Preference</option>
            <option value="fact">Fact</option>
            <option value="procedure">Procedure</option>
          </select>
          <input
            type="text"
            placeholder="Tags (comma-separated)"
            value={tagsText}
            onChange={(e) => setTagsText(e.target.value)}
            disabled={busy}
            style={{ flex: '1 1 140px', minWidth: 0 }}
          />
          <button type="submit" className="jg-agents-btn jg-agents-btn-primary" disabled={busy || !content.trim()}>
            <Plus size={12} /> Save note
          </button>
        </div>
      </form>

      {loading && notes.length === 0 ? (
        <p className="jg-agents-subtitle">Loading Teammate memory…</p>
      ) : notes.length === 0 ? (
        <p className="jg-agents-subtitle">No memory notes recorded for this Teammate yet.</p>
      ) : (
        <ul style={{ listStyle: 'none', padding: 0, margin: 0, display: 'flex', flexDirection: 'column', gap: 8 }}>
          {notes.map((n) => (
            <li
              key={n.id}
              style={{
                padding: '8px 10px',
                borderRadius: 6,
                border: '1px solid var(--jg-border-subtle, var(--border-subtle))',
                background: 'var(--jg-surface-subtle, var(--muted))',
                display: 'flex',
                justifyContent: 'space-between',
                gap: 10,
                alignItems: 'flex-start',
                minWidth: 0,
              }}
            >
              <div style={{ minWidth: 0, overflowWrap: 'anywhere' }}>
                <div style={{ fontSize: 12.5, whiteSpace: 'pre-wrap' }}>{n.content}</div>
                <div className="jg-agents-subtitle" style={{ marginTop: 4 }}>
                  {n.category}
                  {n.tags?.length ? ' · ' + n.tags.join(', ') : ''}
                  {n.source ? ' · ' + n.source : ''}
                </div>
              </div>
              <button
                type="button"
                className="jg-agents-btn"
                aria-label="Delete memory note"
                disabled={busy}
                onClick={() => void handleDelete(n.id)}
              >
                <Trash2 size={12} />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
