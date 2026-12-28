import test from 'node:test';
import assert from 'node:assert/strict';
import {
  buildLiveWorkSnapshotUrl,
  createFetchLiveWorkStreamFactory,
  fetchLiveWorkSnapshot,
  SseFrameParser,
  type LiveWorkSseFrame,
  type LiveWorkStreamFactory,
  type LiveWorkStreamHandlers,
} from '../gateway/liveWork.ts';
import { LIVE_WORK_SCHEMA, type LiveWorkSnapshot } from './liveWorkContract.ts';
import { LiveWorkEventsClient, MAX_REPLAY_WINDOW } from './liveWorkEvents.ts';
import { createLiveWorkStore, RESYNC_LIMIT_MESSAGE } from './liveWorkStore.ts';

interface FakeStream {
  url: string;
  lastEventId: string;
  handlers: LiveWorkStreamHandlers;
  closed: boolean;
}

function createFakeStreams(): { streams: FakeStream[]; factory: LiveWorkStreamFactory } {
  const streams: FakeStream[] = [];
  const factory: LiveWorkStreamFactory = (request, handlers) => {
    const s: FakeStream = { url: request.url, lastEventId: request.lastEventId, handlers, closed: false };
    streams.push(s);
    return {
      close() {
        s.closed = true;
      },
    };
  };
  return { streams, factory };
}

function frame(event: string, data: unknown, id?: string | number): LiveWorkSseFrame {
  return {
    event,
    id: id === undefined ? '' : String(id),
    data: typeof data === 'string' ? data : JSON.stringify(data),
  };
}

function emit(stream: FakeStream, event: string, data: unknown, id?: string | number): void {
  if (stream.closed) return;
  stream.handlers.onFrame(frame(event, data, id));
}

/** Manual scheduler: records delays and runs callbacks only when flushed. */
function manualScheduler() {
  const jobs: Array<{ fn: () => void; ms: number; cancelled: boolean }> = [];
  const schedule = (fn: () => void, ms: number) => {
    const job = { fn, ms, cancelled: false };
    jobs.push(job);
    return () => {
      job.cancelled = true;
    };
  };
  const flush = () => {
    const due = jobs.splice(0, jobs.length);
    for (const job of due) if (!job.cancelled) job.fn();
  };
  const delays = () => jobs.filter((j) => !j.cancelled).map((j) => j.ms);
  return { schedule, flush, delays, jobs };
}

const tick = () => new Promise((r) => setTimeout(r, 5));

