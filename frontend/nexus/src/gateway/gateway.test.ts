// The gateway client against a fake WebSocket gateway. Run: npm test (node --test).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createGateway, toHistoryMessage, GatewayRpcError, type GatewayEvent } from './index.ts';
import { RpcSocket } from './ws.ts';
import { startFakeWsServer, type FakeClient, type FakeFrame, type FakeWsServer } from './testkit.ts';

type Handler = (frame: FakeFrame, client: FakeClient) => void;
type Params = Record<string, unknown>;

const SESSION = 'sess_unit';

/** The gateway's answers, mutable per test. Shapes mirror `routes_canonical_ws.py`. */
function fakeState() {
  return {
    snapshot: {
      handle: { session_id: SESSION, revision: 1, execution_generation: 0, execution_state: 'idle', title: 'Unit', model: null },
      latest_seq: 7,
      messages: [
        { id: 1, role: 'user', content: 'Hi there', created_at: 1700000000.5, request_id: null, metadata: { request_id: 'req_u1' } },
        {
          id: 2, role: 'assistant', content: 'Hello.', created_at: 1700000001, request_id: 'req_a1',
          metadata: { request_id: 'req_a1', presentation: [{ type: 'thinking', text: 'Let me think' }, { type: 'text', text: 'Hello.' }], error: 'boom' },
        },
        { id: 3, role: 'tool', content: '{"tool":"ls"}', created_at: 1700000002, request_id: null, metadata: {} },
        { id: 4, role: 'assistant', content: 'internal note', created_at: 1700000003, request_id: null, metadata: { internal: true } },
      ],
      queued: [],
      open_requests: [],
    } as Params,
    admission: { admitted: true, session_id: SESSION, input_id: 'in_1', request_id: 'req_1', execution_generation: 3, queued: false, queue_position: 0, replayed: false, refusal_reason: null } as Params,
    stop: { ok: true, session_id: SESSION, execution_generation: 3, detail: 'Stopped via canonical RPC' } as Params,
    respond: { ok: true, prompt_id: 'ap_1', status: 'approved' } as Params,
    helloError: false as boolean,
  };
}

async function fakeGateway(overrides: Record<string, Handler> = {}) {
  const state = fakeState();
  const defaults: Record<string, Handler> = {
    'client.hello': (frame, client) => {
      if (state.helloError) client.replyError(frame.id, -32601, 'Unimplemented canonical method: client.hello');
      else client.reply(frame.id, { instance_id: 'gw_fake', authority_epoch: 1, server_requests_enabled: true, replays: [], open_requests: [] });
    },
    'session.resume': (frame, client) => client.reply(frame.id, (frame.params as Params).session_id === SESSION ? state.snapshot : { error: 'not_found' }),
    'prompt.submit': (frame, client) => client.reply(frame.id, { ...state.admission, input_id: (frame.params as Params).input_id, session_id: (frame.params as Params).session_id }),
    'prompt.stop': (frame, client) => client.reply(frame.id, { ...state.stop, execution_generation: (frame.params as Params).execution_generation }),
    'request.respond': (frame, client) => client.reply(frame.id, state.respond),
  };
  const server = await startFakeWsServer((frame, client) => {
    const method = String(frame.method ?? '');
    const handler = overrides[method] ?? defaults[method];
    if (handler) handler(frame, client);
    else client.replyError(frame.id, -32601, `Unimplemented canonical method: ${method}`);
  });
  const calls = (method: string) => server.frames.filter((f) => f.method === method);
  return { server, state, calls };
}

async function waitFor(condition: () => boolean, what: string, timeoutMs = 3000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!condition()) {
    if (Date.now() > deadline) throw new Error(`timed out waiting for ${what}`);
    await new Promise((resolve) => setTimeout(resolve, 5));
  }
}

function collector(): { events: GatewayEvent[]; handler: (event: GatewayEvent) => void; of: (type: string) => GatewayEvent[] } {
  const events: GatewayEvent[] = [];
  return { events, handler: (event) => void events.push(event), of: (type: string) => events.filter((e) => e.type === type) };
}

