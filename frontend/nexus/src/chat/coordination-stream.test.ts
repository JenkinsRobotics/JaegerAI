import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { classifyMessage } from './routine-filter.ts';
import { parseCoordinationMetadata } from './coordination-model.ts';
import { emptyState, reduce } from './state.ts';
import { translateEvent } from '../gateway/index.ts';
import { GlobalEventsClient, parseCoordinationStreamPayload, type EventSourceLike } from '../gateway/global-events.ts';

describe('coordination_stream inline dispatcher stream', () => {
  it('classifyMessage keeps coordination_stream as chat even when failed or routine', () => {
    const cls = classifyMessage({
      role: 'assistant',
      content: 'Webhook failed',
      metadata: { source: 'coordination_stream', kind: 'routine_wake', status: 'failed', routine: true },
    });
    assert.equal(cls, 'chat');
  });

  it('parseCoordinationMetadata parses peer_message, peer_reply, and routine_wake', () => {
    const pm = parseCoordinationMetadata({
      source: 'coordination_stream',
      kind: 'peer_message',
      from_bot: 'jaeger',
      to_bot: 'alpha',
      target_session_id: 'sess_bot_alpha',
      status: 'queued',
      hop: 1,
      hop_chain: ['jaeger', 'alpha'],
      preview: 'Check build status',
    });
    assert.ok(pm);
    assert.equal(pm.label, 'Messaged @alpha');
    assert.equal(pm.botId, 'alpha');
    assert.equal(pm.targetSessionId, 'sess_bot_alpha');
    assert.equal(pm.status, 'queued');

    const pr = parseCoordinationMetadata({
      source: 'coordination_stream',
      kind: 'peer_reply',
      from_bot: 'alpha',
      to_bot: 'jaeger',
      status: 'completed',
      preview: 'Green on 0.0.9-dev',
    });
    assert.ok(pr);
    assert.equal(pr.label, 'Reply from @alpha');
    assert.equal(pr.targetSessionId, null);

    const rw = parseCoordinationMetadata({
      source: 'coordination_stream',
      kind: 'routine_wake',
      routine_id: 'morning-brief',
      trigger_type: 'webhook',
      status: 'completed',
      preview: 'Triggered via webhook',
    });
    assert.ok(rw);
    assert.equal(rw.label, 'Webhook · morning-brief');
  });

  it('reduce upserts coordination.stream by messageId and respects session scoping', () => {
    let st = reduce(emptyState(), { type: 'session.selected', sessionId: 'sess_dispatch' });
    st = reduce(st, {
      type: 'coordination.stream',
      sessionId: 'sess_other',
      messageId: 'msg_other',
      content: 'Should be ignored',
      createdAt: 1000,
      metadata: { source: 'coordination_stream', kind: 'peer_message', to_bot: 'beta', status: 'queued' },
    });
    assert.equal(st.rows.length, 0);

    st = reduce(st, {
      type: 'coordination.stream',
      sessionId: 'sess_dispatch',
      messageId: 'msg_1',
      content: 'Dispatching...',
      createdAt: 1000,
      metadata: { source: 'coordination_stream', kind: 'peer_message', to_bot: 'alpha', status: 'queued', preview: 'Dispatching...' },
    });
    assert.equal(st.rows.length, 1);
    assert.equal(st.rows[0].kind, 'message');
    assert.equal((st.rows[0] as { metadata?: Record<string, unknown> }).metadata?.status, 'queued');

    st = reduce(st, {
      type: 'coordination.stream',
      sessionId: 'sess_dispatch',
      messageId: 'msg_1',
      content: 'Done!',
      createdAt: 2000,
      metadata: { source: 'coordination_stream', kind: 'peer_message', to_bot: 'alpha', status: 'completed', preview: 'Done!' },
    });
    assert.equal(st.rows.length, 1);
    assert.equal((st.rows[0] as { metadata?: Record<string, unknown> }).metadata?.status, 'completed');
  });

  it('translateEvent translates coordination.stream wire events', () => {
    const out = translateEvent(
      {
        seq: 1,
        event: 'coordination.stream',
        session_id: 'sess_dispatch',
        payload: {
          session_id: 'sess_dispatch',
          message_id: 'msg_ws_1',
          content: 'Reply ready',
          metadata: { source: 'coordination_stream', kind: 'peer_reply', from_bot: 'alpha', status: 'completed' },
        },
      },
      new Map(),
    );
    assert.equal(out.length, 1);
    assert.equal(out[0].type, 'coordination.stream');
    if (out[0].type === 'coordination.stream') {
      assert.equal(out[0].messageId, 'msg_ws_1');
      assert.equal(out[0].sessionId, 'sess_dispatch');
    }
  });

  it('GlobalEventsClient parses SSE coordination.stream frames and tracks cursor', () => {
    const listeners = new Map<string, Array<(ev: { data?: string; lastEventId?: string }) => void>>();
    let closed = false;
    let seenUrl = '';
    const fakeEs: EventSourceLike = {
      addEventListener(type, fn) {
        const arr = listeners.get(type) ?? [];
        arr.push(fn);
        listeners.set(type, arr);
      },
      onerror: null,
      close() { closed = true; },
    };

    const client = new GlobalEventsClient('http://127.0.0.1:33418', (url) => {
      seenUrl = url;
      return fakeEs;
    });
    const received: unknown[] = [];
    client.subscribe((ev) => received.push(ev));
    client.start();

    assert.equal(seenUrl, 'http://127.0.0.1:33418/v1/events/global');
    const handlers = listeners.get('coordination.stream') ?? [];
    assert.equal(handlers.length, 1);
    handlers[0]({
      lastEventId: '42',
      data: JSON.stringify({
        session_id: 'sess_dispatch',
        message_id: 'msg_sse_42',
        metadata: { source: 'coordination_stream', kind: 'peer_message', to_bot: 'alpha', status: 'queued', preview: 'Hi' },
      }),
    });

    assert.equal(client.cursor, 42);
    assert.equal(client.buildUrl(), 'http://127.0.0.1:33418/v1/events/global?after_seq=42');
    assert.equal(received.length, 1);
    client.close();
    assert.equal(closed, true);
  });

  it('accepts numeric message_id from live coordination.stream payloads (D-1)', () => {
    const parsed = parseCoordinationStreamPayload({
      session_id: 'sess_dispatch',
      message_id: 1842,
      content: 'Webhook · Morning brief',
      metadata: { source: 'coordination_stream', kind: 'routine_wake', routine_id: 'morning-brief', status: 'completed' },
    });
    assert.ok(parsed);
    assert.equal(parsed.messageId, '1842');

    const translated = translateEvent(
      {
        seq: 2,
        event: 'coordination.stream',
        session_id: 'sess_dispatch',
        payload: {
          session_id: 'sess_dispatch',
          message_id: 77,
          metadata: { source: 'coordination_stream', kind: 'peer_message', to_bot: 'alpha', status: 'queued' },
        },
      },
      new Map(),
    );
    assert.equal(translated.length, 1);
    if (translated[0].type === 'coordination.stream') assert.equal(translated[0].messageId, '77');
  });

  it('does not synthesize sess_bot_<id> when target_session_id is absent (D-3)', () => {
    const pr = parseCoordinationMetadata({
      source: 'coordination_stream',
      kind: 'peer_reply',
      from_bot: 'alpha',
      to_bot: 'jaeger',
      status: 'completed',
    });
    assert.ok(pr);
    assert.equal(pr.targetSessionId, null);
  });

  it('prefers routine display name from content over routine_id (D-4)', () => {
    const named = parseCoordinationMetadata(
      {
        source: 'coordination_stream',
        kind: 'routine_wake',
        routine_id: 'rt_123',
        trigger_type: 'webhook',
        status: 'completed',
      },
      'Webhook · Morning brief',
    );
    assert.ok(named);
    assert.equal(named.label, 'Webhook · Morning brief');

    const explicit = parseCoordinationMetadata(
      {
        source: 'coordination_stream',
        kind: 'routine_wake',
        routine_id: 'rt_123',
        routine_name: 'Morning brief',
        trigger_type: 'event',
        status: 'completed',
      },
      'ignored',
    );
    assert.ok(explicit);
    assert.equal(explicit.label, 'Event · Morning brief');
  });

  it('restarts GlobalEventsClient after close (D-5)', () => {
    let opens = 0;
    const client = new GlobalEventsClient('http://127.0.0.1:33418', () => {
      opens += 1;
      return { addEventListener() {}, onerror: null, close() {} };
    });
    client.start();
    client.close();
    client.start();
    assert.equal(opens, 2);
    client.close();
  });

  it('preserves non-empty content when a live upsert carries an empty content (D-4)', () => {
    let st = reduce(emptyState(), { type: 'session.selected', sessionId: 'sess_dispatch' });
    st = reduce(st, {
      type: 'coordination.stream',
      sessionId: 'sess_dispatch',
      messageId: 'msg_keep',
      content: 'Webhook · Morning brief',
      createdAt: 1000,
      metadata: { source: 'coordination_stream', kind: 'routine_wake', routine_id: 'morning-brief', status: 'queued' },
    });
    st = reduce(st, {
      type: 'coordination.stream',
      sessionId: 'sess_dispatch',
      messageId: 'msg_keep',
      content: '',
      createdAt: 2000,
      metadata: { source: 'coordination_stream', kind: 'routine_wake', routine_id: 'morning-brief', status: 'completed' },
    });
    assert.equal(st.rows.length, 1);
    assert.equal(st.rows[0].kind, 'message');
    if (st.rows[0].kind === 'message') {
      assert.equal(st.rows[0].content, 'Webhook · Morning brief');
      assert.equal(st.rows[0].metadata?.status, 'completed');
    }
  });
});