function makeSnapshot(cursor: number): LiveWorkSnapshot {
  return {
    schema: LIVE_WORK_SCHEMA,
    cursor,
    generated_at: 1000 + cursor,
    health: { enabled: true, up: 2, degraded: 0, down: 0, off: 0, unknown: 0, modules: [], open_defect_count: 0 },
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

test('SseFrameParser handles named events, multi-line data, comments, CRLF/CR/LF, and split chunks', () => {
  const parser = new SseFrameParser();
  const text =
    ': keepalive\r\n\r\n' +
    'id: 1\r\nevent: subagent.spawned\r\ndata: {"a":1}\r\n\r\n' +
    'id: 2\nevent: work.run.finished\ndata: {"schema":\ndata: "x"}\n\n' +
    'id: 3\revent: board.updated\rdata: {}\r\r' +
    'id: 4\ndata: plain\n\n';
  const frames: LiveWorkSseFrame[] = [];
  // Feed one character at a time so every boundary (including \r\n) is split across chunks.
  for (const ch of text) frames.push(...parser.push(ch));
  assert.deepEqual(frames, [
    { event: 'subagent.spawned', id: '1', data: '{"a":1}' },
    { event: 'work.run.finished', id: '2', data: '{"schema":\n"x"}' },
    { event: 'board.updated', id: '3', data: '{}' },
    { event: 'message', id: '4', data: 'plain' },
  ]);
});

test('LiveWorkEventsClient builds after_seq URL and resyncs on gap, schema mismatch, and lossy reconnect', () => {
  const { streams, factory } = createFakeStreams();
  const sched = manualScheduler();
  const resyncReasons: string[] = [];
  const deltas: string[] = [];

  const client = new LiveWorkEventsClient(
    'http://127.0.0.1:8000',
    10,
    {
      onDelta: (d) => deltas.push(d.event),
      onResync: (r) => resyncReasons.push(r),
    },
    factory,
    { schedule: sched.schedule },
  );

  assert.equal(client.buildUrl(), 'http://127.0.0.1:8000/v1/events/global?after_seq=10');
  client.start();
  assert.equal(streams.length, 1);
  assert.equal(streams[0].lastEventId, '10');

  emit(streams[0], 'work.run.finished', { schema: LIVE_WORK_SCHEMA, run_id: 'r1', session_id: 's1', status: 'done' }, 11);
  assert.equal(client.cursor, 11);
  assert.deepEqual(deltas, ['work.run.finished']);
  assert.deepEqual(resyncReasons, []);

  emit(streams[0], 'work.run.finished', { schema: 'jaeger.work.live.v0', run_id: 'r1', session_id: 's1', status: 'done' }, 12);
  assert.deepEqual(resyncReasons, ['schema_mismatch']);

  emit(streams[0], 'work.run.finished', { schema: LIVE_WORK_SCHEMA, run_id: 'r2', session_id: 's1', status: 'done' }, 15);
  assert.deepEqual(resyncReasons, ['schema_mismatch', 'seq_gap']);

  // Stream drops -> reconnect opens a new stream from the current cursor.
  streams[0].handlers.onDisconnect();
  assert.deepEqual(sched.delays(), [500]);
  sched.flush();
  assert.equal(streams.length, 2);
  assert.equal(streams[1].url, 'http://127.0.0.1:8000/v1/events/global?after_seq=15');
  assert.equal(streams[1].lastEventId, '15');

  // Reconnect with non-contiguous first replay -> lossy_reconnect
  emit(streams[1], 'work.run.finished', { schema: LIVE_WORK_SCHEMA, run_id: 'r3', session_id: 's1', status: 'done' }, 18);
  assert.equal(resyncReasons.at(-1), 'lossy_reconnect');

  // Reconnect with >= 40 contiguous replayed events -> lossy_reconnect
  streams[1].handlers.onDisconnect();
  sched.flush();
  assert.equal(streams.length, 3);
  const base = client.cursor;
  for (let i = 1; i <= MAX_REPLAY_WINDOW; i++) {
    emit(streams[2], 'board.updated', { seq: base + i }, base + i);
  }
  assert.equal(resyncReasons.at(-1), 'lossy_reconnect');

  client.close();
  assert.equal(streams[2].closed, true);
  assert.equal(client.isOpen, false);
});

test('D-1 regression: interleaved named non-work.* SSE frames advance the cursor with 0 false seq_gap resyncs', async () => {
  const encoder = new TextEncoder();
  const requests: Array<{ url: string; headers: Record<string, string>; credentials?: string }> = [];
  let pushChunk: ((text: string) => void) | null = null;
  let aborted = false;

  const fakeFetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const headers: Record<string, string> = {};
    new Headers(init?.headers).forEach((v, k) => {
      headers[k] = v;
    });
    requests.push({ url: String(input), headers, credentials: init?.credentials });
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        pushChunk = (text) => controller.enqueue(encoder.encode(text));
        init?.signal?.addEventListener('abort', () => {
          aborted = true;
          try {
            controller.close();
          } catch {
            // already closed
          }
        });
      },
    });
    return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
  }) as typeof fetch;

  const resyncReasons: string[] = [];
  const deltas: string[] = [];
  const client = new LiveWorkEventsClient(
    '',
    5,
    {
      onDelta: (d) => deltas.push(d.event),
      onResync: (r) => resyncReasons.push(r),
    },
    createFetchLiveWorkStreamFactory({ fetchImpl: fakeFetch }),
  );
  client.start();
  await tick();

  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, '/v1/events/global?after_seq=5');
  assert.equal(requests[0].headers['last-event-id'], '5');
  assert.equal(requests[0].headers.accept, 'text/event-stream');
  assert.equal(requests[0].credentials, 'same-origin');

  const run = (id: string) => ({ schema: LIVE_WORK_SCHEMA, run_id: id, session_id: 's1', status: 'running', task: '', kind: 'turn', agent: 'SWE', generation: 1, plan_id: '', step_id: '', current_tool: null, started_at: 1 });
  const wire: Array<[number, string, unknown, string]> = [
    [6, 'subagent.spawned', { agent_id: 'a1' }, '\n'],
    [7, 'work.run.started', { schema: LIVE_WORK_SCHEMA, run: run('r1') }, '\r\n'],
    [8, 'board.updated', { board: 'x' }, '\r\n'],
    [9, 'work.run.updated', { schema: LIVE_WORK_SCHEMA, run: { ...run('r1'), status: 'waiting_approval' } }, '\n'],
    [10, 'bot.dm', { text: 'hi' }, '\n'],
    [11, 'work.tool.started', { schema: LIVE_WORK_SCHEMA, run_id: 'r1', session_id: 's1', tool: { call_id: 'c1', tool: 'edit_file', file: 'a.ts', summary: '', started_at: 1, progress: '', fraction: null } }, '\r\n'],
    [12, 'coordination.stream', { session_id: 's1' }, '\n'],
    [13, 'work.tool.progress', { schema: LIVE_WORK_SCHEMA, run_id: 'r1', call_id: 'c1', progress: 'half', fraction: 0.5 }, '\n'],
    [14, 'self_repair.completed', { id: 'sr' }, '\r\n'],
    [15, 'work.tool.finished', { schema: LIVE_WORK_SCHEMA, run_id: 'r1', call_id: 'c1', ok: true, output_preview: '', file: 'a.ts' }, '\n'],
    [16, 'module.status.changed', { module: 'gateway' }, '\n'],
    [17, 'work.run.finished', { schema: LIVE_WORK_SCHEMA, run_id: 'r1', session_id: 's1', status: 'done' }, '\n'],
  ];
  let raw = ': keepalive\n\n';
  for (const [seq, name, payload, nl] of wire) {
    const json = JSON.stringify(payload);
    // Split one payload across two data: lines to exercise multi-line data.
    const dataLines = seq === 9 ? json.replace(',', `,${nl}data: `) : json;
    raw += `id: ${seq}${nl}event: ${name}${nl}data: ${dataLines}${nl}${nl}`;
  }
  // Push in odd-sized chunks so frames and CRLF pairs straddle chunk boundaries.
  for (let i = 0; i < raw.length; i += 7) pushChunk!(raw.slice(i, i + 7));
  await tick();

  assert.deepEqual(resyncReasons, [], 'no false seq_gap resyncs from named non-work.* frames');
  assert.deepEqual(deltas, [
    'work.run.started',
    'work.run.updated',
    'work.tool.started',
    'work.tool.progress',
    'work.tool.finished',
    'work.run.finished',
  ]);
  assert.equal(client.cursor, 17);

  // Genuine gap is still detected.
  pushChunk!('id: 19\nevent: board.updated\ndata: {}\n\n');
  await tick();
  assert.deepEqual(resyncReasons, ['seq_gap']);

  client.close();
  await tick();
  assert.equal(aborted, true);
});