async function withGateway(overrides: Record<string, Handler> | undefined, reconnectDelaysMs: number[] | undefined, run: (ctx: Awaited<ReturnType<typeof fakeGateway>> & { gateway: ReturnType<typeof createGateway> }) => Promise<void>) {
  const ctx = await fakeGateway(overrides);
  const gateway = createGateway({ url: ctx.server.origin, reconnectDelaysMs });
  try {
    await run({ ...ctx, gateway });
  } finally {
    gateway.close();
    await ctx.server.close();
  }
}

test('split chat keeps history and socket lifetime local to each pane', async () => {
  await withGateway(undefined, undefined, async ({ gateway, state }) => {
    const primary = collector(), secondary = collector();
    gateway.onEvent(primary.handler);
    const left = await gateway.openSession(SESSION);
    assert.ok(gateway.createSessionClient);
    const other = gateway.createSessionClient();
    other.onEvent(secondary.handler);
    const original = state.snapshot;
    try {
      state.snapshot = { ...original, messages: [] };
      await other.openSession(SESSION);
      assert.deepEqual(secondary.of('history'), [{ type: 'history', messages: [] }]);
      assert.deepEqual(primary.of('history'), [{ type: 'history', messages: left }]);
    } finally {
      other.close();
      state.snapshot = original;
    }
    assert.deepEqual(await gateway.openSession(SESSION), left);
    assert.equal(secondary.of('history').length, 1);
  });
});

test('connect opens the socket, runs client.hello and reports connection states', async () => {
  await withGateway(undefined, undefined, async ({ server, gateway }) => {
    const seen = collector();
    gateway.onEvent(seen.handler);
    await gateway.connect();
    assert.deepEqual(seen.of('connection').map((e) => (e as { state: string }).state), ['connecting', 'open']);
    const hello = server.frames.find((f) => f.method === 'client.hello');
    assert.ok(hello, 'client.hello is the first call');
    const params = hello.params as Params;
    assert.equal(params.source, 'web');
    assert.deepEqual(params.watermarks, {});
    assert.equal(typeof params.client_id, 'string');
    // A second connect reuses the open socket.
    await gateway.connect();
    assert.equal(server.clients().length, 1);
  });
});

test('requests are matched to replies by id, even when the server answers out of order', async () => {
  const calls: FakeFrame[] = [];
  const server = await startFakeWsServer((frame, client) => {
    if (frame.method === 'client.hello') return client.reply(frame.id, {});
    calls.push(frame);
    // The fake answers both only once the second call has arrived, newest first.
    if (calls.length === 2) {
      client.reply(calls[1].id, 'second');
      client.reply(calls[0].id, 'first');
    }
  });
  const socket = new RpcSocket({ url: server.url, clientId: 'unit', onEvent: () => {}, onState: () => {} });
  try {
    await socket.connect();
    await assert.rejects(socket.request('prompt.submit', { prompt: '📷'.repeat(3 * 1024 * 1024) }), /gateway limit/);
    const a = socket.request<string>('method.a');
    const b = socket.request<string>('method.b');
    assert.equal(await a, 'first');
    assert.equal(await b, 'second');
  } finally {
    socket.close();
    await server.close();
  }
});

test('a JSON-RPC error rejects the call with the gateway code', async () => {
  await withGateway(
    {
      'session.resume': (frame, client) => client.replyError(frame.id, 4004, 'Session not found: sess_x', 'session_id'),
    },
    undefined,
    async ({ gateway, server }) => {
      await assert.rejects(gateway.openSession('sess_x'), (error: unknown) => error instanceof GatewayRpcError && error.code === 4004 && error.message.includes('Session not found'));
      assert.equal(server.frames.filter((f) => f.method === 'session.resume').length, 1);
    },
  );
});

test('openSession maps stored messages to history and emits a history event', async () => {
  await withGateway(undefined, undefined, async ({ gateway }) => {
    const seen = collector();
    gateway.onEvent(seen.handler);
    const history = await gateway.openSession(SESSION);
    assert.deepEqual(history, [
      { id: '1', role: 'user', content: 'Hi there', createdAt: 1700000000500, metadata: { request_id: 'req_u1' } },
      { id: '2', role: 'assistant', content: 'Hello.', createdAt: 1700000001000, error: 'boom', thinking: 'Let me think', metadata: { error: 'boom', presentation: [{ type: 'thinking', text: 'Let me think' }, { type: 'text', text: 'Hello.' }], request_id: 'req_a1' } },
    ]);
    assert.deepEqual(seen.of('history'), [{ type: 'history', messages: history }]);
    assert.deepEqual(seen.of('turn.state'), [{ type: 'turn.state', state: 'idle' }]);
  });
});

