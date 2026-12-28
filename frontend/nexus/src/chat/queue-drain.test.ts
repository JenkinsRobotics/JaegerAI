import test from 'node:test';
import assert from 'node:assert/strict';
import { decideQueueDrain, type DrainInput, type DrainRowLike } from './queue-drain.ts';
import { ComposerDraftStore, type QueuedMessage, type StorageLike } from './composer-store.ts';
import { loadQueuedMessages, loadStoredQueue, queueStorageKey } from './queuedMessagesStorage.ts';

function memoryStorage(): StorageLike & { map: Map<string, string> } {
  const map = new Map<string, string>();
  return {
    map,
    getItem: (k) => map.get(k) ?? null,
    setItem: (k, v) => { map.set(k, v); },
    removeItem: (k) => { map.delete(k); },
  };
}

const q = (sid: string, prompt: string): QueuedMessage => ({ sid, prompt, images: [] });
const historyAssistant: DrainRowLike = { kind: 'message', id: 'h2', role: 'assistant' };
const historyUser: DrainRowLike = { kind: 'message', id: 'h1', role: 'user' };

function input(over: Partial<DrainInput> = {}): DrainInput {
  return {
    head: { sid: 'sess-a' },
    sid: 'sess-a',
    queueLength: 1,
    paused: false,
    streaming: false,
    lock: false,
    holdSend: false,
    draining: false,
    inFlight: false,
    last: historyAssistant,
    awaiting: null,
    queuedAfterRowId: null,
    ...over,
  };
}

test('D1 idle reload: restored queue with kind message history and awaiting=null drains once idle and ready', () => {
  const d = decideQueueDrain(input());
  assert.equal(d.drain, true);
  assert.deepEqual(decideQueueDrain(input({ last: historyUser })), { drain: true, pause: false, nextAwaiting: null, nextQueuedAfterRowId: null });
  // Completed live reply with no anchor (turn finished while the page was reloading) also drains.
  assert.equal(decideQueueDrain(input({ last: { kind: 'reply', id: 'reply:r1', requestId: 'r1', status: 'complete' } })).drain, true);
  // Several restored items: after the head, the next waits for the head's reply.
  const many = decideQueueDrain(input({ queueLength: 2 }));
  assert.deepEqual(many, { drain: true, pause: false, nextAwaiting: '__pending__', nextQueuedAfterRowId: 'h2' });
});

test('D1 idle reload: waits while not ready (offline/sending, chat opening, history not loaded, in flight)', () => {
  assert.equal(decideQueueDrain(input({ lock: true })).drain, false);
  assert.equal(decideQueueDrain(input({ holdSend: true })).drain, false);
  assert.equal(decideQueueDrain(input({ last: undefined })).drain, false);
  assert.equal(decideQueueDrain(input({ draining: true })).drain, false);
  assert.equal(decideQueueDrain(input({ inFlight: true })).drain, false);
  assert.equal(decideQueueDrain(input({ head: undefined })).drain, false);
  assert.equal(decideQueueDrain(input({ head: { sid: 'other' } })).drain, false);
});

test('D1 idle reload: a stopped or failed last turn pauses instead of auto-sending', () => {
  assert.deepEqual(decideQueueDrain(input({ last: { kind: 'reply', id: 'reply:r1', requestId: 'r1', status: 'stopped' } })), { drain: false, pause: true });
  assert.deepEqual(decideQueueDrain(input({ last: { kind: 'failed', id: 'f1' } })), { drain: false, pause: true });
  assert.deepEqual(decideQueueDrain(input({ last: { kind: 'message', id: 'h3', role: 'assistant', error: 'boom' } })), { drain: false, pause: true });
});

test('D1 mid-turn reload: restored queue waits while busy/streaming and drains when the turn finishes', () => {
  // Reload while the turn is still running: snapshot reports running, anchor effect sets __pending__.
  assert.equal(decideQueueDrain(input({ streaming: true, last: historyUser })).drain, false);
  assert.equal(decideQueueDrain(input({ streaming: true, awaiting: '__pending__', queuedAfterRowId: 'h1' })).drain, false);
  // Turn finishes live: a completed reply row is appended.
  const done = decideQueueDrain(input({ awaiting: '__pending__', queuedAfterRowId: 'h1', last: { kind: 'reply', id: 'reply:r2', requestId: 'r2', status: 'complete' } }));
  assert.equal(done.drain, true);
  // Anchored on a specific request id.
  assert.equal(decideQueueDrain(input({ awaiting: 'r2', last: { kind: 'reply', id: 'reply:r2', requestId: 'r2', status: 'complete' } })).drain, true);
  assert.equal(decideQueueDrain(input({ awaiting: 'r9', last: { kind: 'reply', id: 'reply:r2', requestId: 'r2', status: 'complete' } })).drain, false);
  // Anchored queue still requires a completed reply row (original behavior).
  assert.equal(decideQueueDrain(input({ awaiting: '__pending__', queuedAfterRowId: 'h1', last: historyAssistant })).drain, false);
});

