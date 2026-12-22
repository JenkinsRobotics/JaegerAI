import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react';
import type {
  MemoryExplanation,
  MemoryRecord,
  MemoryRecordKind,
  MemoryRecordScope,
  ProjectMemoryScope,
  ProjectMemoryScopeMode,
} from '../gateway/types';
import {
  buildMemoryUpdatePatch,
  extractDistinctProjectIds,
  formatMemoryTimestamp,
  kindLabel,
  MEMORY_KIND_OPTIONS,
  MEMORY_SCOPE_OPTIONS,
  PROJECT_MEMORY_MODE_OPTIONS,
  projectModeDescription,
  projectModeLabel,
  scopeLabel,
  summarizeMemoryCounts,
  type MemoryEditDraft,
} from './memory-helpers';
import type { TabProps } from './shared';

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message.trim()) return err.message.trim();
  return fallback;
}

export default function Page({ gateway }: TabProps) {
  const [records, setRecords] = useState<MemoryRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  // Filters
  const [query, setQuery] = useState('');
  const [kindFilter, setKindFilter] = useState<'' | MemoryRecordKind>('');
  const [scopeFilter, setScopeFilter] = useState<'' | MemoryRecordScope>('');
  const [projectFilter, setProjectFilter] = useState('');
  const [respectProjectMode, setRespectProjectMode] = useState(false);

  // "Why?" provenance cache & open state
  const [openWhyId, setOpenWhyId] = useState<string | null>(null);
  const [whyById, setWhyById] = useState<Record<string, MemoryExplanation>>({});
  const [whyLoadingId, setWhyLoadingId] = useState<string | null>(null);

  // Inline edit state
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState<MemoryEditDraft>({
    text: '',
    scope: 'global',
    project_id: '',
    reason: '',
  });

  // Inline forget confirmation state
  const [confirmForgetId, setConfirmForgetId] = useState<string | null>(null);
  const [forgetCascade, setForgetCascade] = useState(true);

  // Project memory scope panel
  const [scopeProjectId, setScopeProjectId] = useState('');
  const [projectScope, setProjectScope] = useState<ProjectMemoryScope | null>(null);
  const [selectedMode, setSelectedMode] = useState<ProjectMemoryScopeMode>('default');
  const [scopeBusy, setScopeBusy] = useState(false);

  const available = Boolean(
    gateway.listMemoryRecords
      && gateway.explainMemoryRecord
      && gateway.updateMemoryRecord
      && gateway.forgetMemoryRecord
      && gateway.getProjectMemoryScope
      && gateway.setProjectMemoryScope,
  );

  const refresh = useCallback(async () => {
    if (!gateway.listMemoryRecords) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError('');
    try {
      const res = await gateway.listMemoryRecords({
        q: query.trim() || undefined,
        kind: kindFilter || undefined,
        scope: scopeFilter || undefined,
        project_id: projectFilter.trim() || undefined,
        respect_project_mode: respectProjectMode || undefined,
        limit: 100,
      });
      setRecords(res.records);
    } catch (err) {
      setError(errorMessage(err, 'Failed to load memory records.'));
    } finally {
      setLoading(false);
    }
  }, [gateway, kindFilter, projectFilter, query, respectProjectMode, scopeFilter]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const counts = useMemo(() => summarizeMemoryCounts(records), [records]);
  const knownProjects = useMemo(() => extractDistinctProjectIds(records), [records]);

  async function onToggleWhy(record: MemoryRecord) {
    if (openWhyId === record.id) {
      setOpenWhyId(null);
      return;
    }
    setOpenWhyId(record.id);
    if (whyById[record.id] || !gateway.explainMemoryRecord) return;
    setWhyLoadingId(record.id);
    setError('');
    try {
      const explanation = await gateway.explainMemoryRecord(record.id);
      setWhyById((prev) => ({ ...prev, [record.id]: explanation }));
    } catch (err) {
      setError(errorMessage(err, 'Failed to load provenance for memory record.'));
    } finally {
      setWhyLoadingId(null);
    }
  }

  function startEdit(record: MemoryRecord) {
    setConfirmForgetId(null);
    setEditingId(record.id);
    setDraft({
      text: record.text,
      scope: record.scope,
      project_id: record.project_id ?? '',
      reason: record.reason ?? '',
    });
    setNotice('');
    setError('');
  }

  async function onSaveEdit(e: FormEvent, record: MemoryRecord) {
    e.preventDefault();
    if (!gateway.updateMemoryRecord) return;
    if (draft.scope === 'project' && !draft.project_id.trim()) {
      setError('Project-scoped memories require a project ID.');
      return;
    }
    const patch = buildMemoryUpdatePatch(record, draft);
    if (!patch) {
      setEditingId(null);
      setNotice('No changes to save.');
      return;
    }
    setBusyId(record.id);
    setError('');
    setNotice('');
    try {
      const updated = await gateway.updateMemoryRecord(record.id, patch);
      setRecords((prev) => prev.map((r) => (r.id === record.id ? updated : r)));
      setWhyById((prev) => {
        if (!prev[record.id]) return prev;
        const next = { ...prev };
        delete next[record.id];
        return next;
      });
      setEditingId(null);
      setNotice('Updated memory record ' + updated.id + '.');
    } catch (err) {
      setError(errorMessage(err, 'Failed to update memory record.'));
    } finally {
      setBusyId(null);
    }
  }

  async function onConfirmForget(record: MemoryRecord) {
    if (!gateway.forgetMemoryRecord) return;
    setBusyId(record.id);
    setError('');
    setNotice('');
    try {
      const res = await gateway.forgetMemoryRecord(record.id, {
        cascade: record.kind === 'learning' ? forgetCascade : true,
      });
      const removedSet = new Set(res.removed);
      removedSet.add(record.id);
      setRecords((prev) => prev.filter((r) => !removedSet.has(r.id)));
      if (openWhyId && removedSet.has(openWhyId)) setOpenWhyId(null);
      if (editingId && removedSet.has(editingId)) setEditingId(null);
      setConfirmForgetId(null);
      setNotice(
        res.removed.length > 1
          ? 'Forgot ' + String(res.removed.length) + ' memory records (including cascaded entries).'
          : 'Forgot memory record ' + record.id + '.',
      );
    } catch (err) {
      setError(errorMessage(err, 'Failed to forget memory record.'));
    } finally {
      setBusyId(null);
    }
  }

  async function onLoadProjectScope(targetProjectId?: string) {
    if (!gateway.getProjectMemoryScope) return;
    const pid = (targetProjectId ?? scopeProjectId).trim();
    if (!pid) {
      setError('Enter a project ID to inspect its memory scope.');
      return;
    }
    setScopeProjectId(pid);
    setScopeBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.getProjectMemoryScope(pid);
      setProjectScope(res);
      setSelectedMode(res.mode);
    } catch (err) {
      setError(errorMessage(err, 'Failed to load project memory scope.'));
    } finally {
      setScopeBusy(false);
    }
  }

  async function onSaveProjectScope(e: FormEvent) {
    e.preventDefault();
    if (!gateway.setProjectMemoryScope) return;
    const pid = scopeProjectId.trim();
    if (!pid) {
      setError('Enter a project ID to update its memory scope.');
      return;
    }
    setScopeBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.setProjectMemoryScope(pid, selectedMode);
      setProjectScope(res);
      setSelectedMode(res.mode);
      setNotice('Project "' + res.project_id + '" memory scope set to ' + projectModeLabel(res.mode) + '.');
    } catch (err) {
      setError(errorMessage(err, 'Failed to update project memory scope.'));
    } finally {
      setScopeBusy(false);
    }
  }

  if (!available) {
    return (
      <section>
        <h2>Memory &amp; transparency</h2>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Unavailable</strong>
              <p>This gateway client does not expose the P2-6 memory transparency endpoints.</p>
            </div>
          </div>
        </div>
      </section>
    );
  }

  return (
    <>
      <section>
        <h2>Memory &amp; transparency</h2>
        <p>
          Inspect everything Jaeger remembers across facts, user profile, learning entries, and wiki pages.
          Check why a memory exists, edit its text or scope, or forget it at any time.
        </p>
        {error && (
          <div className="ns-card">
            <div className="ns-line" role="alert">
              {error}
            </div>
          </div>
        )}
        {notice && (
          <div className="ns-card">
            <div className="ns-line" role="status">
              {notice}
            </div>
          </div>
        )}

        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>
                {loading
                  ? 'Loading memory records…'
                  : String(counts.total) + ' memory record' + (counts.total === 1 ? '' : 's')}
              </strong>
              <p>
                Facts: {counts.byKind.fact} · User profile: {counts.byKind.user} · Learning: {counts.byKind.learning} · Wiki: {counts.byKind.wiki}
                {' · '}Global: {counts.byScope.global} · Project: {counts.byScope.project}
              </p>
            </div>
            <button type="button" disabled={loading} onClick={() => void refresh()}>
              Refresh
            </button>
          </div>

          <div className="ns-line" style={{ flexWrap: 'wrap', gap: 8 }}>
            <input
              type="search"
              aria-label="Search memory records"
              placeholder="Search memory text, key, or tags…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              style={{ flex: '1 1 220px' }}
            />
            <select
              aria-label="Filter by memory kind"
              value={kindFilter}
              onChange={(e) => setKindFilter(e.target.value as '' | MemoryRecordKind)}
            >
              <option value="">All kinds</option>
              {MEMORY_KIND_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
            <select
              aria-label="Filter by memory scope"
              value={scopeFilter}
              onChange={(e) => setScopeFilter(e.target.value as '' | MemoryRecordScope)}
            >
              <option value="">All scopes</option>
              {MEMORY_SCOPE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
            <input
              type="text"
              aria-label="Filter by project ID"
              placeholder="Project ID (optional)"
              value={projectFilter}
              onChange={(e) => setProjectFilter(e.target.value)}
              style={{ width: 160 }}
            />
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
              <input
                type="checkbox"
                checked={respectProjectMode}
                onChange={(e) => setRespectProjectMode(e.target.checked)}
              />
              Respect project mode
            </label>
          </div>
        </div>
      </section>

      <section>
        <h2>Project memory scope</h2>
        <p>Control whether a project uses global + project memory, only project memory, or disables memory recall.</p>
        <div className="ns-card">
          <form onSubmit={(e) => void onSaveProjectScope(e)}>
            <div className="ns-line" style={{ flexWrap: 'wrap', gap: 8 }}>
              <input
                type="text"
                aria-label="Project ID for memory scope"
                placeholder="Enter project ID…"
                value={scopeProjectId}
                onChange={(e) => setScopeProjectId(e.target.value)}
                style={{ flex: '1 1 180px' }}
              />
              <button type="button" disabled={scopeBusy} onClick={() => void onLoadProjectScope()}>
                Inspect scope
              </button>
              <select
                aria-label="Project memory scope mode"
                value={selectedMode}
                onChange={(e) => setSelectedMode(e.target.value as ProjectMemoryScopeMode)}
                disabled={scopeBusy}
              >
                {PROJECT_MEMORY_MODE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
              <button type="submit" disabled={scopeBusy || !scopeProjectId.trim()}>
                Save scope
              </button>
            </div>
          </form>

          {knownProjects.length > 0 && (
            <div className="ns-line" style={{ flexWrap: 'wrap', gap: 6 }}>
              <span style={{ fontSize: 12, opacity: 0.8 }}>Known projects:</span>
              {knownProjects.map((pid) => (
                <button
                  key={pid}
                  type="button"
                  disabled={scopeBusy}
                  onClick={() => void onLoadProjectScope(pid)}
                >
                  {pid}
                </button>
              ))}
            </div>
          )}

          {projectScope && (
            <div className="ns-line">
              <div>
                <strong>
                  {projectScope.project_id}: {projectModeLabel(projectScope.mode)}
                </strong>
                <p>
                  {projectModeDescription(projectScope.mode)}
                  {projectScope.updated_at ? ' · Updated ' + formatMemoryTimestamp(projectScope.updated_at) : ''}
                </p>
              </div>
            </div>
          )}
        </div>
      </section>

      <section>
        <h2>Stored records</h2>
        <div className="ns-card">
          {!loading && records.length === 0 && (
            <div className="ns-line">
              <div>
                <strong>No memory records match the current filters</strong>
                <p>Try clearing the search query or switching kind/scope filters.</p>
              </div>
            </div>
          )}

          {records.map((record) => {
            const isEditing = editingId === record.id;
            const isConfirmingForget = confirmForgetId === record.id;
            const isWhyOpen = openWhyId === record.id;
            const explanation = whyById[record.id];
            const isBusy = busyId === record.id;

            return (
              <div key={record.id} className="ns-line" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 12 }}>
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', marginBottom: 4 }}>
                      <strong>{record.key || record.id}</strong>
                      <span style={{ fontSize: 11, opacity: 0.75 }}>[{kindLabel(record.kind)}]</span>
                      <span style={{ fontSize: 11, opacity: 0.75 }}>[{scopeLabel(record.scope, record.project_id)}]</span>
                      {record.category && <span style={{ fontSize: 11, opacity: 0.75 }}>({record.category})</span>}
                    </div>
                    <p style={{ margin: 0, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{record.text}</p>
                    <p style={{ margin: '4px 0 0', fontSize: 12, opacity: 0.72 }}>
                      ID: {record.id}
                      {record.updated_at > 0 ? ' · Updated ' + formatMemoryTimestamp(record.updated_at) : ''}
                      {record.tags.length > 0 ? ' · Tags: ' + record.tags.join(', ') : ''}
                    </p>
                  </div>

                  <div style={{ display: 'flex', gap: 6, flexShrink: 0, flexWrap: 'wrap' }}>
                    <button type="button" disabled={isBusy} onClick={() => void onToggleWhy(record)}>
                      {isWhyOpen ? 'Hide why' : 'Why?'}
                    </button>
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => (isEditing ? setEditingId(null) : startEdit(record))}
                    >
                      {isEditing ? 'Cancel' : 'Edit'}
                    </button>
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => {
                        setEditingId(null);
                        setConfirmForgetId(isConfirmingForget ? null : record.id);
                      }}
                    >
                      Forget
                    </button>
                  </div>
                </div>

                {isWhyOpen && (
                  <div
                    style={{
                      padding: '8px 10px',
                      borderRadius: 6,
                      background: 'rgba(128, 128, 128, 0.08)',
                      fontSize: 13,
                    }}
                  >
                    {whyLoadingId === record.id && !explanation ? (
                      <span>Loading provenance…</span>
                    ) : explanation ? (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                        <div>
                          <strong>Why remembered:</strong> {explanation.reason || 'No explicit reason recorded.'}
                        </div>
                        <div>
                          <strong>Origin store:</strong> {explanation.origin_store}
                          {' · '}
                          <strong>Recalls:</strong> {explanation.recall_count}
                          {explanation.source_session_id ? ' · Session: ' + explanation.source_session_id : ''}
                          {explanation.source_turn_id ? ' · Turn: ' + explanation.source_turn_id : ''}
                        </div>
                        {explanation.parent_ids.length > 0 && (
                          <div>
                            <strong>Parent IDs:</strong> {explanation.parent_ids.join(', ')}
                          </div>
                        )}
                        {explanation.source_excerpt && (
                          <div>
                            <strong>Source excerpt:</strong>{' '}
                            <span style={{ fontStyle: 'italic' }}>“{explanation.source_excerpt}”</span>
                          </div>
                        )}
                      </div>
                    ) : (
                      <span>No provenance available.</span>
                    )}
                  </div>
                )}

                {isEditing && (
                  <form
                    onSubmit={(e) => void onSaveEdit(e, record)}
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 8,
                      padding: '8px 10px',
                      borderRadius: 6,
                      background: 'rgba(128, 128, 128, 0.08)',
                    }}
                  >
                    <textarea
                      aria-label="Edit memory text"
                      rows={3}
                      value={draft.text}
                      onChange={(e) => setDraft((d) => ({ ...d, text: e.target.value }))}
                    />
                    <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                      <select
                        aria-label="Edit memory scope"
                        value={draft.scope}
                        onChange={(e) =>
                          setDraft((d) => ({ ...d, scope: e.target.value as MemoryRecordScope }))
                        }
                      >
                        {MEMORY_SCOPE_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                      {draft.scope === 'project' && (
                        <input
                          type="text"
                          aria-label="Edit memory project ID"
                          placeholder="Project ID"
                          value={draft.project_id}
                          onChange={(e) => setDraft((d) => ({ ...d, project_id: e.target.value }))}
                        />
                      )}
                      <input
                        type="text"
                        aria-label="Edit memory reason"
                        placeholder="Reason (optional)"
                        value={draft.reason}
                        onChange={(e) => setDraft((d) => ({ ...d, reason: e.target.value }))}
                        style={{ flex: '1 1 200px' }}
                      />
                      <button type="submit" disabled={isBusy}>
                        Save changes
                      </button>
                    </div>
                  </form>
                )}

                {isConfirmingForget && (
                  <div
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      gap: 8,
                      flexWrap: 'wrap',
                      padding: '8px 10px',
                      borderRadius: 6,
                      background: 'rgba(220, 60, 60, 0.1)',
                    }}
                  >
                    <div>
                      <strong>Forget this memory?</strong> This permanently removes {record.id}.
                      {record.kind === 'learning' && (
                        <label style={{ marginLeft: 10, fontSize: 12 }}>
                          <input
                            type="checkbox"
                            checked={forgetCascade}
                            onChange={(e) => setForgetCascade(e.target.checked)}
                          />{' '}
                          Cascade derived entries
                        </label>
                      )}
                    </div>
                    <div style={{ display: 'flex', gap: 6 }}>
                      <button type="button" disabled={isBusy} onClick={() => setConfirmForgetId(null)}>
                        Cancel
                      </button>
                      <button type="button" disabled={isBusy} onClick={() => void onConfirmForget(record)}>
                        Confirm forget
                      </button>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </section>
    </>
  );
}
