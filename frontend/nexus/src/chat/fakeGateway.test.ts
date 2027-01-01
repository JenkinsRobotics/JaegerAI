// A fake gateway that replays scripted events, and the chat flow tests that drive the reducer through it: send, deltas,
// a tool call, completion, stop, failure and retry, session switching, health. Nothing here reaches a model or a socket.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { ChatSearchHit, Gateway, GatewayEvent, HistoryMessage, ModelInfo, RoutingInfo, SessionLineage, SessionSummary , RequestDecision } from '../gateway/index.ts';
import { composerDraftStore } from './composer-store.ts';
import { ChatController } from './controller.ts';
import { isOffline, retryPrompt, type ChatState } from './state.ts';

export class FakeGateway implements Gateway {
  sessions: SessionSummary[] = [];
  history: Record<string, HistoryMessage[]> = {};
  models: ModelInfo[] = [{ id: 'local-small', label: 'Local Small', provider: 'ollama' }, { id: 'cloud-big', label: 'Cloud Big', isCloud: true }];
  routing: RoutingInfo = { primary: 'auto', fallback: 'local-small', primaryPinned: false };
  healthResult: { ok: boolean; version: string; model: string } = { ok: true, version: 'fake-1', model: 'local-small' };
  healthFails = false;
  sendFails = false;
  stopFails = false;
  connectFails = false;
  calls: { method: string; args: unknown[] }[] = [];
  handlers = new Set<(event: GatewayEvent) => void>();
  gate: Promise<void> | null = null; // when set, openSession waits for it, so a test can hold history back
  listGate: Promise<void> | null = null; // when set, listSessions waits, so a test can send during startup
  private nextId = 1;
  private nextRequestId = 1;

  private record(method: string, args: unknown[] = []): void { this.calls.push({ method, args }); }
  callsTo(method: string): unknown[][] { return this.calls.filter((c) => c.method === method).map((c) => c.args); }

  addSession(title: string, messages: HistoryMessage[] = [], updatedAt = Date.now()): SessionSummary {
    const session: SessionSummary = { sessionId: `s${this.nextId}`, title, updatedAt: updatedAt + this.nextId }; // later ones are newer
    this.nextId++;
    this.sessions.push(session);
    this.history[session.sessionId] = messages;
    return session;
  }

