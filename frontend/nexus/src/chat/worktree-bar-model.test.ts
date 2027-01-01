import test from 'node:test';
import assert from 'node:assert/strict';
import {
  cleanGitBranch,
  detectWorktreeForPath,
  folderLeafName,
  formatBranchModeLabel,
  parentDirectory,
} from './worktree-bar-model.ts';
import type { WorktreeLease } from '../gateway/types.ts';

const sampleLease: WorktreeLease = {
  lease_id: 'wt_1',
  repo: '/Users/dev/GitHub/JaegerAI',
  path: '/Users/dev/.jaeger/worktree-pool/wt_1',
  branch: 'jaeger/wt-ui-picker',
  base_sha: 'abcdef123456',
  owner_run: 'sess_1',
  created_at: 100,
  heartbeat_at: 100,
  state: 'active',
  snapshot_ref: null,
  metadata: {},
};

test('cleanGitBranch extracts branch names from git status -b headers', () => {
  assert.equal(cleanGitBranch('feat/stable-working-sessions...origin/feat/stable-working-sessions [ahead 2]'), 'feat/stable-working-sessions');
  assert.equal(cleanGitBranch('## main'), 'main');
  assert.equal(cleanGitBranch('No commits yet on main'), 'main');
  assert.equal(cleanGitBranch('HEAD (no branch)'), 'detached HEAD');
  assert.equal(cleanGitBranch(''), '');
});

test('parentDirectory walks safely up POSIX paths without crashing at root', () => {
  assert.equal(parentDirectory('/Users/dev/GitHub/JaegerAI'), '/Users/dev/GitHub');
  assert.equal(parentDirectory('/Users/dev/GitHub/JaegerAI/'), '/Users/dev/GitHub');
  assert.equal(parentDirectory('/Users'), '/');
  assert.equal(parentDirectory('/'), null);
});

test('detectWorktreeForPath matches exact or nested worktree paths and ignores released leases', () => {
  assert.equal(detectWorktreeForPath('/Users/dev/.jaeger/worktree-pool/wt_1', [sampleLease])?.lease_id, 'wt_1');
  assert.equal(detectWorktreeForPath('/Users/dev/.jaeger/worktree-pool/wt_1/frontend', [sampleLease])?.lease_id, 'wt_1');
  assert.equal(detectWorktreeForPath('/Users/dev/GitHub/JaegerAI', [sampleLease]), null);
  assert.equal(
    detectWorktreeForPath('/Users/dev/.jaeger/worktree-pool/wt_1', [{ ...sampleLease, state: 'released' }]),
    null,
  );
});

test('formatBranchModeLabel distinguishes local checkout from isolated worktree', () => {
  assert.deepEqual(formatBranchModeLabel('0.0.9-dev...origin/0.0.9-dev', null), {
    label: '0.0.9-dev',
    mode: 'local',
  });
  assert.deepEqual(formatBranchModeLabel('0.0.9-dev', sampleLease), {
    label: 'jaeger/wt-ui-picker',
    mode: 'worktree',
  });
  assert.equal(folderLeafName('/Users/dev/GitHub/JaegerAI/'), 'JaegerAI');
});

test('Non-repositories and unavailable status never imply a main checkout', () => {
  assert.equal(formatBranchModeLabel('stale', null, false).label, 'No Git repository');
  assert.equal(formatBranchModeLabel('', null).label, 'Git unavailable');
  assert.equal(formatBranchModeLabel('', null, true).label, 'Main checkout');
});
