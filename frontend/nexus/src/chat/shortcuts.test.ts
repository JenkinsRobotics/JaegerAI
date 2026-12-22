import { test } from 'node:test';
import assert from 'node:assert/strict';
import { matchShortcut, shortcutList, shortcutLabel, platformFor, handleShortcut, installShortcuts, type KeyLike, type ShortcutHandlers } from './shortcuts.ts';

const key = (k: Partial<KeyLike>): KeyLike => ({ key: '', metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, ...k });

test('new chat, focus composer, help and stop are matched on their keys, on either platform key', () => {
  assert.equal(matchShortcut(key({ key: 'k', metaKey: true })), 'new-chat');
  assert.equal(matchShortcut(key({ key: 'K', ctrlKey: true })), 'new-chat');
  assert.equal(matchShortcut(key({ key: 'l', metaKey: true })), 'focus-composer');
  assert.equal(matchShortcut(key({ key: 'l', ctrlKey: true })), 'focus-composer');
  assert.equal(matchShortcut(key({ key: '/', ctrlKey: true })), 'toggle-help');
  assert.equal(matchShortcut(key({ key: 'r', metaKey: true, shiftKey: true })), 'toggle-review');
  assert.equal(matchShortcut(key({ key: 'R', ctrlKey: true, shiftKey: true })), 'toggle-review');
  assert.equal(matchShortcut(key({ key: 't', metaKey: true, shiftKey: true })), 'toggle-tasks');
  assert.equal(matchShortcut(key({ key: 'T', ctrlKey: true, shiftKey: true })), 'toggle-tasks');
  assert.equal(matchShortcut(key({ key: 'Escape' })), 'stop');
});

test('plain keys, shifted chords, alt chords, other mod chords and IME composition are not shortcuts', () => {
  assert.equal(matchShortcut(key({ key: 'Enter' })), null);
  assert.equal(matchShortcut(key({ key: 'k' })), null);
  assert.equal(matchShortcut(key({ key: 'k', metaKey: true, shiftKey: true })), null);
  assert.equal(matchShortcut(key({ key: 'k', metaKey: true, altKey: true })), null);
  assert.equal(matchShortcut(key({ key: 'Escape', ctrlKey: true })), null);
  assert.equal(matchShortcut(key({ key: 'r', metaKey: true })), null);
  assert.equal(matchShortcut(key({ key: ' ', ctrlKey: true })), null);
  assert.equal(matchShortcut(key({ key: 'Escape', isComposing: true })), null);
});

test('labels follow the platform', () => {
  assert.equal(platformFor('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)'), 'mac');
  assert.equal(platformFor('Mozilla/5.0 (Windows NT 10.0; Win64; x64)'), 'other');
  assert.equal(platformFor(undefined, 'MacIntel'), 'mac');
  assert.deepEqual(shortcutList('mac').map((s) => s.keys), ['⌘K', '⌘L', 'Esc', '⌘⇧R', '⌘⇧T', '⌘/']);
  assert.deepEqual(shortcutList('other').map((s) => s.keys), ['Ctrl+K', 'Ctrl+L', 'Esc', 'Ctrl+Shift+R', 'Ctrl+Shift+T', 'Ctrl+/']);
  assert.equal(shortcutLabel('stop', 'mac'), shortcutLabel('stop', 'other'));
});

test('a handler runs for its shortcut only, and the listener is removable', () => {
  const calls: string[] = [];
  const handlers: ShortcutHandlers = { 'new-chat': () => calls.push('new'), stop: () => calls.push('stop') };
  assert.equal(handleShortcut(key({ key: 'k', metaKey: true }), handlers), true);
  assert.equal(handleShortcut(key({ key: 'l', ctrlKey: true }), handlers), false); // no handler for focus
  assert.equal(handleShortcut(key({ key: 'Escape' }), handlers), true);
  assert.equal(handleShortcut(key({ key: 'a' }), handlers), false);
  assert.deepEqual(calls, ['new', 'stop']);

  const reg: { fn: ((e: KeyLike) => void) | null } = { fn: null };
  let removed = 0;
  const target = {
    addEventListener: (_: 'keydown', fn: (e: KeyLike) => void) => { reg.fn = fn; },
    removeEventListener: (_: 'keydown', fn: (e: KeyLike) => void) => { if (fn === reg.fn) removed++; },
  };
  const uninstall = installShortcuts(target, handlers);
  assert.ok(reg.fn);
  let prevented = 0;
  reg.fn!({ ...key({ key: 'k', ctrlKey: true }), preventDefault: () => prevented++ });
  assert.equal(prevented, 1);
  reg.fn!(key({ key: 'x' }));
  assert.deepEqual(calls, ['new', 'stop', 'new']);
  uninstall();
  assert.equal(removed, 1);
});
