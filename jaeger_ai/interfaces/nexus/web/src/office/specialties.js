/** Equipment unique to command, operations and the editing studio. */
import * as THREE from 'three';
import { box, mesh, tube, cylinder, sphere } from './primitives.js';
export function serverRack(room, mat, x, z, accent) {
  const rack = new THREE.Group();
  rack.position.set(x, 0, z);
  room.add(rack);
  box(rack, mat, 1, 2.45, 0.88, 0, 1.24, 0, mat.metal, 0, 0.035);
  box(rack, mat, 0.85, 2.2, 0.05, 0, 1.23, 0.455, 0x142627, 0, 0.015);
  for (let i = 0; i < 10; i++) {
    box(rack, mat, 0.78, 0.15, 0.045, 0, 0.28 + i * 0.19, 0.49, mat.metal, 0, 0.006);
    for (let j = 0; j < 17; j++) box(rack, mat, 0.015, 0.1, 0.012, -0.35 + j * 0.042, 0.28 + i * 0.19, 0.52, 0x26393c);
    sphere(rack, mat, 0.013, 0.35, 0.28 + i * 0.19, 0.54, accent);
  }
  for (const xx of [-0.43, 0.43]) box(rack, mat, 0.025, 2.22, 0.025, xx, 1.24, 0.51, accent, 0.8);
  box(rack, mat, 0.015, 2.2, 0.76, 0.513, 1.24, 0, mat.glass);
  for (let i = 0; i < 3; i++)
    tube(
      rack,
      [
        [0.53, 0.25, -0.26 + i * 0.21],
        [0.53, 1.5, -0.26 + i * 0.21],
        [0.53, 2.1, -0.1 + i * 0.15],
        [0.53, 2.1, 0.2],
      ],
      0.025,
      mat(accent, 0.4),
    );
}
export function studioEquipment(room, mat, accent) {
  box(room, mat, 0.5, 0.06, 0.3, -0.8, 1.09, 0.36, 0x494a4b, 0, 0.025);
  cylinder(room, mat, 0.08, 0.08, 0.035, -0.79, 1.14, 0.36, mat.metal);
  for (let i = 0; i < 4; i++) box(room, mat, 0.045, 0.02, 0.04, -0.99 + i * 0.08, 1.145, 0.27, accent, 0.1, 0.005);
  const headband = mesh(room, new THREE.TorusGeometry(0.19, 0.025, 12, 40, Math.PI), mat(0x343638), -1.35, 1.09, 0.32);
  headband.rotation.x = Math.PI / 2;
  for (const x of [-1.54, -1.16]) sphere(room, mat, 0.1, x, 1.1, 0.32, 0x252b2d).scale.set(0.7, 0.45, 1);
  for (const x of [-1.1, 0.8])
    tube(
      room,
      [
        [x, 1.05, -0.12],
        [x + 0.18, 1.05, 0.05],
        [x + 0.3, 1.05, 0.2],
      ],
      0.009,
      mat(0x34383b),
    );
  cylinder(room, mat, 0.026, 0.033, 2.65, 2.4, 1.35, -0.85, mat.metal);
  box(room, mat, 0.66, 0.74, 0.12, 2.4, 2.67, -0.85, 0x313a41, 0, 0.055);
  box(room, mat, 0.59, 0.67, 0.015, 2.4, 2.67, -0.78, 0xffeac0, 0.7, 0.045);
  for (let i = 0; i < 3; i++) {
    const a = (i * Math.PI * 2) / 3;
    tube(
      room,
      [
        [2.4, 0.5, -0.85],
        [2.4 + Math.cos(a) * 0.35, 0.05, -0.85 + Math.sin(a) * 0.35],
      ],
      0.02,
      mat.metal,
    );
  }
  box(room, mat, 0.08, 1.1, 0.75, -3.15, 1.7, -0.2, 0xc8c6b9, 0, 0.025);
}
export function holograms(room, mat, accent) {
  const glass = new THREE.MeshPhysicalMaterial({
    color: accent,
    transparent: true,
    opacity: 0.16,
    roughness: 0.1,
    depthWrite: false,
    side: THREE.DoubleSide,
  });
  for (const side of [-1, 1]) {
    const pane = mesh(
      room,
      new THREE.CylinderGeometry(1.8, 1.8, 0.85, 48, 1, true, side < 0 ? 3.4 : 2, 0.7),
      glass,
      0,
      1.9,
      0.1,
    );
    for (let j = 0; j < 3; j++) {
      const ring = mesh(
        room,
        new THREE.TorusGeometry(0.18 + j * 0.055, 0.006, 6, 48),
        mat(accent, 0.8),
        side * 0.95,
        1.95,
        -0.05,
      );
      ring.rotation.y = side * 0.35;
    }
    for (let j = 0; j < 7; j++)
      box(room, mat, 0.21 + (j % 3) * 0.1, 0.008, 0.008, side * 1.25, 1.65 + j * 0.085, 0.06, accent, 0.65);
  }
  for (let i = 0; i < 4; i++) {
    const ring = mesh(room, new THREE.TorusGeometry(0.44, 0.009, 8, 64), mat(accent, 1.1), 0, 2.2, -0.15);
    ring.rotation.set(i * 0.7, 0.4 + i * 0.6, 0.6);
  }
  for (const x of [-1, 0.9])
    for (let i = 0; i < 3; i++) {
      const ring = mesh(
        room,
        new THREE.TorusGeometry(0.12 + i * 0.055, 0.006, 6, 48),
        mat(accent, 0.65),
        x,
        1.068,
        0.7,
      );
      ring.rotation.x = -Math.PI / 2;
    }
}
