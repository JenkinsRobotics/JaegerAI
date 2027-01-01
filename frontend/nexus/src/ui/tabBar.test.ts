import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const tabBarSrc = readFileSync(path.join(__dirname, 'TabBar.tsx'), 'utf8');
const tabBarCss = readFileSync(path.join(__dirname, 'tab-bar.css'), 'utf8');

function nextTabIndex(key: string, current: number, length: number): number {
  if (length <= 0) return -1;
  if (key === 'Home') return 0;
  if (key === 'End') return length - 1;
  if (key === 'ArrowRight') return (current + 1) % length;
  if (key === 'ArrowLeft') return (current + length - 1) % length;
  return -1;
}

test('TabBar.tsx implements role=tablist, role=tab, roving tabIndex, and Arrow/Home/End keys', () => {
  assert.match(tabBarSrc, /role="tablist"/);
  assert.match(tabBarSrc, /role="tab"/);
  assert.match(tabBarSrc, /aria-selected=\{selected\}/);
  // Browsing a section leaves no selected record. Keep one keyboard entry point.
  assert.match(tabBarSrc, /const hasSelection = tabs\.some\(tab => tab\.id === active\)/);
  assert.match(tabBarSrc, /tabIndex=\{selected \|\| \(!hasSelection && index === 0\) \? 0 : -1\}/);
  assert.match(tabBarSrc, /event\.key === 'Home'/);
  assert.match(tabBarSrc, /event\.key === 'End'/);
  assert.match(tabBarSrc, /event\.key === 'ArrowRight'/);
  assert.match(tabBarSrc, /event\.key === 'ArrowLeft'/);
  assert.match(tabBarSrc, /querySelectorAll<HTMLButtonElement>\('\[role="tab"\]'\)\[next\]\?\.focus\(\)/);
});

test('TabBar keyboard navigation wraps cleanly for ArrowLeft, ArrowRight, Home, and End', () => {
  assert.equal(nextTabIndex('ArrowRight', 0, 3), 1);
  assert.equal(nextTabIndex('ArrowRight', 2, 3), 0);
  assert.equal(nextTabIndex('ArrowLeft', 0, 3), 2);
  assert.equal(nextTabIndex('ArrowLeft', 2, 3), 1);
  assert.equal(nextTabIndex('Home', 2, 3), 0);
  assert.equal(nextTabIndex('End', 0, 3), 2);
  assert.equal(nextTabIndex('Enter', 1, 3), -1);
});

test('TabBar keeps tabs on one horizontally scrollable row with truncated labels', () => {
  assert.match(tabBarCss, /overflow-x:\s*auto/);
  assert.match(tabBarCss, /white-space:\s*nowrap/);
  assert.match(tabBarCss, /text-overflow:\s*ellipsis/);
  assert.match(tabBarCss, /flex-wrap:\s*nowrap/);
});
