import test from 'node:test';
import assert from 'node:assert/strict';
import { notifyNativeTheme } from './macMenuBridge.ts';

test('notifyNativeTheme posts { theme } to jaegerTheme when the native handler exists', () => {
  const posted: unknown[] = [];
  const win = {
    webkit: {
      messageHandlers: {
        jaegerTheme: {
          postMessage(payload: { theme: string }) {
            posted.push(payload);
          },
        },
      },
    },
  };
  assert.equal(notifyNativeTheme('dark', win), true);
  assert.equal(notifyNativeTheme('light', win), true);
  assert.equal(notifyNativeTheme('system', win), true);
  assert.deepEqual(posted, [{ theme: 'dark' }, { theme: 'light' }, { theme: 'system' }]);
});

test('notifyNativeTheme is a safe no-op when webkit or jaegerTheme is absent', () => {
  assert.equal(notifyNativeTheme('dark', {}), false);
  assert.equal(notifyNativeTheme('light', { webkit: {} }), false);
  assert.equal(notifyNativeTheme('system', { webkit: { messageHandlers: {} } }), false);
  assert.equal(notifyNativeTheme('dark', undefined), false);
});
