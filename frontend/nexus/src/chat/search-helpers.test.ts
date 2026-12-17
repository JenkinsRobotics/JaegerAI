import { test } from 'node:test';
import assert from 'node:assert/strict';
import { excerptParts, groupHits, lineageRows } from './search-helpers.ts';
import type { ChatSearchHit } from '../gateway/index.ts';

test('excerptParts splits the [bracketed] matches out of a Gateway snippet', () => {
  assert.deepEqual(excerptParts('...about the [launch] plan for [Friday]'), [
    { text: '...about the ', hit: false }, { text: 'launch', hit: true }, { text: ' plan for ', hit: false }, { text: 'Friday', hit: true },
  ]);
  assert.deepEqual(excerptParts('no markers'), [{ text: 'no markers', hit: false }]);
  assert.deepEqual(excerptParts(''), [{ text: '', hit: false }]);
  assert.deepEqual(excerptParts('[] empty'), [{ text: ' empty', hit: false }]);
});

test('groupHits keeps rank order, one group per chat, bounded excerpts and chats', () => {
  const hit = (messageId: number, sessionId: string, sessionTitle = ''): ChatSearchHit => ({ messageId, sessionId, sessionTitle, role: 'user', excerpt: 'x' + messageId, createdAt: 0 });
  const groups = groupHits([hit(1, 'b', 'Beta'), hit(2, 'a', 'Alpha'), hit(3, 'b', 'Beta'), hit(4, 'b', 'Beta'), hit(5, 'c')], 2, 2);
  assert.deepEqual(groups.map((g) => [g.sessionId, g.title, g.hits.map((h) => h.messageId)]), [['b', 'Beta', [1, 3]], ['a', 'Alpha', [2]]]);
  assert.equal(groupHits([hit(9, 'z')])[0].title, 'Untitled');
});

test('lineageRows lays the chain out root first, then the open chat, then its branches', () => {
  const node = (sessionId: string) => ({ sessionId, title: sessionId.toUpperCase(), createdAt: 0 });
  const rows = lineageRows({ session: node('c'), parent: node('b'), ancestors: [node('b'), node('a')], children: [node('d'), node('e')] });
  assert.deepEqual(rows.map((r) => [r.sessionId, r.relation, r.depth]), [['a', 'ancestor', 0], ['b', 'ancestor', 1], ['c', 'current', 2], ['d', 'branch', 3], ['e', 'branch', 3]]);
  assert.deepEqual(lineageRows({ session: node('solo'), parent: null, ancestors: [], children: [] }).map((r) => r.relation), ['current']);
});
