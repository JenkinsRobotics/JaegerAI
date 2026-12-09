import * as THREE from "three";
import { box, cylinder, sphere, type MaterialFactory } from "./primitives";
import { bindOfficePose } from "./poseRig";

export function buildObservatoryOfficer(mat: MaterialFactory) {
  const root = new THREE.Group();
  const body = new THREE.Group();
  const head = new THREE.Group();
  root.name = "ObservatoryArchivist";
  root.add(body);
  body.add(head);
  head.position.y = 1.67;
  const coat = 0x343039;
  const skirt = 0x282631;
  const skin = 0xc69171;
  const hair = 0x36231f;
  const brass = 0xb7a078;
  const b = (parent: THREE.Object3D, w: number, h: number, d: number, x: number, y: number, z: number, color: number, radius = 0) =>
    box(parent, mat, w, h, d, x, y, z, color, 0, radius);
  const oval = (parent: THREE.Object3D, x: number, y: number, z: number, color: number, sx: number, sy: number, sz: number) => {
    const m = sphere(parent, mat, 1, x, y, z, color);
    m.scale.set(sx, sy, sz);
    return m;
  };
  b(body, 0.57, 0.56, 0.32, 0, 1.02, 0, coat, 0.09);
  cylinder(body, mat, 0.238, 0.32, 0.35, 0, 0.73, 0, skirt);
  cylinder(body, mat, 0.126, 0.15, 0.15, 0, 1.34, 0, coat);
  cylinder(body, mat, 0.089, 0.103, 0.13, 0, 1.41, 0, skin);
  for (let i = 0; i < 3; i++) b(body, 0.1, 0.026, 0.016, 0.1 - i * 0.034, 1.21 - i * 0.105, 0.162, brass);
  oval(head, 0, 0.0, 0.004, skin, 0.242, 0.275, 0.216);
  oval(head, 0, 0.11, -0.054, hair, 0.264, 0.239, 0.235);
  oval(head, 0.145, 0.147, 0.12, hair, 0.147, 0.113, 0.104).rotation.z = -0.42;
  for (const sign of [-1, 1]) {
    for (const [y, z] of [
      [0.12, 0.012],
      [0, -0.08],
      [-0.13, -0.11],
    ] as const) {
      oval(head, sign * 0.213, y, z, hair, 0.11, 0.13, 0.12);
    }
  }
  oval(head, 0, -0.037, 0.213, skin, 0.05, 0.05, 0.05);
  b(head, 0.072, 0.016, 0.018, 0, -0.114, 0.196, 0x743e3a, 0.006);
  const eyes = [-1, 1].map((sign) => b(head, 0.058, 0.026, 0.022, sign * 0.085, 0.016, 0.219, 0x28212c, 0.01));
  const arms = [-1, 1].map((sign) => {
    const pivot = new THREE.Group();
    pivot.position.set(sign * 0.323, 1.21, 0);
    body.add(pivot);
    b(pivot, 0.203, 0.48, 0.19, 0, -0.19, 0, coat, 0.065);
    b(pivot, 0.155, 0.17, 0.154, 0, -0.48, 0.022, coat, 0.046);
    oval(pivot, 0, -0.574, 0.03, skin, 0.068, 0.091, 0.053);
    return pivot;
  });
  const legs = [-1, 1].map((sign) => {
    const pivot = new THREE.Group();
    const knee = new THREE.Group();
    pivot.position.set(sign * 0.145, 0.66, 0);
    body.add(pivot);
    knee.name = sign < 0 ? "Knee_L" : "Knee_R";
    knee.position.y = -0.29;
    pivot.add(knee);
    b(pivot, 0.21, 0.31, 0.19, 0, -0.14, 0, skirt, 0.04);
    b(knee, 0.175, 0.29, 0.175, 0, -0.15, 0, 0x25242a, 0.04);
    b(knee, 0.19, 0.11, 0.27, 0, -0.31, 0.045, 0x211f25, 0.025);
    return pivot;
  });
  const book = new THREE.Group();
  body.add(book);
  book.position.set(0, 1.11, 0.46);
  b(book, 0.43, 0.05, 0.29, 0, 0, 0, 0xa78d64, 0.01);
  b(book, 0.39, 0.023, 0.25, 0, 0.035, 0, 0xe9dcc2);
  return { group: root, update: bindOfficePose({ root, body, head, eyes, book, arms, legs }) };
}
