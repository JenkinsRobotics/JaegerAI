import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Camera,
  ChevronDown,
  FileDiff,
  FolderOpen,
  GitBranch,
  GitMerge,
  Globe,
  RefreshCw,
  Trash2,
} from 'lucide-react';
import type { Gateway, SessionDiffInfo, WorktreeLease } from '../gateway/index.ts';
import {
  folderLeafName,
  formatWorktreeLabel,
  loadSelectedWorktreeId,
  persistSelectedWorktreeId,
  selectPrimaryWorktree,
  shortSha,
  summarizeWorktreePool,
} from './worktree-bar-model.ts';
import './worktree-bar.css';
import { NativeProjectPick } from './NativeProjectPick.tsx';

export type WorkspaceWorktreeBarProps = {
  gateway: Gateway;
  sessionId: string | null;
  sessionDiff: SessionDiffInfo | null;
  offline: boolean;
  onOpenFiles: () => void;
  onOpenReview: () => void;
  onToggleBrowser?: () => void;
};

export function WorkspaceWorktreeBar({
  gateway,
  sessionId,
  sessionDiff,
  offline,
  onOpenFiles,
  onOpenReview,
  onToggleBrowser,
}: WorkspaceWorktreeBarProps) {
  const [leases, setLeases] = useState<WorktreeLease[]>([]);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string>('');
  const [diffPreview, setDiffPreview] = useState<{ leaseId: string; diff: string } | null>(null);
  const [chosenFolder, setChosenFolder] = useState<string | null>(null);
  const [selectedLeaseId, setSelectedLeaseId] = useState<string | null>(() =>
    loadSelectedWorktreeId(sessionId, typeof window !== 'undefined' ? window.localStorage : null),
  );
  const popRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setSelectedLeaseId(loadSelectedWorktreeId(sessionId, typeof window !== 'undefined' ? window.localStorage : null));
    setDiffPreview(null);
    setNotice('');
    setChosenFolder(null);
  }, [sessionId]);

  const refresh = useCallback(async () => {
    if (offline || !gateway.listWorktrees) return;
    setLoading(true);
    try {
      const wtRes = await gateway.listWorktrees({ limit: 25 }).catch(() => null);
      if (wtRes?.leases) setLeases(wtRes.leases.filter((l: WorktreeLease) => l.state !== 'released'));
    } finally {
      setLoading(false);
    }
  }, [gateway, offline]);

  useEffect(() => {
    if (!offline) void refresh();
  }, [offline, sessionId, refresh]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        setOpen(false);
      }
    };
    const onDown = (e: PointerEvent) => {
      if (!popRef.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('pointerdown', onDown);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      document.removeEventListener('pointerdown', onDown);
    };
  }, [open]);

  const primaryWorktree = useMemo(
    () => selectPrimaryWorktree(leases, selectedLeaseId),
    [leases, selectedLeaseId],
  );
  const summary = useMemo(() => summarizeWorktreePool(leases), [leases]);
  const workspacePath = chosenFolder || primaryWorktree?.path || primaryWorktree?.repo || sessionDiff?.workspace || '';
  const folderName = folderLeafName(workspacePath) || 'Workspace';
  const changedCount = sessionDiff?.changedFiles.length ?? 0;

  const chooseLease = (leaseId: string | null) => {
    setSelectedLeaseId(leaseId);
    persistSelectedWorktreeId(sessionId, leaseId, typeof window !== 'undefined' ? window.localStorage : null);
  };

  const inspectDiff = async (leaseId: string) => {
    if (!gateway.getWorktree) return;
    setBusyId(leaseId);
    setNotice('');
    try {
      const detail = await gateway.getWorktree(leaseId, { include_diff: true, max_chars: 12000 });
      setDiffPreview({
        leaseId,
        diff: detail.diff?.trim() || 'Working tree clean (no uncommitted diff).',
      });
    } catch (e) {
      setNotice((e as Error).message || 'Could not load worktree diff.');
    } finally {
      setBusyId(null);
    }
  };

  const runAction = async (leaseId: string, kind: 'snapshot' | 'merge' | 'release') => {
    setBusyId(leaseId);
    setNotice('');
    try {
      if (kind === 'snapshot' && gateway.snapshotWorktree) {
        const res = await gateway.snapshotWorktree(leaseId);
        setNotice(`Snapshotted ${res.snapshot_ref}`);
      } else if (kind === 'merge' && gateway.mergeBackWorktree) {
        const res = await gateway.mergeBackWorktree(leaseId, { strategy: 'cherry-pick' });
        setNotice(res.ok ? 'Merged worktree back cleanly.' : res.result?.error || 'Merge reported conflicts.');
      } else if (kind === 'release' && gateway.releaseWorktree) {
        await gateway.releaseWorktree(leaseId, {});
        if (selectedLeaseId === leaseId) chooseLease(null);
        setNotice('Released worktree lease.');
      }
      await refresh();
    } catch (e) {
      setNotice((e as Error).message || `Worktree ${kind} failed.`);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="nx-wt-bar" ref={popRef} role="region" aria-label="Working folder and Git worktree">
      <div className="nx-wt-bar-left">
        <button
          type="button"
          className="nx-wt-pill"
          title={workspacePath ? `Working folder: ${workspacePath}` : 'Open workspace files'}
          onClick={onOpenFiles}
        >
          <FolderOpen size={13} strokeWidth={1.8} aria-hidden="true" />
          <span className="nx-wt-pill-text">{folderName}</span>
        </button>

        <NativeProjectPick gateway={gateway} sessionId={sessionId} offline={offline} onChanged={(cwd) => { setChosenFolder(cwd); void refresh(); }} />

        <button
          type="button"
          className="nx-wt-pill"
          aria-haspopup="dialog"
          aria-expanded={open}
          title={primaryWorktree ? `Git worktree: ${formatWorktreeLabel(primaryWorktree)}` : 'Git worktree selector'}
          onClick={() => {
            const next = !open;
            setOpen(next);
            if (next && !offline) void refresh();
          }}
        >
          <GitBranch size={13} strokeWidth={1.8} aria-hidden="true" />
          <span className="nx-wt-pill-text">
            {primaryWorktree ? formatWorktreeLabel(primaryWorktree) : 'Main checkout'}
          </span>
          {summary.active > 0 && <span className="nx-wt-count">{summary.active}</span>}
          <ChevronDown size={12} strokeWidth={1.8} aria-hidden="true" />
        </button>
      </div>

      <div className="nx-wt-bar-right">
        {changedCount > 0 && (
          <button
            type="button"
            className="nx-wt-diff-pill"
            title="Review session file changes"
            onClick={onOpenReview}
          >
            <FileDiff size={12} strokeWidth={1.8} aria-hidden="true" />
            <span>{changedCount} {changedCount === 1 ? 'change' : 'changes'}</span>
          </button>
        )}
        {onToggleBrowser && (
          <button
            type="button"
            className="nx-wt-pill"
            title="Open right-side Browser pane"
            onClick={onToggleBrowser}
          >
            <Globe size={13} strokeWidth={1.8} aria-hidden="true" />
            <span className="nx-wt-pill-text">Browser</span>
          </button>
        )}
      </div>

      {open && (
        <div className="nx-wt-popover" role="dialog" aria-label="Git worktrees">
          <div className="nx-wt-pop-head">
            <div>
              <div className="nx-wt-pop-title">Git Worktrees</div>
              <div className="nx-wt-pop-sub">
                {offline
                  ? 'Gateway offline'
                  : `${summary.active} active · ${summary.snapshotted} snapshotted · ${summary.idle} idle`}
              </div>
            </div>
            <button
              type="button"
              className="nx-wt-action-btn"
              disabled={offline || loading}
              onClick={() => void refresh()}
            >
              <RefreshCw size={11} aria-hidden="true" />
              <span>{loading ? 'Refreshing…' : 'Refresh'}</span>
            </button>
          </div>

          <div className="nx-wt-list">
            {leases.length === 0 ? (
              <div className="nx-wt-pop-sub">
                No active worktree leases. Main checkout ({folderName}) is active.
              </div>
            ) : (
              leases.map((lease) => {
                const selected = primaryWorktree?.lease_id === lease.lease_id;
                const busy = busyId === lease.lease_id;
                return (
                  <div key={lease.lease_id} className="nx-wt-item" data-selected={selected ? 'true' : 'false'}>
                    <div className="nx-wt-item-top">
                      <button
                        type="button"
                        className="nx-wt-item-select"
                        onClick={() => chooseLease(lease.lease_id)}
                      >
                        <GitBranch size={12} aria-hidden="true" />
                        <span className="nx-wt-pill-text">{formatWorktreeLabel(lease)}</span>
                      </button>
                      <span className="nx-wt-state-badge" data-state={lease.state}>
                        {lease.state}
                      </span>
                    </div>
                    <div className="nx-wt-item-meta" title={lease.path}>
                      {folderLeafName(lease.path)}
                      {shortSha(lease.base_sha) ? ` · ${shortSha(lease.base_sha)}` : ''}
                    </div>
                    <div className="nx-wt-item-actions">
                      {gateway.getWorktree && (
                        <button type="button" className="nx-wt-action-btn" disabled={busy} onClick={() => void inspectDiff(lease.lease_id)}>
                          <FileDiff size={11} aria-hidden="true" /> Diff
                        </button>
                      )}
                      {gateway.snapshotWorktree && (
                        <button type="button" className="nx-wt-action-btn" disabled={busy} onClick={() => void runAction(lease.lease_id, 'snapshot')}>
                          <Camera size={11} aria-hidden="true" /> Snapshot
                        </button>
                      )}
                      {gateway.mergeBackWorktree && (
                        <button type="button" className="nx-wt-action-btn" disabled={busy} onClick={() => void runAction(lease.lease_id, 'merge')}>
                          <GitMerge size={11} aria-hidden="true" /> Merge back
                        </button>
                      )}
                      {gateway.releaseWorktree && (
                        <button type="button" className="nx-wt-action-btn" disabled={busy} onClick={() => void runAction(lease.lease_id, 'release')}>
                          <Trash2 size={11} aria-hidden="true" /> Release
                        </button>
                      )}
                    </div>
                  </div>
                );
              })
            )}
          </div>

          {diffPreview && <pre className="nx-wt-diff-box">{diffPreview.diff}</pre>}
          {notice && <div className="nx-wt-notice" role="status">{notice}</div>}
        </div>
      )}
    </div>
  );
}
