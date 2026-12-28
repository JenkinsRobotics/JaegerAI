import test from 'node:test';
import assert from 'node:assert/strict';
import { openChatMachineStatusSheet } from './chat-machine-status-action.ts';

test('chat machine status click dispatches jaeger:open-status for the machines section', () => {
  const target = new EventTarget();
  const previous = (globalThis as { window?: unknown }).window;
  (globalThis as { window?: unknown }).window = target;
  const seen: unknown[] = [];
  target.addEventListener('jaeger:open-status', (event) => {
    seen.push((event as CustomEvent).detail);
  });
  try {
    openChatMachineStatusSheet();
  } finally {
    (globalThis as { window?: unknown }).window = previous;
  }
  assert.equal(seen.length, 1);
  assert.deepEqual(seen[0], { section: 'machines' });
});
