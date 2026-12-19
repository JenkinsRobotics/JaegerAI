import test from 'node:test';
import assert from 'node:assert/strict';
import { ComposerDraftStore, type StorageLike } from './composer-store.ts';

function memoryStorage(): StorageLike {
  const map = new Map<string, string>();
  return {
    getItem: (k) => map.get(k) ?? null,
    setItem: (k, v) => { map.set(k, v); },
    removeItem: (k) => { map.delete(k); },
  };
}

test('ComposerDraftStore isolates drafts per thread and persists across reload via sessionStorage', () => {
  const storage = memoryStorage();
  const store1 = new ComposerDraftStore(storage);

  store1.patch('thread-a', {
    text: 'Draft survives reflow',
    selectionStart: 6,
    selectionEnd: 14,
    modelOverride: 'mimo-v2.6:9b',
    effortOverride: 'high',
    images: ['data:image/png;base64,abc'],
    docs: [{ name: 'notes.md', body: 'hello' }],
  });
  store1.patch('thread-b', { text: 'Other thread draft' });

  assert.equal(store1.get('thread-a').text, 'Draft survives reflow');
  assert.equal(store1.get('thread-a').images.length, 1);
  assert.equal(store1.get('thread-b').text, 'Other thread draft');

  // Simulate full WebView reload: new store instance reading same sessionStorage
  const store2 = new ComposerDraftStore(storage);
  const restoredA = store2.get('thread-a');
  assert.equal(restoredA.text, 'Draft survives reflow');
  assert.equal(restoredA.selectionStart, 6);
  assert.equal(restoredA.selectionEnd, 14);
  assert.equal(restoredA.modelOverride, 'mimo-v2.6:9b');
  assert.equal(restoredA.effortOverride, 'high');
  assert.equal(store2.get('thread-b').text, 'Other thread draft');
});

test('ComposerDraftStore clearSent resets text and attachments while preserving model/effort overrides', () => {
  const storage = memoryStorage();
  const store = new ComposerDraftStore(storage);
  let notifications = 0;
  const unsub = store.subscribe(() => { notifications++; });

  store.patch('thread-x', {
    text: 'Send me',
    images: ['data:image/png;base64,xyz'],
    docs: [{ name: 'a.txt', body: '123' }],
    modelOverride: 'auto',
    effortOverride: 'medium',
  });
  store.clearSent('thread-x');
  unsub();

  const after = store.get('thread-x');
  assert.equal(after.text, '');
  assert.equal(after.images.length, 0);
  assert.equal(after.docs.length, 0);
  assert.equal(after.modelOverride, 'auto');
  assert.equal(after.effortOverride, 'medium');
  assert.ok(notifications >= 2);
});