  connect(): Promise<void> { this.record('connect'); return this.connectFails ? Promise.reject(new Error('socket refused')) : Promise.resolve(); }
  close(): void { this.record('close'); }
  async openSession(sessionId: string): Promise<HistoryMessage[]> {
    this.record('openSession', [sessionId]);
    if (this.gate) await this.gate;
    return [...(this.history[sessionId] ?? [])];
  }
  readonly sendInputIds: (string | undefined)[] = [];
  async send(sessionId: string, prompt: string, images?: string[], inputId?: string): Promise<string> {
    this.sendInputIds.push(inputId);
    this.record('send', [sessionId, prompt, images]);
    if (this.sendFails) throw new Error('socket closed');
    return `r${this.nextRequestId++}`;
  }
  async stop(sessionId: string): Promise<void> { this.record('stop', [sessionId]); if (this.stopFails) throw new Error('not running'); }
  async respond(requestId: string, decision: RequestDecision, value?: string): Promise<void> { this.record('respond', [requestId, decision, value]); }
  async listSessions(): Promise<SessionSummary[]> {
    this.record('listSessions');
    if (this.listGate) await this.listGate;
    return [...this.sessions];
  }
  async createSession(title?: string): Promise<SessionSummary> {
    this.record('createSession', [title]);
    const session = this.addSession(title || 'New chat', [], Date.now());
    session.updatedAt = Date.now();
    return session;
  }
  async renameSession(sessionId: string, title: string): Promise<void> {
    this.record('renameSession', [sessionId, title]);
    const session = this.sessions.find((s) => s.sessionId === sessionId);
    if (session) session.title = title;
  }
  async branchSession(sessionId: string, opts: { messageId?: number; idempotencyKey?: string } = {}): Promise<SessionSummary> {
    this.record('branchSession', [sessionId, opts]);
    const parent = this.sessions.find((s) => s.sessionId === sessionId);
    if (!parent) throw new Error('session not found');
    const child = this.addSession(parent.title + ' #2', [...(this.history[sessionId] || [])]);
    return child;
  }
  async exportSession(sessionId: string, format: 'md' | 'jsonl' = 'md'): Promise<{ filename: string; mime: string; text: string }> {
    this.record('exportSession', [sessionId, format]);
    if (!this.sessions.some((s) => s.sessionId === sessionId)) throw new Error('session not found');
    return { filename: `${sessionId}.${format}`, mime: 'text/markdown', text: '# chat' };
  }
  searchFails = false;
  async searchChats(query: string, opts: { sessionId?: string; limit?: number } = {}): Promise<ChatSearchHit[]> {
    this.record('searchChats', [query, opts]);
    if (this.searchFails) throw new Error('search offline');
    const needle = query.toLowerCase();
    return Object.entries(this.history).flatMap(([sessionId, rows]) => rows
      .map((row, i) => ({ row, i }))
      .filter(({ row }) => row.content.toLowerCase().includes(needle))
      .map(({ row, i }) => ({ messageId: i + 1, sessionId, sessionTitle: this.sessions.find((s) => s.sessionId === sessionId)?.title ?? '', role: row.role, excerpt: row.content, createdAt: 0 })));
  }
  async sessionLineage(sessionId: string): Promise<SessionLineage> {
    this.record('sessionLineage', [sessionId]);
    const session = this.sessions.find((s) => s.sessionId === sessionId);
    if (!session) throw new Error('session not found');
    const node = (s: SessionSummary) => ({ sessionId: s.sessionId, title: s.title, createdAt: s.updatedAt });
    const children = this.sessions.filter((s) => s.title.startsWith(session.title + ' #')).map(node);
    return { session: node(session), parent: null, ancestors: [], children };
  }
  async deleteSession(sessionId: string): Promise<void> {
    this.record('deleteSession', [sessionId]);
    this.sessions = this.sessions.filter((s) => s.sessionId !== sessionId);
    delete this.history[sessionId];
  }
  async listModels(): Promise<ModelInfo[]> { this.record('listModels'); return [...this.models]; }
  async getRouting(): Promise<RoutingInfo> { this.record('getRouting'); return { ...this.routing }; }
  async setRouting(patch: Record<string, unknown>): Promise<RoutingInfo> {
    this.record('setRouting', [patch]);
    this.routing = { ...this.routing, ...patch };
    return { ...this.routing };
  }
  composer: Gateway['composer'] = {
    selectModel: async (sid, provider, id) => {
      this.record('selectModel', [sid, provider, id]);
      return { ...this.routing, primary: id, session_selection: true };
    },
    followDefault: async (sid) => {
      this.record('followDefault', [sid]);
      return { ...this.routing, session_selection: false };
    },
    transcribe: async () => '',
    steer: async () => {},
  };
  async pendingApprovals(): Promise<number> {
    return 0;
  }

  async systemMonitor(): Promise<import('../gateway/index.ts').SystemSnapshot | null> {
    return null;
  }

  async health(): Promise<{ ok: boolean; version: string; model: string }> {
    this.record('health');
    if (this.healthFails) throw new Error('gateway down');
    return this.healthResult;
  }
  onEvent(handler: (event: GatewayEvent) => void): () => void {
    this.handlers.add(handler);
    return () => { this.handlers.delete(handler); };
  }

  /** Push one event to every subscriber, as the gateway client would. */
  emit(event: GatewayEvent): void { for (const handler of [...this.handlers]) handler(event); }

  /** Replay a scripted sequence, optionally with a pause between events to mimic streaming. */
  async replay(events: GatewayEvent[], delayMs = 0): Promise<void> {
    for (const event of events) {
      this.emit(event);
      if (delayMs) await new Promise((resolve) => setTimeout(resolve, delayMs));
    }
  }