test('message deltas are forwarded by channel and aggregated; events of other sessions are dropped', async () => {
  await withGateway(undefined, undefined, async ({ gateway, server }) => {
    const seen = collector();
    gateway.onEvent(seen.handler);
    await gateway.openSession(SESSION);
    seen.events.length = 0;
    const client = server.clients()[0];
    client.pushEvent('message.delta', SESSION, { request_id: 'req_2', delta: 'Hel', channel: 'answer' }, 8, 3);
    client.pushEvent('message.delta', 'sess_other', { request_id: 'req_9', delta: 'OTHER', channel: 'answer' }, 9, 1);
    client.pushEvent('message.delta', SESSION, { request_id: 'req_2', delta: 'lo', channel: 'answer' }, 10, 3);
    client.pushEvent('message.delta', SESSION, { request_id: 'req_2', delta: 'pondering', channel: 'reasoning' }, 11, 3);
    client.pushEvent('gateway.ready', undefined, { protocol: 'jaeger-gateway-v1' }, 0, 0);
    await waitFor(() => seen.of('message.delta').length === 3, 'three deltas');
    assert.deepEqual(seen.events, [
      { type: 'message.delta', channel: 'answer', delta: 'Hel', requestId: 'req_2' },
      { type: 'message.delta', channel: 'answer', delta: 'lo', requestId: 'req_2' },
      { type: 'message.delta', channel: 'reasoning', delta: 'pondering', requestId: 'req_2' },
    ]);
    // The complete seals the answer; the reasoning stays separate.
    client.pushEvent('message.complete', SESSION, { request_id: 'req_2', content: 'Hello', verdict: 'complete', error: null }, 12, 3);
    await waitFor(() => seen.of('message.complete').length === 1, 'complete');
    assert.deepEqual(seen.of('message.complete'), [{ type: 'message.complete', requestId: 'req_2', content: 'Hello' }]);
    assert.equal(seen.of('error').length, 0);
  });
});

test('a complete with empty content falls back to the aggregated answer text', async () => {
  await withGateway(undefined, undefined, async ({ gateway, server }) => {
    const seen = collector();
    gateway.onEvent(seen.handler);
    await gateway.openSession(SESSION);
    const client = server.clients()[0];
    client.pushEvent('message.delta', SESSION, { request_id: 'req_3', delta: 'Part', channel: 'answer' }, 1, 1);
    client.pushEvent('message.delta', SESSION, { request_id: 'req_3', delta: 'ial', channel: 'answer' }, 2, 1);
    client.pushEvent('message.complete', SESSION, { request_id: 'req_3', content: '', verdict: 'cancelled', error: 'Stopped via canonical RPC' }, 3, 1);
    await waitFor(() => seen.of('error').length === 1, 'error after complete');
    assert.deepEqual(seen.of('message.complete'), [{ type: 'message.complete', requestId: 'req_3', content: 'Partial' }]);
    assert.deepEqual(seen.of('error'), [{ type: 'error', message: 'Stopped via canonical RPC', requestId: 'req_3' }]);
  });
});

test('tool and turn events are translated to the contract names', async () => {
  await withGateway(undefined, undefined, async ({ gateway, server }) => {
    const seen = collector();
    gateway.onEvent(seen.handler);
    await gateway.openSession(SESSION);
    seen.events.length = 0;
    const client = server.clients()[0];
    client.pushEvent('tool.start', SESSION, { request_id: 'req_4', call_id: 'call_1', tool_name: 'shell', step: 1, summary: 'ls', arguments: { cmd: 'ls' } }, 1, 2);
    client.pushEvent('tool.complete', SESSION, { request_id: 'req_4', call_id: 'call_1', tool_name: 'shell', step: 1, ok: false, output_preview: '', error: 'permission denied', duration_ms: 12 }, 2, 2);
    client.pushEvent('turn.state', SESSION, { request_id: 'req_4', state: 'running', phase: 'run.started', queued_count: 0 }, 3, 2);
    client.pushEvent('turn.recovery_wait', SESSION, { request_id: 'req_4', cycle: 1, total_cycles: 3, wait_seconds: 2, reason: 'transient', notice: 'retrying' }, 4, 2);
    client.pushEvent('session.updated', SESSION, { revision: 2, title: 'Unit' }, 5, 2);
    await waitFor(() => seen.of('turn.state').length === 2, 'turn states');
    assert.deepEqual(seen.events, [
      { type: 'tool.start', requestId: 'req_4', callId: 'call_1', tool: 'shell', args: { cmd: 'ls' } },
      { type: 'tool.complete', requestId: 'req_4', callId: 'call_1', tool: 'shell', error: 'permission denied', durationMs: 12 },
      { type: 'turn.state', state: 'running' },
      { type: 'turn.state', state: 'recovering' },
    ]);
  });
});

