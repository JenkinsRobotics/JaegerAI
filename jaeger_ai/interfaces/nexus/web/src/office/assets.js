import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
const cache = new Map();
const KINDS = new Set(['chief', 'coder', 'ops', 'researcher', 'creator']);
export async function loadRoom(kind) {
  if (kind === 'jaeger') kind = 'chief';
  if (!KINDS.has(kind)) kind = 'coder';
  const url = new URL(`./office/models/${kind}-room.glb`, document.baseURI).href;
  if (!cache.has(url))
    cache.set(
      url,
      fetch(url, { signal: AbortSignal.timeout(10000) })
        .then((r) => {
          if (!r.ok) throw new Error('Room asset unavailable');
          return r.arrayBuffer();
        })
        .catch((error) => {
          cache.delete(url);
          throw error;
        }),
    );
  // Parse into owned geometry per renderer, so teardown cannot invalidate another scene.
  const gltf = await new GLTFLoader().parseAsync((await cache.get(url)).slice(0), '');
  return {
    group: gltf.scene,
    screen: gltf.scene.getObjectByName('MonitorScreen'),
  };
}
export function disposeObject(root) {
  const geometries = new Set(),
    materials = new Set();
  root.traverse((obj) => {
    if (obj.geometry) geometries.add(obj.geometry);
    if (obj.material) materials.add(obj.material);
  });
  geometries.forEach((g) => g.dispose());
  disposeMaterials(materials);
}

export function disposeMaterials(materials) {
  const textures = new Set();
  for (const material of materials) {
    for (const value of Object.values(material)) if (value?.isTexture) textures.add(value);
    material.dispose();
  }
  for (const texture of textures) {
    texture.dispose();
    texture.image?.close?.();
  }
}
