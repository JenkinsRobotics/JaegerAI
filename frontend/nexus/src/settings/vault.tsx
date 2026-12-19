import { useCallback, useEffect, useMemo, useState } from 'react';
import type {
  VaultAuditEvent,
  VaultEntryKind,
  VaultEntryRecord,
  VaultRequestRecord,
  VaultRequestStatus,
  VaultSummary,
} from '../gateway';
import type { TabProps } from './shared';

const ENTRY_KINDS: { value: VaultEntryKind; label: string; defaultField: string }[] = [
  { value: 'login', label: 'Login', defaultField: 'password' },
  { value: 'api_key', label: 'API key', defaultField: 'api_key' },
  { value: 'token', label: 'Token', defaultField: 'token' },
  { value: 'note', label: 'Secure note', defaultField: 'secret' },
  { value: 'custom', label: 'Custom', defaultField: 'secret' },
];

type SecretPair = { name: string; value: string };

type EditDraft = {
  label: string;
  kind: VaultEntryKind;
  site_domain: string;
  username: string;
  tags: string;
  notes: string;
  rotateField: string;
  rotateValue: string;
};

type FulfillDraft = {
  secrets: Record<string, string>;
  username: string;
  tags: string;
  notes: string;
};

function defaultFieldForKind(kind: VaultEntryKind): string {
  return ENTRY_KINDS.find((k) => k.value === kind)?.defaultField ?? 'password';
}

function formatTs(ts: number | null): string {
  if (!ts) return '—';
  try {
    return new Date(ts * 1000).toLocaleString();
  } catch {
    return '—';
  }
}

function parseTags(raw: string): string[] {
  return raw
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
}

