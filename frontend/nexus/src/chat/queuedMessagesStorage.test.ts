import test from 'node:test';
import assert from 'node:assert/strict';
import { ComposerDraftStore, type QueuedMessage, type StorageLike } from './composer-store.ts';
import {
  QUEUE_STORAGE_PREFIX,
  clearQueuedMessages,
  loadQueuedMessages,
  queueStorageKey,
  sanitizeQueuedMessages,
  saveQueuedMessages,
} from './queuedMessagesStorage.ts';

function memoryStorage(seed: Record<string, string> = {}): StorageLike & { map: Map<string, string> } {
  const map = new Map<string, string>(Object.entries(seed));
  return {
    map,
    getItem: (k) => map.get(k) ?? null,
    setItem: (k, v) => { map.set(k, v); },
    removeItem: (k) => { map.delete(k); },
  };
}

function throwingStorage(): StorageLike {
  const boom = () => { throw new Error('QuotaExceededError'); };
  return { getItem: boom, setItem: boom, removeItem: boom };
}

const q = (sid: string, prompt: string, extra: Partial<QueuedMessage> = {}): QueuedMessage => ({ sid, prompt, images: [], ...extra });

test('BUG-015: queued messages survive a reload/remount for the same session', () => {
  const drafts = memoryStorage();
  const queue = memoryStorage();
  const before = new ComposerDraftStore(drafts, queue);
  before.patch('sess-a', { queue: [q('sess-a', 'first', { inputId: 'in_1', images: ['data:image/png;base64,AA'] }), q('sess-a', 'second')] });

  assert.equal(queue.map.has(queueStorageKey('sess-a')), true);
  assert.equal(queueStorageKey('sess-a'), QUEUE_STORAGE_PREFIX + 'sess-a');

  // Simulate a browser/WebView reload: fresh store instances over the same storage.
  const after = new ComposerDraftStore(drafts, queue);
  after.restoreQueuedMessages('sess-a');
  const restored = after.get('sess-a').queue;
  assert.deepEqual(restored.map((m) => m.prompt), ['first', 'second']);
  assert.equal(restored[0]?.inputId, 'in_1');
  assert.deepEqual(restored[0]?.images, ['data:image/png;base64,AA']);
  assert.equal(restored[0]?.sid, 'sess-a');
});

test('BUG-015: queues stay isolated per session and switching never clobbers another session', () => {
  const drafts = memoryStorage();
  const queue = memoryStorage();
  const store = new ComposerDraftStore(drafts, queue);
  store.patch('sess-a', { queue: [q('sess-a', 'A1')] });
  store.patch('sess-b', { queue: [q('sess-b', 'B1'), q('sess-b', 'B2')] });

  // Switch A -> B -> A within one page lifetime.
  store.restoreQueuedMessages('sess-b');
  store.restoreQueuedMessages('sess-a');
  assert.deepEqual(store.get('sess-a').queue.map((m) => m.prompt), ['A1']);
  assert.deepEqual(store.get('sess-b').queue.map((m) => m.prompt), ['B1', 'B2']);

  // Reload, then open B first, then A: each session gets only its own queue.
  const reloaded = new ComposerDraftStore(drafts, queue);
  reloaded.restoreQueuedMessages('sess-b');
  assert.deepEqual(reloaded.get('sess-b').queue.map((m) => m.prompt), ['B1', 'B2']);
  reloaded.restoreQueuedMessages('sess-a');
  assert.deepEqual(reloaded.get('sess-a').queue.map((m) => m.prompt), ['A1']);
  assert.deepEqual(reloaded.get('sess-c').queue, []);

  // Emptying A leaves B's stored queue untouched.
  reloaded.patch('sess-a', { queue: [] });
  assert.equal(queue.map.has(queueStorageKey('sess-a')), false);
  assert.deepEqual(loadQueuedMessages('sess-b', queue).map((m) => m.prompt), ['B1', 'B2']);
});

