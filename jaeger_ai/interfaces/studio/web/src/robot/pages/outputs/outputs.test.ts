import { expect, test } from 'vitest';
import { deviceName, listOutputs, shown, type Voice } from './outputs.ts';

const voice = { enabled: true, speak_replies: true, microphone_enabled: false, input_device: 2, output_device: null } as Voice;
const devices = [{ id: 2, name: 'Desk mic', inputs: 1, outputs: 0 }];
const panel = { width: 64, height: 64, fps: 30, brightness: 1, gamma: 1, order: 'RGB', rotate: 0, flip: false };

test('outputs are the panel, the displays, the speaker and the microphone, each with its state', () => {
  const rows = listOutputs(panel, [{ id: 'd1', name: 'Desk', size: 512 }, { id: 'd2', name: 'Wall', size: 256 }], ['d1'], ['d1'], voice, devices);
  expect(rows.map(r => [r.id, r.on])).toEqual([['panel', null], ['d1', true], ['d2', false], ['speaker', true], ['microphone', false]]);
  expect(rows[1].status).toBe('Open in a window · opens at startup');
  expect(rows[4].detail).toBe('Desk mic');
  expect(shown(rows, 'sound', '').map(r => r.id)).toEqual(['speaker', 'microphone']);
  expect(shown(rows, 'all', 'wall').map(r => r.id)).toEqual(['d2']);
  expect(listOutputs(null, [], [], [], null, [])).toEqual([]);
  expect(deviceName(devices, 9)).toBe('Device 9 (not connected)');
});
