import test from 'node:test';
import assert from 'node:assert/strict';
import type { Gateway, GatewayEvent } from '../gateway/index.ts';
import { JaegerAppRuntime } from './appRuntime.ts';

function fakeGateway() {
  const listeners = new Set<(e: GatewayEvent) => void>();
  const gw = {
    onEvent(fn: (e: GatewayEvent) => void) {
      listeners.add(fn);
      return () => { listeners.delete(fn); };
    },
  } as unknown as Gateway;
  return {
    gw,
    emit: (e: GatewayEvent) => { for (const fn of listeners) fn(e); },
    listenerCount: () => listeners.size,
  };
}

test('JaegerAppRuntime attaches one authoritative listener and deduplicates sequenced events', () => {
  const { gw, emit, listenerCount } = fakeGateway();
  const rt = new JaegerAppRuntime(gw);
  rt.start();
  rt.start();
  assert.equal(listenerCount(), 1, 'start() must be idempotent');

  emit({ type: 'request.open', seq: 10 } as unknown as GatewayEvent);
  emit({ type: 'request.open', seq: 10 } as unknown as GatewayEvent);
  assert.equal(rt.getSnapshot().pendingApprovals, 1, 'duplicate seq must not double-count approvals');

  emit({ type: 'message.complete', seq: 11 } as unknown as GatewayEvent);
  assert.equal(rt.getSnapshot().pendingApprovals, 0);

  rt.dispose();
  assert.equal(listenerCount(), 0);
});

test('JaegerAppRuntime owns media, voice, camera, browser, and E-Stop state independently of mounted views', () => {
  const { gw } = fakeGateway();
  const rt = new JaegerAppRuntime(gw);

  rt.ingestMediaEvent({ event: 'camera_state', awake: true, estopLatched: true, tracking: true });
  assert.equal(rt.getSnapshot().cameraState?.awake, true);
  assert.equal(rt.getSnapshot().estop.active, true);

  rt.ingestMediaEvent({ event: 'avatar', emotion: 'focused', gesture: 'nod' });
  assert.equal(rt.getSnapshot().mood, 'focused');
  assert.equal(rt.getSnapshot().avatarAction?.gesture, 'nod');

  rt.ingestMediaEvent({ event: 'browser', url: 'https://jaeger.local/docs' });
  assert.equal(rt.getSnapshot().browserUrl, 'https://jaeger.local/docs');
  assert.equal(rt.getSnapshot().browserRequestSeq, 1);

  rt.setVoiceState({ liveVoice: true, voicePhase: 'listening' });
  rt.navigate('settings');
  assert.equal(rt.getSnapshot().activePage, 'settings');
  assert.equal(rt.getSnapshot().previousPage, 'chat');
  assert.equal(rt.getSnapshot().liveVoice, true, 'navigating must never drop live voice state');
  assert.equal(rt.getSnapshot().estop.active, true, 'navigating must never reset E-Stop');
});

test('JaegerAppRuntime isolates extension failures without affecting core state', () => {
  const { gw } = fakeGateway();
  const rt = new JaegerAppRuntime(gw);
  rt.markExtensionFailed('worldview', 'WebGL context lost');
  assert.equal(rt.getSnapshot().failedExtensions.worldview, 'WebGL context lost');
  rt.clearExtensionFailure('worldview');
  assert.equal(rt.getSnapshot().failedExtensions.worldview, undefined);
});

test('browser requests are foreground only, deduplicated and consumed once', () => {
  const {gw} = fakeGateway();
  const rt = new JaegerAppRuntime(gw);
  const event = {type:'browser.open', sessionId:'a', actionId:'one', url:'https://example.org', requestId:'r'} as const;
  rt.setSession('b');
  rt.ingestGatewayEvent(event);
  assert.equal(rt.getSnapshot().browserUrl, null);
  rt.setSession('a');
  rt.ingestGatewayEvent(event);
  rt.ingestGatewayEvent({...event, actionId:'two'});
  rt.finishBrowserRequest(1);
  assert.equal(rt.getSnapshot().browserUrl, event.url);
  rt.finishBrowserRequest(2);
  rt.ingestGatewayEvent(event);
  assert.equal(rt.getSnapshot().browserUrl, null);
  rt.openBrowserUrl(event.url);
  rt.setSession('b');
  assert.equal(rt.getSnapshot().browserUrl, null);
});

test('reload restores a core page in this window while launch and deep links take priority', () => {
  const { gw } = fakeGateway();
  const storage = new Map<string, string>();
  let type = 'navigate';
  const location = { hash: '', search: '' };
  const original = Object.getOwnPropertyDescriptor(globalThis, 'window');
  Object.defineProperty(globalThis, 'window', { configurable: true, value: {
    performance: { getEntriesByType: () => [{ type }] },
    location,
    sessionStorage: {
      getItem: (key: string) => storage.get(key),
      setItem: (key: string, value: string) => storage.set(key, value),
    },
  }});
  try {
    const launch = () => new JaegerAppRuntime(gw);
    launch().navigate('work');
    type = 'reload';
    assert.equal(launch().getSnapshot().activePage, 'work');
    location.hash = '#/settings/models';
    assert.equal(launch().getSnapshot().activePage, 'chat');
    location.hash = '';
    launch().navigate('agents');
    location.search = '?welcome';
    assert.equal(launch().getSnapshot().activePage, 'chat');
    location.search = '';
    launch().navigate('agents');
    type = 'navigate';
    assert.equal(launch().getSnapshot().activePage, 'chat');
    type = 'reload';
    assert.equal(launch().getSnapshot().activePage, 'chat');
    launch().navigate('unknown-extension');
    assert.equal(launch().getSnapshot().activePage, 'chat');
  } finally {
    if (original) Object.defineProperty(globalThis, 'window', original);
    else Reflect.deleteProperty(globalThis, 'window');
  }
});
