// Pure model helpers for the Antigravity-style Host + Working Folder + Branch/Worktree target bar.
import type { WorktreeLease } from '../gateway/types.ts';

const SELECTED_WORKTREE_PREFIX = 'jaeger.chat.worktree.';

export function folderLeafName(rawPath: string | null | undefined): string {
  const cleaned = (rawPath || '').trim().replace(/[\\/]+$/, '');
  if (!cleaned) return '';
  const parts = cleaned.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] || cleaned;
}

export function parentDirectory(rawPath: string | null | undefined): string | null {
  const cleaned = (rawPath || '').trim().replace(/[\\/]+$/, '');
  if (!cleaned || cleaned === '/' || /^[A-Za-z]:$/.test(cleaned)) return null;
  const sep = cleaned.includes('\\') && !cleaned.includes('/') ? '\\' : '/';
  const idx = cleaned.lastIndexOf(sep);
  if (idx <= 0) return sep === '/' ? '/' : null;
  return cleaned.slice(0, idx);
}

/** Normalize `git status -b` branch headers like `main...origin/main [ahead 1]` -> `main`. */
export function cleanGitBranch(rawBranch: string | null | undefined): string {
  const trimmed = (rawBranch || '').trim().replace(/^##\s*/, '');
  if (!trimmed) return '';
  const noCommits = trimmed.match(/^No commits yet on\s+(.+)$/i);
  if (noCommits) return noCommits[1].trim();
  const initial = trimmed.match(/^Initial commit on\s+(.+)$/i);
  if (initial) return initial[1].trim();
  if (/^HEAD\s*\(no branch\)/i.test(trimmed)) return 'detached HEAD';
  const beforeTracking = trimmed.split('...')[0].trim();
  return beforeTracking.split(/\s+\[/)[0].trim();
}

export function formatWorktreeLabel(lease: Pick<WorktreeLease, 'branch' | 'lease_id'>): string {
  const branch = (lease.branch || '').trim();
  return branch || lease.lease_id;
}

export function shortSha(sha: string | null | undefined): string {
  const trimmed = (sha || '').trim();
  return trimmed ? trimmed.slice(0, 7) : '';
}

function normalizePath(raw: string | null | undefined): string {
  return (raw || '').trim().replace(/[\\/]+$/, '');
}

/** Detect if the active session workspace path is inside an existing non-released worktree lease. */
export function detectWorktreeForPath(
  workspacePath: string | null | undefined,
  leases: ReadonlyArray<WorktreeLease>,
): WorktreeLease | null {
  const target = normalizePath(workspacePath);
  if (!target) return null;
  for (const lease of leases) {
    if (lease.state === 'released') continue;
    const lp = normalizePath(lease.path);
    if (!lp) continue;
    if (target === lp || target.startsWith(lp + '/') || target.startsWith(lp + '\\')) {
      return lease;
    }
  }
  return null;
}

/** Build the compact Antigravity-style branch & mode label (`feat/foo · local` or `wt-fix · worktree`). */
export function formatBranchModeLabel(
  branch: string | null | undefined,
  activeWorktree: Pick<WorktreeLease, 'branch' | 'lease_id'> | null,
  tracked?: boolean,
): { label: string; mode: 'worktree' | 'local' } {
  if (activeWorktree) {
    return { label: formatWorktreeLabel(activeWorktree), mode: 'worktree' };
  }
  if (tracked === false) return {label:'No Git repository', mode:'local'};
  const clean = cleanGitBranch(branch);
  return { label: clean || (tracked ? 'Main checkout' : 'Git unavailable'), mode: 'local' };
}

export function summarizeWorktreePool(leases: ReadonlyArray<WorktreeLease>): {
  active: number;
  snapshotted: number;
  idle: number;
  total: number;
} {
  let active = 0;
  let snapshotted = 0;
  let idle = 0;
  for (const l of leases) {
    if (l.state === 'active') active += 1;
    else if (l.state === 'snapshotted') snapshotted += 1;
    else if (l.state === 'idle') idle += 1;
  }
  return { active, snapshotted, idle, total: leases.length };
}

export function selectPrimaryWorktree(
  leases: ReadonlyArray<WorktreeLease>,
  preferredLeaseId?: string | null,
): WorktreeLease | null {
  if (!leases.length) return null;
  if (preferredLeaseId) {
    const exact = leases.find((l) => l.lease_id === preferredLeaseId && l.state !== 'released');
    if (exact) return exact;
  }
  const active = leases
    .filter((l) => l.state === 'active')
    .sort((a, b) => (b.heartbeat_at || b.created_at || 0) - (a.heartbeat_at || a.created_at || 0));
  if (active.length) return active[0];

  const rest = leases
    .filter((l) => l.state !== 'released')
    .sort((a, b) => (b.heartbeat_at || b.created_at || 0) - (a.heartbeat_at || a.created_at || 0));
  return rest[0] ?? null;
}

export function loadSelectedWorktreeId(
  sessionId: string | null,
  storage?: Pick<Storage, 'getItem'> | null,
): string | null {
  if (!sessionId || !storage) return null;
  try {
    return storage.getItem(`${SELECTED_WORKTREE_PREFIX}${sessionId}`);
  } catch {
    return null;
  }
}

export function persistSelectedWorktreeId(
  sessionId: string | null,
  leaseId: string | null,
  storage?: Pick<Storage, 'setItem' | 'removeItem'> | null,
): void {
  if (!sessionId || !storage) return;
  const key = `${SELECTED_WORKTREE_PREFIX}${sessionId}`;
  try {
    if (leaseId) storage.setItem(key, leaseId);
    else storage.removeItem(key);
  } catch {
    // Ignore storage errors.
  }
}
