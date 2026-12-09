import { ActorMotion, type MotionRules } from "./behavior";
import { initialFloorPose, orderFor, type FloorDesk, type FloorPlan, type Handoff } from "./floor";

export function officeActorKey(desk: FloorDesk) {
  return JSON.stringify([desk.id, desk.botId]);
}

export function getOfficeActor(registry: Map<string, ActorMotion>, desk: FloorDesk, floor: FloorPlan) {
  const key = officeActorKey(desk);
  let motion = registry.get(key);
  if (!motion) {
    motion = new ActorMotion();
    motion.pose = initialFloorPose(floor, desk.id);
    registry.set(key, motion);
  }
  return motion;
}

export function advanceOfficeActor(
  motion: ActorMotion,
  desk: FloorDesk,
  floor: FloorPlan,
  rules: MotionRules,
  handoff: Handoff | undefined,
  now: number,
  reduced: boolean,
) {
  return motion.advanceOnFloor(desk.sceneAction, now, reduced, floor, orderFor(floor, desk, rules, handoff));
}