test('send submits prompt.submit and returns the request id; a refusal rejects and emits an error', async () => {
  await withGateway(undefined, undefined, async ({ gateway, server, state }) => {
    const seen = collector();
    gateway.onEvent(seen.handler);
    const requestId = await gateway.send(SESSION, 'What is two plus two?', ['data:image/png;base64,AAAA']);
    assert.equal(requestId, 'req_1');
    const submit = server.frames.find((f) => f.method === 'prompt.submit');
    assert.deepEqual((submit?.params as Params).images, ['data:image/png;base64,AAAA']);
    assert.equal((submit?.params as Params).session_id, SESSION);
    assert.equal((submit?.params as Params).prompt, 'What is two plus two?');
    assert.deepEqual((submit?.params as Params).attachments, []);
    assert.equal(typeof (submit?.params as Params).input_id, 'string');

    state.admission = { ...state.admission, admitted: false, request_id: 'in_2', refusal_reason: 'model_unavailable' };
    await assert.rejects(gateway.send(SESSION, 'again'), /model_unavailable/);
    await waitFor(() => seen.of('error').length === 1, 'error event');
    assert.deepEqual(seen.of('error'), [{ type: 'error', message: 'model_unavailable', requestId: 'in_2' }]);
  });
});

test('stop sends the active generation and never adopts a generation from a refusal', async () => {
  const generations: unknown[] = [];
  await withGateway(
    {
      'prompt.stop': (frame, client) => {
        const generation = (frame.params as Params).execution_generation;
        generations.push(generation);
        if (generation !== 5) client.reply(frame.id, { ok: false, session_id: SESSION, execution_generation: 5, detail: 'stale_generation: expected 5, got 3' });
        else client.reply(frame.id, { ok: true, session_id: SESSION, execution_generation: 5, detail: 'Stopped via canonical RPC' });
      },
    },
    undefined,
    async ({ gateway }) => {
      await gateway.openSession(SESSION);
      await gateway.send(SESSION, 'hi'); // admission reports execution_generation 3
      await assert.rejects(gateway.stop(SESSION), /stale_generation/);
      assert.deepEqual(generations, [3]);
    },
  );
});

test('stop resolves quietly when nothing runs and rejects on other refusals', async () => {
  await withGateway(undefined, undefined, async ({ gateway, state }) => {
    await gateway.openSession(SESSION);
    state.stop = { ok: false, session_id: SESSION, execution_generation: 0, detail: 'no_active_run' };
    await gateway.stop(SESSION);
    state.stop = { ok: false, session_id: SESSION, execution_generation: 0, detail: 'permission_denied' };
    await assert.rejects(gateway.stop(SESSION), /permission_denied/);
  });
});

