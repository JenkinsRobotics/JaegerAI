import test from 'node:test';
import assert from 'node:assert/strict';
import { buildArtifactRelationships } from './artifactsModel.ts';

test('buildArtifactRelationships links Goals to Being Created work and matching Created assets', () => {
  const res = buildArtifactRelationships({
    goals: [
      { goal_id: 'g-droid', title: 'Droid Face', domain: 'robotics', priority: 1, status: 'active' },
    ],
    boardItems: [
      {
        goal_id: 'g-droid',
        item_id: 't-1',
        title: 'Wire full-bleed Droid Face mode',
        brief: 'Home stage',
        state: 'working',
        holder: 'Jaeger',
      },
      {
        goal_id: 'g-droid',
        item_id: 't-done',
        title: 'Old completed task',
        brief: '',
        state: 'done',
      },
    ],
    created: [
      {
        id: 'a-1',
        kind: 'image',
        label: 'Droid Face mockup.png',
        value: '/files/droid-face.png',
        sessionId: 's-1',
        sessionTitle: 'Droid Face design',
        timestamp: 1700000000000,
      },
      {
        id: 'a-2',
        kind: 'file',
        label: 'release-notes.md',
        value: '/files/release-notes.md',
        sessionId: 's-2',
        sessionTitle: 'Release prep',
        timestamp: 1700000001000,
      },
    ],
    knowledge: [
      {
        id: 'k-1',
        kind: 'wiki',
        title: 'Audio echo calibration',
        summary: 'Requires Mac Studio check',
        tags: ['voice'],
        updatedAt: 1700000002000,
      },
    ],
  });

  assert.equal(res.beingCreatedCount, 1);
  assert.equal(res.createdCount, 2);
  assert.equal(res.knowledgeCount, 1);

  const goalGroup = res.groups.find((g) => g.id === 'goal:g-droid');
  assert.ok(goalGroup, 'Goal lineage group should exist');
  assert.equal(goalGroup.inFlight.length, 1);
  assert.equal(goalGroup.created.length, 1);
  assert.equal(goalGroup.created[0].id, 'a-1');

  const sessionGroup = res.groups.find((g) => g.id === 'session:s-2');
  assert.ok(sessionGroup, 'Unmatched created asset should group under its originating session');
  assert.equal(sessionGroup.created[0].id, 'a-2');
});

test('buildArtifactRelationships filters across groups while preserving lineage context', () => {
  const res = buildArtifactRelationships({
    goals: [{ goal_id: 'g-1', title: 'Ares Voice', domain: 'audio', priority: 1, status: 'active' }],
    boardItems: [
      { goal_id: 'g-1', item_id: 't-1', title: 'Echo test', brief: '', state: 'ready', holder: 'Ares' },
    ],
    created: [
      {
        id: 'a-9',
        kind: 'file',
        label: 'budget.csv',
        value: '/files/budget.csv',
        sessionId: 's-9',
        sessionTitle: 'Finance',
        timestamp: 1700000000000,
      },
    ],
    query: 'echo',
  });

  assert.equal(res.groups.length, 1);
  assert.equal(res.groups[0].id, 'goal:g-1');
  assert.equal(res.groups[0].inFlight[0].title, 'Echo test');
});

test('buildArtifactRelationships prefers explicit goalId and projectId foreign keys over text heuristics', () => {
  const res = buildArtifactRelationships({
    goals: [{ goal_id: 'g-42', title: 'Ship Beta', domain: 'release', priority: 1, status: 'active' }],
    created: [
      {
        id: 'a-fk',
        kind: 'file',
        label: 'unrelated-filename.pdf',
        value: '/files/unrelated.pdf',
        sessionId: 's-1',
        sessionTitle: 'Misc',
        timestamp: 1700000000000,
        goalId: 'g-42',
        agentId: 'jaeger',
      },
    ],
  });

  const goalGroup = res.groups.find((g) => g.id === 'goal:g-42');
  assert.ok(goalGroup);
  assert.equal(goalGroup.created.length, 1);
  assert.equal(goalGroup.created[0].id, 'a-fk');
});

test('diagrams stay with the originating chat even when a goal title matches', () => {
  const result = buildArtifactRelationships({
    goals: [{ goal_id: 'g-1', title: 'Flow diagram', domain: 'work', priority: 1, status: 'active' }],
    created: [{
      id: 'diagram-7-0', kind: 'diagram', label: 'Flow diagram · 7.1',
      value: 'diagram-7-0.mmd', sessionId: 'original', sessionTitle: 'Chat', timestamp: 100,
    }],
    query: 'diagram-7', knowledge: [],
  });
  assert.equal(result.groups.length, 1);
  assert.equal(result.groups[0].sessionId, 'original');
  assert.equal(result.groups[0].created[0].id, 'diagram-7-0');
});

test('overview counts reflect the same search as the visible rows', () => {
  const result = buildArtifactRelationships({
    query: 'references',
    boardItems: [{ item_id: '1', title: 'Check references', state: 'working', brief: '' }],
    created: [{ id: 'a', kind: 'file', label: 'notes.md', sessionTitle: 'Draft', sessionId: 's', value: 'notes.md', timestamp: 1 }],
    knowledge: [{ id: 'k', kind: 'wiki', title: 'Design', summary: '', tags: ['layout'], updatedAt: 1 }],
  });
  assert.equal(result.beingCreatedCount, 1);
  assert.equal(result.createdCount, 0);
  assert.equal(result.knowledgeCount, 0);
});
