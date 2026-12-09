import * as THREE from "three";
import type { FloorPlan } from "./floor";
import { box, type MaterialFactory } from "./primitives";
import { dressObservatory } from "./observatoryGeometry";
import type { OfficeTheme } from "./theme";

const OBSERVATORY_TINTS = new Map<number, number>([
  [0x9aaca9, 0x42474f],
  [0x36565d, 0x83786a],
  [0x718491, 0x77604d],
  [0x9d856c, 0x663d39],
  [0x678983, 0x525b60],
  [0x808698, 0x4b4862],
  [0x778b87, 0x535358],
  [0x418da2, 0xd18337],
  [0x31535c, 0x3a3341],
  [0x637b83, 0x5a5356],
]);

export function buildFloorGeometry(floor: FloorPlan, mat: MaterialFactory, theme: OfficeTheme = "studio") {
  const observatory = theme === "observatory";
  const root = new THREE.Group();
  const { left, right, top, bottom } = floor.bounds;
  const b = (
    parent: THREE.Object3D,
    w: number,
    h: number,
    d: number,
    x: number,
    y: number,
    z: number,
    color: number | THREE.Material,
    r = 0,
  ) =>
    box(
      parent,
      mat,
      w,
      h,
      d,
      x,
      y,
      z,
      observatory && typeof color === "number" ? OBSERVATORY_TINTS.get(color) ?? color : color,
      0,
      r,
    );
  const timber = observatory ? mat(0x77604f) : mat.wood;
  const floorWidth = right - left + 0.5;
  const depth = bottom - top + 0.5;
  b(root, floorWidth, 0.16, depth, 0, -0.1, (top + bottom) / 2, 0x9aaca9);
  b(root, floorWidth, 0.75, 0.15, 0, 0.35, top - 0.32, 0x36565d);
  b(root, 0.15, 0.75, depth, left - 0.32, 0.35, (top + bottom) / 2, 0x36565d);
  for (const [x, z, w, d, tint] of [
    [-6, -3.75, 5, 3.2, 0x718491],
    [0, -3, 7.7, 3.75, 0x9d856c],
    [6.25, -3.5, 4.35, 3.9, 0x678983],
    [6.75, 2.95, 3.6, 4, 0x808698],
    [-2, 3.5, 12.5, 2.8, 0x778b87],
  ] as const) {
    b(root, w, 0.025, d, x, -0.005, z, tint);
  }
  for (const [label, x, z] of [
    ["Library", -6, -1.55],
    ["Meeting", 0, -1.55],
    ["Break room", 6.25, -1.55],
    ["Quiet room", 6.75, 1.25],
    ["Workstations", -2, 1.85],
  ] as const) {
    const canvas = document.createElement("canvas");
    canvas.width = 256;
    canvas.height = 64;
    const context = canvas.getContext("2d");
    if (!context) continue;
    context.fillStyle = observatory ? "#392d30" : "#223b40";
    context.fillRect(0, 0, 256, 64);
    context.fillStyle = "#e6f1ea";
    context.font = "600 28px system-ui";
    context.textAlign = "center";
    context.textBaseline = "middle";
    context.fillText(label, 128, 32);
    const map = new THREE.CanvasTexture(canvas);
    map.colorSpace = THREE.SRGBColorSpace;
    const plate = new THREE.Mesh(new THREE.PlaneGeometry(2.1, 0.55), new THREE.MeshBasicMaterial({ map }));
    plate.rotation.x = -Math.PI / 2;
    plate.position.set(x, 0.022, z);
    root.add(plate);
  }
  let table: THREE.Group | undefined;
  const screens = new Map<string, THREE.Mesh>();
  for (const f of floor.fixtures) {
    const g = new THREE.Group();
    g.position.set(f.x, 0, f.z);
    root.add(g);
    const p = (
      w: number,
      h: number,
      d: number,
      x: number,
      y: number,
      z: number,
      color: number | THREE.Material,
      r = 0,
    ) => b(g, w, h, d, x, y, z, color, r);
    switch (f.kind) {
      case "workstation": {
        p(f.width, 0.12, f.depth, 0, 0.96, 0, timber, 0.03);
        for (const x of [-0.62, 0.62]) p(0.07, 0.9, 0.52, x, 0.45, 0, 0x333f46);
        p(0.11, 0.23, 0.11, 0, 1.1, 0.16, 0x253340);
        p(0.79, 0.46, 0.09, 0, 1.37, 0.16, 0x182a37, 0.03);
        const screen = p(0.72, 0.39, 0.015, 0, 1.37, 0.108, 0x418da2);
        screen.material = (screen.material as THREE.Material).clone();
        screens.set(f.id, screen);
        p(0.49, 0.03, 0.15, 0, 1.03, -0.18, 0x2b4147, 0.01);
        p(0.56, 0.11, 0.52, 0, 0.46, -1, 0x31535c, 0.04);
        p(0.54, 0.55, 0.11, 0, 0.69, -1.24, 0x31535c, 0.04);
        p(0.23, 0.42, 0.23, 0, 0.21, -1, 0x365157);
        g.traverse((object) => {
          object.userData.deskId = f.id;
        });
        break;
      }
      case "shelves":
        p(f.width, 1.5, 0.14, 0, 0.75, -0.23, timber);
        for (const y of [0.17, 0.63, 1.09, 1.51]) p(f.width, 0.09, f.depth, 0, y, 0, timber);
        for (let i = 0; i < 30; i++) {
          p(
            0.12,
            0.26 + (i % 4) * 0.03,
            0.28,
            ((i % 10) - 4.5) * 0.33,
            0.35 + Math.floor(i / 10) * 0.46,
            0,
            [0xa04e47, 0x416f79, 0xc29d4f, 0x44625c][i % 4],
          );
        }
        break;
      case "sofa":
        p(f.width, 0.48, f.depth, 0, 0.26, 0, 0x2c675e, 0.1);
        p(f.width, 0.72, 0.18, 0, 0.55, -0.29, 0x347b6e, 0.08);
        for (const x of [-0.78, 0, 0.78]) p(0.75, 0.14, 0.56, x, 0.52, 0.06, 0x4a9380, 0.06);
        break;
      case "bed":
        p(f.width, 0.44, f.depth, 0, 0.24, 0, timber, 0.04);
        p(1.26, 0.17, 1.65, 0, 0.53, 0, 0xc3caa9, 0.07);
        p(0.93, 0.16, 0.39, 0, 0.65, 0.55, 0xe2e2c8, 0.07);
        p(1.21, 0.08, 1.02, 0, 0.65, -0.29, 0x526080, 0.04);
        p(0.62, 0.45, 0.5, -0.25, 0.23, -1.25, 0x526080, 0.04);
        break;
      case "table":
        table = g;
        p(f.width, 0.12, f.depth, 0, 0.9, 0, timber, 0.1);
        p(0.36, 0.85, 0.42, 0, 0.43, 0, 0x454b53);
        if (observatory) p(1.24, 0.026, 0.84, 0, 0.972, 0, mat(0xb65b20, 0.72), 0.01);
        else p(0.32, 0.04, 0.36, 0.25, 0.98, 0.15, 0x466574, 0.02);
        break;
      default:
        p(f.width, 1.18, f.depth, 0, 0.58, 0, 0x637b83, 0.02);
    }
  }
  if (observatory) dressObservatory(root, floor, table, mat, b);
  return { root, table, screens };
}