test('request.open becomes a request event and respond answers it with the prompt generation', async () => {
  await withGateway(undefined, undefined, async ({ gateway, server }) => {
    const seen = collector();
    gateway.onEvent(seen.handler);
    await gateway.openSession(SESSION);
    const client = server.clients()[0];
    client.pushEvent(
      'request.open', SESSION,
      { prompt: { kind: 'approval', prompt_id: 'ap_1', session_id: SESSION, execution_generation: 4, created_at: 1, approval: { prompt_id: 'ap_1', session_id: SESSION, execution_generation: 4, tool_name: 'shell', summary: 'Run rm -rf?', choices: ['approve', 'deny'], timeout_s: 300 }, clarify: null } },
      20, 4,
    );
    await waitFor(() => seen.of('request.open').length === 1, 'request.open');
    assert.deepEqual(seen.of('request.open'), [{ type: 'request.open', requestId: 'ap_1', kind: 'approval', prompt: 'Run rm -rf?', toolName: 'shell', choices: ['approve', 'deny'] }]);
    await gateway.respond('ap_1', 'deny');
    const respond = server.frames.find((f) => f.method === 'request.respond');
    assert.deepEqual(respond?.params, { prompt_id: 'ap_1', session_id: SESSION, execution_generation: 4, payload: { decision: 'deny' } });
    await assert.rejects(gateway.respond('ap_1', 'approve'), /not open/);
    client.pushEvent('request.open', SESSION,
      { prompt: { kind: 'clarify', prompt_id: 'cl_2', session_id: SESSION, execution_generation: 4, clarify: {question: 'Why?'} } },
      21, 4);
    await waitFor(() => seen.of('request.open').length === 2, 'clarification');
    await gateway.respond('cl_2', 'answer', 'because');
    const second = server.frames.filter((f) => f.method === 'request.respond')[1];
    assert.deepEqual((second?.params as Params).payload, { selected_ids: [], freeform_text: 'because' });
  });
});

test('open requests in the resume snapshot are emitted, and a refusal to respond rejects', async () => {
  await withGateway(undefined, undefined, async ({ gateway, state, server }) => {
    const seen = collector();
    gateway.onEvent(seen.handler);
    state.snapshot = {
      ...state.snapshot,
      open_requests: [
        { kind: 'clarify', prompt_id: 'cl_1', session_id: SESSION, execution_generation: 2, created_at: 1, approval: null, clarify: { prompt_id: 'cl_1', session_id: SESSION, execution_generation: 2, question: 'Which file?', options: [], allow_freeform: true } },
        { kind: 'approval', prompt_id: 'bad', session_id: SESSION, execution_generation: 2, created_at: 1, approval: null, clarify: null },
      ],
    } as Params;
    await gateway.openSession(SESSION);
    assert.deepEqual(seen.of('request.open'), [
      { type: 'request.open', requestId: 'cl_1', kind: 'clarify', prompt: 'Which file?' },
      { type: 'request.open', requestId: 'bad', kind: 'approval' },
    ]);
    state.respond = { ok: false, prompt_id: 'cl_1', status: 'stale_generation' };
    await assert.rejects(gateway.respond('cl_1', 'answer', 'a.txt'), /stale_generation/);
    assert.equal((server.frames.find((f) => f.method === 'request.respond')?.params as Params).execution_generation, 2);
  });
});

test('after a drop the client reconnects with growing delays and resumes the open session', async () => {
  await withGateway(undefined, [20, 40, 80], async ({ gateway, server, state }) => {
    const seen = collector();
    gateway.onEvent(seen.handler);
    await gateway.openSession(SESSION);
    assert.equal(server.clients().length, 1);
    const droppedAt = Date.now();
    server.clients()[0].drop();
    await waitFor(() => seen.of('history').length === 2, 'a second history after resume');
    const reconnectMs = Date.now() - droppedAt;
    assert.ok(reconnectMs >= 15, `waited the first delay (${reconnectMs}ms)`);
    assert.deepEqual(seen.of('connection').map((e) => (e as { state: string }).state), ['connecting', 'open', 'closed', 'connecting', 'open']);
    assert.deepEqual(
      server.frames.map((f) => f.method),
      ['client.hello', 'session.resume', 'client.hello', 'session.resume'],
      'hello then resume again, nothing else',
    );
    const resume = server.frames[3].params as Params;
    assert.equal(resume.session_id, SESSION);
    assert.equal(resume.after_seq, 0);
    assert.equal(resume.subscribe, true);
    assert.equal(resume.include_messages, true);
    // The second history reflects the gateway's current snapshot.
    state.snapshot = { ...state.snapshot, messages: [{ id: 9, role: 'user', content: 'after drop', created_at: 1, metadata: {} }] } as Params;
    // The replayed deltas of the running turn reach the UI again after the history reset.
    const client = server.clients()[0];
    client.pushEvent('message.delta', SESSION, { request_id: 'req_5', delta: 'again', channel: 'answer' }, 1, 1);
    await waitFor(() => seen.of('message.delta').length === 1, 'delta after resume');
  });
});