export default function Vault({ gateway }: TabProps) {
  const [summary, setSummary] = useState<VaultSummary | null>(null);
  const [entries, setEntries] = useState<VaultEntryRecord[]>([]);
  const [requests, setRequests] = useState<VaultRequestRecord[]>([]);
  const [audit, setAudit] = useState<VaultAuditEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const [entryQuery, setEntryQuery] = useState('');
  const [entryKindFilter, setEntryKindFilter] = useState<VaultEntryKind | ''>('');
  const [requestStatusFilter, setRequestStatusFilter] = useState<VaultRequestStatus | ''>('pending');

  const [newLabel, setNewLabel] = useState('');
  const [newKind, setNewKind] = useState<VaultEntryKind>('login');
  const [newDomain, setNewDomain] = useState('');
  const [newUsername, setNewUsername] = useState('');
  const [newTags, setNewTags] = useState('');
  const [newNotes, setNewNotes] = useState('');
  const [newSecrets, setNewSecrets] = useState<SecretPair[]>([{ name: 'password', value: '' }]);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState<EditDraft | null>(null);

  const [fulfillingId, setFulfillingId] = useState<string | null>(null);
  const [fulfillDraft, setFulfillDraft] = useState<FulfillDraft | null>(null);
  const [denyNotes, setDenyNotes] = useState<Record<string, string>>({});

  const available = Boolean(gateway.listVaultEntries && gateway.listVaultRequests && gateway.listVaultAudit);

  const load = useCallback(async () => {
    if (!gateway.listVaultEntries || !gateway.listVaultRequests || !gateway.listVaultAudit) {
      setError('Credential vault API is unavailable on this gateway connection.');
      setLoading(false);
      return;
    }
    setLoading(true);
    setError('');
    try {
      const [entriesRes, requestsRes, auditRes] = await Promise.all([
        gateway.listVaultEntries({
          kind: entryKindFilter || undefined,
          q: entryQuery.trim() || undefined,
        }),
        gateway.listVaultRequests({
          status: requestStatusFilter || undefined,
          limit: 50,
        }),
        gateway.listVaultAudit({ limit: 30 }),
      ]);
      setEntries(entriesRes.entries);
      setSummary(entriesRes.summary);
      setRequests(requestsRes.requests);
      setAudit(auditRes);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load credential vault.');
    } finally {
      setLoading(false);
    }
  }, [gateway, entryKindFilter, entryQuery, requestStatusFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  const pendingCount = useMemo(
    () => summary?.pending_requests ?? requests.filter((r) => r.status === 'pending').length,
    [summary, requests],
  );

  function handleKindChange(nextKind: VaultEntryKind) {
    setNewKind(nextKind);
    setNewSecrets((prev) => {
      if (prev.length === 1 && !prev[0].value) {
        return [{ name: defaultFieldForKind(nextKind), value: '' }];
      }
      return prev;
    });
  }

  async function handleCreateEntry(event: React.FormEvent) {
    event.preventDefault();
    if (!gateway.createVaultEntry) return;
    const secretsMap: Record<string, string> = {};
    for (const pair of newSecrets) {
      const k = pair.name.trim();
      if (k && pair.value.length > 0) secretsMap[k] = pair.value;
    }
    if (!newLabel.trim()) {
      setError('Label is required.');
      return;
    }
    if (Object.keys(secretsMap).length === 0) {
      setError('Enter at least one non-empty secret value.');
      return;
    }
    setBusy('create');
    setError('');
    setNotice('');
    try {
      const created = await gateway.createVaultEntry({
        label: newLabel.trim(),
        kind: newKind,
        site_domain: newDomain.trim(),
        username: newUsername.trim(),
        tags: parseTags(newTags),
        notes: newNotes.trim(),
        secrets: secretsMap,
      });
      setNewLabel('');
      setNewDomain('');
      setNewUsername('');
      setNewTags('');
      setNewNotes('');
      setNewSecrets([{ name: defaultFieldForKind(newKind), value: '' }]);
      setNotice('Saved "' + created.label + '" to local vault (' + created.backend + ').');
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to save vault entry.');
    } finally {
      setBusy(null);
    }
  }

  function startEdit(entry: VaultEntryRecord) {
    setEditingId(entry.entry_id);
    setEditDraft({
      label: entry.label,
      kind: entry.kind,
      site_domain: entry.site_domain,
      username: entry.username,
      tags: entry.tags.join(', '),
      notes: entry.notes,
      rotateField: entry.field_names[0] || defaultFieldForKind(entry.kind),
      rotateValue: '',
    });
  }

  async function handleSaveEdit(entryId: string) {
    if (!gateway.updateVaultEntry || !editDraft) return;
    setBusy('edit:' + entryId);
    setError('');
    setNotice('');
    try {
      const patch: {
        label?: string;
        kind?: VaultEntryKind;
        site_domain?: string;
        username?: string;
        tags?: string[];
        notes?: string;
        secrets?: Record<string, string>;
      } = {
        label: editDraft.label.trim(),
        kind: editDraft.kind,
        site_domain: editDraft.site_domain.trim(),
        username: editDraft.username.trim(),
        tags: parseTags(editDraft.tags),
        notes: editDraft.notes.trim(),
      };
      if (editDraft.rotateField.trim() && editDraft.rotateValue.length > 0) {
        patch.secrets = { [editDraft.rotateField.trim()]: editDraft.rotateValue };
      }
      const updated = await gateway.updateVaultEntry(entryId, patch);
      setEditingId(null);
      setEditDraft(null);
      setNotice(
        patch.secrets
          ? 'Updated "' + updated.label + '" and rotated secret.'
          : 'Updated metadata for "' + updated.label + '".',
      );
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to update vault entry.');
    } finally {
      setBusy(null);
    }
  }

  async function handleDeleteEntry(entry: VaultEntryRecord) {
    if (!gateway.deleteVaultEntry) return;
    setBusy('del:' + entry.entry_id);
    setError('');
    setNotice('');
    try {
      await gateway.deleteVaultEntry(entry.entry_id);
      if (editingId === entry.entry_id) {
        setEditingId(null);
        setEditDraft(null);
      }
      setNotice('Deleted "' + entry.label + '" from local vault.');
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to delete vault entry.');
    } finally {
      setBusy(null);
    }
  }

  function startFulfill(req: VaultRequestRecord) {
    const secrets: Record<string, string> = {};
    for (const f of req.fields) secrets[f] = '';
    setFulfillingId(req.request_id);
    setFulfillDraft({
      secrets,
      username: '',
      tags: '',
      notes: '',
    });
  }

  async function handleFulfillRequest(req: VaultRequestRecord) {
    if (!gateway.fulfillVaultRequest || !fulfillDraft) return;
    const secrets: Record<string, string> = {};
    for (const f of req.fields) {
      const val = fulfillDraft.secrets[f] ?? '';
      if (val.length > 0) secrets[f] = val;
    }
    if (Object.keys(secrets).length === 0) {
      setError('Enter the requested secret value(s) before fulfilling.');
      return;
    }
    setBusy('fulfill:' + req.request_id);
    setError('');
    setNotice('');
    try {
      const result = await gateway.fulfillVaultRequest(req.request_id, {
        secrets,
        username: fulfillDraft.username.trim(),
        tags: parseTags(fulfillDraft.tags),
        notes: fulfillDraft.notes.trim(),
      });
      setFulfillingId(null);
      setFulfillDraft(null);
      setNotice('Fulfilled request "' + result.request.label + '" and stored entry "' + result.entry.label + '".');
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to fulfill secret request.');
    } finally {
      setBusy(null);
    }
  }

  async function handleDenyRequest(req: VaultRequestRecord) {
    if (!gateway.denyVaultRequest) return;
    setBusy('deny:' + req.request_id);
    setError('');
    setNotice('');
    try {
      const denied = await gateway.denyVaultRequest(req.request_id, (denyNotes[req.request_id] || '').trim());
      setDenyNotes((prev) => {
        const next = { ...prev };
        delete next[req.request_id];
        return next;
      });
      if (fulfillingId === req.request_id) {
        setFulfillingId(null);
        setFulfillDraft(null);
      }
      setNotice('Denied secret request "' + denied.label + '".');
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to deny secret request.');
    } finally {
      setBusy(null);
    }
  }

  return (
    <>
      <section>
        <h2>Local credential vault</h2>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Owner-local encrypted storage</strong>
              <p>
                Secrets are stored directly in your local backend ({summary?.backend ?? 'loading…'}) and are never
                returned over HTTP or published on gateway events.
              </p>
              {summary && (
                <p>
                  <small>
                    {summary.total_entries} {summary.total_entries === 1 ? 'entry' : 'entries'} stored ·{' '}
                    {pendingCount} pending secret {pendingCount === 1 ? 'request' : 'requests'}
                  </small>
                </p>
              )}
            </div>
            <button type="button" disabled={loading || busy !== null} onClick={() => void load()}>
              {loading ? 'Refreshing…' : 'Refresh'}
            </button>
          </div>
        </div>
        {error && <p role="alert">{error}</p>}
        {notice && <p role="status">{notice}</p>}
      </section>

      {available && (
        <>
          <section>
            <h2>Masked secret requests</h2>
            <div className="ns-card">
              <div className="ns-line">
                <div>
                  <strong>Filter by status</strong>
                  <p>Review, fulfill with masked input, or deny requests raised by local agents.</p>
                </div>
                <select
                  aria-label="Filter secret requests by status"
                  value={requestStatusFilter}
                  onChange={(e) => setRequestStatusFilter(e.currentTarget.value as VaultRequestStatus | '')}
                >
                  <option value="pending">Pending</option>
                  <option value="">All statuses</option>
                  <option value="fulfilled">Fulfilled</option>
                  <option value="denied">Denied</option>
                  <option value="expired">Expired</option>
                </select>
              </div>
              {requests.length === 0 ? (
                <div className="ns-line">
                  <p role="status">No matching secret requests.</p>
                </div>
              ) : (
                requests.map((req) => (
                  <div className="ns-line" key={req.request_id} style={{ flexDirection: 'column', alignItems: 'stretch', gap: '8px' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '12px' }}>
                      <div>
                        <strong>{req.label}</strong>{' '}
                        <small>
                          [{req.status}] · {req.kind}
                          {req.site_domain ? ' · ' + req.site_domain : ''}
                        </small>
                        <p>
                          Requested by <code>{req.requested_by}</code>
                          {req.reason ? ' — ' + req.reason : ''}
                        </p>
                        <p>
                          <small>
                            Fields: {req.fields.join(', ')} · Expires: {formatTs(req.expires_at)}
                            {req.resolution_note ? ' · Note: ' + req.resolution_note : ''}
                          </small>
                        </p>
                      </div>
                      {req.status === 'pending' && (
                        <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
                          <button
                            type="button"
                            disabled={busy !== null}
                            onClick={() => (fulfillingId === req.request_id ? (setFulfillingId(null), setFulfillDraft(null)) : startFulfill(req))}
                          >
                            {fulfillingId === req.request_id ? 'Cancel' : 'Fulfill'}
                          </button>
                          <button
                            type="button"
                            disabled={busy !== null}
                            onClick={() => void handleDenyRequest(req)}
                          >
                            {busy === 'deny:' + req.request_id ? 'Denying…' : 'Deny'}
                          </button>
                        </div>
                      )}
                    </div>

                    {req.status === 'pending' && fulfillingId !== req.request_id && (
                      <div>
                        <input
                          type="text"
                          aria-label={'Denial note for ' + req.label}
                          placeholder="Optional note when denying"
                          value={denyNotes[req.request_id] || ''}
                          onChange={(e) => setDenyNotes((prev) => ({ ...prev, [req.request_id]: e.currentTarget.value }))}
                        />
                      </div>
                    )}

                    {req.status === 'pending' && fulfillingId === req.request_id && fulfillDraft && (
                      <form
                        onSubmit={(e) => {
                          e.preventDefault();
                          void handleFulfillRequest(req);
                        }}
                        style={{ display: 'grid', gap: '8px', paddingTop: '6px' }}
                      >
                        {req.fields.map((field) => (
                          <label key={field} style={{ display: 'grid', gap: '4px' }}>
                            <small>Secret field: {field}</small>
                            <input
                              type="password"
                              autoComplete="new-password"
                              required
                              placeholder={'Enter ' + field}
                              value={fulfillDraft.secrets[field] ?? ''}
                              onChange={(e) => {
                                const val = e.currentTarget.value;
                                setFulfillDraft((prev) =>
                                  prev ? { ...prev, secrets: { ...prev.secrets, [field]: val } } : prev,
                                );
                              }}
                            />
                          </label>
                        ))}
                        <input
                          type="text"
                          placeholder="Username / account (optional)"
                          value={fulfillDraft.username}
                          onChange={(e) =>
                            setFulfillDraft((prev) => (prev ? { ...prev, username: e.currentTarget.value } : prev))
                          }
                        />
                        <input
                          type="text"
                          placeholder="Tags (comma-separated, optional)"
                          value={fulfillDraft.tags}
                          onChange={(e) =>
                            setFulfillDraft((prev) => (prev ? { ...prev, tags: e.currentTarget.value } : prev))
                          }
                        />
                        <input
                          type="text"
                          placeholder="Notes (optional)"
                          value={fulfillDraft.notes}
                          onChange={(e) =>
                            setFulfillDraft((prev) => (prev ? { ...prev, notes: e.currentTarget.value } : prev))
                          }
                        />
                        <div>
                          <button type="submit" disabled={busy !== null}>
                            {busy === 'fulfill:' + req.request_id ? 'Storing…' : 'Store secret & fulfill'}
                          </button>
                        </div>
                      </form>
                    )}
                  </div>
                ))
              )}
            </div>
          </section>

          <section>
            <h2>Add credential</h2>
            <div className="ns-card">
              <form onSubmit={(e) => void handleCreateEntry(e)} style={{ display: 'grid', gap: '8px', padding: '12px' }}>
                <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr', gap: '8px' }}>
                  <input
                    type="text"
                    required
                    aria-label="Credential label"
                    placeholder="Label (e.g. GitHub PAT, Acme Admin)"
                    value={newLabel}
                    onChange={(e) => setNewLabel(e.currentTarget.value)}
                  />
                  <select
                    aria-label="Credential kind"
                    value={newKind}
                    onChange={(e) => handleKindChange(e.currentTarget.value as VaultEntryKind)}
                  >
                    {ENTRY_KINDS.map((k) => (
                      <option key={k.value} value={k.value}>
                        {k.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px' }}>
                  <input
                    type="text"
                    aria-label="Site domain"
                    placeholder="Site domain (e.g. github.com)"
                    value={newDomain}
                    onChange={(e) => setNewDomain(e.currentTarget.value)}
                  />
                  <input
                    type="text"
                    aria-label="Username"
                    placeholder="Username or email (optional)"
                    value={newUsername}
                    onChange={(e) => setNewUsername(e.currentTarget.value)}
                  />
                </div>
                {newSecrets.map((pair, idx) => (
                  <div key={idx} style={{ display: 'grid', gridTemplateColumns: '1fr 2fr auto', gap: '8px' }}>
                    <input
                      type="text"
                      aria-label={'Secret field name ' + String(idx + 1)}
                      placeholder="Field name (e.g. password)"
                      value={pair.name}
                      onChange={(e) => {
                        const val = e.currentTarget.value;
                        setNewSecrets((prev) => prev.map((p, i) => (i === idx ? { ...p, name: val } : p)));
                      }}
                    />
                    <input
                      type="password"
                      autoComplete="new-password"
                      aria-label={'Secret field value ' + String(idx + 1)}
                      placeholder="Secret value (stored locally, never shown again)"
                      value={pair.value}
                      onChange={(e) => {
                        const val = e.currentTarget.value;
                        setNewSecrets((prev) => prev.map((p, i) => (i === idx ? { ...p, value: val } : p)));
                      }}
                    />
                    {newSecrets.length > 1 && (
                      <button
                        type="button"
                        onClick={() => setNewSecrets((prev) => prev.filter((_, i) => i !== idx))}
                      >
                        Remove
                      </button>
                    )}
                  </div>
                ))}
                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px' }}>
                  <input
                    type="text"
                    aria-label="Tags"
                    placeholder="Tags (comma-separated)"
                    value={newTags}
                    onChange={(e) => setNewTags(e.currentTarget.value)}
                  />
                  <input
                    type="text"
                    aria-label="Notes"
                    placeholder="Non-secret notes (optional)"
                    value={newNotes}
                    onChange={(e) => setNewNotes(e.currentTarget.value)}
                  />
                </div>
                <div style={{ display: 'flex', gap: '8px' }}>
                  <button
                    type="button"
                    onClick={() => setNewSecrets((prev) => [...prev, { name: '', value: '' }])}
                  >
                    + Add secret field
                  </button>
                  <button type="submit" disabled={busy !== null}>
                    {busy === 'create' ? 'Saving…' : 'Save to vault'}
                  </button>
                </div>
              </form>
            </div>
          </section>

          <section>
            <h2>Stored credentials</h2>
            <div className="ns-card">
              <div className="ns-line" style={{ gap: '8px' }}>
                <input
                  type="search"
                  aria-label="Search vault entries"
                  placeholder="Search by label, domain, username, or notes"
                  value={entryQuery}
                  onChange={(e) => setEntryQuery(e.currentTarget.value)}
                  style={{ flex: 1 }}
                />
                <select
                  aria-label="Filter entries by kind"
                  value={entryKindFilter}
                  onChange={(e) => setEntryKindFilter(e.currentTarget.value as VaultEntryKind | '')}
                >
                  <option value="">All kinds</option>
                  {ENTRY_KINDS.map((k) => (
                    <option key={k.value} value={k.value}>
                      {k.label}
                    </option>
                  ))}
                </select>
              </div>
              {entries.length === 0 ? (
                <div className="ns-line">
                  <p role="status">No vault entries stored.</p>
                </div>
              ) : (
                entries.map((entry) => (
                  <div className="ns-line" key={entry.entry_id} style={{ flexDirection: 'column', alignItems: 'stretch', gap: '8px' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '12px' }}>
                      <div>
                        <strong>{entry.label}</strong>{' '}
                        <small>
                          [{entry.kind}]
                          {entry.site_domain ? ' · ' + entry.site_domain : ''}
                          {entry.username ? ' · ' + entry.username : ''}
                        </small>
                        <p>
                          <small>
                            Masked fields:{' '}
                            {entry.field_names.length > 0
                              ? entry.field_names.map((f) => f + ': ' + (entry.masked_fields[f] ?? '••••••••')).join(', ')
                              : 'none'}
                          </small>
                        </p>
                        {(entry.tags.length > 0 || entry.notes) && (
                          <p>
                            <small>
                              {entry.tags.length > 0 ? 'Tags: ' + entry.tags.join(', ') : ''}
                              {entry.tags.length > 0 && entry.notes ? ' · ' : ''}
                              {entry.notes}
                            </small>
                          </p>
                        )}
                        <p>
                          <small>
                            Backend: {entry.backend} · Updated: {formatTs(entry.updated_at)}
                            {entry.last_used_at ? ' · Last used: ' + formatTs(entry.last_used_at) : ''}
                          </small>
                        </p>
                      </div>
                      <div style={{ display: 'flex', gap: '6px' }}>
                        <button
                          type="button"
                          disabled={busy !== null}
                          onClick={() => (editingId === entry.entry_id ? (setEditingId(null), setEditDraft(null)) : startEdit(entry))}
                        >
                          {editingId === entry.entry_id ? 'Close' : 'Edit'}
                        </button>
                        <button
                          type="button"
                          disabled={busy !== null}
                          onClick={() => void handleDeleteEntry(entry)}
                        >
                          {busy === 'del:' + entry.entry_id ? 'Deleting…' : 'Delete'}
                        </button>
                      </div>
                    </div>

                    {editingId === entry.entry_id && editDraft && (
                      <form
                        onSubmit={(e) => {
                          e.preventDefault();
                          void handleSaveEdit(entry.entry_id);
                        }}
                        style={{ display: 'grid', gap: '8px', paddingTop: '6px' }}
                      >
                        <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr', gap: '8px' }}>
                          <input
                            type="text"
                            required
                            value={editDraft.label}
                            onChange={(e) => setEditDraft((d) => (d ? { ...d, label: e.currentTarget.value } : d))}
                          />
                          <select
                            value={editDraft.kind}
                            onChange={(e) =>
                              setEditDraft((d) => (d ? { ...d, kind: e.currentTarget.value as VaultEntryKind } : d))
                            }
                          >
                            {ENTRY_KINDS.map((k) => (
                              <option key={k.value} value={k.value}>
                                {k.label}
                              </option>
                            ))}
                          </select>
                        </div>
                        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px' }}>
                          <input
                            type="text"
                            placeholder="Site domain"
                            value={editDraft.site_domain}
                            onChange={(e) => setEditDraft((d) => (d ? { ...d, site_domain: e.currentTarget.value } : d))}
                          />
                          <input
                            type="text"
                            placeholder="Username"
                            value={editDraft.username}
                            onChange={(e) => setEditDraft((d) => (d ? { ...d, username: e.currentTarget.value } : d))}
                          />
                        </div>
                        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '8px' }}>
                          <input
                            type="text"
                            placeholder="Tags (comma-separated)"
                            value={editDraft.tags}
                            onChange={(e) => setEditDraft((d) => (d ? { ...d, tags: e.currentTarget.value } : d))}
                          />
                          <input
                            type="text"
                            placeholder="Notes"
                            value={editDraft.notes}
                            onChange={(e) => setEditDraft((d) => (d ? { ...d, notes: e.currentTarget.value } : d))}
                          />
                        </div>
                        <div style={{ display: 'grid', gridTemplateColumns: '1fr 2fr', gap: '8px' }}>
                          <input
                            type="text"
                            placeholder="Rotate secret field name"
                            value={editDraft.rotateField}
                            onChange={(e) => setEditDraft((d) => (d ? { ...d, rotateField: e.currentTarget.value } : d))}
                          />
                          <input
                            type="password"
                            autoComplete="new-password"
                            placeholder="New secret value (leave blank to keep existing)"
                            value={editDraft.rotateValue}
                            onChange={(e) => setEditDraft((d) => (d ? { ...d, rotateValue: e.currentTarget.value } : d))}
                          />
                        </div>
                        <div>
                          <button type="submit" disabled={busy !== null}>
                            {busy === 'edit:' + entry.entry_id ? 'Saving…' : 'Save changes'}
                          </button>
                        </div>
                      </form>
                    )}
                  </div>
                ))
              )}
            </div>
          </section>

          <section>
            <h2>Vault audit log</h2>
            <div className="ns-card">
              {audit.length === 0 ? (
                <div className="ns-line">
                  <p role="status">No audit events recorded yet.</p>
                </div>
              ) : (
                audit.map((ev) => (
                  <div className="ns-line" key={ev.id}>
                    <div>
                      <strong>{ev.event_type}</strong> <small>by {ev.actor}</small>
                      <p>
                        <small>
                          {ev.entry_id ? 'entry=' + ev.entry_id + ' ' : ''}
                          {ev.request_id ? 'request=' + ev.request_id + ' ' : ''}
                          {ev.detail ? '— ' + ev.detail : ''}
                        </small>
                      </p>
                    </div>
                    <small>{formatTs(ev.created_at)}</small>
                  </div>
                ))
              )}
            </div>
          </section>
        </>
      )}
    </>
  );
}
