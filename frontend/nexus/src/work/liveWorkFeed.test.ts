import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildLiveWorkSnapshotUrl,
  fetchLiveWorkSnapshot,
  type EventSourceLike,
} from '../gateway/liveWork.ts';
import { LIVE_WORK_SCHEMA, type LiveWorkSnapshot } from './liveWorkContract.ts';
import { LiveWorkEventsClient, MAX_REPLAY_WINDOW } from './liveWorkEvents.ts';
import { createLiveWorkStore } from './liveWorkStore.ts';

class FakeEventSource implements EventSourceLike {
  readonly url: string;
  readonly listeners = new Map<string, Array<(ev: { data?: string; lastEventId?: string }) => void>>();
  onerror: ((err: unknown) => void) | null = null;
  closed = false;

  constructor(url: string) {
    this.url = url;
  }

  addEventListener(type: string, listener: (ev: { data?: string; lastEventId?: string }) => void): void {
    const arr = this.listeners.get(type) ?? [];
    arr.push(listener);
    this.listeners.set(type, arr);
  }

  emit(type: string, data: unknown, lastEventId?: string): void {
    const arr = this.listeners.get(type) ?? [];
    const payload = typeof data === 'string' ? data : JSON.stringify(data);
    for (const fn of arr) fn({ data: payload, lastEventId });
  }

  triggerError(): void {
    this.onerror?.(new Error('network drop'));
  }

  close(): void {
    this.closed = true;
  }
}

function makeSnapshot(cursor: number): LiveWorkSnapshot {
  return {
    schema: LIVE_WORK_SCHEMA,
    cursor,
    generated_at: 1000 + cursor,
    health: {
      enabled: true,
      up: 2,
      degraded: 0,
      down: 0,
      off: 0,
      unknown: 0,
      modules: [],
      open_defect_count: 0,
    },
    runs: [],
    plans: [],
    receipts: [],
  };
}

test('buildLiveWorkSnapshotUrl and fetchLiveWorkSnapshot obey route contract', async () => {
  assert.equal(buildLiveWorkSnapshotUrl(), '/v1/work/live');
  assert.equal(
    buildLiveWorkSnapshotUrl({ projectId: 'proj-42', receiptsLimit: 25 }),
    '/v1/work/live?project_id=proj-42&receipts_limit=25',
  );

  let requestedUrl = '';
  const fakeFetch: typeof fetch = async (input) => {
    requestedUrl = String(input);
    return new Response(JSON.stringify({ ok: true, snapshot: makeSnapshot(7) }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  };

  const snap = await fetchLiveWorkSnapshot({ projectId: 'proj-42' }, fakeFetch);
  assert.equal(requestedUrl, '/v1/work/live?project_id=proj-42');
  assert.equal(snap.cursor, 7);
  assert.equal(snap.schema, LIVE_WORK_SCHEMA);
});

test('LiveWorkEventsClient builds after_seq URL and resyncs on gap, schema mismatch, and lossy reconnect', () => {
  const sources: FakeEventSource[] = [];
  const resyncReasons: string[] = [];
  const deltas: string[] = [];

  const client = new LiveWorkEventsClient(
    'http://127.0.0.1:8000',
    10,
    {
      onDelta: (d) => deltas.push(d.event),
      onResync: (r) => resyncReasons.push(r),
    },
    (url) => {
      const es = new FakeEventSource(url);
      sources.push(es);
      return es;
    },
  );

  assert.equal(client.buildUrl(), 'http://127.0.0.1:8000/v1/events/global?after_seq=10');
  client.start();
  assert.equal(sources.length, 1);

  // Contiguous event seq=11
  sources[0].emit(
    'work.run.finished',
    { schema: LIVE_WORK_SCHEMA, run_id: 'r1', session_id: 's1', status: 'done' },
    '11',
  );
  assert.equal(client.cursor, 11);
  assert.deepEqual(deltas, ['work.run.finished']);
  assert.deepEqual(resyncReasons, []);

  // Schema mismatch on seq=12
  sources[0].emit(
    'work.run.finished',
    { schema: 'jaeger.work.live.v0', run_id: 'r1', session_id: 's1', status: 'done' },
    '12',
  );
  assert.deepEqual(resyncReasons, ['schema_mismatch']);

  // Sequence gap 12 -> 15
  sources[0].emit(
    'work.run.finished',
    { schema: LIVE_WORK_SCHEMA, run_id: 'r2', session_id: 's1', status: 'done' },
    '15',
  );
  assert.deepEqual(resyncReasons, ['schema_mismatch', 'seq_gap']);

  // Reconnect with non-contiguous first replay -> lossy_reconnect
  sources[0].triggerError();
  sources[0].emit(
    'work.run.finished',
    { schema: LIVE_WORK_SCHEMA, run_id: 'r3', session_id: 's1', status: 'done' },
    '18',
  );
  assert.equal(resyncReasons.at(-1), 'lossy_reconnect');

  // Reconnect with >= 40 contiguous replayed events -> lossy_reconnect
  sources[0].triggerError();
  const base = client.cursor;
  for (let i = 1; i <= MAX_REPLAY_WINDOW; i++) {
    sources[0].emit('message', { seq: base + i }, String(base + i));
  }
  assert.equal(resyncReasons.at(-1), 'lossy_reconnect');

  client.close();
  assert.equal(sources[0].closed, true);
});

test('LiveWorkStore shares one SSE connection across ref-counted subscribers and resyncs cleanly', async () => {
  const sources: FakeEventSource[] = [];
  let fetchCount = 0;

  const store = createLiveWorkStore({
    origin: '',
    fetchSnapshot: async () => {
      fetchCount += 1;
      return makeSnapshot(fetchCount * 10);
    },
    createEventSource: (url) => {
      const es = new FakeEventSource(url);
      sources.push(es);
      return es;
    },
  });

  const rel1 = store.acquire();
  const rel2 = store.acquire();
  await new Promise((r) => setTimeout(r, 10));

  assert.equal(store.subscriberCount, 2);
  assert.equal(fetchCount, 1);
  assert.equal(sources.length, 1);
  assert.equal(sources[0].url, '/v1/events/global?after_seq=10');
  assert.equal(store.getState().connection, 'live');

  // Trigger seq gap -> automatic snapshot resync + new SSE stream at cursor=20
  sources[0].emit(
    'work.run.finished',
    { schema: LIVE_WORK_SCHEMA, run_id: 'r1', session_id: 's1', status: 'done' },
    '14',
  );
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(fetchCount, 2);
  assert.equal(sources.length, 2);
  assert.equal(sources[0].closed, true);
  assert.equal(sources[1].url, '/v1/events/global?after_seq=20');

  // First release keeps stream open; second release closes stream
  rel1();
  assert.equal(store.hasOpenStream, true);
  rel2();
  assert.equal(store.hasOpenStream, false);
  assert.equal(sources[1].closed, true);
});