test('reconnect delays grow while the gateway stays unreachable, reset after a success, and close() stops reconnecting', async () => {
  await withGateway(undefined, [20, 60, 120], async ({ gateway, server }) => {
    const seen = collector();
    gateway.onEvent(seen.handler);
    await gateway.openSession(SESSION);
    const opens = () => seen.of('connection').filter((e) => (e as { state: string }).state === 'open').length;
    const states = () => seen.of('connection').map((e) => (e as { state: string }).state).join(',');

    // First drop: the gateway is unreachable for two attempts, then answers again.
    server.refuseUpgrades = true;
    const droppedAt = Date.now();
    server.clients()[0].drop();
    await new Promise((resolve) => setTimeout(resolve, 20 + 60 - 10)); // attempt 1 (20ms) and attempt 2 (60ms) were both refused
    assert.equal(opens(), 1, `no reconnect yet (${states()})`);
      assert.ok(seen.of('connection').filter((e) => (e as { state: string }).state === 'connecting').length >= 2, 'two refused attempts were made');
    server.refuseUpgrades = false;
    await waitFor(() => opens() === 2, 'second reconnect');
    assert.ok(Date.now() - droppedAt >= 20 + 60, `waited the growing delays (${Date.now() - droppedAt}ms)`);

    // The counter resets after a successful handshake: the next drop waits the first delay again.
    const secondDropAt = Date.now();
    server.clients()[0].drop();
    await waitFor(() => opens() === 3, 'third reconnect');
    assert.ok(Date.now() - secondDropAt < 60, 'back to the first delay');

    gateway.close();
    await new Promise((resolve) => setTimeout(resolve, 250));
    assert.equal(server.clients().length, 0, 'no socket after close');
    assert.equal(opens(), 3, 'close() stopped the retries');
    assert.equal((seen.of('connection').at(-1) as { state: string }).state, 'closed');
  });
});

test('a gateway that is down rejects connect without waiting for the retries', async () => {
  const server = await startFakeWsServer(() => {});
  const origin = server.origin;
  await server.close(); // nothing listens on the port any more
  const gateway = createGateway({ url: origin, reconnectDelaysMs: [10, 10] });
  try {
    await assert.rejects(gateway.openSession(SESSION), /failed to connect|closed before opening|timed out|refused/i);
    await assert.rejects(gateway.send(SESSION, 'x'), /failed to connect|closed before opening|timed out|refused/i);
  } finally {
    gateway.close();
  }
});


test('respond forwards allow_session, allow_always, and deny reason note', async () => {
  await withGateway(undefined, undefined, async ({ gateway, server }) => {
    const seen = collector();
    gateway.onEvent(seen.handler);
    await gateway.openSession(SESSION);
    const client = server.clients()[0];
    const offer = (seq: number) => client.pushEvent(
      'request.open',
      SESSION,
      {
        prompt: {
          kind: 'approval',
          prompt_id: 'ap_scope',
          session_id: SESSION,
          execution_generation: 5,
          created_at: 1,
          approval: {
            tool_name: 'run_shell',
            summary: 'Run tests',
            command: 'pytest -q',
            choices: ['approve', 'allow_session', 'allow_always', 'deny'],
          },
          clarify: null,
        },
      },
      seq,
      5,
    );
    offer(21);
    await waitFor(() => seen.of('request.open').length === 1, 'scoped request.open');
    assert.deepEqual(seen.of('request.open')[0], {
      type: 'request.open',
      requestId: 'ap_scope',
      kind: 'approval',
      prompt: 'Run tests',
      toolName: 'run_shell',
      command: 'pytest -q',
      choices: ['approve', 'allow_session', 'allow_always', 'deny'],
    });
    await gateway.respond('ap_scope', 'allow_session');
    offer(22);
    await waitFor(() => seen.of('request.open').length === 2, 'next approval');
    await gateway.respond('ap_scope', 'allow_always');
    offer(23);
    await waitFor(() => seen.of('request.open').length === 3, 'last approval');
    await gateway.respond('ap_scope', 'deny', 'Not on production');
    const frames = server.frames.filter((f) => f.method === 'request.respond');
    assert.deepEqual(frames[0]?.params, { prompt_id: 'ap_scope', session_id: SESSION, execution_generation: 5, payload: { decision: 'allow_session' } });
    assert.deepEqual(frames[1]?.params, { prompt_id: 'ap_scope', session_id: SESSION, execution_generation: 5, payload: { decision: 'allow_always' } });
    assert.deepEqual(frames[2]?.params, { prompt_id: 'ap_scope', session_id: SESSION, execution_generation: 5, payload: { decision: 'deny', note: 'Not on production' } });
  });
});