test('N2 failed delivery pauses the queue, persists the pause, and survives reload paused', async () => {
  const drafts = memoryStorage();
  const queue = memoryStorage();
  const store = new ComposerDraftStore(drafts, queue);
  const head = q('sess-a', 'follow up');
  store.patch('sess-a', { queue: [head] });
  assert.equal(await store.deliverHead(head, async () => false), false);
  assert.equal(store.get('sess-a').queuePaused, true);
  assert.equal(loadStoredQueue('sess-a', queue).paused, true);
  assert.deepEqual(loadQueuedMessages('sess-a', queue).map((m) => m.prompt), ['follow up']);

  await assert.rejects(store.deliverHead(head, async () => { throw new Error('disconnect'); }));
  assert.equal(loadStoredQueue('sess-a', queue).paused, true);

  // Reload: restored paused, and the drain decision refuses to auto-send it while idle.
  const reloaded = new ComposerDraftStore(drafts, queue);
  const restored = reloaded.restoreQueuedMessages('sess-a');
  assert.equal(restored.queuePaused, true);
  assert.equal(restored.queue.length, 1);
  assert.equal(decideQueueDrain(input({ paused: restored.queuePaused === true })).drain, false);

  // User edits or removes the paused item: Composer clears the pause; persisted as unpaused.
  reloaded.setQueuePaused('sess-a', false);
  assert.equal(loadStoredQueue('sess-a', queue).paused, false);
  assert.equal(decideQueueDrain(input({ paused: false })).drain, true);
});

test('N2 pause from Stop or a stopped reply is persisted; legacy array payloads load unpaused', () => {
  const queue = memoryStorage();
  const store = new ComposerDraftStore(memoryStorage(), queue);
  store.patch('sess-b', { queue: [q('sess-b', 'later')] });
  store.setQueuePaused('sess-b', true);
  assert.equal(loadStoredQueue('sess-b', queue).paused, true);
  // Emptying the queue removes the key, pause included.
  store.patch('sess-b', { queue: [] });
  assert.equal(queue.map.has(queueStorageKey('sess-b')), false);

  queue.setItem(queueStorageKey('legacy'), JSON.stringify([{ sid: 'legacy', prompt: 'old', images: [] }]));
  const legacy = new ComposerDraftStore(memoryStorage(), queue).get('legacy');
  assert.deepEqual(legacy.queue.map((m) => m.prompt), ['old']);
  assert.equal(Boolean(legacy.queuePaused), false);
});

test('N1 adopt() with a non-empty target leaves no orphaned __default__ queue and pins sids', () => {
  const queue = memoryStorage();
  const store = new ComposerDraftStore(memoryStorage(), queue);
  store.patch(null, { queue: [q('', 'early')] });
  store.patch('sess-t', { queue: [q('sess-t', 'target-own')], text: 'target draft' });
  store.adopt('sess-t');
  assert.deepEqual(store.get('sess-t').queue.map((m) => [m.sid, m.prompt]), [['sess-t', 'target-own'], ['sess-t', 'early']]);
  assert.equal(store.get('sess-t').text, 'target draft');
  assert.equal(queue.map.has(queueStorageKey(null)), false);
  assert.deepEqual(store.get(null).queue, []);

  // Reload, then a later blank chat reads the default key: nothing leaks back.
  const reloaded = new ComposerDraftStore(memoryStorage(), queue);
  assert.deepEqual(reloaded.get(null).queue, []);
  assert.deepEqual(reloaded.get('sess-t').queue.map((m) => m.sid), ['sess-t', 'sess-t']);
});

test('N1 adopt() with an empty target moves the queue; default-key items never carry sid __default__', () => {
  const queue = memoryStorage();
  const store = new ComposerDraftStore(memoryStorage(), queue);
  store.patch(null, { queue: [q('', 'early')] });
  store.adopt('sess-fresh');
  assert.deepEqual(store.get('sess-fresh').queue.map((m) => [m.sid, m.prompt]), [['sess-fresh', 'early']]);
  assert.equal(queue.map.has(queueStorageKey(null)), false);

  // A pre-session queue that is restored before any chat opens is pinned to '' (Composer compares sid ?? '').
  const queue2 = memoryStorage();
  const s1 = new ComposerDraftStore(memoryStorage(), queue2);
  s1.patch(null, { queue: [q('', 'typed early')] });
  const s2 = new ComposerDraftStore(memoryStorage(), queue2);
  const early = s2.get(null).queue;
  assert.equal(early[0]?.sid, '');
  assert.equal(decideQueueDrain(input({ head: { sid: early[0]!.sid }, sid: '' })).drain, true);
});