  /** A reply the way the gateway sends one: request, reasoning, a tool call, answer text, completion. */
  script(requestId: string, prompt: string): GatewayEvent[] {
    return [
      { type: 'request.open', requestId, kind: 'chat', prompt },
      { type: 'turn.state', state: 'thinking' },
      { type: 'message.delta', channel: 'reasoning', delta: 'The user asks ', requestId },
      { type: 'message.delta', channel: 'reasoning', delta: 'a question.', requestId },
      { type: 'tool.start', callId: 'c1', tool: 'search', args: { q: prompt } },
      { type: 'tool.complete', callId: 'c1', tool: 'search', output: 'result 1' },
      { type: 'message.delta', channel: 'answer', delta: 'The answer ', requestId },
      { type: 'message.delta', channel: 'answer', delta: 'is **four**.', requestId },
      { type: 'message.complete', requestId, content: 'The answer is **four**.' },
    ];
  }
}

const settle = (): Promise<void> => new Promise((resolve) => setTimeout(resolve, 0));
const last = (s: ChatState) => s.rows[s.rows.length - 1];

async function started(fake: FakeGateway, options: { initialSessionId?: string } = {}): Promise<ChatController> {
  const controller = new ChatController(fake, { healthIntervalMs: 0, ...options });
  await controller.start();
  await settle();
  return controller;
}

test('send through deltas and a tool call to completion', async () => {
  const fake = new FakeGateway();
  fake.addSession('Earlier', [{ id: 'h1', role: 'user', content: 'Old question', createdAt: 1 }, { id: 'h2', role: 'assistant', content: 'Old answer', createdAt: 2, thinking: 'old reasoning' }]);
  fake.addSession('Latest', [{ id: 'h3', role: 'user', content: 'Latest question', createdAt: 3 }]);
  const controller = await started(fake);
  const seen: ChatState[] = [];
  controller.subscribe((s) => seen.push(s));

  // the most recently updated conversation opens, with its history
  assert.equal(controller.getState().sessionId, 's2');
  assert.equal(controller.getState().connection, 'open');
  assert.equal(controller.getState().health?.version, 'fake-1');
  assert.equal(controller.getState().rows.length, 1);
  assert.equal(isOffline(controller.getState()), false);

  assert.equal(await controller.send('What is 2+2?', ['data:image/png;base64,AAAA']), true);
  assert.deepEqual(fake.callsTo('send'), [['s2', 'What is 2+2?', ['data:image/png;base64,AAAA']]]);
  assert.equal(controller.getState().rows.length, 2); // the user's row shows at once
  assert.equal(controller.getState().pending, null);
  assert.equal(seen.length > 0, true);

  const script = fake.script('r1', 'What is 2+2?');
  for (const event of script.slice(0, 4)) fake.emit(event);
  let s = controller.getState();
  assert.equal(s.pending?.requestId, 'r1');
  assert.equal(s.pending?.reasoning, 'The user asks a question.');
  assert.equal(s.pending?.answer, '');
  assert.equal(s.turnState, 'thinking');
  fake.emit(script[4]);
  fake.emit(script[5]);
  s = controller.getState();
  assert.equal(s.pending?.tools.length, 1);
  assert.equal(s.pending?.tools[0].status, 'complete');
  assert.equal(s.pending?.tools[0].output, 'result 1');
  fake.emit(script[6]);
  fake.emit(script[7]);
  s = controller.getState();
  assert.equal(s.pending?.answer, 'The answer is **four**.');
  assert.equal(s.pending?.reasoning, 'The user asks a question.');
  fake.emit(script[8]);
  s = controller.getState();
  assert.equal(s.pending, null);
  assert.equal(s.rows.length, 3);
  const reply = last(s);
  assert.equal(reply.kind, 'reply');
  assert.equal(reply.kind === 'reply' && reply.status, 'complete');
  assert.equal(reply.kind === 'reply' && reply.answer, 'The answer is **four**.');
  assert.equal(reply.kind === 'reply' && reply.reasoning, 'The user asks a question.');
  assert.equal(reply.kind === 'reply' && reply.tools[0].callId, 'c1');
  await controller.dispose();
});

