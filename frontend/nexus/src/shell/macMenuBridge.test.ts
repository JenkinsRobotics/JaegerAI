import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import {
  installMacMenuBridge,
  isNativeProjectPickerAvailable,
  pickNativeProjectPaths,
  readMacSceneBudget,
  type MacSceneBudget,
} from './macMenuBridge.ts';

describe('Mac app 5-event menu & lifecycle bridge', () => {
  it('handles jaeger:menu (new & open), jaeger:activity, and jaeger:awake with synchronous preventDefault()', () => {
    const target = new EventTarget();
    const doc = { documentElement: { dataset: {} as Record<string, string | undefined> } };
    const calls: string[] = [];

    const dispose = installMacMenuBridge(
      {
        onNewChat: () => calls.push('new'),
        onOpenSession: (sid) => calls.push(`open:${sid}`),
        onOpenActivity: () => calls.push('activity'),
        onOpenSettings: () => calls.push('awake'),
      },
      target,
      doc,
    );

    const evNew = new CustomEvent('jaeger:menu', { cancelable: true, detail: { action: 'new', sessionId: '' } });
    assert.equal(target.dispatchEvent(evNew), false, 'jaeger:menu new must call preventDefault() synchronously');
    assert.equal(evNew.defaultPrevented, true);

    const evOpen = new CustomEvent('jaeger:menu', { cancelable: true, detail: { action: 'open', sessionId: 'sess_bot_alpha' } });
    assert.equal(target.dispatchEvent(evOpen), false, 'jaeger:menu open must call preventDefault() synchronously');
    assert.equal(evOpen.defaultPrevented, true);

    const evActivity = new CustomEvent('jaeger:activity', { cancelable: true, detail: { action: '', sessionId: '' } });
    assert.equal(target.dispatchEvent(evActivity), false, 'jaeger:activity must call preventDefault() synchronously');
    assert.equal(evActivity.defaultPrevented, true);

    const evAwake = new CustomEvent('jaeger:awake', { cancelable: true, detail: { action: '', sessionId: '' } });
    assert.equal(target.dispatchEvent(evAwake), false, 'jaeger:awake must call preventDefault() synchronously');
    assert.equal(evAwake.defaultPrevented, true);

    assert.deepEqual(calls, ['new', 'open:sess_bot_alpha', 'activity', 'awake']);

    dispose();
    const afterDispose = new CustomEvent('jaeger:activity', { cancelable: true, detail: { action: '', sessionId: '' } });
    assert.equal(target.dispatchEvent(afterDispose), true, 'disposed listener must not preventDefault');
  });

  it('reads dataset.jaegerSceneBudget on non-cancelable jaeger:scene-budget events', () => {
    const target = new EventTarget();
    const doc = { documentElement: { dataset: { jaegerSceneBudget: 'active' } as Record<string, string | undefined> } };
    const seen: MacSceneBudget[] = [];

    const dispose = installMacMenuBridge(
      {
        onNewChat: () => {},
        onOpenSession: () => {},
        onOpenActivity: () => {},
        onOpenSettings: () => {},
        onSceneBudgetChange: (b) => seen.push(b),
      },
      target,
      doc,
    );

    assert.equal(readMacSceneBudget(doc), 'active');
    doc.documentElement.dataset.jaegerSceneBudget = 'low-power';
    target.dispatchEvent(new Event('jaeger:scene-budget'));
    doc.documentElement.dataset.jaegerSceneBudget = 'hidden';
    target.dispatchEvent(new Event('jaeger:scene-budget'));

    assert.deepEqual(seen, ['active', 'low-power', 'hidden']);
    dispose();
  });

  it('calls window.webkit.messageHandlers.jaegerProject.postMessage({ multiple }) and returns [path] or []', async () => {
    assert.equal(isNativeProjectPickerAvailable({}), false);
    assert.deepEqual(await pickNativeProjectPaths({ multiple: false }, {}), []);

    const received: Array<{ multiple: boolean }> = [];
    const mockWin = {
      webkit: {
        messageHandlers: {
          jaegerProject: {
            async postMessage(payload: { multiple: boolean }) {
              received.push(payload);
              return payload.multiple ? ['/Users/matthewjenkins/GitHub/JaegerAI', '/tmp/demo'] : ['/Users/matthewjenkins/GitHub/JaegerAI'];
            },
          },
        },
      },
    };

    assert.equal(isNativeProjectPickerAvailable(mockWin), true);
    const single = await pickNativeProjectPaths({ multiple: false }, mockWin);
    const multi = await pickNativeProjectPaths({ multiple: true }, mockWin);
    assert.deepEqual(single, ['/Users/matthewjenkins/GitHub/JaegerAI']);
    assert.deepEqual(multi, ['/Users/matthewjenkins/GitHub/JaegerAI', '/tmp/demo']);
    assert.deepEqual(received, [{ multiple: false }, { multiple: true }]);
  });
});
