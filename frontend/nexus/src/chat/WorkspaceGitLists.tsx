import { useMemo } from 'react';
import { Camera, Check, FileDiff, GitBranch, GitMerge, Search, Trash2 } from 'lucide-react';
import type { Gateway, WorktreeLease } from '../gateway/index.ts';
import { folderLeafName, formatWorktreeLabel, shortSha } from './worktree-bar-model.ts';

type Props = {
  gateway: Gateway;
  leases: WorktreeLease[];
  activeWorktree: WorktreeLease | null;
  busyId: string | null;
  offline: boolean;
  sessionId: string | null;
  applyWorkspacePath: (path: string, leaseId: string | null) => Promise<void>;
  inspectDiff: (id: string) => Promise<void>;
  runWorktreeAction: (id: string, kind: 'snapshot' | 'merge' | 'release') => Promise<void>;
  branches: Array<{ current: boolean; name: string; sha: string; subject: string }>;
  branchFilter: string;
  setBranchFilter: (value: string) => void;
  handleSwitchBranch: (name: string) => Promise<void>;
};

export function WorkspaceGitLists({ gateway, leases, activeWorktree, busyId, offline, sessionId,
  applyWorkspacePath, inspectDiff, runWorktreeAction, branches, branchFilter, setBranchFilter, handleSwitchBranch }: Props) {
  const filteredBranches = useMemo(() => {
    const q = branchFilter.trim().toLowerCase();
    if (!q) return branches;
    return branches.filter((b) => b.name.toLowerCase().includes(q) || b.subject.toLowerCase().includes(q));
  }, [branches, branchFilter]);

  return <>
    {/* Active Worktrees */}
    {leases.length > 0 && (
      <div className="nx-wt-section">
        <div className="nx-wt-section-label">Isolated Worktrees</div>
        <div className="nx-wt-list">
          {leases.map((lease) => {
            const selected = activeWorktree?.lease_id === lease.lease_id;
            const busy = busyId === lease.lease_id;
            return (
              <div key={lease.lease_id} className="nx-wt-item" data-selected={selected ? 'true' : 'false'}>
                <div className="nx-wt-item-top">
                  <button
                    type="button"
                    className="nx-wt-item-select"
                    disabled={offline || !sessionId || busy}
                    onClick={() => void applyWorkspacePath(lease.path, lease.lease_id)}
                  >
                    <GitBranch size={12} aria-hidden="true" />
                    <span className="nx-wt-pill-text">{formatWorktreeLabel(lease)}</span>
                  </button>
                  <span className="nx-wt-state-badge" data-state={lease.state}>
                    {selected ? 'editing' : lease.state}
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
                    <button type="button" className="nx-wt-action-btn" disabled={busy} onClick={() => void runWorktreeAction(lease.lease_id, 'snapshot')}>
                      <Camera size={11} aria-hidden="true" /> Snapshot
                    </button>
                  )}
                  {gateway.mergeBackWorktree && (
                    <button type="button" className="nx-wt-action-btn" disabled={busy} onClick={() => void runWorktreeAction(lease.lease_id, 'merge')}>
                      <GitMerge size={11} aria-hidden="true" /> Merge back
                    </button>
                  )}
                  {gateway.releaseWorktree && (
                    <button type="button" className="nx-wt-action-btn" disabled={busy} onClick={() => void runWorktreeAction(lease.lease_id, 'release')}>
                      <Trash2 size={11} aria-hidden="true" /> Release
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    )}

    {/* Local Git Branches */}
    {branches.length > 0 && !activeWorktree && (
      <div className="nx-wt-section">
        <div className="nx-wt-section-label">Local Branches</div>
        {branches.length > 6 && (
          <div className="nx-wt-search-wrap">
            <Search size={12} aria-hidden="true" />
            <input
              type="text"
              className="nx-wt-search-input"
              placeholder="Filter branches…"
              value={branchFilter}
              onChange={(e) => setBranchFilter(e.target.value)}
            />
          </div>
        )}
        <div className="nx-wt-list nx-wt-list-branches">
          {filteredBranches.map((br) => (
            <button
              key={br.name}
              type="button"
              className="nx-wt-pick-row"
              data-selected={br.current ? 'true' : 'false'}
              disabled={offline || br.current || busyId !== null}
              onClick={() => void handleSwitchBranch(br.name)}
            >
              <GitBranch size={12} aria-hidden="true" />
              <span className="nx-wt-pick-main">
                <span className="nx-wt-pick-name">{br.name}</span>
                <span className="nx-wt-item-meta">{br.sha} · {br.subject}</span>
              </span>
              {br.current && <Check size={12} aria-hidden="true" />}
            </button>
          ))}
        </div>
      </div>
    )}

  </>;
}
