import assert from 'node:assert/strict';
import { test } from 'vitest';
import { closePlayer, control, openPlayer, popOut, Refused, type Player } from './players.ts';

type Sent = { path: string; method: string; body: unknown };
function stub(answer: (sent: Sent) => { status?: number; data?: unknown } | Error) {
  const sent: Sent[] = [];
  globalThis.fetch = (async (path: string, init?: RequestInit) => {
    const one = { path, method: init?.method ?? 'GET', headers: init?.headers, body: init?.body ? JSON.parse(String(init.body)) : undefined };
    sent.push(one);
    const a = answer(one);
    if (a instanceof Error) throw a;
    return new Response(JSON.stringify(a.data ?? {}), { status: a.status ?? 200 });
  }) as typeof fetch;
  return sent;
}
const PLAYER: Player = { id: 'p1', look: 'orbs', size: 64, fps: 30, viewer: 'http://127.0.0.1:1/view/index.html?token=t', status: '', offers: { emotions: [], reactions: [], actions: [] } };

test('opening a player sends the look, the size and the rate', async () => {
  const sent = stub(() => ({ data: PLAYER }));
  assert.deepEqual(await openPlayer('orbs', 64), PLAYER);
  assert.deepEqual(sent, [{ path: 'players', method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Jaeger-Request': '1' }, body: { look: 'orbs', size: 64, fps: 30 } }]);
});

test('a refusal carries the sentence the app gave', async () => {
  stub(() => ({ status: 409, data: { error: '4 players are open, which is the most at once. Close one first.' } }));
  await assert.rejects(openPlayer('orbs', 64), (e: unknown) => e instanceof Refused && e.message.includes('Close one first'));
});

test('an app that is not answering says so plainly', async () => {
  stub(() => new TypeError('fetch failed'));
  await assert.rejects(closePlayer('p1'), (e: unknown) => e instanceof Refused && e.message === 'Jaeger AI is not answering.');
});

test('a command and a close name the player', async () => {
  const sent = stub(() => ({ data: { ok: true } }));
  await control('p1', 'emotion', 'joy'); await closePlayer('p1');
  assert.deepEqual(sent.map(s => [s.path, s.body]), [['players/p1/control', { op: 'emotion', value: 'joy' }], ['players/p1/close', {}]]);
});

test('popping out opens a browser window only when the app has no window of its own', async () => {
  const opened: string[] = [];
  (globalThis as { window?: unknown }).window = { open: (url: string) => { opened.push(url); } };
  stub(() => ({ data: { native: true } })); await popOut(PLAYER);
  assert.deepEqual(opened, []);
  stub(() => ({ data: { native: false } })); await popOut(PLAYER);
  assert.deepEqual(opened, [PLAYER.viewer]);
});
