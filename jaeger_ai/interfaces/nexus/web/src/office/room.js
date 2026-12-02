/** Distinct reference-based spaces, assembled from shared furniture assets. */
import * as THREE from 'three';
import { mergeGeometries, mergeVertices } from 'three/addons/utils/BufferGeometryUtils.js';
import { box, cylinder, mesh, tube } from './primitives.js';
import { monitor, keyboard, chair, plant, bookshelf, lamp, mug } from './props.js';
import { serverRack, holograms, studioEquipment } from './specialties.js';
import { layoutFor } from './layouts.js';
function architecture(room, mat, kind) {
  for (let i = 0; i < 18; i++) {
    const plank = box(room, mat, 6.8, 0.06, 0.34, 0, -0.045, -3 + i * 0.345, mat.wood, 0, 0.007);
    plank.material = mat.wood;
  }
  if (kind === 'creator') {
    box(room, mat, 6.8, 3.5, 0.08, 0, 1.7, -2.25, 0x3b2d21);
    for (let i = 0; i < 64; i++) box(room, mat, 0.065, 3.5, 0.095, -3.35 + i * 0.105, 1.7, -2.17, mat.wood, 0, 0.006);
  } else if (kind === 'researcher') {
    box(room, mat, 6.8, 3.5, 0.1, 0, 1.7, -2.55, mat.wood);
    bookshelf(room, mat, -2.5, -2.23, { width: 1.5, height: 3.2, rows: 5 });
  } else {
    box(room, mat, 6.8, 3.4, 0.035, 0, 1.66, -2.5, mat.glass);
    for (const x of [-3.35, 0, 3.35]) box(room, mat, 0.045, 3.45, 0.065, x, 1.66, -2.5, mat.metal);
    box(room, mat, 0.035, 3.4, 5.9, -4.5, 1.66, 0.4, mat.glass);
    box(room, mat, 0.065, 3.45, 0.065, -4.5, 1.66, 3.25, mat.metal);
    if (kind === 'coder') {
      const frost = new THREE.MeshPhysicalMaterial({
        color: 0xd5ded7,
        transparent: true,
        opacity: 0.25,
        roughness: 0.85,
        depthWrite: false,
      });
      for (let i = 0; i < 7; i++) box(room, mat, 0.6, 0.8, 0.005, -3 + i * 0.9, 1.5, -2.47, frost);
    }
  }
}
function desk(room, mat, x, z, width = 3.4, finish = mat.wood) {
  box(room, mat, width, 0.12, 1.18, x, 0.98, z, finish, 0, 0.055);
  box(room, mat, 0.6, 0.87, 0.86, x - width / 2 + 0.37, 0.45, z, 0xe2e3df, 0, 0.025);
  for (let i = 0; i < 3; i++) {
    box(room, mat, 0.55, 0.22, 0.035, x - width / 2 + 0.37, 0.22 + i * 0.25, z + 0.44, 0xefefea, 0, 0.012);
    box(room, mat, 0.17, 0.023, 0.02, x - width / 2 + 0.37, 0.29 + i * 0.25, z + 0.464, 0x3b3e40, 0, 0.01);
  }
  for (const zz of [z - 0.42, z + 0.42])
    cylinder(room, mat, 0.03, 0.035, 0.92, x + width / 2 - 0.13, 0.45, zz, mat.metal);
}
export function buildRoom(accent, mat, kind = 'coder') {
  if (kind === 'jaeger') kind = 'chief';
  const room = new THREE.Group();
  room.name = kind + '-room';
  architecture(room, mat, kind);
  const layout = layoutFor(kind);
  chair(room, mat, layout.desk.x, layout.desk.z, accent, layout.desk.facing);
  if (kind === 'coder') {
    desk(room, mat, -0.25, -0.1, 3.5);
    monitor(room, mat, { x: -0.3, y: 1.64, z: -0.44, w: 1.33, h: 0.85, kind, accent });
    monitor(room, mat, { x: -1.47, y: 1.6, z: -0.17, w: 0.88, h: 0.8, angle: 0.45, kind, accent });
    monitor(room, mat, { x: 0.91, y: 1.6, z: -0.16, w: 0.92, h: 0.8, angle: -0.42, kind, accent });
    keyboard(room, mat, 0.15, 0.3, accent);
    lamp(room, mat, -1.7, 0.26);
    mug(room, mat, -0.67, 0.36);
    plant(room, mat, -2.4, 1.1, 1.45, 'fern');
    plant(room, mat, 2.2, -1.25, 1.7, 'fern');
    bookshelf(room, mat, -2.25, -2.1, { width: 1.1, height: 1.55 });
    tube(
      room,
      [
        [-0.5, 1.06, -0.1],
        [-0.8, 1.06, 0.16],
        [-1.2, 1.06, 0.1],
        [-1.4, 1.06, 0.27],
      ],
      0.009,
      mat(0xb9bfc5),
    );
  } else if (kind === 'researcher') {
    desk(room, mat, 0, 0.9, 3.6);
    monitor(room, mat, { x: -0.15, y: 1.4, z: 0.72, w: 1.3, h: 0.75, angle: Math.PI, kind, accent });
    keyboard(room, mat, 0.6, 0.25, accent, Math.PI);
    lamp(room, mat, -1.35, 0.8, 'fabric');
    bookshelf(room, mat, 0.5, -1.6, { width: 3.8, height: 1.55, rows: 2 });
    plant(room, mat, -1.8, -1.05, 1.55);
    plant(room, mat, 2.65, 0.6, 1.7);
    box(room, mat, 0.6, 0.1, 0.4, 1.15, 1.1, 0.75, 0xa49bba, 0, 0.015);
    box(room, mat, 0.58, 0.07, 0.38, 1.13, 1.18, 0.73, 0xeee6d3, 0, 0.006);
  } else if (kind === 'creator') {
    desk(room, mat, 0.15, -0.1, 3.8, mat(0xeee9dc));
    box(room, mat, 3.8, 0.27, 0.95, 0.15, 0.81, -0.15, accent, 0, 0.07);
    box(room, mat, 3.1, 0.12, 0.45, 0.1, 1.13, -0.43, accent, 0, 0.045);
    monitor(room, mat, { x: -0.65, y: 1.72, z: -0.5, w: 1.4, h: 0.85, angle: 0.16, kind, accent });
    monitor(room, mat, { x: 0.83, y: 1.72, z: -0.38, w: 1.4, h: 0.85, angle: -0.2, kind, accent });
    keyboard(room, mat, 0.3, 0.32, accent);
    studioEquipment(room, mat, accent);
    plant(room, mat, 2.6, -1.2, 1.8);
    plant(room, mat, 2.4, 1.5, 1.3, 'fern');
    bookshelf(room, mat, -2.25, -1.95, { width: 1.2, height: 1.4 });
  } else if (kind === 'ops') {
    desk(room, mat, 0.85, -0.05, 2.9, mat.metal);
    box(room, mat, 0.7, 0.85, 0.93, 1.95, 0.43, -0.05, mat.metal, 0, 0.025);
    for (let i = 0; i < 3; i++) box(room, mat, 0.64, 0.025, 0.02, 1.95, 0.23 + i * 0.24, 0.427, accent, 0.2);
    monitor(room, mat, { x: 0.12, y: 1.62, z: -0.38, w: 1.25, h: 0.8, angle: 0.16, kind, accent });
    monitor(room, mat, { x: 1.43, y: 1.62, z: -0.23, w: 1.22, h: 0.8, angle: -0.2, kind, accent });
    keyboard(room, mat, 0.7, 0.34, accent);
    serverRack(room, mat, -1.5, -0.65, accent);
    plant(room, mat, -2.65, -1.65, 1.7, 'fern');
    plant(room, mat, 2.65, 1.5, 1.45, 'fern');
  } else {
    const glass = new THREE.MeshPhysicalMaterial({
      color: 0x9ce6e1,
      metalness: 0.12,
      roughness: 0.13,
      transparent: true,
      opacity: 0.38,
      side: THREE.DoubleSide,
      depthWrite: false,
    });
    box(room, mat, 3.45, 0.08, 1.3, 0, 1.02, 0.65, glass, 0, 0.06);
    for (const x of [-1.4, 1.4]) box(room, mat, 0.06, 0.95, 1.13, x, 0.5, 0.65, glass, 0, 0.02);
    holograms(room, mat, accent);
    keyboard(room, mat, 0, 0.25, accent, Math.PI);
    plant(room, mat, -2.4, 0.7, 1.65, 'fern');
    plant(room, mat, 2.4, 0.8, 1.7);
    plant(room, mat, -1.9, -1.65, 1.4, 'fern');
    bookshelf(room, mat, 1.6, -2.15, { width: 2, height: 2.8, rows: 4 });
  }
  // Export/render static furniture in material batches, preserving lights and screens.
  room.updateMatrixWorld(true);
  const batches = new Map(),
    remove = [];
  let screen;
  room.traverse((obj) => {
    if (!obj.isMesh) return;
    if (obj.name === 'MonitorScreen') {
      screen ||= obj;
      return;
    }
    const g = (obj.geometry.index ? obj.geometry.toNonIndexed() : obj.geometry.clone()).applyMatrix4(obj.matrixWorld);
    if (!batches.has(obj.material)) batches.set(obj.material, []);
    batches.get(obj.material).push(g);
    remove.push(obj);
  });
  remove.forEach((obj) => {
    obj.parent.remove(obj);
    obj.geometry.dispose();
  });
  for (const [material, parts] of batches) {
    const combined = mergeGeometries(parts, false);
    const geometry = mergeVertices(combined, 1e-5);
    combined.dispose();
    parts.forEach((g) => g.dispose());
    const m = mesh(room, geometry, material);
    m.castShadow = !material.transparent;
  }
  return { group: room, screen };
}