test('a replayed stream with pauses can be stopped, and a late final message still lands', async () => {
  const fake = new FakeGateway();
  fake.addSession('Chat');
  const controller = await started(fake);
  await controller.send('Go on');
  const streaming = fake.replay(fake.script('r9', 'Go on').slice(0, 5), 2);
  for (let i = 0; i < 50 && !controller.getState().pending?.tools.length; i++) await settle();
  assert.equal(controller.getState().pending?.tools[0].status, 'running');
  await controller.stop();
  assert.deepEqual(fake.callsTo('stop'), [['s1']]);
  const row = last(controller.getState());
  assert.equal(row.kind === 'reply' && row.status, 'stopped');
  assert.equal(controller.getState().pending, null);
  await streaming;
  // events after the stop open no new draft for the same request id... the next deltas belong to the stopped request
  fake.emit({ type: 'message.complete', requestId: 'r9', content: 'final text' });
  const updated = last(controller.getState());
  assert.equal(updated.kind === 'reply' && updated.answer, 'final text');
  assert.equal(controller.getState().rows.length, 2);
  await controller.dispose();
  assert.equal(fake.handlers.size, 0, 'nothing is left subscribed after dispose');
});

test('startup send waits for the primary session and keeps the early text and JPEG', async () => {
  const fake = new FakeGateway();
  const home = fake.addSession('Jaeger Chat');
  let release!: () => void;
  fake.listGate = new Promise<void>((resolve) => { release = resolve; });
  composerDraftStore.clearSent(null);
  composerDraftStore.patch(null, { text: 'Local mobile test', images: ['data:image/jpeg;base64,AA'] });
  const controller = new ChatController(fake, { healthIntervalMs: 0 });
  const starting = controller.start();
  await settle();
  assert.equal(controller.getState().sessionId, null);
  const sent = await Promise.race([
    controller.send('Local mobile test', ['data:image/jpeg;base64,AA']),
    new Promise<string>((resolve) => setTimeout(() => resolve('hung'), 200)),
  ]);
  assert.equal(sent, false);
  assert.equal(fake.callsTo('send').length, 0);
  assert.equal(fake.callsTo('createSession').length, 0);
  release();
  await starting;
  assert.equal(controller.getState().sessionId, home.sessionId);
  assert.equal(composerDraftStore.get(home.sessionId).text, 'Local mobile test');
  assert.deepEqual(composerDraftStore.get(home.sessionId).images, ['data:image/jpeg;base64,AA']);
  composerDraftStore.clearSent(null);
  composerDraftStore.clearSent(home.sessionId);
  await controller.dispose();
});

test('a blank start can still send before any session exists', async () => {
  const fake = new FakeGateway();
  const controller = new ChatController(fake, { healthIntervalMs: 0, startBlank: true });
  await controller.start();
  assert.equal(controller.getState().sessionId, null);
  assert.equal(await controller.send('Hi'), true);
  assert.equal(fake.callsTo('createSession').length, 1);
  assert.equal(fake.callsTo('send').length, 1);
  await controller.dispose();
});

test('a send the gateway refuses leaves a retryable row; retry resends the same prompt without another user row', async () => {
  const fake = new FakeGateway();
  fake.addSession('Chat');
  const controller = await started(fake);
  fake.sendFails = true;
  assert.equal(await controller.send('Hello'), false);
  const row = last(controller.getState());
  assert.equal(row.kind, 'failed');
  assert.equal(row.kind === 'failed' && row.message, 'socket closed');
  assert.equal(retryPrompt(controller.getState(), row.id), 'Hello');
  fake.sendFails = false;
  assert.equal(await controller.retry(row.id), true);
  assert.deepEqual(fake.callsTo('send').map((a) => a[1]), ['Hello', 'Hello']);
  assert.equal(controller.getState().rows.length, 1); // no second user row
  fake.emit({ type: 'request.open', requestId: 'r2', kind: 'chat' });
  fake.emit({ type: 'message.complete', requestId: 'r2', content: 'Hi' });
  assert.equal(last(controller.getState()).kind, 'reply');
  assert.equal(await controller.retry('no-such-row'), false);
  await controller.dispose();
});

