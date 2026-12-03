import { test } from 'node:test';
import assert from 'node:assert/strict';
import { actionFor, ActorMotion, motionClip, REST_AFTER_MS, STATIONS, type Desk } from './behavior.ts';
const desk: Desk = {
  id: 'coder',
  botId: 'coder',
  name: 'Coder',
  state: 'idle',
  zone: 'engineering',
  currentTask: '',
  statusLabel: 'Free',
  agentId: '',
};
test('only idle, connected desks rest; queued work and approvals stay awake', () => {
  assert.equal(actionFor(desk, REST_AFTER_MS - 1, true), 'idle');
  assert.equal(actionFor(desk, REST_AFTER_MS, true), 'sleeping');
  assert.equal(actionFor({ ...desk, state: 'up_next' }, 900000, true), 'queued');
  assert.equal(actionFor({ ...desk, state: 'needs_you' }, 900000, true), 'waiting');
  assert.equal(actionFor({ ...desk, state: 'estop' }, 900000, true), 'stopped');
  assert.equal(actionFor(desk, 900000, false), 'offline');
});
test('live tool activity overrides role and work wakes a resting character', () => {
  assert.equal(actionFor({ ...desk, state: 'working', currentTool: 'web_search' }, 900000, true), 'researching');
  assert.equal(
    actionFor(
      {
        ...desk,
        botId: 'researcher',
        state: 'working',
        currentTool: 'write_file',
      },
      0,
      true,
    ),
    'typing',
  );
  assert.equal(actionFor({ ...desk, state: 'working', activity: 'thinking' }, 900000, true), 'thinking');
  assert.equal(actionFor({ ...desk, activity: 'typing' }, 900000, true), 'typing');
});
test('a character walks to books, returns to the desk, rests, and wakes for work', () => {
  const actor = new ActorMotion();
  let now = 0;
  const advance = (action: Parameters<ActorMotion['update']>[0], seconds: number) => {
    let walked = false;
    for (let i = 0; i < seconds * 20; i++) {
      now += 0.05;
      walked = actor.update(action, now, 0.05).walking || walked;
    }
    return walked;
  };
  assert.equal(advance('researching', 8), true);
  assert.ok(Math.abs(actor.pose.x - STATIONS.shelf.x) < 0.01);
  advance('researching', 15);
  assert.ok(Math.abs(actor.pose.x - STATIONS.desk.x) < 0.01);
  assert.equal(actor.pose.seated, true);
  advance('sleeping', 8);
  assert.ok(Math.abs(actor.pose.x - STATIONS.rest.x) < 0.01);
  advance('typing', 8);
  assert.equal(actor.pose.seated, true);
  assert.ok(Math.abs(actor.pose.x - STATIONS.desk.x) < 0.01);
});
test('reduced motion jumps to the correct pose, disconnect freezes position', () => {
  const actor = new ActorMotion();
  const resting = actor.update('sleeping', 10, 0.05, true);
  assert.equal(resting.x, STATIONS.rest.x);
  const offline = actor.update('offline', 20, 0.05);
  assert.equal(offline.x, resting.x);
  assert.equal(offline.walking, false);
});

test('visual rules match the real trigger and prefer specific agents without changing their state', () => {
  const rules = {
    motion: { working: 'type-at-desk' },
    agent_motion: { coder: { working: 'slow-walk-to-front', reading: 'read-at-desk' } },
  };
  const actor = new ActorMotion();
  const work = actionFor({ ...desk, state: 'working' }, 0, true);
  assert.equal(motionClip(rules, desk, 'researching'), 'read-at-desk');
  assert.equal(motionClip(rules, { id: 'ops', botId: 'ops' }, work), 'type-at-desk');
  const pose = actor.advance(work, 1, true, motionClip(rules, desk, work));
  assert.equal(pose.x, STATIONS.front.x);
  assert.equal(pose.action, 'idle');
  assert.equal(actor.action, 'typing');
  assert.equal(motionClip(rules, desk, 'offline'), undefined);
  assert.equal(actor.advance('stopped', 2, true, 'type-at-desk').action, 'stopped');
  assert.equal(actor.pose.x, STATIONS.front.x);
});

test('a second camera on the same tick does not double-step the actor', () => {
  const actor = new ActorMotion();
  actor.advance('idle', 0);
  actor.advance('waiting', 1);
  const pose = actor.advance('waiting', 2);
  const second = actor.advance('waiting', 2);
  assert.deepEqual(second, pose);
});

test('each specialist uses its own stations and wakes in place from the chair', async () => {
  const { ROOM_LAYOUTS } = await import('./layouts.js');
  for (const layout of Object.values(ROOM_LAYOUTS)) {
    const actor = new ActorMotion(layout);
    actor.update('typing', 0, 0.05, true);
    assert.equal(actor.pose.facing, layout.desk.facing);
    const reading = actor.update('researching', 1, 0.05, true);
    assert.equal(reading.x, layout.shelf.x);
    const rest = actor.update('sleeping', 20, 0.05, true);
    assert.equal(rest.x, layout.desk.x);
    assert.equal(rest.seated, true);
    const working = actor.update('typing', 21, 0.05);
    assert.equal(working.walking, false);
    assert.equal(working.seated, true);
    const idle = actor.update('idle', 22, 0.05, true);
    const atDesk = !('standby' in layout) || layout.standby !== 'front';
    assert.equal(idle.seated, atDesk, 'standby respects the room reference pose');
    assert.equal(idle.walking, false);
  }
});
