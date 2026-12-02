import assert from 'node:assert/strict';
import { test } from 'vitest';
import { blank, lit, perRow, read, set, write } from './bitmap.ts';

test('the leftmost pixel is the high bit of the first byte of its row', () => {
  const b = set(blank(10, 2), 0, 0, true);
  assert.equal(perRow(10), 2);
  assert.deepEqual(b.data, [128, 0, 0, 0]);
  assert.deepEqual(set(b, 9, 1, true).data, [128, 0, 0, 64]);
  assert.equal(lit(set(b, 9, 1, true), 9, 1), true);
  assert.equal(lit(b, 1, 0), false);
});

test('clearing a pixel leaves its neighbours', () => {
  const full = { ...blank(8, 1), data: [255] };
  assert.deepEqual(set(full, 3, 0, false).data, [0b11101111]);
});

test('a file round-trips, and text that is not a whole bitmap is refused', () => {
  const b = set(blank(8, 8), 2, 5, true);
  assert.deepEqual(read(write(b)), b);
  assert.equal(read('{not json'), null);
  assert.equal(read(JSON.stringify({ type: 'monochrome_packed', width: 128, height: 64, data: new Array(944).fill(0) })), null);   // the short file that ships in assets/bitmaps
  assert.equal(read(JSON.stringify({ type: 'other', width: 8, height: 1, data: [0] })), null);
});
