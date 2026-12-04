import { test } from 'node:test';
import assert from 'node:assert/strict';
import { advanceOfficeActor, getOfficeActor } from './floorActors.ts';
import { makeFloor, type FloorDesk } from './floor.ts';
import { renderStyleOf } from './illustration.ts';
import type { ActorMotion } from './behavior.ts';

test('a second presentation sees the identical in-flight actor and does not step it twice', () => {
  const actors = new Map<string, ActorMotion>();
  const floor = makeFloor(['researcher']);
  const row: FloorDesk = { id: 'researcher', botId: 'researcher', sceneAction: 'researching' };
  const beforeSwitch = getOfficeActor(actors, row, floor);
  advanceOfficeActor(beforeSwitch, row, floor, {}, undefined, 1, false);
  const walking = advanceOfficeActor(beforeSwitch, row, floor, {}, undefined, 1.08, false);
  assert.equal(walking.walking, true);
  const afterSwitch = getOfficeActor(actors, row, floor);
  assert.equal(afterSwitch, beforeSwitch);
  assert.deepEqual(advanceOfficeActor(afterSwitch, row, floor, {}, undefined, 1.08, false), walking);
  assert.equal(afterSwitch.floorDestination, 'library');
  assert.equal(renderStyleOf('sprites'), 'sprites');
});
