import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ageBucket, filterSessions, isFiltering, chatCountLabel, agentTag, machineLabel, NO_FILTER, AGE_BUCKET_LABELS } from './rail-helpers.ts';

// Local noon on a fixed day, and the local start of that day, so the tests do not depend on the clock.
const NOW = new Date(2026, 11, 14, 12, 0, 0).getTime();
const START_OF_TODAY = new Date(2026, 11, 14, 0, 0, 0).getTime();
const YESTERDAY = new Date(2026, 11, 13, 23, 30).getTime();
const OLD = new Date(2026, 11, 1, 9, 0, 0).getTime();

const S = (id: string, title: string, updatedAt: number) => ({ sessionId: id, title, updatedAt });
const SESSIONS = [
  S('a', 'Untitled chat', NOW - 5 * 60_000),
  S('b', 'Peer review', YESTERDAY),
  S('c', 'Fix the rail', OLD),
  S('d', 'Untitled chat', START_OF_TODAY),
];

test('age bucket sorts a time by local calendar day, not by 24h distance', () => {
  assert.equal(ageBucket(NOW, NOW), 'today');
  assert.equal(ageBucket(START_OF_TODAY, NOW), 'today'); // 00:00 today is still today, though 12h old
  assert.equal(ageBucket(YESTERDAY, NOW), 'yesterday'); // 23:30 yesterday is yesterday, though 12.5h old
  assert.equal(ageBucket(OLD, NOW), 'older');
  assert.equal(ageBucket(new Date(2026, 11, 13, 0, 0, 5).getTime(), NOW), 'yesterday');
  assert.equal(ageBucket(NOW + 60_000, NOW), 'today'); // clock skew: a little in the future is today
  assert.equal(ageBucket(new Date(2025, 11, 14).getTime(), NOW), 'older'); // same date last year
});

test('age bucket uses the day boundaries, so the day before today is never "older"', () => {
  const lateYesterday = new Date(2026, 11, 13, 23, 59, 59).getTime();
  const earlyYesterday = new Date(2026, 11, 13, 0, 0, 0).getTime();
  assert.equal(ageBucket(lateYesterday, NOW), 'yesterday');
  assert.equal(ageBucket(earlyYesterday, new Date(2026, 11, 14, 0, 0, 1).getTime()), 'yesterday');
});

test('the All bucket keeps every conversation in its order', () => {
  assert.deepEqual(filterSessions(SESSIONS, NO_FILTER, NOW), SESSIONS);
  assert.equal(isFiltering(NO_FILTER), false);
});

test('each age bucket keeps only its own conversations', () => {
  const ids = (bucket: 'today' | 'yesterday' | 'older') => filterSessions(SESSIONS, { bucket, query: '' }, NOW).map((s) => s.sessionId);
  assert.deepEqual(ids('today'), ['a', 'd']);
  assert.deepEqual(ids('yesterday'), ['b']);
  assert.deepEqual(ids('older'), ['c']);
  for (const k of Object.keys(AGE_BUCKET_LABELS) as ('all' | 'today' | 'yesterday' | 'older')[]) {
    assert.ok(['All', 'Today', 'Yesterday', 'Older'].includes(AGE_BUCKET_LABELS[k]));
  }
});

test('title search is a case-insensitive substring of the title, untitled conversations included', () => {
  const q = (query: string) => filterSessions(SESSIONS, { bucket: 'all', query }, NOW).map((s) => s.sessionId);
  assert.deepEqual(q('peer'), ['b']);
  assert.deepEqual(q('  REVIEW  '), ['b']);
  assert.deepEqual(q('untitled'), ['a', 'd']);
  assert.deepEqual(q('chat'), ['a', 'd']);
  assert.deepEqual(q('nothing matches'), []);
  assert.deepEqual(q('   '), ['a', 'b', 'c', 'd']);
  assert.equal(isFiltering({ bucket: 'all', query: 'x' }), true);
  assert.equal(isFiltering({ bucket: 'older', query: '' }), true);
});

test('a blank title reads as "Untitled" for the search', () => {
  const blank = [{ sessionId: 'z', title: '', updatedAt: NOW }];
  assert.deepEqual(filterSessions(blank, { bucket: 'all', query: 'untitled' }, NOW), blank);
  assert.deepEqual(filterSessions(blank, { bucket: 'all', query: 'peer' }, NOW), []);
});

test('the age bucket and the search combine as AND', () => {
  const both = filterSessions(SESSIONS, { bucket: 'today', query: 'untitled' }, NOW).map((s) => s.sessionId);
  assert.deepEqual(both, ['a', 'd']);
  assert.deepEqual(filterSessions(SESSIONS, { bucket: 'older', query: 'untitled' }, NOW), []);
  assert.deepEqual(filterSessions(SESSIONS, { bucket: 'yesterday', query: 'peer' }, NOW).map((s) => s.sessionId), ['b']);
});

test('chat count reads as a sentence', () => {
  assert.equal(chatCountLabel(0), 'No chats');
  assert.equal(chatCountLabel(1), '1 chat');
  assert.equal(chatCountLabel(9), '9 chats');
});

test('agent tag is the first three letters, uppercased', () => {
  assert.equal(agentTag('Jaeger'), 'JAE');
  assert.equal(agentTag('al'), 'AL');
  assert.equal(agentTag(''), 'JAE');
});

test('the machine is Connected only while the socket is open', () => {
  assert.equal(machineLabel('open'), 'Connected');
  for (const s of ['unknown', 'connecting', 'closed']) assert.equal(machineLabel(s), 'Offline');
});
