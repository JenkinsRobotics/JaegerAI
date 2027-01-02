import * as T from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';

export function robotScene() {
  const scene = new T.Scene(),
    cam = new T.OrthographicCamera(-4.8, 4.8, 3.4, -3.4, 0.1, 70);
  const r = new T.WebGLRenderer({ alpha: true, antialias: true });
  r.setSize(1280, 906);
  r.shadowMap.enabled = true;
  r.shadowMap.type = T.PCFSoftShadowMap;
  const light = new T.DirectionalLight(0xfff2d6, 2.6);
  scene.add(light, new T.HemisphereLight(0xe4faff, 0x9b9bc0, 1.95));
  light.castShadow = true;
  light.shadow.mapSize.set(1536, 1536);
  Object.assign(light.shadow.camera, { left: -6, right: 6, top: 6, bottom: -6, near: 0.1, far: 25 });
  light.shadow.normalBias = 0.018;
  const white = 0xe0edff,
    navy = 0x1d3154,
    blue = 0x536ffa,
    yellow = 0xffb129,
    red = 0xff263c,
    teal = 0x18e6b2;
  function add(parent, shape, c, x, y, z, glow = false) {
    const mesh = new T.Mesh(
      shape,
      glow
        ? new T.MeshBasicMaterial({ color: c })
        : new T.MeshStandardMaterial({ color: c, roughness: 0.45, metalness: 0.16 }),
    );
    mesh.castShadow = mesh.receiveShadow = !glow;
    mesh.position.set(x, y, z);
    parent.add(mesh);
    return mesh;
  }
  function box(p, c, x, y, z, w, h, l, round = 0.05, glow = false) {
    return add(p, new RoundedBoxGeometry(w, h, l, 3, round), c, x, y, z, glow);
  }
  function group(p, x, y, z) {
    const g = new T.Group();
    p.add(g);
    g.position.set(x, y, z);
    return g;
  }
  const base = group(scene, 0, 0, 0);
  box(base, navy, 0, -0.245, 0, 8.05, 0.45, 5.55, 0.16);
  box(base, 0x99adce, 0, -0.04, 0, 7.85, 0.12, 5.35, 0.05);
  for (let i = -7; i <= 7; i++) box(base, 0x788baa, i * 0.5, 0.024, 0, 0.018, 0.006, 5.2, 0);
  for (let i = -5; i <= 5; i++) box(base, 0x788baa, 0, 0.024, i * 0.5, 7.7, 0.006, 0.018, 0);
  for (let i of [-1, 1]) {
    box(base, navy, i * 3.58, 1.94, -2, 0.36, 4, 0.42);
    box(base, teal, i * 3.58, 2, -1.78, 0.072, 3.4, 0.02, 0.01, true);
    box(base, white, i * 3.58, 0.24, -2, 0.73, 0.47, 0.8, 0.1);
  }
  box(base, white, 0, 4, -1.99, 7.8, 0.51, 0.58, 0.12);
  box(base, navy, 0, 4, -1.7, 7.35, 0.22, 0.1);
  for (let i = -16; i <= 16; i++)
    box(base, white, i * 0.2, 4, -1.644, 0.017, i % 4 == 0 ? 0.13 : 0.07, 0.015, 0);
  [blue, yellow, red].forEach((color, i) => {
    const p = group(base, (i - 1) * 2.35, 0, 1.47);
    box(p, navy, 0, 0.11, 0, 2, 0.15, 1.63);
    for (let v of [-1, 1]) {
      box(p, color, v * 0.93, 0.41, 0, 0.14, 0.8, 1.62);
      box(p, color, 0, 0.41, v * 0.75, 1.97, 0.8, 0.15);
    }
    for (let j = 0; j < 3; j++) box(p, white, (j - 1) * 0.16, 0.43, 0.84, 0.08, 0.28, 0.02, 0.01, true);
    return p;
  });
  const cube = box(base, red, -1, 0.47, -0.51, 0.9, 0.9, 0.9, 0.095);
  box(cube, white, 0, 0.45, 0, 0.3, 0.01, 0.3, 0.05, true);
  const rig = group(base, 0, 0, 0);
  box(rig, blue, 0, 4, -2, 1.25, 0.8, 0.97, 0.15);
  const rail = box(rig, navy, 0, 4, -1, 0.42, 0.23, 2);
  const rod = box(rig, navy, 0, 3, 0, 0.28, 1, 0.28);
  const head = group(rig, 0, 2, 0);
  box(head, white, 0, 0, 0, 1.55, 0.94, 1.14, 0.24);
  box(head, navy, 0, 0, 0.52, 1.21, 0.63, 0.24, 0.12);
  add(head, new T.CylinderGeometry(0.266, 0.266, 0.2, 32), blue, 0, 0.02, 0.68).rotation.x = Math.PI / 2;
  add(head, new T.CylinderGeometry(0.184, 0.184, 0.21, 32), navy, 0, 0.02, 0.72).rotation.x = Math.PI / 2;
  add(head, new T.SphereGeometry(0.085, 20, 20), teal, -0.03, 0.075, 0.815, true);
  const fingers = [-1, 1].map((v) => {
    const p = group(head, 0, -0.78, 0);
    box(p, navy, 0, 0, 0, 0.17, 0.84, 0.54);
    box(p, yellow, -v * 0.04, -0.36, 0, 0.245, 0.25, 0.58);
    return p;
  });

  return (t, s, pulse) => {
    const shift = s(16.88, 17.4),
      reach = s(16.82, 17.38);
    const miss = pulse(7.8, 8.58, 8.95, 9.48) + pulse(11, 12.93, 13.43, 14.24);
    const grip = pulse(16.26, 16.77, 17.46, 18.05),
      release = s(17.44, 17.73);
    const z = -0.66 + reach * 2.13,
      dx = -1.48 + shift * 3.83;
    rig.position.x = dx + 3.1 * (1 - s(0.36, 3.3)) + 1.71 * pulse(5.8, 7.72, 13.3, 15.7);
    head.position.set(
      0,
      2.87 - 1.31 * miss - 1.32 * pulse(15.76, 16.21, 16.46, 16.86) + 0.06 * Math.sin(t * 4),
      z,
    );
    rod.scale.y = 4 - head.position.y;
    rod.position.set(0, 4 - rod.scale.y / 2, z);
    rail.position.z = (z - 2) / 2;
    rail.scale.z = (z + 2) / 2;
    fingers.forEach(
      (v, i) =>
        (v.position.x =
          (2 * i - 1) *
          (0.83 - 0.23 * grip - 0.46 * (pulse(8.56, 8.8, 9.14, 9.55) + pulse(12.93, 13.27, 13.56, 14.12)))),
    );
    cube.position.set(dx, 0.475 + 1.32 * s(16.46, 16.86) - 1.15 * release, z);
    light.position.set(-7 + 7 * s(14.87, 16.05), 5 + 5 * s(14.87, 16.05), -2 + 3 * s(14.9, 16));
    cam.position.set(4 * Math.cos(t * 0.34), 8 + 2 * Math.sin(t * 0.32), 15);
    cam.lookAt(0, 1.8, 0);
    cam.zoom = 0.91 + 0.022 * Math.sin(2 * t);
    cam.updateProjectionMatrix();
    r.render(scene, cam);

    return r.domElement;
  };
}
