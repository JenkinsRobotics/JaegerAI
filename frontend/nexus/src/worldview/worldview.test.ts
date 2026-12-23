import test from 'node:test';
import assert from 'node:assert/strict';
import { cartesianToLatLon, latLonToCartesian } from './renderer.ts';
import { emptyLayout, movePane, parseLayout, removePane } from '../layout-editor/layout.ts';
import { translateEvent } from '../gateway/index.ts';

test('Worldview coordinate math round-trips lat/lon through 3D globe vectors', () => {
  const cases: [number, number][] = [
    [35.42, 140.18],   // Tokyo Bay
    [53.18, -166.45],  // Aleutian Trench
    [-27.36, -70.95],  // Atacama, Chile
    [63.84, -22.43],   // Iceland
    [0, 0],            // Null Island
  ];
  for (const [lat, lon] of cases) {
    const [x, y, z] = latLonToCartesian(lat, lon, 1);
    assert.ok(Math.abs(Math.hypot(x, y, z) - 1) < 1e-5);
    const back = cartesianToLatLon(x, y, z);
    assert.ok(Math.abs(back.latitude - lat) < 0.01, `lat ${back.latitude} vs ${lat}`);
    assert.ok(Math.abs(back.longitude - lon) < 0.01, `lon ${back.longitude} vs ${lon}`);
  }
});

test('Worldview workbench layout integration preserves zones and nexus.layout.v1 compatibility', () => {
  const base = emptyLayout();
  const moved = movePane(base, 'worldview', 'right');
  assert.equal(moved.zones.main, 'chat');
  assert.equal(moved.zones.right, 'worldview');
  assert.equal(moved.zones.bottom, 'terminal');
  assert.equal(moved.zones.bottom2, 'files');

  const roundTripped = parseLayout(JSON.stringify(moved));
  assert.equal(roundTripped.zones.right, 'worldview');
  assert.equal(roundTripped.zones.bottom, 'terminal');

  const closed = removePane(roundTripped, 'right');
  assert.equal(closed.zones.right, undefined);
  assert.equal(closed.zones.main, 'chat');
  assert.equal(closed.zones.bottom, 'terminal');

  const legacy = JSON.stringify({
    mode: 'advanced',
    template: 'default',
    shape: 'default',
    zones: { main: 'chat', right: 'review', bottom: 'terminal', bottom2: 'files' },
    custom: [],
  });
  const parsed = parseLayout(legacy);
  assert.deepEqual(parsed.zones, { main: 'chat', right: 'review', bottom: 'terminal', bottom2: 'files' });
});

test('Worldview gateway WS event translation maps eventSelected and command events', () => {
  const drafts = new Map();
  const sel = translateEvent(
    {
      event: 'worldview.eventSelected',
      seq: 1,
      session_id: 's1',
      authority_epoch: 1,
      execution_generation: 1,
      timestamp_ms: Date.now(),
      payload: { event_id: 'wv-eq-tokyo-01' },
    },
    drafts,
  );
  assert.deepEqual(sel, [{ type: 'worldview.eventSelected', payload: { event_id: 'wv-eq-tokyo-01' } }]);

  const cmd = translateEvent(
    {
      event: 'worldview.command',
      seq: 2,
      session_id: 's1',
      authority_epoch: 1,
      execution_generation: 1,
      timestamp_ms: Date.now(),
      payload: { command: 'worldview.focusEvent', command_id: 'wvcmd_1', event_id: 'wv-eq-chile-03' },
    },
    drafts,
  );
  assert.deepEqual(cmd, [
    {
      type: 'worldview.command',
      payload: { command: 'worldview.focusEvent', command_id: 'wvcmd_1', event_id: 'wv-eq-chile-03' },
    },
  ]);
});
