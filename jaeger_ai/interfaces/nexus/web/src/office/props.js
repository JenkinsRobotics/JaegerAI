/** Reusable furniture and equipment. Each room composes its own layout. */
import * as THREE from 'three';
import { box, sphere, cylinder, mesh, tube } from './primitives.js';
import { leafTexture, screenTexture } from './textures.js';
export function monitor(
  parent,
  mat,
  { x = 0, y = 1.55, z = -0.45, w = 1.4, h = 0.83, angle = 0, kind = 'coder', accent = 0x73cbfa } = {},
) {
  const group = new THREE.Group();
  group.position.set(x, y, z);
  group.rotation.y = angle;
  parent.add(group);
  const display = screenTexture(kind, accent, x < -1 ? 1 : x > 0.4 ? 2 : 0);
  box(group, mat, w + 0.05, h + 0.06, 0.075, 0, 0, 0, kind === 'researcher' ? 0xb9acbd : 0x252b32, 0, 0.025);
  const screen = mesh(
    group,
    new THREE.PlaneGeometry(w, h),
    new THREE.MeshStandardMaterial({
      map: display,
      emissive: 0xffffff,
      emissiveMap: display,
      emissiveIntensity: 0.28,
      roughness: 0.42,
    }),
    0,
    0,
    0.041,
  );
  screen.name = 'MonitorScreen';
  cylinder(group, mat, 0.027, 0.04, 0.28, 0, -h / 2 - 0.15, 0, mat.metal);
  box(group, mat, 0.5, 0.024, 0.32, 0, -h / 2 - 0.29, 0.04, mat.metal, 0, 0.025);
  return group;
}
export function keyboard(parent, mat, x, z, accent, angle = 0) {
  const g = new THREE.Group();
  g.position.set(x, 1.055, z);
  g.rotation.y = angle;
  parent.add(g);
  box(g, mat, 0.92, 0.06, 0.33, 0, 0, 0, 0xc2ced1, 0, 0.025);
  for (let row = 0; row < 5; row++)
    for (let key = 0; key < 15; key++)
      box(
        g,
        mat,
        key === 7 && row === 4 ? 0.2 : 0.045,
        0.026,
        0.041,
        (key - 7) * 0.057,
        0.044,
        (row - 2) * 0.058,
        (key + row) % 17 ? 0xe8e8df : accent,
        0,
        0.005,
      );
  box(g, mat, 0.94, 0.006, 0.35, 0, -0.025, 0, accent, 0.12, 0.015);
  sphere(g, mat, 0.085, 0.68, 0, 0.02, 0xe7ebe8).scale.set(0.7, 0.5, 1.2);
}
export function chair(parent, mat, x, z, accent, facing = Math.PI) {
  const g = new THREE.Group();
  g.position.set(x, 0, z);
  g.rotation.y = facing;
  parent.add(g);
  cylinder(g, mat, 0.05, 0.07, 0.46, 0, 0.25, 0, mat.metal);
  for (let i = 0; i < 5; i++) {
    const a = (i * Math.PI * 2) / 5;
    tube(
      g,
      [
        [0, 0.12, 0],
        [Math.cos(a) * 0.2, 0.1, Math.sin(a) * 0.2],
        [Math.cos(a) * 0.43, 0.08, Math.sin(a) * 0.43],
      ],
      0.027,
      mat.metal,
    );
    sphere(g, mat, 0.055, Math.cos(a) * 0.43, 0.055, Math.sin(a) * 0.43, 0x343c43);
  }
  box(g, mat, 0.78, 0.15, 0.72, 0, 0.57, 0, mat.wood, 0, 0.08);
  box(g, mat, 0.72, 0.13, 0.68, 0, 0.66, 0.02, accent, 0, 0.09);
  const back = box(g, mat, 0.75, 0.88, 0.15, 0, 1.1, -0.32, mat.wood, 0, 0.08);
  back.rotation.x = -0.12;
  const cushion = box(g, mat, 0.68, 0.8, 0.13, 0, 1.1, -0.23, accent, 0, 0.08);
  cushion.rotation.x = -0.12;
  for (const side of [-1, 1]) {
    tube(
      g,
      [
        [side * 0.41, 0.55, -0.13],
        [side * 0.44, 0.79, -0.13],
        [side * 0.44, 0.82, 0.25],
      ],
      0.025,
      mat.metal,
    );
    box(g, mat, 0.13, 0.08, 0.48, side * 0.44, 0.86, 0.08, accent, 0, 0.04);
  }
  return g;
}
export function plant(parent, mat, x, z, scale = 1, kind = 'monstera') {
  const g = new THREE.Group();
  g.position.set(x, 0, z);
  g.scale.setScalar(scale * 0.8);
  parent.add(g);
  cylinder(g, mat, 0.26, 0.2, 0.45, 0, 0.225, 0, 0xe1dacb);
  cylinder(g, mat, 0.235, 0.235, 0.015, 0, 0.453, 0, 0x3c3329);
  const leafmat = new THREE.MeshStandardMaterial({
    color: 0xffffff,
    map: leafTexture(),
    alphaTest: 0.5,
    roughness: 0.55,
    side: THREE.DoubleSide,
  });
  if (kind === 'fern') {
    leafmat.map.dispose();
    leafmat.dispose();
    fernFoliage(g, mat, new THREE.MeshStandardMaterial({ color: 0x3b6d32, roughness: 0.5, side: THREE.DoubleSide }));
    return g;
  }
  for (let i = 0; i < 11; i++) {
    const a = i * 2.399,
      reach = 0.32 + (i % 3) * 0.13,
      height = 0.6 + (i % 5) * 0.17;
    const tip = [Math.cos(a) * reach, height, Math.sin(a) * reach];
    tube(g, [[0, 0.4, 0], [tip[0] * 0.4, height * 0.8, tip[2] * 0.4], tip], 0.008, mat(0x4d773a));
    const geo = new THREE.PlaneGeometry(0.4, 0.62, 10, 16);
    geo.translate(0, 0.31, 0);
    const pos = geo.attributes.position;
    for (let n = 0; n < pos.count; n++) {
      const y = pos.getY(n);
      pos.setZ(n, Math.sin(y * 5) * 0.055 - Math.abs(pos.getX(n)) * 0.12);
    }
    geo.computeVertexNormals();
    const leaf = mesh(g, geo, leafmat, ...tip);
    leaf.rotation.set(-0.75, a, Math.sin(a) * 0.2);
    leaf.scale.set(kind === 'fern' ? 0.55 : 1, kind === 'fern' ? 1.3 : 1, 1);
    if (kind === 'monstera')
      for (let k = 0; k < 3; k++) {
        const vein = tube(
          leaf,
          [
            [0, k * 0.13 + 0.07, 0.005],
            [0.09, k * 0.13 + 0.13, 0.012],
          ],
          0.002,
          mat(0x74934a),
        );
        vein.castShadow = false;
      }
  }
  return g;
}
export function bookshelf(parent, mat, x, z, { width = 2.8, height = 2, rows = 3, angle = 0 } = {}) {
  const g = new THREE.Group();
  g.position.set(x, 0, z);
  g.rotation.y = angle;
  parent.add(g);
  box(g, mat, width, height, 0.1, 0, height / 2, -0.2, mat.wood);
  for (const side of [-1, 1]) box(g, mat, 0.08, height, 0.48, (side * width) / 2, height / 2, 0, mat.wood);
  for (let row = 0; row <= rows; row++) {
    const y = 0.1 + (row * (height - 0.2)) / rows;
    box(g, mat, width, 0.07, 0.48, 0, y, 0, mat.wood);
    if (row === rows) break;
    for (let i = 0; i < Math.floor(width / 0.13) - 1; i++) {
      const h = 0.27 + ((i * 3 + row) % 4) * 0.044,
        b = box(
          g,
          mat,
          0.075,
          h,
          0.27,
          -width / 2 + 0.13 + i * 0.13,
          y + 0.04 + h / 2,
          0.035,
          [0xded7c4, 0xc6b6a2, 0x9eafb0, 0xaaa2b3, 0xe0dcd1][(i + row) % 5],
          0,
          0.006,
        );
      b.rotation.z = i % 6 === 0 ? 0.12 : 0;
    }
  }
  return g;
}
export function lamp(parent, mat, x, z, kind = 'wood') {
  const g = new THREE.Group();
  g.position.set(x, 1.03, z);
  parent.add(g);
  cylinder(g, mat, 0.16, 0.18, 0.045, 0, 0.025, 0, kind === 'wood' ? mat.wood : mat.metal);
  if (kind === 'wood') {
    tube(
      g,
      [
        [0, 0.06, 0],
        [-0.07, 0.49, 0],
        [0.13, 0.7, 0],
      ],
      0.022,
      mat.wood,
    );
    cylinder(g, mat, 0.08, 0.15, 0.2, 0.15, 0.6, 0, mat.wood);
  } else {
    cylinder(g, mat, 0.012, 0.018, 0.58, 0, 0.3, 0, 0xc9a664);
    const shade = mesh(
      g,
      new THREE.CylinderGeometry(0.19, 0.27, 0.34, 40, 1, true),
      new THREE.MeshStandardMaterial({
        color: 0xffe5b2,
        roughness: 1,
        side: THREE.DoubleSide,
        emissive: 0xffc86b,
        emissiveIntensity: 0.3,
      }),
      0,
      0.65,
      0,
    );
  }
  const light = new THREE.PointLight(0xffdba5, 0.9, 2.5, 2);
  light.position.set(0.08, 0.45, 0);
  g.add(light);
  return g;
}
export function mug(parent, mat, x, z) {
  cylinder(parent, mat, 0.085, 0.075, 0.16, x, 1.12, z, 0xbfa385);
  cylinder(parent, mat, 0.072, 0.072, 0.005, x, 1.205, z, 0x4a3024);
  const h = mesh(parent, new THREE.TorusGeometry(0.065, 0.014, 12, 24), mat(0xbfa385), x + 0.09, 1.13, z);
  h.rotation.y = Math.PI / 2;
}
function fernFoliage(g, mat, leafmat) {
  const shape = new THREE.Shape();
  shape.moveTo(0, 0);
  shape.bezierCurveTo(-0.045, 0.06, -0.035, 0.16, 0, 0.24);
  shape.bezierCurveTo(0.035, 0.16, 0.045, 0.06, 0, 0);
  const geometry = new THREE.ShapeGeometry(shape, 8);
  const pos = geometry.attributes.position;
  for (let n = 0; n < pos.count; n++) pos.setZ(n, Math.sin(pos.getY(n) * 12) * 0.015);
  geometry.computeVertexNormals();
  for (let i = 0; i < 10; i++) {
    const a = i * 2.399,
      reach = 0.6 + (i % 3) * 0.15,
      height = 0.7 + (i % 4) * 0.12;
    const point = (t) => [
      Math.cos(a) * reach * t,
      0.43 + Math.sin((t * Math.PI) / 2) * height - t * t * 0.14,
      Math.sin(a) * reach * t,
    ];
    tube(g, [point(0), point(0.4), point(0.8), point(1)], 0.007, mat(0x597d3c));
    for (let j = 1; j <= 8; j++)
      for (const side of [-1, 1]) {
        const leaf = mesh(g, geometry, leafmat, ...point(j / 9));
        leaf.rotation.set(-Math.PI / 2 + 0.35, 0, -a + side * 1.0);
        leaf.scale.setScalar(0.65 + Math.sin((j / 9) * Math.PI) * 0.5);
      }
  }
}