test('D2 reload while waiting_approval: restored queue waits, then drains once the approval resolves and the turn finishes', () => {
  // Reload while the turn waits for approval: not streaming, awaiting null, last row is the user message.
  assert.equal(decideQueueDrain(input({ awaitingApproval: true, last: historyUser })).drain, false);
  assert.equal(decideQueueDrain(input({ awaitingApproval: true })).drain, false);
  // Approval resolves and the turn keeps running: still busy.
  assert.equal(decideQueueDrain(input({ streaming: true, awaiting: '__pending__', queuedAfterRowId: 'h1', last: historyUser })).drain, false);
  // Turn completes live: anchored on the running turn, completed reply drains the head.
  assert.equal(decideQueueDrain(input({ awaitingApproval: false, awaiting: '__pending__', queuedAfterRowId: 'h1', last: { kind: 'reply', id: 'reply:r3', requestId: 'r3', status: 'complete' } })).drain, true);
  // Approval resolves with the session idle again and no anchor: unanchored idle drain.
  assert.equal(decideQueueDrain(input({ awaitingApproval: false, last: historyAssistant })).drain, true);
  // A paused queue still does not drain after the approval clears.
  assert.equal(decideQueueDrain(input({ awaitingApproval: false, paused: true })).drain, false);
});

test('D2 reload with an open approval/clarification request: restored queue waits until the request clears', () => {
  // Composer passes awaitingApproval = turnState === 'waiting_approval' || openRequest !== null.
  const openRequest = { requestId: 'req-approve' };
  const busy = (turnState: string | null, req: unknown) => turnState === 'waiting_approval' || req !== null;
  assert.equal(decideQueueDrain(input({ awaitingApproval: busy(null, openRequest), last: historyUser })).drain, false);
  assert.equal(decideQueueDrain(input({ awaitingApproval: busy('waiting_approval', null), last: historyUser })).drain, false);
  assert.equal(decideQueueDrain(input({ awaitingApproval: busy(null, null), last: historyUser })).drain, true);
  // Anchored queue also waits while an approval is open.
  assert.equal(decideQueueDrain(input({ awaitingApproval: true, awaiting: 'r2', last: { kind: 'reply', id: 'reply:r2', requestId: 'r2', status: 'complete' } })).drain, false);
});

test('D2 Composer wires waiting_approval and openRequest into the drain decision and anchor', async () => {
  const { readFileSync } = await import('node:fs');
  const src = readFileSync(new URL('./Composer.tsx', import.meta.url), 'utf8');
  assert.ok(src.includes("const awaitingApproval = state.turnState === 'waiting_approval' || state.openRequest !== null;"));
  assert.ok(src.includes('awaitingApproval,'));
  assert.ok(src.includes("else if (awaitingApproval && !paused && !awaiting.current) {"));
});

test('N4 adopt() merge keeps the queue paused when the pre-session queue was paused', () => {
  const queue = memoryStorage();
  const store = new ComposerDraftStore(memoryStorage(), queue);
  store.patch(null, { queue: [q('', 'early')] });
  store.setQueuePaused(null, true);
  store.patch('sess-p', { queue: [q('sess-p', 'target-own')] });
  store.adopt('sess-p');
  assert.deepEqual(store.get('sess-p').queue.map((m) => [m.sid, m.prompt]), [['sess-p', 'target-own'], ['sess-p', 'early']]);
  assert.equal(store.get('sess-p').queuePaused, true);
  assert.equal(loadStoredQueue('sess-p', queue).paused, true);

  // Target paused, early not paused: stays paused.
  const queue2 = memoryStorage();
  const s2 = new ComposerDraftStore(memoryStorage(), queue2);
  s2.patch(null, { queue: [q('', 'early2')] });
  s2.patch('sess-q', { queue: [q('sess-q', 'own')] });
  s2.setQueuePaused('sess-q', true);
  s2.adopt('sess-q');
  assert.equal(s2.get('sess-q').queuePaused, true);

  // Neither paused: merged queue stays unpaused.
  const queue3 = memoryStorage();
  const s3 = new ComposerDraftStore(memoryStorage(), queue3);
  s3.patch(null, { queue: [q('', 'early3')] });
  s3.patch('sess-r', { queue: [q('sess-r', 'own')] });
  s3.adopt('sess-r');
  assert.equal(Boolean(s3.get('sess-r').queuePaused), false);
});
