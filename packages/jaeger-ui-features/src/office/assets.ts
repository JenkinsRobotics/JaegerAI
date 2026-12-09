import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { officeAsset } from "./theme";

const cache = new Map<string, Promise<ArrayBuffer>>();
const KINDS = new Set(["chief", "coder", "ops", "researcher", "creator"]);

export async function loadRoom(kind: string) {
  let normalized = kind === "jaeger" ? "chief" : kind;
  if (!KINDS.has(normalized)) normalized = "coder";
  const url = new URL(officeAsset(`office/models/${normalized}-room.glb`), document.baseURI).href;
  if (!cache.has(url)) {
    cache.set(
      url,
      fetch(url, { signal: AbortSignal.timeout(10000) })
        .then((r) => {
          if (!r.ok) throw new Error("Room asset unavailable");
          return r.arrayBuffer();
        })
        .catch((error) => {
          cache.delete(url);
          throw error;
        }),
    );
  }
  const buffer = await cache.get(url)!;
  const gltf = await new GLTFLoader().parseAsync(buffer.slice(0), "");
  return {
    group: gltf.scene,
    screen: gltf.scene.getObjectByName("MonitorScreen"),
  };
}

export function disposeObject(root: THREE.Object3D) {
  const geometries = new Set<THREE.BufferGeometry>();
  const mats = new Set<THREE.Material>();
  root.traverse((obj) => {
    const meshObj = obj as THREE.Mesh;
    if (meshObj.geometry) geometries.add(meshObj.geometry);
    if (meshObj.material) {
      if (Array.isArray(meshObj.material)) meshObj.material.forEach((m) => mats.add(m));
      else mats.add(meshObj.material);
    }
  });
  geometries.forEach((g) => g.dispose());
  disposeMaterials(mats);
}

export function disposeMaterials(mats: Iterable<THREE.Material>) {
  const textures = new Set<THREE.Texture>();
  for (const material of mats) {
    for (const value of Object.values(material as unknown as Record<string, unknown>)) {
      if (value && typeof value === "object" && "isTexture" in value && (value as THREE.Texture).isTexture) {
        textures.add(value as THREE.Texture);
      }
    }
    material.dispose();
  }
  for (const texture of textures) {
    texture.dispose();
    const img = texture.image as { close?: () => void } | undefined;
    img?.close?.();
  }
}
