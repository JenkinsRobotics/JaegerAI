// The sidebar's pure logic: the search filter, the Inbox/Notifications count rule and the Jaeger row's target.
// (No DOM test runner is configured in this repo, so the component's behaviour is covered through
// the helpers it renders with; see sidebar.ts.)
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { countLabel, filterSections, matchesQuery, searchIsEmpty, visibleCount } from './sidebar.ts';
import type { ShellItem, ShellSection } from './AppShell.tsx';

const item = (id: string, label: string, badge?: number): ShellItem => ({ id, label, icon: 'x', ...(badge !== undefined ? { badge } : {}) });
const sections: ShellSection[] = [{ id: 'primary', items: [item('chat', 'Chats'), item('market', 'Jaeger Market'), item('inbox', 'Inbox', 0)] }];

test('the search field filters rows by label, case-insensitively, and an empty query keeps everything', () => {
  assert.equal(filterSections(sections, '').length, 1);
  assert.deepEqual(filterSections(sections, '')[0].items.map(i => i.id), ['chat', 'market', 'inbox']);
  assert.deepEqual(filterSections(sections, '  ')[0].items.length, 3);
  assert.deepEqual(filterSections(sections, 'jaeger')[0].items.map(i => i.id), ['market']);
  assert.deepEqual(filterSections(sections, 'CHAT')[0].items.map(i => i.id), ['chat']);
  assert.equal(matchesQuery('Jaeger Market', '  market '), true);
  assert.equal(matchesQuery('Chats', 'chat '), true);   // trailing space in the query is trimmed, the label is not
  assert.equal(matchesQuery('Chats', 'zzz'), false);
});

test('a query that matches nothing leaves no sections, and the shell is told the search is empty', () => {
  assert.deepEqual(filterSections(sections, 'nothing'), []);
  assert.equal(searchIsEmpty(sections, 'nothing'), true);
  assert.equal(searchIsEmpty(sections, ''), false);
  assert.equal(searchIsEmpty(sections, 'chat'), false);
});

test('sections that lose all their rows drop out while the others keep their order', () => {
  const two: ShellSection[] = [
    { id: 'a', items: [item('x', 'Alpha'), item('y', 'Beta')] },
    { id: 'b', items: [item('z', 'Gamma')] },
    { id: 'c', items: [item('w', 'Alpine')] },
  ];
  const out = filterSections(two, 'al');
  assert.deepEqual(out.map(s => s.id), ['a', 'c']);
  assert.deepEqual(out[0].items.map(i => i.id), ['x']);
  assert.deepEqual(filterSections(two, 'beta').map(s => s.id), ['a']);
  // the originals are never mutated
  assert.equal(two[0].items.length, 2);
});

test('the Inbox and Notifications counts render only when the count is non-zero', () => {
  assert.equal(visibleCount(0), null);
  assert.equal(visibleCount(-1), null);
  assert.equal(visibleCount(undefined), null);
  assert.equal(visibleCount(null), null);
  assert.equal(visibleCount('3'), null);   // a string badge is not a count
  assert.equal(visibleCount(Number.NaN), null);
  assert.equal(visibleCount(1), 1);
  assert.equal(visibleCount(42), 42);
  assert.equal(countLabel(1), '1');
  assert.equal(countLabel(99), '99');
  assert.equal(countLabel(100), '99+');
  assert.equal(countLabel(1234), '99+');
});
