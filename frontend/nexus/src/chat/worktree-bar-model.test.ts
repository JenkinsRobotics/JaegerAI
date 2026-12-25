import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import type { WorktreeLease } from '../gateway/types.ts';
import {
  folderLeafName,
  formatWorktreeLabel,
  loadSelectedWorktreeId,
  persistSelectedWorktreeId,
  selectPrimaryWorktree,
  shortSha,
  summarizeWorktreePool,
} from './worktree-bar-model.ts';

function makeLease(overrides: Partial<WorktreeLease> = {}): WorktreeLease {
  return {
    lease_id: 'wt_01',
    repo: '/Users/dev/JaegerAI',
    path: '/Users/dev/.jaeger/worktrees/wt_01',
    branch: 'feat/session-buckets',
    base_sha: 'abcdef1234567890',
    owner_run: 'run_1',
    created_at: 100,
    heartbeat_at: 200,
    state: 'active',
    snapshot_ref: null,
    metadata: {},
    ...overrides,
  };
}

describe('worktree-bar-model', () => {
  it('extracts clean folder leaf names across POSIX and Windows paths', () => {
    assert.equal(folderLeafName('/Users/dev/JaegerAI/'), 'JaegerAI');
    assert.equal(folderLeafName('C:\\Users\\dev\\JaegerAI\\'), 'JaegerAI');
    assert.equal(folderLeafName(''), '');
  });

  it('formats labels, short SHAs, and pool counts', () => {
    const leases = [
      makeLease({ lease_id: 'wt_1', state: 'active', branch: 'feat/a' }),
      makeLease({ lease_id: 'wt_2', state: 'snapshotted', branch: '' }),
      makeLease({ lease_id: 'wt_3', state: 'idle', branch: 'fix/b' }),
    ];
    assert.equal(formatWorktreeLabel(leases[0]), 'feat/a');
    assert.equal(formatWorktreeLabel(leases[1]), 'wt_2');
    assert.equal(shortSha(leases[0].base_sha), 'abcdef1');
    assert.deepEqual(summarizeWorktreePool(leases), { active: 1, snapshotted: 1, idle: 1, total: 3 });
  });

  it('selects preferred non-released worktree, else most recent active lease', () => {
    const oldActive = makeLease({ lease_id: 'wt_old', state: 'active', heartbeat_at: 100 });
    const newActive = makeLease({ lease_id: 'wt_new', state: 'active', heartbeat_at: 500 });
    const released = makeLease({ lease_id: 'wt_rel', state: 'released', heartbeat_at: 999 });

    assert.equal(selectPrimaryWorktree([oldActive, newActive, released])?.lease_id, 'wt_new');
    assert.equal(selectPrimaryWorktree([oldActive, newActive, released], 'wt_old')?.lease_id, 'wt_old');
    assert.equal(selectPrimaryWorktree([oldActive, newActive, released], 'wt_rel')?.lease_id, 'wt_new');
    assert.equal(selectPrimaryWorktree([released]), null);
  });

  it('persists and clears selected worktree per session', () => {
    const map = new Map<string, string>();
    const store = {
      getItem: (k: string) => map.get(k) ?? null,
      setItem: (k: string, v: string) => { map.set(k, v); },
      removeItem: (k: string) => { map.delete(k); },
    };
    assert.equal(loadSelectedWorktreeId('s1', store), null);
    persistSelectedWorktreeId('s1', 'wt_01', store);
    assert.equal(loadSelectedWorktreeId('s1', store), 'wt_01');
    persistSelectedWorktreeId('s1', null, store);
    assert.equal(loadSelectedWorktreeId('s1', store), null);
  });
});
