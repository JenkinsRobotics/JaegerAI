import * as THREE from "three";
import type { Pose } from "./behavior";

export type RigParts = {
  root: THREE.Group;
  body: THREE.Group;
  head: THREE.Group;
  eyes: THREE.Object3D[];
  marks?: THREE.Group | null;
  book: THREE.Group;
  arms: THREE.Group[];
  legs: THREE.Group[];
};

export function bindOfficePose({ root, body, head, eyes, marks = null, book, arms, legs }: RigParts) {
  function update(pose: Pose, t: number, reduced: boolean) {
    root.position.set(pose.x, 0, pose.z);
    root.rotation.y = pose.facing;
    const moving = pose.walking && !reduced;
    const frozen = pose.action === "offline" || pose.action === "stopped";
    const sleeping = pose.action === "sleeping" && pose.seated && !moving;
    const typing = pose.action === "typing" && pose.seated;
    const reading = pose.action === "researching" && !moving;
    body.position.set(0, pose.seated ? 0.035 : 0, 0);
    body.rotation.set(0, 0, 0);
    head.rotation.set(sleeping ? 0.22 : 0, pose.seated && pose.facing > 2 ? 1.85 : 0.22, 0);
    if (sleeping) body.rotation.x = -0.12;
    else if (moving) body.position.y += Math.abs(Math.sin(t * 8)) * 0.035;
    else if (!reduced && !frozen) {
      body.position.y += Math.sin(t * 1.8) * 0.008;
      if (pose.action === "thinking" || pose.action === "meeting") head.rotation.z = Math.sin(t * 1.1) * 0.065;
    }
    eyes.forEach((e) => {
      e.scale.y = sleeping ? 0.12 : frozen ? 0.5 : 1;
    });
    if (marks) {
      marks.visible = sleeping;
      marks.children.forEach((m, i) => {
        m.position.y = 1.8 + i * 0.18 + (reduced ? 0 : ((t * 0.2) % 1) * 0.1);
      });
    }
    book.visible = reading;
    arms.forEach((arm, i) => {
      arm.rotation.set(
        moving
          ? Math.sin(t * 8 + i * Math.PI) * 0.4
          : typing
            ? -1.42 + (reduced ? 0 : Math.sin(t * 10 + i * 2) * 0.045)
            : reading
              ? -1.4
              : sleeping
                ? -0.55
                : 0,
        0,
        0,
      );
      if (pose.action === "waiting" && !moving && i === 1) arm.rotation.z = -0.4;
      if (pose.action === "meeting" && !moving && i === 1) {
        arm.rotation.x = reduced ? -0.35 : -0.37 + Math.sin(t * 3.1) * 0.25;
      }
    });
    legs.forEach((leg, i) => {
      leg.rotation.x = pose.seated ? -1.08 : moving ? Math.sin(t * 8 + i * Math.PI) * 0.4 : 0;
      const knee = leg.getObjectByName(i === 0 ? "Knee_L" : "Knee_R");
      if (knee) {
        knee.rotation.x = pose.seated ? 1.08 : moving ? Math.max(0, -Math.sin(t * 8 + i * Math.PI)) * 0.35 : 0;
      }
    });
  }
  return update;
}