test('LiveWorkStore shares one SSE connection across ref-counted subscribers and resyncs cleanly', async () => {
  const { streams, factory } = createFakeStreams();
  const sched = manualScheduler();
  let fetchCount = 0;

  const store = createLiveWorkStore({
    origin: '',
    fetchSnapshot: async () => {
      fetchCount += 1;
      return makeSnapshot(fetchCount * 10);
    },
    openStream: factory,
    schedule: sched.schedule,
  });

  const rel1 = store.acquire();
  const rel2 = store.acquire();
  await tick();

  assert.equal(store.subscriberCount, 2);
  assert.equal(fetchCount, 1);
  assert.equal(streams.length, 1);
  assert.equal(streams[0].url, '/v1/events/global?after_seq=10');
  assert.equal(store.getState().connection, 'live');

  emit(streams[0], 'work.run.finished', { schema: LIVE_WORK_SCHEMA, run_id: 'r1', session_id: 's1', status: 'done' }, 14);
  assert.equal(store.getState().connection, 'resyncing');
  assert.deepEqual(sched.delays(), [500]);
  sched.flush();
  await tick();
  assert.equal(fetchCount, 2);
  assert.equal(streams.length, 2);
  assert.equal(streams[0].closed, true);
  assert.equal(streams[1].url, '/v1/events/global?after_seq=20');

  rel1();
  assert.equal(store.hasOpenStream, true);
  rel2();
  assert.equal(store.hasOpenStream, false);
  assert.equal(streams[1].closed, true);
});

