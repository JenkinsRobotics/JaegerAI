import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { closeStatusSheetView, openStatusSheetView } from './status-sheet-state.ts';
import { openStatusSheet } from './statusEvents.ts';

test('jaeger:open-status opens StatusSheet on the requested section and closes cleanly', () => {
  const target = new EventTarget();
  const previous = (globalThis as { window?: unknown }).window;
  (globalThis as { window?: unknown }).window = target;
  let view: import('./status-sheet-state.ts').StatusSheetView = { open: false, section: 'overview' };
  target.addEventListener('jaeger:open-status', (event) => {
    view = openStatusSheetView((event as CustomEvent).detail);
  });
  try {
    openStatusSheet({ section: 'machines' });
  } finally {
    (globalThis as { window?: unknown }).window = previous;
  }
  assert.equal(view.open, true);
  assert.equal(view.section, 'machines');
  view = closeStatusSheetView(view);
  assert.equal(view.open, false);
  assert.equal(view.section, 'machines');
});

test('main.tsx mounts StatusSheet from the open-status state', () => {
  const source = readFileSync(new URL('../main.tsx', import.meta.url), 'utf8');
  assert.match(source, /<StatusSheet/);
  assert.match(source, /open=\{statusSheetOpen\}/);
  assert.match(source, /initialSection=\{statusSheetSection\}/);
  assert.match(source, /onClose=\{\(\) => setStatusSheetOpen\(false\)\}/);
});