test('late text from a streaming tab stays out of the selected chat during resume', async () => {
  let finishResume: (() => void) | undefined;
  await withGateway({
    'session.resume': (frame, client) => {
      const snapshot = fakeState().snapshot;
      if ((frame.params as Params).session_id === SESSION) return client.reply(frame.id, snapshot);
      finishResume = () => client.reply(frame.id, {
        ...snapshot, handle: {session_id: 'second', execution_state: 'idle'}, messages: [],
      });
      client.pushEvent('message.delta', SESSION, {request_id: 'running', delta: 'late text'}, 9, 1);
      client.pushEvent('worldview.command', undefined, {command: 'ready'}, 10, 1);
    },
  }, undefined, async ({gateway, server}) => {
    const seen = collector();
    const hidden: string[] = [];
    gateway.onBackgroundEvent!((sid, event) => {
      if(event.type==='message.delta') hidden.push(`${sid}:${event.delta}`);
    });
    gateway.onEvent(seen.handler);
    await gateway.openSession(SESSION);
    const switching = gateway.openSession('second');
    await waitFor(() => seen.of('worldview.command').length === 1, 'frames during resume');
    assert.deepEqual(hidden,[`${SESSION}:late text`]);
    finishResume!();
    await switching;
    server.clients()[0].pushEvent('message.delta', 'second', {request_id: 'current', delta: 'new text'}, 11, 1);
    await waitFor(() => seen.of('message.delta').some(e => e.type === 'message.delta' && e.delta === 'new text'), 'new reply');
    assert.deepEqual(seen.of('message.delta').map(e => e.type === 'message.delta' && e.delta), ['new text']);
    assert.equal(server.clients().length, 1);
  });
});

test('a live socket recovers a missed resume response without resubmitting the prompt', async () => {
  let attempts = 0;
  const { server, calls } = await fakeGateway({
    'session.resume': (frame, client) => {
      if (++attempts !== 2) client.reply(frame.id, fakeState().snapshot);
    },
  });
  const gateway = createGateway({ url: server.origin, reconnectDelaysMs: [10], requestTimeoutMs: 200 });
  try {
    const seen = collector();
    gateway.onEvent(seen.handler);
    await gateway.openSession(SESSION);
    server.clients()[0].drop();
    await waitFor(() => seen.of('history').length === 2, 'history after timeout');
    assert.equal(attempts, 3);
    assert.equal(calls('prompt.submit').length, 0);
    server.clients()[0].pushEvent('message.delta', SESSION, { request_id: 'req_5', delta: 'continued', channel: 'answer' }, 1, 1);
    await waitFor(() => seen.of('message.delta').length === 1, 'continued reply');
  } finally {
    gateway.close();
    await server.close();
  }
});

test('aggregate photo wire limit rejects locally, preserving the socket for text', async () => {
  await withGateway(undefined, [20], async ({ gateway, server, calls }) => {
    await gateway.openSession(SESSION);
    const client = server.clients()[0];
    // Each image fits separately. Only UTF-8 accounting puts the entire frame over 12 MiB.
    const photo = 'data:image/jpeg;base64,' + 'A'.repeat(6 * 1024 * 1024 - 4096);
    await assert.rejects(gateway.send(SESSION, '📷'.repeat(2048), [photo, photo]), /gateway limit/);
    assert.equal(await gateway.send(SESSION, 'next'), 'req_1');
    assert.deepEqual(calls('prompt.submit').map(f => (f.params as Params).prompt), ['next']);
    assert.equal(server.clients()[0], client);
    assert.equal(await gateway.send(SESSION, 'fits', [photo, photo]), 'req_1');
    assert.equal(calls('client.hello').length, 1);
  });
});

