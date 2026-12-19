import { useCallback, useEffect, useState, type FormEvent } from 'react';
import type {
  SystemBackupListResult,
  SystemBackupManifest,
  SystemBackupPruneReport,
  SystemBackupRestoreReport,
  SystemBackupVerifyResult,
} from '../gateway/types';
import type { TabProps } from './shared';

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message.trim()) return err.message.trim();
  return fallback;
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '0 B';
  if (bytes < 1024) return bytes + ' B';
  const kb = bytes / 1024;
  if (kb < 1024) return kb.toFixed(1) + ' KB';
  const mb = kb / 1024;
  if (mb < 1024) return mb.toFixed(2) + ' MB';
  return (mb / 1024).toFixed(2) + ' GB';
}

function shortSha(sha: string): string {
  return sha ? sha.slice(0, 12) : '—';
}

export function SqliteBackupsSection({ gateway }: Pick<TabProps, 'gateway'>) {
  const [list, setList] = useState<SystemBackupListResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  // Create form state
  const [label, setLabel] = useState('');
  const [verifyOnCreate, setVerifyOnCreate] = useState(true);
  const [selectedPaths, setSelectedPaths] = useState<string[]>([]);

  // Inspection / verification / restore state
  const [inspected, setInspected] = useState<SystemBackupManifest | null>(null);
  const [lastVerify, setLastVerify] = useState<SystemBackupVerifyResult | null>(null);
  const [restoreTargetId, setRestoreTargetId] = useState<string | null>(null);
  const [createSafetyBackup, setCreateSafetyBackup] = useState(true);
  const [verifyBeforeRestore, setVerifyBeforeRestore] = useState(true);
  const [lastRestore, setLastRestore] = useState<SystemBackupRestoreReport | null>(null);

  // Prune form state
  const [keepLast, setKeepLast] = useState('10');
  const [keepLabels, setKeepLabels] = useState('pre-restore');
  const [lastPrune, setLastPrune] = useState<SystemBackupPruneReport | null>(null);

  const available = Boolean(
    gateway.listBackups
      && gateway.getBackup
      && gateway.createBackup
      && gateway.verifyBackup
      && gateway.restoreBackup
      && gateway.pruneBackups,
  );

  const refresh = useCallback(async () => {
    if (!gateway.listBackups) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError('');
    try {
      const data = await gateway.listBackups({ limit: 50 });
      setList(data);
    } catch (err) {
      setError(errorMessage(err, 'Failed to load SQLite state backups.'));
    } finally {
      setLoading(false);
    }
  }, [gateway]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  function togglePath(relPath: string) {
    setSelectedPaths((prev) =>
      prev.includes(relPath) ? prev.filter((item) => item !== relPath) : [...prev, relPath],
    );
  }

  async function onCreate(event: FormEvent) {
    event.preventDefault();
    if (!gateway.createBackup || busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.createBackup({
        label: label.trim() || undefined,
        verify: verifyOnCreate,
        include_paths: selectedPaths.length > 0 ? selectedPaths : undefined,
      });
      setLabel('');
      setInspected(res.backup);
      setNotice(
        'Created backup ' + res.backup.backup_id + ' (' + res.backup.databases.length + ' database(s), '
          + formatBytes(res.backup.total_bytes) + ').',
      );
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to create SQLite backup.'));
    } finally {
      setBusy(false);
    }
  }

  async function onInspect(backupId: string) {
    if (!gateway.getBackup || busy) return;
    setBusy(true);
    setError('');
    try {
      const res = await gateway.getBackup(backupId);
      setInspected(res.backup);
    } catch (err) {
      setError(errorMessage(err, 'Failed to inspect backup manifest.'));
    } finally {
      setBusy(false);
    }
  }

  async function onVerify(backupId: string) {
    if (!gateway.verifyBackup || busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.verifyBackup(backupId, true);
      setLastVerify(res);
      setNotice(
        res.valid
          ? 'Verified backup ' + backupId + ' (' + res.verification.checked_count + ' database(s) passed SHA-256 + integrity_check).'
          : 'Backup ' + backupId + ' failed verification (' + res.verification.errors.length + ' error(s)).',
      );
    } catch (err) {
      setError(errorMessage(err, 'Failed to verify backup.'));
    } finally {
      setBusy(false);
    }
  }

  async function onConfirmRestore(backupId: string) {
    if (!gateway.restoreBackup || busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.restoreBackup(backupId, {
        confirm: true,
        create_safety_backup: createSafetyBackup,
        verify_first: verifyBeforeRestore,
      });
      setLastRestore(res.restore);
      setRestoreTargetId(null);
      setNotice(
        'Restored ' + res.restore.restored_paths.length + ' database(s) from ' + res.restore.backup_id
          + (res.restore.safety_backup_id ? ' (safety backup: ' + res.restore.safety_backup_id + ').' : '.'),
      );
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to restore backup.'));
    } finally {
      setBusy(false);
    }
  }

  async function onPrune(event: FormEvent) {
    event.preventDefault();
    if (!gateway.pruneBackups || busy) return;
    const parsedKeep = Number(keepLast);
    if (!Number.isFinite(parsedKeep) || parsedKeep < 0) {
      setError('keep_last must be a non-negative integer.');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const pinned = keepLabels
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean);
      const res = await gateway.pruneBackups({
        keep_last: Math.floor(parsedKeep),
        keep_labels: pinned,
      });
      setLastPrune(res.prune);
      setNotice(
        'Pruned ' + res.prune.removed_ids.length + ' backup(s), freed ' + formatBytes(res.prune.freed_bytes)
          + ' (' + res.prune.kept_ids.length + ' kept).',
      );
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to prune backups.'));
    } finally {
      setBusy(false);
    }
  }

  if (!available) {
    return (
      <section>
        <h2>SQLite state backups</h2>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Unavailable on this Gateway</strong>
              <p>Connect to a local Jaeger Gateway supporting /v1/system/backups.</p>
            </div>
          </div>
        </div>
      </section>
    );
  }

  const discovered = list?.discovered_databases ?? [];
  const backups = list?.backups ?? [];

  return (
    <section>
      <h2>SQLite state backups</h2>
      <p>
        Owner-local online WAL-safe snapshots of Jaeger SQLite state databases with SHA-256 + PRAGMA integrity_check verification,
        confirmed restore with pre-restore safety backups, and retention pruning.
      </p>
      {error && <div className="ns-card"><div className="ns-line" role="alert">{error}</div></div>}
      {notice && <div className="ns-card"><div className="ns-line" role="status">{notice}</div></div>}

      <div className="ns-card">
        <div className="ns-line">
          <div>
            <strong>
              Snapshots: {list ? list.total + ' total (' + formatBytes(list.total_bytes) + ')' : loading ? 'Loading…' : '0 total'}
            </strong>
            <p>
              Discovered SQLite databases: {discovered.length}
              {list?.backup_root ? ' · Root: ' + list.backup_root : ''}
            </p>
            {list?.state_dir && <p>State dir: {list.state_dir}</p>}
          </div>
          <button type="button" disabled={loading || busy} onClick={() => void refresh()}>
            Refresh
          </button>
        </div>

        <form className="ns-line" onSubmit={(e) => void onCreate(e)} style={{ flexWrap: 'wrap', gap: 8 }}>
          <div style={{ flex: 1, minWidth: 200 }}>
            <strong>Create atomic snapshot</strong>
            <p>Uses SQLite online backup API (WAL-safe) and writes an atomic manifest.</p>
          </div>
          <input
            type="text"
            aria-label="Backup label"
            placeholder="Optional label (e.g. pre-upgrade)"
            value={label}
            disabled={busy}
            onChange={(e) => setLabel(e.currentTarget.value)}
          />
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <input
              type="checkbox"
              checked={verifyOnCreate}
              disabled={busy}
              onChange={(e) => setVerifyOnCreate(e.currentTarget.checked)}
            />
            Verify after create
          </label>
          <button type="submit" disabled={busy || discovered.length === 0}>
            {busy ? 'Working…' : 'Create backup'}
          </button>
        </form>

        {discovered.length > 0 && (
          <div className="ns-line" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 6 }}>
            <div>
              <strong>Discovered databases ({selectedPaths.length > 0 ? selectedPaths.length + ' selected' : 'all included'})</strong>
              <p>Leave all unchecked to include every discovered database, or pick a subset for the next snapshot.</p>
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10 }}>
              {discovered.map((db) => (
                <label key={db.rel_path} style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={selectedPaths.includes(db.rel_path)}
                    disabled={busy}
                    onChange={() => togglePath(db.rel_path)}
                  />
                  <span>{db.rel_path} ({formatBytes(db.size_bytes)})</span>
                </label>
              ))}
            </div>
          </div>
        )}
      </div>

      <div className="ns-card">
        {backups.length === 0 ? (
          <div className="ns-line">
            <div>
              <strong>{loading ? 'Loading snapshots…' : 'No SQLite snapshots yet'}</strong>
              <p>Create a backup above to capture a verified point-in-time snapshot of local state databases.</p>
            </div>
          </div>
        ) : (
          backups.map((item) => (
            <div key={item.backup_id} className="ns-line" style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <div>
                  <strong>{item.backup_id}</strong>
                  {item.label && <span> · {item.label}</span>}
                  <p>
                    {item.created_at || '—'} · {item.databases.length} db(s) · {formatBytes(item.total_bytes)} · {item.verified ? 'Verified' : 'Unverified'}
                  </p>
                </div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <button type="button" disabled={busy} onClick={() => void onInspect(item.backup_id)}>
                    Inspect
                  </button>
                  <button type="button" disabled={busy} onClick={() => void onVerify(item.backup_id)}>
                    Verify
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => setRestoreTargetId((prev) => (prev === item.backup_id ? null : item.backup_id))}
                  >
                    Restore…
                  </button>
                </div>
              </div>

              {restoreTargetId === item.backup_id && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8, paddingTop: 6, borderTop: '1px solid var(--border, rgba(128,128,128,0.25))' }}>
                  <div>
                    <strong>Confirm restore of {item.backup_id}?</strong>
                    <p>This overwrites matching SQLite files in {list?.state_dir || 'state_dir'} and cleans stale WAL/SHM files.</p>
                  </div>
                  <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'center' }}>
                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                      <input
                        type="checkbox"
                        checked={createSafetyBackup}
                        disabled={busy}
                        onChange={(e) => setCreateSafetyBackup(e.currentTarget.checked)}
                      />
                      Create pre-restore safety backup
                    </label>
                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                      <input
                        type="checkbox"
                        checked={verifyBeforeRestore}
                        disabled={busy}
                        onChange={(e) => setVerifyBeforeRestore(e.currentTarget.checked)}
                      />
                      Verify before restore
                    </label>
                    <button type="button" disabled={busy} onClick={() => setRestoreTargetId(null)}>
                      Cancel
                    </button>
                    <button type="button" disabled={busy} onClick={() => void onConfirmRestore(item.backup_id)}>
                      {busy ? 'Restoring…' : 'Confirm restore'}
                    </button>
                  </div>
                </div>
              )}
            </div>
          ))
        )}
      </div>

      {inspected && (
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Manifest: {inspected.backup_id}</strong>
              <p>
                Schema v{inspected.schema_version} · {inspected.created_at || '—'} · {inspected.databases.length} db(s) · {formatBytes(inspected.total_bytes)}
              </p>
            </div>
            <button type="button" onClick={() => setInspected(null)}>Close</button>
          </div>
          {inspected.databases.map((db) => (
            <div key={db.rel_path} className="ns-line">
              <div>
                <strong>{db.rel_path}</strong>
                <p>
                  {formatBytes(db.size_bytes)} · mode: {db.journal_mode || '—'} · tables: {db.table_count} · sha256: {shortSha(db.sha256)} · {db.integrity_ok ? 'integrity ok' : 'integrity failed: ' + db.integrity_detail}
                </p>
              </div>
            </div>
          ))}
        </div>
      )}

      {lastVerify && (
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>
                Verification ({lastVerify.verification.backup_id}): {lastVerify.valid ? 'PASSED' : 'FAILED'}
              </strong>
              <p>
                Checked {lastVerify.verification.checked_count} database(s)
                {lastVerify.verification.errors.length > 0 ? ' · Errors: ' + lastVerify.verification.errors.join('; ') : ' · 0 errors'}
              </p>
            </div>
            <button type="button" onClick={() => setLastVerify(null)}>Dismiss</button>
          </div>
        </div>
      )}

      {lastRestore && (
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Last restore: {lastRestore.backup_id}</strong>
              <p>
                Restored {lastRestore.restored_paths.join(', ') || 'none'} into {lastRestore.target_dir}
                {lastRestore.safety_backup_id ? ' · Safety backup: ' + lastRestore.safety_backup_id : ''}
              </p>
            </div>
            <button type="button" onClick={() => setLastRestore(null)}>Dismiss</button>
          </div>
        </div>
      )}

      <div className="ns-card">
        <form className="ns-line" onSubmit={(e) => void onPrune(e)} style={{ flexWrap: 'wrap', gap: 8 }}>
          <div style={{ flex: 1, minWidth: 200 }}>
            <strong>Retention & prune</strong>
            <p>Keep the newest N snapshots plus any snapshots whose label matches the comma-separated pinned list.</p>
          </div>
          <input
            type="number"
            min={0}
            aria-label="Keep last snapshots"
            value={keepLast}
            disabled={busy}
            style={{ width: 72 }}
            onChange={(e) => setKeepLast(e.currentTarget.value)}
          />
          <input
            type="text"
            aria-label="Pinned labels"
            placeholder="Pinned labels (comma-separated)"
            value={keepLabels}
            disabled={busy}
            onChange={(e) => setKeepLabels(e.currentTarget.value)}
          />
          <button type="submit" disabled={busy || backups.length === 0}>
            Prune old backups
          </button>
        </form>
        {lastPrune && (
          <div className="ns-line">
            <div>
              <strong>Last prune result</strong>
              <p>
                Removed {lastPrune.removed_ids.length} snapshot(s), kept {lastPrune.kept_ids.length}, freed {formatBytes(lastPrune.freed_bytes)}.
              </p>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
