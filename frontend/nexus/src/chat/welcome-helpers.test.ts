import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  FALLBACK_ROWS,
  TOUR_ROW,
  WELCOME_DISMISSED_KEY,
  actionLabel,
  isWelcomeDismissed,
  setWelcomeDismissed,
  welcomeRows,
  welcomeStorage,
  type WelcomeStorage,
} from './welcome-helpers.ts';

function memoryStorage(initial: Record<string, string> = {}): WelcomeStorage & { data: Map<string, string> } {
  const data = new Map(Object.entries(initial));
  return {
    data,
    getItem: (key) => data.get(key) ?? null,
    setItem: (key, value) => void data.set(key, String(value)),
    removeItem: (key) => void data.delete(key),
  };
}

test('with no suggestions the card is Hermes\'s three rows, the last of them the tour', () => {
  assert.deepEqual(welcomeRows([], 'Jaeger'), [...FALLBACK_ROWS]);
  assert.deepEqual(
    welcomeRows(['', '   '], 'Jaeger').map((row) => row.title),
    ['Turn a video into a page', 'Keep me updated weekly', 'Show me around again'],
  );
  assert.deepEqual(FALLBACK_ROWS.map((row) => [row.glyph, row.title, row.line]), [
    ['document', 'Turn a video into a page', 'A useful way to save what you learn'],
    ['routine', 'Keep me updated weekly', 'Let a routine follow a topic for you'],
    ['refresh', 'Show me around again', 'Reopen the product introduction'],
  ]);
  assert.equal(TOUR_ROW.kind, 'tour');
});

test('Jaeger\'s suggestions fill the Try rows and the tour stays the last row', () => {
  const rows = welcomeRows(['Summarize what changed recently', 'Plan the next work session', 'Explain a file or a project'], 'Jaeger');
  assert.equal(rows.length, 3);
  assert.deepEqual(
    rows.map((row) => [row.kind, row.title, row.line, row.glyph]),
    [
      ['suggestion', 'Summarize what changed recently', 'Ask Jaeger about this', 'document'],
      ['suggestion', 'Plan the next work session', 'Ask Jaeger about this', 'routine'],
      ['tour', 'Show me around again', 'Reopen the product introduction', 'refresh'],
    ],
  );
  assert.equal(welcomeRows(['One suggestion'], 'Jaeger').length, 2);
});

test('the action label is Try for a suggestion and Open for the tour', () => {
  assert.equal(actionLabel('suggestion'), 'Try');
  assert.equal(actionLabel('tour'), 'Open');
  for (const row of welcomeRows(['A', 'B'], 'Jaeger')) assert.equal(actionLabel(row.kind), row.kind === 'tour' ? 'Open' : 'Try');
});

test('the welcome is dismissed only once the key says so', () => {
  const store = memoryStorage();
  assert.equal(isWelcomeDismissed(store), false);
  assert.equal(isWelcomeDismissed(null), false);
  assert.equal(isWelcomeDismissed(memoryStorage({ [WELCOME_DISMISSED_KEY]: '0' })), false);
  assert.equal(isWelcomeDismissed(memoryStorage({ [WELCOME_DISMISSED_KEY]: '1' })), true);
  assert.equal(isWelcomeDismissed(memoryStorage({ 'other': '1' })), false);
});

test('dismissing records the key and a reset removes it', () => {
  const store = memoryStorage();
  setWelcomeDismissed(store, true);
  assert.equal(store.data.get(WELCOME_DISMISSED_KEY), '1');
  assert.equal(isWelcomeDismissed(store), true);
  setWelcomeDismissed(store, false);
  assert.equal(store.data.has(WELCOME_DISMISSED_KEY), false);
  assert.equal(isWelcomeDismissed(store), false);
});

test('a missing or failing storage neither throws nor pretends to remember', () => {
  assert.doesNotThrow(() => setWelcomeDismissed(null, true));
  assert.doesNotThrow(() => setWelcomeDismissed(null, false));
  assert.equal(isWelcomeDismissed(null), false);
  const broken = { getItem: () => { throw new Error('blocked'); }, setItem: () => { throw new Error('blocked'); }, removeItem: () => { throw new Error('blocked'); } };
  assert.equal(isWelcomeDismissed(broken), false);
  assert.doesNotThrow(() => setWelcomeDismissed(broken, true));
  const store = welcomeStorage();
  assert.ok(store === null || typeof store.getItem === 'function');
});

test('welcomeStorage returns the browser store when there is one, and nothing otherwise', () => {
  const saved = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: memoryStorage({ [WELCOME_DISMISSED_KEY]: '1' }) });
  try {
    assert.equal(isWelcomeDismissed(welcomeStorage()), true);
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: 'not a function' } });
    assert.equal(welcomeStorage(), null);
  } finally {
    if (saved) Object.defineProperty(globalThis, 'localStorage', saved);
    else delete (globalThis as { localStorage?: unknown }).localStorage;
  }
  assert.equal(welcomeStorage() === null || typeof welcomeStorage()?.getItem === 'function', true);
});
