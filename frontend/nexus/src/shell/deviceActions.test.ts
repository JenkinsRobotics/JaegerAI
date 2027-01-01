import test from 'node:test';
import assert from 'node:assert/strict';
import { addDeviceInput, deviceActions } from './deviceActions.ts';

test('native input only appends an explicit nonempty result and exposes errors', async () => {
  assert.equal(deviceActions({}), undefined);
  const appended: string[] = [], warnings: string[] = [];
  for (const result of ['scan', '', null, new Error('Denied')]) {
    await addDeviceInput('original', s => appended.push(s), s => warnings.push(s), {
      webkit: {messageHandlers: {jaegerDeviceActions: {postMessage: async draft => {
        assert.equal(draft, 'original');
        if (result instanceof Error) throw result;
        return result;
      }}}},
    });
  }
  assert.deepEqual(appended, ['scan']);
  assert.deepEqual(warnings, ['Denied']);
});
