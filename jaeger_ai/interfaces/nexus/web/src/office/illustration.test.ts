import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { HQ_ART, illustrationFor, renderStyleOf } from './illustration.ts';

test('each built-in agent preserves its original art and uses its own authored reading frame', () => {
  for (const id of ['chief', 'coder', 'ops', 'researcher', 'creator']) {
    const idle = illustrationFor(id, 'idle');
    const offline = illustrationFor(id, 'offline');
    const reading = illustrationFor(id, 'researching');
    assert.equal(idle.src, `./office/room-${id}.jpg`);
    assert.equal(offline.src, idle.src);
    assert.equal(reading.src, `./office/frames/${id}-reading.jpg`);
    assert.ok(existsSync(new URL(`../../public/${reading.src}`, import.meta.url)));
  }
  assert.equal(illustrationFor('another-agent', 'researching').src, HQ_ART);
});

test('the coding and sleeping scenes use actual activity and do not confuse idle with AutoDream', () => {
  assert.equal(illustrationFor('coder', 'typing').src, './office/room-coder.jpg');
  assert.equal(illustrationFor('ops', 'typing').src, './office/frames/ops-working.jpg');
  assert.equal(illustrationFor('jaeger', 'dreaming').src, './office/frames/chief-dreaming.jpg');
  assert.equal(illustrationFor('jaeger', 'sleeping').src, './office/room-chief.jpg');
  assert.equal(renderStyleOf('illustrated'), 'illustrated');
  assert.equal(renderStyleOf(null), 'standard');
});