test('retry after a dropped connection sends the same text and JPEG again', async () => {
  const fake = new FakeGateway();
  fake.addSession('Chat');
  const controller = await started(fake);
  const images = ['data:image/jpeg;base64,AA'];
  fake.sendFails = true;
  assert.equal(await controller.send('Look at this', images), false);
  const row = last(controller.getState());
  assert.equal(row.kind, 'failed');
  assert.deepEqual(row.kind === 'failed' ? row.images : undefined, images);
  fake.sendFails = false;
  assert.equal(await controller.retry(row.id), true);
  const sent = fake.callsTo('send');
  assert.deepEqual(sent[sent.length - 1], [controller.getState().sessionId, 'Look at this', images]);
  await controller.dispose();
});

test('an error mid-reply marks the reply failed and retry resends its prompt', async () => {
  const fake = new FakeGateway();
  fake.addSession('Chat');
  const controller = await started(fake);
  const photos = ['data:image/png;base64,AAAA'];
  await controller.send('Try', photos);
  fake.emit({ type: 'request.open', requestId: 'r1', kind: 'chat' });
  fake.emit({ type: 'message.delta', channel: 'answer', delta: 'Half', requestId: 'r1' });
  fake.emit({ type: 'error', message: 'model offline', requestId: 'r1' });
  const row = last(controller.getState());
  assert.equal(row.kind === 'reply' && row.status, 'failed');
  assert.equal(row.kind === 'reply' && row.answer, 'Half');
  assert.equal(retryPrompt(controller.getState(), row.id), 'Try');
  await controller.retry(row.id);
  assert.equal(fake.callsTo('send')[1][1], 'Try');
  assert.deepEqual(fake.callsTo('send')[1][2], photos);
  assert.equal(controller.getState().rows.length, 2);
  await controller.dispose();
});

test('events for another session are dropped; a late history for a session we left is ignored', async () => {
  const fake = new FakeGateway();
  fake.addSession('One', [{ id: 'a', role: 'user', content: 'one', createdAt: 1 }]);
  fake.addSession('Two', [{ id: 'b', role: 'user', content: 'two', createdAt: 2 }]);
  const controller = await started(fake, { initialSessionId: 's1' });
  const one = controller.getState().rows[0];
  assert.equal(one.kind === 'message' && one.content, 'one');
  fake.emit({ type: 'message.delta', channel: 'answer', delta: 'elsewhere', requestId: 'rx', sessionId: 's2' } as GatewayEvent);
  assert.equal(controller.getState().pending, null);
  assert.equal(controller.getState().rows.length, 1);

  let release: () => void = () => undefined;
  fake.gate = new Promise<void>((resolve) => { release = resolve; });
  const switching = controller.selectSession('s2');
  await settle();
  assert.equal(controller.getState().sessionId, 's2');
  assert.equal(controller.getState().rows.length, 0);
  release();
  await switching;
  await settle();
  assert.equal(controller.getState().rows.length, 1);
  const two = controller.getState().rows[0];
  assert.equal(two.kind === 'message' && two.content, 'two');
  await controller.dispose();
});

test('health failure and a closed connection show offline; reconnect and a good health clear it', async () => {
  const fake = new FakeGateway();
  fake.addSession('Chat');
  const controller = await started(fake);
  fake.healthFails = true;
  await controller.refreshHealth();
  assert.equal(controller.getState().healthFailed, true);
  assert.equal(isOffline(controller.getState()), true);
  fake.healthFails = false;
  await controller.refreshHealth();
  assert.equal(isOffline(controller.getState()), false);
  fake.emit({ type: 'connection', state: 'closed' });
  assert.equal(isOffline(controller.getState()), true);
  fake.connectFails = true;
  await controller.reconnect();
  assert.equal(controller.getState().connection, 'closed');
  assert.ok(controller.getState().rows.some((r) => r.kind === 'failed' && r.message.includes('socket refused')));
  fake.connectFails = false;
  await controller.reconnect();
  assert.equal(controller.getState().connection, 'open');
  assert.equal(isOffline(controller.getState()), false);
  await controller.dispose();
});

