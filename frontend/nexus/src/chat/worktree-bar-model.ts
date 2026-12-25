// Pure model helpers for the Working Folder + Git Worktree selector bar over the chat tab strip.
import type { WorktreeLease } from '../gateway/types.ts';

const SELECTED_WORKTREE_PREFIX = 'jaeger.chat.worktree.';

export function folderLeafName(rawPath: string | null | undefined): string {
  const cleaned = (rawPath || '').trim().replace(/[\\/]+$/, '');
  if (!cleaned) return '';
  const parts = cleaned.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] || cleaned;
}

export function formatWorktreeLabel(lease: Pick<WorktreeLease, 'branch' | 'lease_id'>): string {
  const branch = (lease.branch || '').trim();
  return branch || lease.lease_id;
}

export function shortSha(sha: string | null | undefined): string {
  const trimmed = (sha || '').trim();
  return trimmed ? trimmed.slice(0, 7) : '';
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
