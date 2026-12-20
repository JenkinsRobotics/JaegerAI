import test from 'node:test';
import assert from 'node:assert/strict';
import type { MemoryRecord } from '../gateway/types.ts';
import {
  buildMemoryUpdatePatch,
  extractDistinctProjectIds,
  kindLabel,
  projectModeLabel,
  scopeLabel,
  summarizeMemoryCounts,
} from './memory-helpers.ts';

function sample(overrides: Partial<MemoryRecord> = {}): MemoryRecord {
  return {
    id: 'fact:user:tz',
    kind: 'fact',
    key: 'tz',
    text: 'Pacific time',
    scope: 'global',
    project_id: null,
    source_session_id: null,
    source_turn_id: null,
    created_at: 100,
    updated_at: 200,
    reason: 'User profile',
    category: null,
    tags: [],
    ...overrides,
  };
}

test('summarizeMemoryCounts tallies records by kind and scope', () => {
  const counts = summarizeMemoryCounts([
    sample({ id: 'fact:a:1', kind: 'fact', scope: 'global' }),
    sample({ id: 'fact:user:2', kind: 'user', scope: 'global' }),
    sample({ id: 'learning:3', kind: 'learning', scope: 'project', project_id: 'alpha' }),
    sample({ id: 'wiki:notes.md', kind: 'wiki', scope: 'project', project_id: 'beta' }),
  ]);
  assert.equal(counts.total, 4);
  assert.deepEqual(counts.byKind, { fact: 1, user: 1, learning: 1, wiki: 1 });
  assert.deepEqual(counts.byScope, { global: 2, project: 2 });
});

test('buildMemoryUpdatePatch returns null when unchanged and minimal patch when changed', () => {
  const rec = sample();
  assert.equal(
    buildMemoryUpdatePatch(rec, {
      text: 'Pacific time',
      scope: 'global',
      project_id: '',
      reason: 'User profile',
    }),
    null,
  );

  const patch = buildMemoryUpdatePatch(rec, {
    text: 'America/Los_Angeles',
    scope: 'project',
    project_id: 'jaeger-ai',
    reason: 'User profile',
  });
  assert.deepEqual(patch, {
    text: 'America/Los_Angeles',
    scope: 'project',
    project_id: 'jaeger-ai',
  });
});

test('extractDistinctProjectIds returns sorted unique project ids', () => {
  const ids = extractDistinctProjectIds([
    sample({ id: '1', project_id: 'zeta' }),
    sample({ id: '2', project_id: 'alpha' }),
    sample({ id: '3', project_id: 'alpha' }),
    sample({ id: '4', project_id: null }),
  ]);
  assert.deepEqual(ids, ['alpha', 'zeta']);
});

test('labels format memory kind, scope, and project mode cleanly', () => {
  assert.equal(kindLabel('user'), 'User profile');
  assert.equal(scopeLabel('global', null), 'Global');
  assert.equal(scopeLabel('project', 'jaeger'), 'Project: jaeger');
  assert.equal(projectModeLabel('project_only'), 'Project only');
});
