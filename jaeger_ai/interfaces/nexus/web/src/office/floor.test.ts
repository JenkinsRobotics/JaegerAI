import { test } from 'node:test';
import assert from 'node:assert/strict';
import { ActorMotion, actionFor, type Desk } from './behavior.ts';
import { initialFloorPose, makeFloor, orderFor, selectHandoff, type FloorDesk } from './floor.ts';

const ids = ['coder', 'jaeger', 'researcher'];
const coder: FloorDesk = { id: 'coder', botId: 'coder', sceneAction: 'sleeping' };
const researcher: FloorDesk = { id: 'researcher', botId: 'researcher', sceneAction: 'idle' };
const exchange = { id: 'reply', participants: ['coder', 'researcher'] as [string, string], expiresAt: 40 };

test('connected floor separates rest, reading, coding and actual AutoDream', () => {
  const floor = makeFloor(ids);
  assert.equal(orderFor(floor, coder, {}).destination, 'lounge');
  assert.equal(orderFor(floor, coder, {}).visual, 'idle');
  assert.equal(orderFor(floor, { ...coder, sceneAction: 'researching' }, {}).destination, 'library');
  assert.equal(orderFor(floor, { ...coder, sceneAction: 'typing' }, {}).destination, 'desk');
  assert.equal(orderFor(floor, { ...coder, sceneAction: 'dreaming' }, {}).destination, 'quiet');
  const desk: Desk = {
    ...coder, name: 'Coder', zone: 'engineering', statusLabel: '', currentTask: '',
    agentId: '', state: 'idle', activity: 'dreaming',
  };
  assert.equal(actionFor(desk, 1, true), 'dreaming');
  assert.equal(actionFor({ ...desk, state: 'working' }, 1, true), 'typing');
  assert.equal(actionFor(desk, 1, false), 'offline');
  for (const id of ids) for (const sceneAction of ['sleeping', 'researching', 'typing'] as const) {
    const order = orderFor(floor, { id, botId: id, sceneAction }, {});
    assert.notEqual(floor.route(initialFloorPose(floor, id), order.spot), null);
  }
});

test('work and approvals take priority over a handoff, and never derive one from an unread count', () => {
  const floor = makeFloor(ids);
  assert.equal(selectHandoff([coder, researcher], { unread: { researcher: 2 } }, 10), undefined);
  assert.equal(selectHandoff([coder, researcher], { handoffs: [exchange] }, 41), undefined);
  for (const sceneAction of ['typing', 'waiting', 'queued', 'dreaming', 'offline', 'stopped'] as const) {
    assert.equal(selectHandoff([{ ...coder, sceneAction }, researcher], { handoffs: [exchange] }, 10), undefined);
  }
  assert.equal(selectHandoff([coder, researcher], { handoffs: [exchange] }, 10), exchange);
  const left = orderFor(floor, coder, {}, exchange);
  const right = orderFor(floor, researcher, {}, exchange);
  assert.equal(left.destination, 'meeting');
  assert.equal(left.spot.facing, -right.spot.facing);
  assert.ok(left.spot.x < floor.table.x && right.spot.x > floor.table.x);
});

test('moving the meeting table changes the obstacle and redirects an actor without resetting its pose', () => {
  const floor = makeFloor(ids);
  const moved = makeFloor(ids, 'east');
  assert.equal(floor.walkable({ x: 0, z: -3 }), false);
  assert.equal(moved.walkable({ x: 0, z: -3 }), true);
  assert.equal(moved.walkable({ x: 2, z: -3 }), false);
  const across = floor.route({ x: -2, z: -3 }, { x: 2, z: -3 });
  assert.ok(across?.length && across.some((p) => p.z !== -3));
  assert.ok(across?.every(floor.walkable));
  const actor = new ActorMotion();
  actor.pose = initialFloorPose(floor, coder.id);
  for (let frame = 0; frame < 40; frame++) actor.advanceOnFloor(coder.sceneAction, frame / 20, false, floor, orderFor(floor, coder, {}, exchange));
  const before = { ...actor.pose };
  actor.advanceOnFloor(coder.sceneAction, 2, false, moved, orderFor(moved, coder, {}, exchange));
  assert.ok(Math.hypot(actor.pose.x - before.x, actor.pose.z - before.z) < 0.15);
  for (let frame = 41; frame < 300; frame++) {
    actor.advanceOnFloor(coder.sceneAction, frame / 20, false, moved, orderFor(moved, coder, {}, exchange));
    assert.ok(moved.walkable(actor.pose));
  }
  assert.equal(actor.pose.action, 'meeting');
  assert.equal(actor.pose.x, moved.table.x - 1.5);
  const atMeeting = { ...actor.pose };
  const offline = actor.advanceOnFloor('offline', 16, false, moved, orderFor(moved, coder, {}, exchange));
  assert.equal(offline.x, atMeeting.x);
  assert.equal(offline.z, atMeeting.z);
  assert.equal(offline.walking, false);
});
