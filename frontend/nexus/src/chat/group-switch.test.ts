import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { Gateway } from '../gateway/index.ts';
import { ChatController } from './controller.ts';

test('a late pause callback from the previous room cannot load settings into this room', async () => {
  const calls: string[] = [];
  const controller = new ChatController({
    openSession: async () => [],
    groups: {
      async getSettings(id: string) {
        calls.push(id);
        return { group: { members: [{ member_id: id }] }, settings: { room_paused: id === 'old' } };
      },
    },
  } as unknown as Gateway);
  await controller.selectSession('old-session');
  await controller.selectSession('current');
  const active = await controller.loadGroupSettings('new', 'current');
  await controller.loadGroupSettings('old', 'old-session');
  assert.deepEqual(calls, ['new']);
  assert.deepEqual(active?.members, [{ member_id: 'new' }]);
  assert.equal(controller.getState().groupSettings?.room_paused, false);
});
