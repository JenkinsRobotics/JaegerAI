/** One rounded, articulated robot asset; only accent materials vary by specialist. */
import * as THREE from 'three';
import { box, sphere, cylinder, tube } from './primitives.js';
export function buildRobot(accent, mat) {
  const root = new THREE.Group(),
    body = new THREE.Group(),
    head = new THREE.Group();
  root.name = 'Robot';
  body.name = 'Body';
  head.name = 'Head';
  root.add(body);
  body.add(head);
  head.position.y = 1.68;
  const ceramic = new THREE.MeshPhysicalMaterial({
    color: 0xf2f0e7,
    roughness: 0.22,
    metalness: 0.16,
    clearcoat: 0.7,
    clearcoatRoughness: 0.18,
  });
  const trim = new THREE.MeshPhysicalMaterial({ color: accent, roughness: 0.24, metalness: 0.38, clearcoat: 0.5 });
  const joint = mat(0x30383e),
    visor = new THREE.MeshPhysicalMaterial({ color: 0x07191f, roughness: 0.13, metalness: 0.28, clearcoat: 1 });
  const torso = box(body, mat, 0.62, 0.62, 0.42, 0, 0.98, 0, ceramic, 0, 0.14);
  box(body, mat, 0.58, 0.14, 0.43, 0, 0.72, 0, trim, 0, 0.065);
  cylinder(body, mat, 0.15, 0.15, 0.12, 0, 1.29, 0, joint);
  const helmet = sphere(head, mat, 0.44, 0, 0, 0, ceramic);
  helmet.scale.set(1, 0.94, 0.91);
  const crown = new THREE.Mesh(new THREE.SphereGeometry(0.446, 40, 20, 0, Math.PI * 2, 0, 1.02), trim);
  crown.scale.copy(helmet.scale);
  head.add(crown);
  box(body, mat, 0.48, 0.38, 0.045, 0, 1.01, 0.216, trim, 0, 0.07);
  function faceSurface(w, h, material, offset) {
    const geometry = new THREE.PlaneGeometry(w, h, 32, 20),
      position = geometry.attributes.position,
      r = 0.095;
    for (let i = 0; i < position.count; i++) {
      let x = position.getX(i),
        y = position.getY(i);
      const cx = Math.max(0, Math.abs(x) - (w / 2 - r)),
        cy = Math.max(0, Math.abs(y) - (h / 2 - r)),
        length = Math.hypot(cx, cy);
      if (length > r) {
        x = Math.sign(x) * (w / 2 - r + (cx * r) / length);
        y = Math.sign(y) * (h / 2 - r + (cy * r) / length);
      }
      position.setXYZ(i, x, y, 0.407 * Math.sqrt(Math.max(0.1, 1 - (x / 0.49) ** 2 - (y / 0.44) ** 2)) + offset);
    }
    geometry.computeVertexNormals();
    const surface = new THREE.Mesh(geometry, material);
    surface.position.y = -0.015;
    head.add(surface);
  }
  faceSurface(0.69, 0.36, trim, 0.008);
  faceSurface(0.65, 0.32, visor, 0.016);
  for (const side of [-1, 1]) {
    const ear = cylinder(head, mat, 0.17, 0.17, 0.075, side * 0.423, 0, 0, trim);
    ear.rotation.z = Math.PI / 2;
    const cover = cylinder(head, mat, 0.133, 0.133, 0.079, side * 0.438, 0, 0, ceramic);
    cover.rotation.z = Math.PI / 2;
  }
  const eyes = [-1, 1].map((sign) => {
    const g = new THREE.Group();
    g.position.set(sign * 0.145, 0.015, 0.414);
    head.add(g);
    const points = Array.from({ length: 17 }, (_, i) => {
      const a = (i * Math.PI) / 16;
      return [Math.cos(a) * 0.065, Math.sin(a) * 0.052, 0];
    });
    tube(g, points, 0.012, mat(accent, 2));
    return g;
  });
  const badge = cylinder(body, mat, 0.052, 0.052, 0.012, 0, 1.04, 0.247, ceramic);
  badge.rotation.x = Math.PI / 2;
  const arms = [-1, 1].map((sign) => {
    const pivot = new THREE.Group();
    pivot.name = sign < 0 ? 'Arm_L' : 'Arm_R';
    pivot.position.set(sign * 0.38, 1.14, 0);
    body.add(pivot);
    sphere(pivot, mat, 0.125, 0, 0, 0, trim);
    const upper = sphere(pivot, mat, 0.12, 0, -0.13, 0, ceramic);
    upper.scale.set(1, 1.5, 1);
    sphere(pivot, mat, 0.085, 0, -0.29, 0, joint);
    const forearm = sphere(pivot, mat, 0.115, 0, -0.38, 0.025, ceramic);
    forearm.scale.set(1, 1.4, 1);
    cylinder(pivot, mat, 0.09, 0.09, 0.05, 0, -0.51, 0.03, trim);
    box(pivot, mat, 0.15, 0.1, 0.12, 0, -0.56, 0.05, joint, 0, 0.035);
    for (let f = 0; f < 3; f++) {
      const finger = box(pivot, mat, 0.033, 0.09, 0.04, (f - 1) * 0.043, -0.63, 0.075, mat.metal, 0, 0.016);
      finger.rotation.x = -0.15;
    }
    return pivot;
  });
  const legs = [-1, 1].map((sign) => {
    const pivot = new THREE.Group();
    pivot.name = sign < 0 ? 'Leg_L' : 'Leg_R';
    pivot.position.set(sign * 0.17, 0.67, 0);
    body.add(pivot);
    sphere(pivot, mat, 0.12, 0, 0, 0, joint);
    const thigh = sphere(pivot, mat, 0.125, 0, -0.15, 0, ceramic);
    thigh.scale.set(1, 1.65, 1);
    const knee = new THREE.Group();
    knee.name = sign < 0 ? 'Knee_L' : 'Knee_R';
    knee.position.y = -0.3;
    pivot.add(knee);
    sphere(knee, mat, 0.105, 0, 0, 0, trim);
    const shin = sphere(knee, mat, 0.115, 0, -0.13, 0.02, ceramic);
    shin.scale.set(1, 1.35, 1);
    box(knee, mat, 0.24, 0.14, 0.36, 0, -0.28, 0.09, trim, 0, 0.065);
    return pivot;
  });
  const book = new THREE.Group();
  book.name = 'Book';
  body.add(book);
  box(book, mat, 0.48, 0.035, 0.32, 0, 0, 0, trim, 0, 0.01);
  box(book, mat, 0.45, 0.06, 0.3, 0, 0.035, 0, 0xeee6d6, 0, 0.005);
  book.position.set(0, 1.1, 0.46);
  const marks = new THREE.Group();
  marks.name = 'SleepMarks';
  root.add(marks);
  for (let i = 0; i < 3; i++) {
    const g = new THREE.Group();
    marks.add(g);
    g.position.set(0.42 + i * 0.15, 1.8 + i * 0.18, 0);
    tube(
      g,
      [
        [0, 0.08, 0],
        [0.13, 0.08, 0],
        [0, -0.06, 0],
        [0.13, -0.06, 0],
      ],
      0.009,
      mat(accent, 0.7),
    );
  }
  function update(pose, t, reduced) {
    root.position.set(pose.x, 0, pose.z);
    root.rotation.y = pose.facing;
    const moving = pose.walking && !reduced,
      frozen = ['offline', 'stopped'].includes(pose.action),
      sleeping = pose.action === 'sleeping' && pose.seated && !moving,
      typing = pose.action === 'typing' && pose.seated,
      reading = pose.action === 'researching' && !moving;
    body.position.set(0, pose.seated ? 0.035 : 0, 0);
    body.rotation.set(0, 0, 0);
    head.rotation.set(sleeping ? 0.22 : 0, pose.seated && pose.facing > 2 ? 1.85 : 0.22, 0);
    if (sleeping) body.rotation.x = -0.12;
    else if (moving) body.position.y += Math.abs(Math.sin(t * 8)) * 0.035;
    else if (!reduced && !frozen) {
      body.position.y += Math.sin(t * 1.8) * 0.008;
      if (pose.action === 'thinking' || pose.action === 'meeting') head.rotation.z = Math.sin(t * 1.1) * 0.065;
    }
    eyes.forEach((e) => (e.scale.y = sleeping ? 0.12 : frozen ? 0.5 : 1));
    marks.visible = sleeping;
    marks.children.forEach((m, i) => {
      m.position.y = 1.8 + i * 0.18 + (reduced ? 0 : ((t * 0.2) % 1) * 0.1);
    });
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
      if (pose.action === 'waiting' && !moving && i === 1) arm.rotation.z = -0.4;
      if (pose.action === 'meeting' && !moving && i === 1) arm.rotation.x = reduced ? -0.35 : -0.37 + Math.sin(t * 3.1) * 0.25;
    });
    legs.forEach((leg, i) => {
      leg.rotation.x = pose.seated ? -1.08 : moving ? Math.sin(t * 8 + i * Math.PI) * 0.4 : 0;
      leg.getObjectByName(i === 0 ? 'Knee_L' : 'Knee_R').rotation.x = pose.seated
        ? 1.08
        : moving
          ? Math.max(0, -Math.sin(t * 8 + i * Math.PI)) * 0.35
          : 0;
    });
  }
  return { group: root, update };
}
