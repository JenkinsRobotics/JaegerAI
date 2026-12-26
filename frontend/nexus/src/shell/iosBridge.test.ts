import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  formatSharedCapture,
  installIOSBridgeListeners,
  isIOSHost,
  setIOSAudioSession,
  streamAppleIntelligence,
  syncIOSHandoff,
  syncIOSLiveActivity,
  triggerIOSHaptic,
} from './iosBridge.ts';

function makeMockWindow() {
  const sent: unknown[] = [];
  const target = new EventTarget();
  const win = {
    webkit: {
      messageHandlers: {
        jaegerIOS: {
          postMessage: (msg: unknown) => sent.push(msg),
        },
      },
    },
    addEventListener: target.addEventListener.bind(target),
    removeEventListener: target.removeEventListener.bind(target),
    dispatchEvent: target.dispatchEvent.bind(target),
  } as unknown as Window;
  return { win, sent };
}

test('iosBridge sends haptics, Live Activity, audio session, and Handoff messages', () => {
  const { win, sent } = makeMockWindow();
  assert.equal(isIOSHost(win), true);
  assert.equal(triggerIOSHaptic('success', win), true);
  assert.equal(
    syncIOSLiveActivity(
      { action: 'update', sessionId: 's1', title: 'Build', step: 'Running tests', progress: 1.4, needsApproval: true },
      win,
    ),
    true,
  );
  assert.equal(setIOSAudioSession('voice', win), true);
  assert.equal(syncIOSHandoff('s1', 'Mobile audit', win), true);

  assert.deepEqual(sent, [
    { type: 'haptic', style: 'success' },
    {
      type: 'liveActivity',
      action: 'update',
      sessionId: 's1',
      title: 'Build',
      step: 'Running tests',
      progress: 1,
      needsApproval: true,
    },
    { type: 'audioSession', mode: 'voice' },
    { type: 'handoff', sessionId: 's1', title: 'Mobile audit' },
  ]);
});

test('formatSharedCapture combines text and URL without duplicating URL', () => {
  assert.equal(formatSharedCapture({ text: 'Check this', url: 'https://jaeger.ai' }), 'Check this\nhttps://jaeger.ai');
  assert.equal(formatSharedCapture({ text: 'See https://jaeger.ai', url: 'https://jaeger.ai' }), 'See https://jaeger.ai');
  assert.equal(formatSharedCapture({ url: 'https://jaeger.ai' }), 'https://jaeger.ai');
  assert.equal(formatSharedCapture({}), '');
});

test('streamAppleIntelligence streams chunks and removes listener on done', () => {
  const { win, sent } = makeMockWindow();
  const received: Array<{ chunk: string; done: boolean; error?: string }> = [];
  streamAppleIntelligence('Summarize', (chunk, done, error) => received.push({ chunk, done, error }), win);
  assert.equal(sent.length, 1);
  const reqId = (sent[0] as { requestId: string }).requestId;

  win.dispatchEvent(new CustomEvent('jaeger:ios-ai-chunk', { detail: { requestId: reqId, chunk: 'Hello ', done: false } }));
  win.dispatchEvent(new CustomEvent('jaeger:ios-ai-chunk', { detail: { requestId: reqId, chunk: 'world', done: true } }));
  win.dispatchEvent(new CustomEvent('jaeger:ios-ai-chunk', { detail: { requestId: reqId, chunk: 'ignored', done: false } }));

  assert.deepEqual(received, [
    { chunk: 'Hello ', done: false, error: undefined },
    { chunk: 'world', done: true, error: undefined },
  ]);
});

test('installIOSBridgeListeners routes intent, share, and network events and cleans up', () => {
  const { win } = makeMockWindow();
  const log: string[] = [];
  const dispose = installIOSBridgeListeners(
    {
      onIntent: (d) => log.push(`intent:${d.action}:${d.prompt ?? ''}`),
      onShare: (text) => log.push(`share:${text}`),
      onNetwork: (n) => log.push(`net:${n.online}:${n.interface}`),
    },
    win,
  );

  win.dispatchEvent(new CustomEvent('jaeger:ios-intent', { detail: { action: 'voice' } }));
  win.dispatchEvent(new CustomEvent('jaeger:ios-share', { detail: { text: 'Article', url: 'https://example.com' } }));
  win.dispatchEvent(new CustomEvent('jaeger:ios-network', { detail: { online: true, interface: 'cellular', constrained: false, expensive: true } }));
  dispose();
  win.dispatchEvent(new CustomEvent('jaeger:ios-intent', { detail: { action: 'estop' } }));

  assert.deepEqual(log, [
    'intent:voice:',
    'share:Article\nhttps://example.com',
    'net:true:cellular',
  ]);
});
