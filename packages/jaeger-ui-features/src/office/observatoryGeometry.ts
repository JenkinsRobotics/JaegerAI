import * as THREE from "three";
import type { FloorPlan } from "./floor";
import type { MaterialFactory } from "./primitives";

const AMBER = 0xffb756;
const STONE = 0x847a6f;
const GRAPHITE = 0x303946;

type BoxHelper = (
  parent: THREE.Object3D,
  w: number,
  h: number,
  d: number,
  x: number,
  y: number,
  z: number,
  color: number | THREE.Material,
  r?: number,
) => THREE.Mesh;

export function dressObservatory(
  root: THREE.Group,
  floor: FloorPlan,
  table: THREE.Group | undefined,
  mat: MaterialFactory,
  boxFn: BoxHelper,
) {
  const top = floor.bounds.top - 0.34;
  const frame = (w: number, h: number, d: number, x: number, y: number, z: number, color: number | THREE.Material) =>
    boxFn(root, w, h, d, x, y, z, color);

  for (let i = 0; i < 5; i++) {
    const x = -7 + i * 3.5;
    const glass = new THREE.Mesh(
      new THREE.PlaneGeometry(3.44, 1.75),
      new THREE.MeshBasicMaterial({ color: 0x172b42, side: THREE.DoubleSide }),
    );
    glass.position.set(x, 1.5, top - 0.03);
    root.add(glass);
    frame(0.12, 1.85, 0.16, x - 1.75, 1.5, top, STONE);
    for (let j = 0; j < 3; j++) {
      const height = 0.28 + ((i * 3 + j * 2) % 5) * 0.15;
      frame(0.26 + (j % 2) * 0.14, height, 0.04, x - 1 + j, 0.66 + height / 2, top + 0.02, GRAPHITE);
      frame(0.09, 0.035, 0.01, x - 1 + j, 0.62 + height, top + 0.048, mat(AMBER, 0.7));
    }
  }
  frame(0.12, 1.85, 0.16, 8.75, 1.5, top, STONE);
  frame(17.6, 0.11, 0.17, 0, 2.38, top, STONE);

  if (!table) return;
  for (const r of [0.16, 0.26, 0.4]) {
    const marker = new THREE.Mesh(
      new THREE.RingGeometry(r - 0.006, r, 45),
      new THREE.MeshBasicMaterial({ color: 0xffd487, side: THREE.DoubleSide }),
    );
    marker.rotation.x = -Math.PI / 2;
    marker.position.y = 0.989;
    table.add(marker);
  }
  for (const x of [-0.67, 0.67]) {
    boxFn(table, 0.055, 0.21, 0.055, x, 1.075, -0.39, STONE);
    boxFn(table, 0.15, 0.065, 0.13, x, 1.205, -0.39, mat(0xffdc98, 1.15), 0.02);
  }
}