test('sessions: new, rename, delete with a confirm step upstream, and the open one moves on', async () => {
  const fake = new FakeGateway();
  fake.addSession('Old one');
  fake.addSession('Newest');
  const controller = await started(fake);
  assert.equal(controller.getState().sessionId, 's2');
  const created = await controller.newSession();
  assert.ok(created);
  assert.equal(controller.getState().sessionId, created!.sessionId);
  assert.equal(controller.getState().sessions.length, 3);
  assert.equal(controller.getState().rows.length, 0);
  await controller.renameSession(created!.sessionId, '  Renamed  ');
  assert.equal(controller.getState().sessions.find((s) => s.sessionId === created!.sessionId)?.title, 'Renamed');
  assert.deepEqual(fake.callsTo('renameSession'), [[created!.sessionId, 'Renamed']]);
  await controller.deleteSession(created!.sessionId);
  assert.equal(controller.getState().sessions.length, 2);
  assert.equal(controller.getState().sessionId, 's2'); // the newest remaining conversation opens
  assert.equal(controller.getState().rows.length, 0); // ...which has no messages yet
  await controller.deleteSession('s1');
  assert.equal(controller.getState().sessionId, 's2');
  await controller.deleteSession('s2');
  assert.equal(controller.getState().sessions.length, 1); // an empty account gets a fresh conversation
  await controller.dispose();
});

test('model picker changes only its chat, even without the session_selection flag; default is a separate action', async () => {
  const fake = new FakeGateway();
  fake.addSession('Chat');
  const controller = await started(fake);
  assert.deepEqual((await controller.models()).map((m) => m.id), ['local-small', 'cloud-big']);
  assert.equal(controller.getState().routing?.primary, 'auto');
  const routing = await controller.setPrimary('cloud-big');
  assert.equal(routing?.primary, 'cloud-big');
  assert.deepEqual(fake.callsTo('selectModel'), [['s1', 'Custom', 'cloud-big']]);
  assert.deepEqual(fake.callsTo('setRouting'), []);
  assert.equal(controller.getState().routing?.primary, 'cloud-big');
  assert.equal((await controller.setPrimary('auto'))?.primary, 'auto');
  assert.deepEqual(fake.callsTo('followDefault'), [['s1']]);
  assert.deepEqual(fake.callsTo('setRouting'), []);
  await controller.setGlobalDefault('local-small');
  assert.deepEqual(fake.callsTo('setRouting'), [[{ primary: 'local-small' }]]);
  await controller.dispose();
});

test('picker without session selection capability fails closed instead of updating global default', async () => {
  const fake = new FakeGateway();
  fake.composer = undefined;
  fake.addSession('Chat');
  const controller = await started(fake);
  assert.equal(await controller.setPrimary('cloud-big'), null);
  assert.deepEqual(fake.callsTo('setRouting'), []);
  await controller.dispose();
});

test('an approval arrives as an open request and the answer clears it', async () => {
  const fake = new FakeGateway();
  fake.addSession('Chat');
  const controller = await started(fake);
  await controller.send('Deploy');
  fake.emit({ type: 'request.open', requestId: 'p1', kind: 'approval', prompt: 'run deploy.sh' });
  assert.deepEqual(controller.getState().openRequest, { requestId: 'p1', kind: 'approval', prompt: 'run deploy.sh' });
  await controller.respond('p1', 'approve');
  assert.deepEqual(fake.callsTo('respond'), [['p1', 'approve', undefined]]);
  assert.equal(controller.getState().openRequest, null);
  await controller.dispose();
});

test('sessions: branch opens the lineage-named child with one idempotency key; export returns the file or reports the failure', async () => {
  const fake = new FakeGateway();
  fake.addSession('Plan');
  const controller = await started(fake);
  const child = await controller.branchSession('s1');
  assert.ok(child);
  assert.equal(child!.title, 'Plan #2');
  assert.equal(controller.getState().sessionId, child!.sessionId);
  const [[parentId, opts]] = fake.callsTo('branchSession') as [[string, { idempotencyKey?: string }]];
  assert.equal(parentId, 's1');
  assert.ok(opts.idempotencyKey && opts.idempotencyKey.length >= 8);
  assert.equal(await controller.branchSession('missing'), null);
  assert.ok(controller.getState().rows.some((r) => r.kind === 'failed' && /Could not branch/.test(r.message)));
  const file = await controller.exportSession('s1');
  assert.deepEqual(file, { filename: 's1.md', mime: 'text/markdown', text: '# chat' });
  assert.equal(await controller.exportSession('missing'), null);
});