test('toHistoryMessage preserves tool cards from persisted metadata.presentation', () => {
  const msg = toHistoryMessage({
    id: 42,
    role: 'assistant',
    content: 'Done.',
    created_at: 1700000000,
    metadata: {
      presentation: [
        { type: 'thinking', text: 'checking' },
        { type: 'tool', callId: 'tc_a', toolName: 'shell', status: 'completed', output: 'ok', durationMs: 25 },
        { type: 'tool', callId: 'tc_b', toolName: 'read_file', status: 'failed', error: 'ENOENT' },
        { type: 'text', text: 'Done.' },
      ],
    },
  });
  assert.ok(msg);
  assert.equal(msg.thinking, 'checking');
  assert.deepEqual(msg.tools, [
    { callId: 'tc_a', tool: 'shell', status: 'complete', output: 'ok', durationMs: 25 },
    { callId: 'tc_b', tool: 'read_file', status: 'error', error: 'ENOENT' },
  ]);
});

test('BUG-014 & BUG-016: canonical WS translates tool.delta and run.steered frames', async () => {
  await withGateway(undefined, undefined, async ({ gateway, server }) => {
    const seen = collector();
    gateway.onEvent(seen.handler);
    await gateway.openSession(SESSION);
    seen.events.length = 0;
    const client = server.clients()[0];
    client.pushEvent('tool.delta', SESSION, { request_id: 'req_9', call_id: '', tool_name: '', step: 1, delta: '{"q":"jaeger"}' }, 1, 2);
    client.pushEvent('run.steered', SESSION, { request_id: 'req_9', prompt: 'Skip docs', message_id: 77, receipt_id: 'rcpt_9', created_at: 1700000010 }, 2, 2);
    await waitFor(() => seen.of('run.steered').length === 1, 'run.steered event');
    assert.deepEqual(seen.events, [
      { type: 'tool.delta', delta: '{"q":"jaeger"}', step: 1, requestId: 'req_9' },
      { type: 'run.steered', prompt: 'Skip docs', requestId: 'req_9', messageId: '77', receiptId: 'rcpt_9', createdAt: 1700000010 },
    ]);
  });
});

test('two live sockets route approval and stop to distinct session generations', async () => {
  const second = 'sess_other';
  await withGateway({
    'session.resume': (frame, client) => {
      const session_id = (frame.params as Params).session_id;
      const execution_generation = session_id === SESSION ? 8 : 13;
      const prompt = { session_id, execution_generation, prompt_id: 'p_' + session_id, kind: 'approval' };
      client.reply(frame.id, {
        handle: { session_id, revision: 1, execution_generation, execution_state: 'waiting_approval' },
        messages: [], latest_seq: 1, queued: [], open_requests: [prompt, { ...prompt, session_id: 'wrong', prompt_id: 'invalid' }],
      });
    },
  }, undefined, async ({gateway, calls}) => {
    const other = gateway.createSessionClient!();
    const a = collector(), b = collector();
    gateway.onEvent(a.handler);
    other.onEvent(b.handler);
    try {
      await Promise.all([gateway.openSession(SESSION), other.openSession(second)]);
      assert.equal(a.of('request.open').length, 1);
      assert.equal(b.of('request.open').length, 1);
      await assert.rejects(gateway.respond('p_' + second, 'approve'), /not open/);
      await Promise.all([gateway.stop(SESSION), other.respond('p_' + second, 'approve')]);
      assert.deepEqual(calls('prompt.stop').map(f => f.params), [{session_id: SESSION, execution_generation: 8}]);
      assert.deepEqual(calls('request.respond').map(f => f.params), [{
        session_id: second, execution_generation: 13, prompt_id: 'p_' + second, payload: {decision: 'approve'},
      }]);
    } finally {
      other.close();
    }
  });
});

test('provider retry policy reaches the chat alongside the reset time', async () => {
  await withGateway(undefined, undefined, async ({ gateway, server }) => {
    const seen = collector();
    gateway.onEvent(seen.handler);
    await gateway.openSession(SESSION);
    const message = 'Monthly allowance used up. Resets Jan 01 at 12:00 AM PST.';
    server.clients()[0].pushEvent('message.complete', SESSION, {
      request_id: 'quota', content: message, verdict: 'error', error: message, retryable: false,
    }, 8, 1);
    await waitFor(() => seen.of('error').length === 1, 'non-retryable completion');
    assert.deepEqual(seen.of('error'), [{ type: 'error', message, requestId: 'quota', retryable: false }]);
  });
});
