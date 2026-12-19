import { useCallback, useEffect, useState, type FormEvent } from 'react';
import type {
  WorktreeGcResult,
  WorktreeLease,
  WorktreeLeaseState,
  WorktreeListResult,
  WorktreeMergeResponse,
  WorktreeMergeStrategy,
  WorktreeReleaseResponse,
} from '../gateway/types';
import type { TabProps } from './shared';

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message.trim()) return err.message.trim();
  return fallback;
}

function formatEpoch(sec: number | null | undefined): string {
  if (typeof sec !== 'number' || !Number.isFinite(sec) || sec <= 0) return '—';
  try {
    return new Date(sec * 1000).toLocaleString();
  } catch {
    return String(sec);
  }
}

function shortSha(sha: string): string {
  return sha ? sha.slice(0, 10) : '—';
}

export default function Page({ gateway }: TabProps) {
  const [list, setList] = useState<WorktreeListResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const [stateFilter, setStateFilter] = useState<'' | WorktreeLeaseState>('');
  const [repoFilter, setRepoFilter] = useState('');
  const [limitFilter, setLimitFilter] = useState('50');

  const [gcIdleDays, setGcIdleDays] = useState('7');
  const [gcKeepMax, setGcKeepMax] = useState('100');
  const [lastGc, setLastGc] = useState<WorktreeGcResult | null>(null);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedLease, setSelectedLease] = useState<WorktreeLease | null>(null);
  const [selectedDiff, setSelectedDiff] = useState<string | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);

  const [snapshotMessage, setSnapshotMessage] = useState('');
  const [restoreOwner, setRestoreOwner] = useState('');
  const [mergeStrategy, setMergeStrategy] = useState<WorktreeMergeStrategy>('cherry-pick');
  const [mergeTargetRef, setMergeTargetRef] = useState('');
  const [lastMerge, setLastMerge] = useState<WorktreeMergeResponse | null>(null);
  const [releaseDiscard, setReleaseDiscard] = useState(false);
  const [releaseDeleteBranch, setReleaseDeleteBranch] = useState(false);
  const [lastRelease, setLastRelease] = useState<WorktreeReleaseResponse | null>(null);

  const available = Boolean(
    gateway.listWorktrees
      && gateway.getWorktree
      && gateway.snapshotWorktree
      && gateway.restoreWorktree
      && gateway.mergeBackWorktree
      && gateway.releaseWorktree
      && gateway.gcWorktrees,
  );

  const refresh = useCallback(async () => {
    if (!gateway.listWorktrees) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError('');
    try {
      const parsedLimit = Math.max(1, Math.min(200, Number(limitFilter) || 50));
      const data = await gateway.listWorktrees({
        state: stateFilter || undefined,
        repo: repoFilter.trim() || undefined,
        limit: parsedLimit,
      });
      setList(data);
      if (selectedId) {
        const updated = data.leases.find((l) => l.lease_id === selectedId) ?? null;
        if (updated) setSelectedLease(updated);
      }
    } catch (err) {
      setError(errorMessage(err, 'Failed to load worktree pool leases.'));
    } finally {
      setLoading(false);
    }
  }, [gateway, stateFilter, repoFilter, limitFilter, selectedId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function onInspect(lease: WorktreeLease) {
    if (selectedId === lease.lease_id) {
      setSelectedId(null);
      setSelectedLease(null);
      setSelectedDiff(null);
      setLastMerge(null);
      setLastRelease(null);
      return;
    }
    setSelectedId(lease.lease_id);
    setSelectedLease(lease);
    setSelectedDiff(null);
    setLastMerge(null);
    setLastRelease(null);
    setSnapshotMessage('');
    setRestoreOwner(lease.owner_run || '');
    setMergeTargetRef('');
    setReleaseDiscard(false);
    setReleaseDeleteBranch(false);
  }

  async function onLoadDiff(leaseId: string) {
    if (!gateway.getWorktree) return;
    setDiffLoading(true);
    setError('');
    try {
      const detail = await gateway.getWorktree(leaseId, { include_diff: true, max_chars: 16000 });
      setSelectedLease(detail.lease);
      setSelectedDiff(detail.diff ?? '');
    } catch (err) {
      setError(errorMessage(err, 'Failed to load working-tree diff.'));
    } finally {
      setDiffLoading(false);
    }
  }

  async function onSnapshot(event: FormEvent) {
    event.preventDefault();
    if (!gateway.snapshotWorktree || !selectedId) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.snapshotWorktree(selectedId, snapshotMessage.trim() || undefined);
      if (res.lease) setSelectedLease(res.lease);
      setSnapshotMessage('');
      setNotice('Created snapshot ' + (res.snapshot_ref || '(unnamed)') + ' for ' + res.lease_id + '.');
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to snapshot worktree lease.'));
    } finally {
      setBusy(false);
    }
  }

  async function onRestore(event: FormEvent) {
    event.preventDefault();
    if (!gateway.restoreWorktree || !selectedId) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.restoreWorktree(selectedId, restoreOwner.trim() || undefined);
      setSelectedLease(res.lease);
      setNotice('Restored worktree lease ' + res.lease.lease_id + ' (' + res.lease.state + ').');
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to restore worktree lease.'));
    } finally {
      setBusy(false);
    }
  }

  async function onMergeBack(event: FormEvent) {
    event.preventDefault();
    if (!gateway.mergeBackWorktree || !selectedId) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.mergeBackWorktree(selectedId, {
        strategy: mergeStrategy,
        target_ref: mergeTargetRef.trim() || undefined,
      });
      setLastMerge(res);
      if (res.lease) setSelectedLease(res.lease);
      if (res.ok) {
        setNotice(
          'Merged ' + selectedId + ' via ' + res.result.strategy
            + ' (' + res.result.applied_commits.length + ' commit(s)).',
        );
      } else {
        setNotice(
          'Merge-back reported conflicts (' + res.result.conflicts.length + ' file(s)) via '
            + res.result.strategy + '.',
        );
      }
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to merge back worktree lease.'));
    } finally {
      setBusy(false);
    }
  }

  async function onRelease(event: FormEvent) {
    event.preventDefault();
    if (!gateway.releaseWorktree || !selectedId) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.releaseWorktree(selectedId, {
        discard: releaseDiscard,
        delete_branch: releaseDeleteBranch,
      });
      setLastRelease(res);
      if (res.lease) setSelectedLease(res.lease);
      setNotice(
        'Released ' + res.outcome.lease_id
          + (res.outcome.preserved ? ' (changes preserved in snapshot)' : res.outcome.removed ? ' (worktree removed)' : '')
          + '.',
      );
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to release worktree lease.'));
    } finally {
      setBusy(false);
    }
  }

  async function onGcSubmit(event: FormEvent) {
    event.preventDefault();
    if (!gateway.gcWorktrees) return;
    const idleVal = Number(gcIdleDays);
    const keepVal = Number(gcKeepMax);
    if (!Number.isFinite(idleVal) || idleVal < 0 || !Number.isFinite(keepVal) || keepVal < 0) {
      setError('GC idle_days and keep_max must be non-negative numbers.');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.gcWorktrees({
        idle_days: idleVal,
        keep_max: Math.floor(keepVal),
      });
      setLastGc(res);
      setNotice('Worktree GC removed ' + res.removed_count + ' lease(s).');
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to run worktree garbage collection.'));
    } finally {
      setBusy(false);
    }
  }

  if (!available) {
    return (
      <section>
        <h2>Worktree pool</h2>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Unavailable on this Gateway</strong>
              <p>Connect to a local Jaeger Gateway supporting /v1/system/worktrees.</p>
            </div>
          </div>
        </div>
      </section>
    );
  }

  const counts = list?.counts;
  const leases = list?.leases ?? [];

  return (
    <>
      <section>
        <h2>Worktree pool</h2>
        <p>
          Owner-local inspection and lifecycle controls for unified SQLite-tracked git worktree leases:
          diffs, crash-safe snapshots, restore, merge-back, lock-aware release, and garbage collection.
        </p>
        {error && <div className="ns-card"><div className="ns-line" role="alert">{error}</div></div>}
        {notice && <div className="ns-card"><div className="ns-line" role="status">{notice}</div></div>}
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>
                Leases: {list ? list.total + ' total' : loading ? 'Loading…' : '0 total'}
              </strong>
              <p>
                Active: {counts?.active ?? 0} · Idle: {counts?.idle ?? 0} · Snapshotted: {counts?.snapshotted ?? 0} · Released: {counts?.released ?? 0}
              </p>
              {list?.base_dir && (
                <p>Base dir: {list.base_dir} · Registry: {list.db_path || '—'}</p>
              )}
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button type="button" disabled={loading || busy} onClick={() => void refresh()}>
                Refresh
              </button>
            </div>
          </div>

          <form className="ns-line" onSubmit={(e) => void onGcSubmit(e)} style={{ flexWrap: 'wrap', gap: 8 }}>
            <div style={{ flex: 1, minWidth: 200 }}>
              <strong>Garbage collect leases</strong>
              <p>Prune idle or excess worktree leases older than idle_days while keeping up to keep_max.</p>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <input
                type="number"
                aria-label="GC idle days"
                min={0}
                step={0.5}
                value={gcIdleDays}
                disabled={busy}
                onChange={(e) => setGcIdleDays(e.target.value)}
                style={{ width: 80 }}
              />
              <input
                type="number"
                aria-label="GC keep max"
                min={0}
                step={1}
                value={gcKeepMax}
                disabled={busy}
                onChange={(e) => setGcKeepMax(e.target.value)}
                style={{ width: 84 }}
              />
              <button type="submit" disabled={busy}>
                {busy ? 'Working…' : 'Run GC'}
              </button>
            </div>
          </form>

          {lastGc && (
            <div className="ns-line">
              <div>
                <strong>Last GC removed {lastGc.removed_count} lease(s)</strong>
                <p>{lastGc.removed_ids.length > 0 ? lastGc.removed_ids.join(', ') : 'No leases matched GC criteria.'}</p>
              </div>
            </div>
          )}
        </div>
      </section>

      <section>
        <h2>Leases</h2>
        <div className="ns-card">
          <form
            className="ns-line"
            onSubmit={(e) => {
              e.preventDefault();
              void refresh();
            }}
            style={{ flexWrap: 'wrap', gap: 8 }}
          >
            <select
              aria-label="Filter by lease state"
              value={stateFilter}
              disabled={loading || busy}
              onChange={(e) => setStateFilter(e.target.value as '' | WorktreeLeaseState)}
            >
              <option value="">All states</option>
              <option value="active">active</option>
              <option value="idle">idle</option>
              <option value="snapshotted">snapshotted</option>
              <option value="released">released</option>
            </select>
            <input
              type="text"
              aria-label="Filter by repo path"
              placeholder="Repo path (optional)"
              value={repoFilter}
              disabled={loading || busy}
              onChange={(e) => setRepoFilter(e.target.value)}
              style={{ flex: 1, minWidth: 160 }}
            />
            <input
              type="number"
              aria-label="Lease limit"
              min={1}
              max={200}
              value={limitFilter}
              disabled={loading || busy}
              onChange={(e) => setLimitFilter(e.target.value)}
              style={{ width: 72 }}
            />
            <button type="submit" disabled={loading || busy}>
              Apply
            </button>
          </form>

          {leases.length === 0 ? (
            <div className="ns-line">
              <div>
                <strong>{loading ? 'Loading leases…' : 'No worktree leases found'}</strong>
                <p>Leases appear here when agents or tools allocate isolated git worktrees.</p>
              </div>
            </div>
          ) : (
            leases.map((lease) => {
              const isSelected = selectedId === lease.lease_id;
              return (
                <div className="ns-line" key={lease.lease_id} style={{ flexWrap: 'wrap', gap: 8 }}>
                  <div style={{ flex: 1, minWidth: 220 }}>
                    <strong>
                      {lease.lease_id} · {lease.state} · {lease.branch || '(detached)'}
                    </strong>
                    <p>
                      Owner: {lease.owner_run || '—'} · Base: {shortSha(lease.base_sha)}
                      {lease.snapshot_ref ? ' · Snapshot: ' + lease.snapshot_ref : ''}
                    </p>
                    <p>
                      Repo: {lease.repo || '—'} · Path: {lease.path || '—'}
                    </p>
                    <p>
                      Created: {formatEpoch(lease.created_at)} · Heartbeat: {formatEpoch(lease.heartbeat_at)}
                    </p>
                  </div>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <button type="button" disabled={busy} onClick={() => void onInspect(lease)}>
                      {isSelected ? 'Hide' : 'Inspect'}
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </section>

      {selectedLease && (
        <section>
          <h2>Lease controls · {selectedLease.lease_id}</h2>
          <div className="ns-card">
            <div className="ns-line">
              <div>
                <strong>Working-tree diff</strong>
                <p>Inspect uncommitted changes in {selectedLease.path || selectedLease.lease_id} (up to 16 KB).</p>
              </div>
              <button
                type="button"
                disabled={diffLoading || busy}
                onClick={() => void onLoadDiff(selectedLease.lease_id)}
              >
                {diffLoading ? 'Loading…' : selectedDiff === null ? 'Load diff' : 'Reload diff'}
              </button>
            </div>
            {selectedDiff !== null && (
              <div className="ns-line">
                <pre
                  style={{
                    width: '100%',
                    maxHeight: 260,
                    overflow: 'auto',
                    margin: 0,
                    fontSize: 12,
                    whiteSpace: 'pre-wrap',
                    wordBreak: 'break-word',
                  }}
                >
                  {selectedDiff || '(clean working tree — no diff)'}
                </pre>
              </div>
            )}

            <form className="ns-line" onSubmit={(e) => void onSnapshot(e)} style={{ flexWrap: 'wrap', gap: 8 }}>
              <div style={{ flex: 1, minWidth: 180 }}>
                <strong>Snapshot</strong>
                <p>Create a synthetic recovery commit under refs/jaeger/worktrees/{selectedLease.lease_id}.</p>
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                <input
                  type="text"
                  aria-label="Snapshot message"
                  placeholder="Optional message"
                  value={snapshotMessage}
                  disabled={busy}
                  onChange={(e) => setSnapshotMessage(e.target.value)}
                  style={{ minWidth: 160 }}
                />
                <button type="submit" disabled={busy}>
                  Snapshot
                </button>
              </div>
            </form>

            <form className="ns-line" onSubmit={(e) => void onRestore(e)} style={{ flexWrap: 'wrap', gap: 8 }}>
              <div style={{ flex: 1, minWidth: 180 }}>
                <strong>Restore</strong>
                <p>Re-materialize this lease from its saved snapshot ref.</p>
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                <input
                  type="text"
                  aria-label="Restore owner run"
                  placeholder="Owner run (optional)"
                  value={restoreOwner}
                  disabled={busy}
                  onChange={(e) => setRestoreOwner(e.target.value)}
                  style={{ minWidth: 160 }}
                />
                <button type="submit" disabled={busy}>
                  Restore
                </button>
              </div>
            </form>

            <form className="ns-line" onSubmit={(e) => void onMergeBack(e)} style={{ flexWrap: 'wrap', gap: 8 }}>
              <div style={{ flex: 1, minWidth: 180 }}>
                <strong>Merge back</strong>
                <p>Apply worktree commits to target_ref; conflicts return a structured 409 conflict report.</p>
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                <select
                  aria-label="Merge strategy"
                  value={mergeStrategy}
                  disabled={busy}
                  onChange={(e) => setMergeStrategy(e.target.value as WorktreeMergeStrategy)}
                >
                  <option value="cherry-pick">cherry-pick</option>
                  <option value="apply-patch">apply-patch</option>
                  <option value="rebase">rebase</option>
                </select>
                <input
                  type="text"
                  aria-label="Merge target ref"
                  placeholder="Target ref (optional)"
                  value={mergeTargetRef}
                  disabled={busy}
                  onChange={(e) => setMergeTargetRef(e.target.value)}
                  style={{ minWidth: 140 }}
                />
                <button type="submit" disabled={busy}>
                  Merge back
                </button>
              </div>
            </form>

            {lastMerge && (
              <div className="ns-line">
                <div style={{ width: '100%' }}>
                  <strong>
                    Merge result ({lastMerge.result.strategy}): {lastMerge.ok ? 'Succeeded' : 'Conflicts / failed'}
                  </strong>
                  <p>
                    Applied commits: {lastMerge.result.applied_commits.length > 0 ? lastMerge.result.applied_commits.join(', ') : 'none'}
                    {lastMerge.result.conflicts.length > 0
                      ? ' · Conflicts: ' + lastMerge.result.conflicts.join(', ')
                      : ''}
                    {lastMerge.result.error ? ' · Error: ' + lastMerge.result.error : ''}
                  </p>
                  {lastMerge.result.patch_preview && (
                    <pre style={{ maxHeight: 160, overflow: 'auto', margin: '6px 0 0', fontSize: 12 }}>
                      {lastMerge.result.patch_preview}
                    </pre>
                  )}
                </div>
              </div>
            )}

            <form className="ns-line" onSubmit={(e) => void onRelease(e)} style={{ flexWrap: 'wrap', gap: 8 }}>
              <div style={{ flex: 1, minWidth: 180 }}>
                <strong>Release lease</strong>
                <p>Clean up the worktree directory (preserves dirty changes as a snapshot unless discard is checked).</p>
              </div>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                  <input
                    type="checkbox"
                    checked={releaseDiscard}
                    disabled={busy}
                    onChange={(e) => setReleaseDiscard(e.target.checked)}
                  />
                  Discard dirty
                </label>
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                  <input
                    type="checkbox"
                    checked={releaseDeleteBranch}
                    disabled={busy}
                    onChange={(e) => setReleaseDeleteBranch(e.target.checked)}
                  />
                  Delete branch
                </label>
                <button type="submit" disabled={busy}>
                  Release
                </button>
              </div>
            </form>

            {lastRelease && (
              <div className="ns-line">
                <div>
                  <strong>
                    Release outcome: {lastRelease.outcome.removed ? 'Removed' : 'Retained'}
                    {lastRelease.outcome.preserved ? ' · Preserved' : ''}
                    {lastRelease.outcome.branch_deleted ? ' · Branch deleted' : ''}
                  </strong>
                  <p>
                    {lastRelease.outcome.reason || 'Released.'}
                    {lastRelease.outcome.snapshot_ref ? ' · Snapshot: ' + lastRelease.outcome.snapshot_ref : ''}
                  </p>
                </div>
              </div>
            )}
          </div>
        </section>
      )}
    </>
  );
}