test('sessions: message search returns hits or null when it fails; lineage lists the branch for the branches view', async () => {
  const fake = new FakeGateway();
  fake.addSession('Plan', [{ id: 'm1', role: 'user', content: 'Draft the launch checklist', createdAt: 0 }]);
  fake.addSession('Notes', [{ id: 'm2', role: 'assistant', content: 'nothing relevant', createdAt: 0 }]);
  const controller = await started(fake);
  assert.deepEqual(await controller.searchChats('x'), []);
  assert.equal(fake.callsTo('searchChats').length, 0);
  const hits = await controller.searchChats('  launch ');
  assert.deepEqual(hits?.map((h) => [h.sessionId, h.sessionTitle]), [['s1', 'Plan']]);
  assert.deepEqual(fake.callsTo('searchChats')[0], ['launch', { limit: 20 }]);
  fake.searchFails = true;
  assert.equal(await controller.searchChats('launch'), null);
  assert.ok(!controller.getState().rows.some((r) => r.kind === 'failed'));
  const child = await controller.branchSession('s1');
  const lineage = await controller.sessionLineage('s1');
  assert.deepEqual(lineage?.children.map((c) => c.sessionId), [child!.sessionId]);
  assert.equal(await controller.sessionLineage('missing'), null);
});

test('settings.updated: conversational configuration update refreshes routing and models without resetting chat state', async () => {
  const fake = new FakeGateway();
  fake.addSession('Main', [{ id: 'm1', role: 'user', content: 'Switch model', createdAt: 0 }]);
  const controller = await started(fake);
  const routingBefore = fake.callsTo('getRouting').length;
  const modelsBefore = fake.callsTo('listModels').length;
  fake.routing = { primary: 'codex:gpt-6-sol', fallback: 'omlx:qwen3-8b', primaryPinned: true, reasoning_effort: 'high' };
  fake.emit({
    type: 'settings.updated',
    revisionId: 'cfg_abc12345',
    changedKeys: ['model', 'reasoning_effort'],
    actor: 'agent_tool',
  });
  await new Promise((r) => setTimeout(r, 15));
  assert.equal(fake.callsTo('getRouting').length, routingBefore + 1);
  assert.equal(fake.callsTo('listModels').length, modelsBefore + 1);
  assert.equal(controller.getState().routing?.primary, 'codex:gpt-6-sol');
  assert.equal(controller.getState().rows.length, 1);
  await controller.dispose();
});


test('background session sync picks up phone changes without switching chats', async (t) => {
  t.mock.timers.enable({ apis: ['setInterval'] });
  const fake = new FakeGateway();
  const current = fake.addSession('Web');
  const controller = new ChatController(fake);
  await controller.start();
  const phone = fake.addSession('Phone');
  t.mock.timers.tick(15_000);
  await new Promise<void>((resolve) => setImmediate(resolve));
  assert.ok(controller.getState().sessions.some(s => s.sessionId === phone.sessionId));
  assert.equal(controller.getState().sessionId, current.sessionId);
  await controller.dispose();
  const calls = fake.callsTo('listSessions').length;
  t.mock.timers.tick(15_000);
  assert.equal(fake.callsTo('listSessions').length, calls);
});

test('reconnect refreshes sessions so changes made on Hermes iOS appear immediately', async () => {
  const fake = new FakeGateway();
  const initial = fake.addSession('Web');
  const controller = new ChatController(fake, { healthIntervalMs: 0 });
  await controller.start();
  const phone = fake.addSession('From Hermes iOS');
  fake.emit({ type: 'connection', state: 'closed' });
  fake.emit({ type: 'connection', state: 'open' });
  await new Promise<void>((resolve) => setImmediate(resolve));
  assert.ok(controller.getState().sessions.some((s) => s.sessionId === phone.sessionId));
  assert.equal(controller.getState().sessionId, initial.sessionId);
  await controller.dispose();
});