test('D-2 regression: resync backoff caps at 4 consecutive resyncs, sets error, and manual refresh recovers', async () => {
  const { streams, factory } = createFakeStreams();
  const sched = manualScheduler();
  let fetchCount = 0;
  let badSchema = true;

  const store = createLiveWorkStore({
    origin: '',
    fetchSnapshot: async () => {
      fetchCount += 1;
      return makeSnapshot(5);
    },
    openStream: factory,
    schedule: sched.schedule,
  });

  const release = store.acquire();
  await tick();
  assert.equal(fetchCount, 1);
  assert.equal(store.getState().connection, 'live');

  const mismatch = (s: FakeStream, seq: number) =>
    emit(s, 'work.run.finished', { schema: 'jaeger.work.live.v2', run_id: 'r1', session_id: 's1', status: 'done' }, seq);

  const observedDelays: number[] = [];
  for (let i = 0; i < 4; i++) {
    mismatch(streams.at(-1)!, 6);
    observedDelays.push(...sched.delays());
    assert.equal(store.getState().connection, 'resyncing');
    sched.flush();
    await tick();
  }
  assert.deepEqual(observedDelays, [500, 1000, 2000, 4000]);
  assert.equal(fetchCount, 5, 'initial snapshot + 4 resyncs');
  assert.equal(store.consecutiveResyncCount, 4);

  // 5th consecutive resync request: stop, error, no further fetch.
  mismatch(streams.at(-1)!, 6);
  assert.equal(store.getState().connection, 'error');
  assert.equal(store.getState().error, RESYNC_LIMIT_MESSAGE);
  assert.equal(sched.delays().length, 0);
  assert.equal(streams.at(-1)!.closed, true);
  await tick();
  assert.equal(fetchCount, 5);

  // Manual refresh resets the budget and recovers once the stream is healthy again.
  badSchema = false;
  await store.refresh();
  await tick();
  assert.equal(fetchCount, 6);
  assert.equal(store.getState().connection, 'live');
  assert.equal(store.getState().error, null);
  assert.equal(store.consecutiveResyncCount, 0);
  assert.equal(badSchema, false);

  // Backoff restarts at 500 ms after the reset.
  mismatch(streams.at(-1)!, 6);
  assert.deepEqual(sched.delays(), [500]);
  sched.flush();
  await tick();

  // A valid delta resets the consecutive counter and backoff.
  emit(streams.at(-1)!, 'work.receipt.recorded', {
    schema: LIVE_WORK_SCHEMA,
    receipt: { receipt_id: 'rc', kind: 'step_verify', subject: 's', outcome: 'pass', verifier: '', checks: [], recorded_at: 1 },
  }, 6);
  assert.equal(store.consecutiveResyncCount, 0);
  mismatch(streams.at(-1)!, 7);
  assert.deepEqual(sched.delays(), [500]);

  release();
});
