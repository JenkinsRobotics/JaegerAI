import * as THREE from "three";
import { RoundedBoxGeometry } from "three/examples/jsm/geometries/RoundedBoxGeometry.js";
import { oakTexture } from "./textures";

export const PALETTES: Record<string, number> = {
  chief: 0x53cfd1,
  jaeger: 0x53cfd1,
  coder: 0x397cda,
  ops: 0x21b985,
  researcher: 0xa782d5,
  creator: 0xe9a234,
};

export function palette(id: string): number {
  return PALETTES[id] || 0x63bfc6;
}

export type MaterialFactory = ((color: number, glow?: number) => THREE.MeshStandardMaterial) & {
  readonly wood: THREE.MeshStandardMaterial;
  metal: THREE.MeshStandardMaterial;
  glass: THREE.MeshPhysicalMaterial;
  lowPoly?: boolean;
};

export function materials(): MaterialFactory {
  const cache = new Map<string, THREE.MeshStandardMaterial>();
  const mat = ((color: number, glow = 0) => {
    const key = `${color}:${glow}`;
    if (!cache.has(key)) {
      cache.set(
        key,
        new THREE.MeshStandardMaterial({
          color,
          roughness: 0.34,
          metalness: 0.16,
          emissive: color,
          emissiveIntensity: glow,
        }),
      );
    }
    return cache.get(key)!;
  }) as MaterialFactory;

  Object.defineProperty(mat, "wood", {
    get: () => {
      if (!cache.has("wood")) {
        cache.set(
          "wood",
          new THREE.MeshStandardMaterial({ color: 0xffeed2, map: oakTexture(), roughness: 0.48, metalness: 0 }),
        );
      }
      return cache.get("wood")!;
    },
  });
  mat.metal = new THREE.MeshStandardMaterial({ color: 0xc4c8c6, roughness: 0.28, metalness: 0.78 });
  mat.glass = new THREE.MeshPhysicalMaterial({
    color: 0xd9f0ed,
    transparent: true,
    opacity: 0.16,
    roughness: 0.18,
    metalness: 0.05,
    depthWrite: false,
    side: THREE.DoubleSide,
  });
  return mat;
}

export function mesh(
  parent: THREE.Object3D,
  geometry: THREE.BufferGeometry,
  material: THREE.Material,
  x = 0,
  y = 0,
  z = 0,
) {
  const obj = new THREE.Mesh(geometry, material);
  obj.position.set(x, y, z);
  obj.castShadow = true;
  obj.receiveShadow = true;
  parent.add(obj);
  return obj;
}

export function box(
  parent: THREE.Object3D,
  mat: MaterialFactory,
  w: number,
  h: number,
  d: number,
  x: number,
  y: number,
  z: number,
  color: number | THREE.Material,
  glow = 0,
  radius = 0,
) {
  return mesh(
    parent,
    radius && !mat?.lowPoly
      ? new RoundedBoxGeometry(w, h, d, 2, Math.min(radius, w / 3, h / 3, d / 3))
      : new THREE.BoxGeometry(w, h, d),
    typeof color === "object" ? color : mat(color, glow),
    x,
    y,
    z,
  );
}

export function sphere(
  parent: THREE.Object3D,
  mat: MaterialFactory,
  r: number,
  x: number,
  y: number,
  z: number,
  color: number | THREE.Material,
) {
  const segW = mat?.lowPoly ? 10 : 40;
  const segH = mat?.lowPoly ? 8 : 28;
  return mesh(
    parent,
    new THREE.SphereGeometry(r, segW, segH),
    typeof color === "object" ? color : mat(color),
    x,
    y,
    z,
  );
}

export function cylinder(
  parent: THREE.Object3D,
  mat: MaterialFactory,
  r1: number,
  r2: number,
  h: number,
  x: number,
  y: number,
  z: number,
  color: number | THREE.Material,
) {
  const seg = mat?.lowPoly ? 10 : 32;
  return mesh(
    parent,
    new THREE.CylinderGeometry(r1, r2, h, seg),
    typeof color === "object" ? color : mat(color),
    x,
    y,
    z,
  );
}

export function tube(
  parent: THREE.Object3D,
  points: [number, number, number][],
  radius: number,
  material: THREE.Material,
) {
  const lowPoly = Boolean(material?.userData?.lowPoly);
  return mesh(
    parent,
    new THREE.TubeGeometry(
      new THREE.CatmullRomCurve3(points.map((p) => new THREE.Vector3(...p))),
      lowPoly ? 4 : radius <= 0.01 ? 8 : 20,
      radius,
      lowPoly ? 3 : radius <= 0.01 ? 4 : 8,
      false,
    ),
    material,
  );
}