test('repeated failed retries retain the original photos and reuse stable inputId', async () => {
  const fake = new FakeGateway();
  fake.addSession('Chat');
  const controller = await started(fake);
  const photos = ['data:image/png;base64,AAAA'];
  fake.sendFails = true;
  assert.equal(await controller.send('Caption', photos), false);
  assert.equal(await controller.retry(last(controller.getState()).id), false);
  fake.sendFails = false;
  assert.equal(await controller.retry(last(controller.getState()).id), true);
  assert.deepEqual(fake.callsTo('send').map(args => args[2]), [photos, photos, photos]);
  const ids = fake.sendInputIds;
  assert.equal(typeof ids[0], 'string');
  assert.ok(String(ids[0]).length > 0);
  assert.deepEqual(ids, [ids[0], ids[0], ids[0]]);
  await controller.dispose();
});

test('returning to a tab paints its own rows before resume, without creating a chat', async () => {
  const fake = new FakeGateway();
  fake.addSession('One', [{ id: 'a', role: 'user', content: 'one', createdAt: 1 }]);
  fake.addSession('Two', [{ id: 'b', role: 'user', content: 'two', createdAt: 2 }]);
  const c = await started(fake, {initialSessionId: 's1'});
  try {
    const cold = c.selectSession('s2');
    assert.equal(c.getState().loadingHistory, true);
    assert.deepEqual(c.getState().rows, []);
    await cold;
    const two = c.getState().rows;
    let release!: () => void;
    fake.gate = new Promise<void>(resolve => { release = resolve; });
    const first = c.selectSession('s1');
    const row = c.getState().rows[0];
    assert.equal(row.kind === 'message' && row.content, 'one');
    const last = c.selectSession('s2');
    assert.deepEqual(c.getState().rows, two);
    release();
    await Promise.all([first, last]);
    assert.equal(c.getState().sessionId, 's2');
    assert.equal(c.getState().loadingHistory, false);
    assert.deepEqual(c.getState().rows, two);
    assert.equal(fake.callsTo('createSession').length, 0);
  } finally { await c.dispose(); }
});

test('hidden chat continues, indicates unread, and never leaks into the selected chat', async () => {
  const fake = new FakeGateway();
  fake.addSession('One'); fake.addSession('Two');
  const c = await started(fake, {initialSessionId:'s1'});
  try {
    const delta = (sessionId:string, text:string) => fake.emit({type:'message.delta',sessionId,requestId:'r',channel:'answer',delta:text} as GatewayEvent);
    delta('s1','first');
    await c.selectSession('s2');
    delta('s2','second'); delta('s1',' reply');
    assert.equal(c.tabStatus('s1'), 'Running');
    fake.emit({type:'message.complete',sessionId:'s1',requestId:'r',content:''} as GatewayEvent);
    assert.equal(c.tabStatus('s1'), 'Unread');
    assert.equal(c.getState().pending?.answer, 'second');
    const opening = c.selectSession('s1');
    const row = c.getState().rows.at(-1);
    assert.equal(row?.kind === 'reply' && row.answer, 'first reply');
    assert.equal(c.tabStatus('s1'), '');
    assert.equal(c.tabStatus('s2'), 'Running');
    await opening;
    const back = c.selectSession('s2');
    fake.emit({type:'history', messages:[], continuing:true});
    await back;
    delta('s2',' reply');
    assert.equal(c.getState().pending?.answer, 'second reply');
  } finally { await c.dispose(); }
});

test('an approval is local and stopping a waiting pane preserves the other pane', async () => {
  const left = new FakeGateway(), right = new FakeGateway();
  left.addSession('First');
  right.addSession('Second');
  const a = await started(left), b = await started(right);
  try {
    left.emit({type:'request.open', requestId:'left', kind:'approval'});
    right.emit({type:'request.open', requestId:'right', kind:'approval'});
    await a.respond('right', 'approve');
    assert.equal(left.callsTo('respond').length, 0);
    left.stopFails = true;
    await a.stop();
    assert.equal(a.getState().openRequest?.requestId, 'left');
    left.stopFails = false;
    await a.stop();
    assert.equal(a.getState().openRequest, null);
    assert.equal(b.getState().openRequest?.requestId, 'right');
    assert.equal(right.callsTo('stop').length, 0);
    await b.respond('right', 'approve');
    assert.deepEqual(right.callsTo('respond'), [['right','approve',undefined]]);
  } finally {
    await Promise.all([a.dispose(), b.dispose()]);
  }
});
