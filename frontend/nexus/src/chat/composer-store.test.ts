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

test('adopting the initial session keeps text and JPEG typed before a session existed', () => {
  const store = new ComposerDraftStore(memoryStorage());
  store.patch(null, { text: 'Local mobile test', images: ['data:image/jpeg;base64,AA'] });
  store.patch('sess_home', { text: 'leave this chat alone' });

  const moved = store.adopt('sess_primary');
  assert.equal(moved.text, 'Local mobile test');
  assert.deepEqual(moved.images, ['data:image/jpeg;base64,AA']);
  assert.equal(store.get('sess_primary').text, 'Local mobile test');
  assert.equal(store.get(null).text, '');
  assert.equal(store.get(null).images.length, 0);
  assert.equal(store.get('sess_home').text, 'leave this chat alone');

  store.patch(null, { text: 'second early note' });
  store.adopt('sess_home');
  assert.equal(store.get('sess_home').text, 'leave this chat alone');
  assert.equal(store.get(null).text, 'second early note');
});


test('late acceptance never erases new edits or removes a replacement queue head', async () => {
  const store = new ComposerDraftStore(null);
  const item = { sid: 'a', prompt: 'one', images: ['photo'] };
  const sent = store.patch('a', { text: 'first', queue: [item] });
  assert.equal(await store.deliverHead(item, async () => false), false);
  await assert.rejects(store.deliverHead(item, async () => { throw Error('disconnect'); }));
  assert.equal(store.get('a').queue[0], item);
  const pending = store.deliverHead(item, async () => true);
  const next = { ...item, prompt: 'two' };
  store.patch('a', { text: 'new', queue: [next] });
  store.clearSent('a', sent);
  assert.equal(await pending, true);
  assert.equal(store.get('a').text, 'new');
  assert.equal(store.get('a').queue[0], next);
  assert.equal(await store.deliverHead(next, async () => true), true);
  assert.deepEqual(store.get('a').queue, []);
});
