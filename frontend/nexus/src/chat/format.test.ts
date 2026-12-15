import { test } from 'node:test';
import assert from 'node:assert/strict';
import { relativeTime, summarize, formatDuration, formatBytes, isPlausibleTime } from './format.ts';

const MIN = 60_000;
const HOUR = 60 * MIN;
const DAY = 24 * HOUR;

test('relative time picks the coarsest unit that is still useful', () => {
  const now = Date.UTC(2026, 11, 14, 12, 0, 0);
  assert.equal(relativeTime(now - 5_000, now), 'Just now');
  assert.equal(relativeTime(now - 59_000, now), 'Just now');
  assert.equal(relativeTime(now - 5 * MIN, now), '5m ago');
  assert.equal(relativeTime(now - 3 * HOUR, now), '3h ago');
  assert.equal(relativeTime(now - 23 * HOUR, now), '23h ago');
  assert.equal(relativeTime(now - 26 * HOUR, now), 'Yesterday');
  const old = relativeTime(new Date(2026, 11, 3, 9).getTime(), now);
  assert.equal(old.replace(/\u00a0/g, ' '), 'Dec 3');
  const lastYear = relativeTime(new Date(2025, 2, 3, 9).getTime(), now);
  assert.ok(lastYear.includes('2025'), lastYear);
  assert.equal(relativeTime(now + 10_000, now), 'Just now'); // slight clock skew in the future
  assert.equal(isPlausibleTime(0, now), false);
  assert.equal(isPlausibleTime(now + 2 * DAY, now), false);
  assert.equal(isPlausibleTime(now - HOUR, now), true);
});

test('tool summaries are one line, bounded, and readable for any JSON', () => {
  assert.equal(summarize(undefined), '');
  assert.equal(summarize(null), '');
  assert.equal(summarize('  line one\nline two  '), 'line one line two');
  assert.equal(summarize({ cmd: 'ls -la', cwd: '/tmp' }), '{"cmd":"ls -la","cwd":"/tmp"}');
  const long = summarize('x'.repeat(300));
  assert.equal(long.length, 140);
  assert.ok(long.endsWith('…'));
  const circular: { self?: unknown } = {};
  circular.self = circular;
  assert.equal(summarize(circular), '[object Object]');
  assert.equal(summarize('a'.repeat(100) + '\n' + 'b'.repeat(100)).length, 140);
});

test('durations and sizes', () => {
  assert.equal(formatDuration(0), '0s');
  assert.equal(formatDuration(4_400), '4s');
  assert.equal(formatDuration(65_000), '1m 05s');
  assert.equal(formatDuration(-5), '0s');
  assert.equal(formatBytes(512), '512 B');
  assert.equal(formatBytes(20_000), '20 kB');
  assert.equal(formatBytes(3_500_000), '3.3 MB');
});