test('BUG-015: drain, edit and cancel/remove clear items from storage, removing the key when empty', async () => {
  const drafts = memoryStorage();
  const queue = memoryStorage();
  const store = new ComposerDraftStore(drafts, queue);
  const one = q('s', 'one');
  const two = q('s', 'two');
  const three = q('s', 'three');
  store.patch('s', { queue: [one, two, three] });

  // Drain (auto-submit of the head after the reply completes).
  assert.equal(await store.deliverHead(one, async () => true), true);
  assert.deepEqual(loadQueuedMessages('s', queue).map((m) => m.prompt), ['two', 'three']);

  // Failed delivery keeps the item queued and stored.
  assert.equal(await store.deliverHead(two, async () => false), false);
  assert.deepEqual(loadQueuedMessages('s', queue).map((m) => m.prompt), ['two', 'three']);

  // Edit moves an item back to the draft and removes it from the queue.
  store.update('s', (prev) => ({ ...prev, text: two.prompt, queue: prev.queue.filter((m) => m !== two) }));
  assert.deepEqual(loadQueuedMessages('s', queue).map((m) => m.prompt), ['three']);

  // Cancel/remove (×) of the last item removes the storage key.
  store.update('s', (prev) => ({ ...prev, queue: prev.queue.filter((m) => m !== three) }));
  assert.equal(queue.map.has(queueStorageKey('s')), false);

  // Steer sends the current draft as guidance and leaves queued items alone; storage mirrors that.
  store.patch('s', { queue: [q('s', 'kept')], text: 'guidance' });
  store.clearSent('s');
  assert.deepEqual(loadQueuedMessages('s', queue).map((m) => m.prompt), ['kept']);

  // Reload after everything was removed shows an empty queue.
  store.patch('s', { queue: [] });
  const reloaded = new ComposerDraftStore(drafts, queue);
  assert.deepEqual(reloaded.get('s').queue, []);
});

test('BUG-015: adopting the pre-session draft moves its stored queue onto the new session', () => {
  const drafts = memoryStorage();
  const queue = memoryStorage();
  const store = new ComposerDraftStore(drafts, queue);
  store.patch(null, { queue: [q('', 'early')] });
  assert.equal(queue.map.has(queueStorageKey(null)), true);
  store.adopt('sess-new');
  assert.equal(queue.map.has(queueStorageKey(null)), false);
  assert.deepEqual(loadQueuedMessages('sess-new', queue).map((m) => [m.sid, m.prompt]), [['sess-new', 'early']]);
});

test('BUG-015: corrupt JSON, invalid entries and throwing storage degrade gracefully', () => {
  const corrupt = memoryStorage({ [queueStorageKey('bad')]: '{not json' });
  assert.deepEqual(loadQueuedMessages('bad', corrupt), []);
  const store = new ComposerDraftStore(memoryStorage(), corrupt);
  assert.deepEqual(store.get('bad').queue, []);

  const wrongShape = memoryStorage({ [queueStorageKey('obj')]: JSON.stringify({ nope: true }) });
  assert.deepEqual(loadQueuedMessages('obj', wrongShape), []);

  const mixed = memoryStorage({
    [queueStorageKey('mix')]: JSON.stringify([
      null, 42, 'str', { prompt: 7 }, { prompt: '   ' },
      { sid: 'other', prompt: 'ok', images: ['a', 3, null] , inputId: 'in_x' },
      { prompt: 'no images' },
    ]),
  });
  assert.deepEqual(loadQueuedMessages('mix', mixed), [
    { sid: 'mix', prompt: 'ok', images: ['a'], inputId: 'in_x' },
    { sid: 'mix', prompt: 'no images', images: [] },
  ]);
  assert.deepEqual(sanitizeQueuedMessages(undefined), []);

  const broken = throwingStorage();
  assert.deepEqual(loadQueuedMessages('x', broken), []);
  assert.doesNotThrow(() => saveQueuedMessages('x', [q('x', 'p')], broken));
  assert.doesNotThrow(() => clearQueuedMessages('x', broken));
  assert.deepEqual(loadQueuedMessages('x', null), []);
  assert.doesNotThrow(() => saveQueuedMessages('x', [q('x', 'p')], null));

  const t = new ComposerDraftStore(memoryStorage(), broken);
  assert.doesNotThrow(() => t.patch('x', { queue: [q('x', 'still in memory')] }));
  assert.deepEqual(t.get('x').queue.map((m) => m.prompt), ['still in memory']);
});
