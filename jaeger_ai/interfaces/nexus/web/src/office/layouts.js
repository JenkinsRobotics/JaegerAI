/** Each camera and floor plan follows its own reference, in room-local meters. */
const forward = { x: 0, z: 1.65, facing: 0 };
export const ROOM_LAYOUTS = {
  coder: {
    camera: [-3.6, 3.1, 3.4],
    target: [-0.2, 1.22, -0.1],
    fov: 36,
    desk: { x: 0.45, z: 0.9, facing: Math.PI },
    shelf: { x: -2.25, z: -1.45, facing: Math.PI },
    front: { ...forward, x: 1.4 },
    aisle: 1.65,
  },
  creator: {
    camera: [-3.9, 3.1, 3.6],
    target: [0.1, 1.25, -0.15],
    fov: 36,
    desk: { x: 0.7, z: 0.9, facing: Math.PI },
    shelf: { x: -2.2, z: -1.4, facing: Math.PI },
    front: { ...forward, x: 1.6 },
    aisle: 1.65,
  },
  ops: {
    standby: 'front',
    camera: [-3.8, 3.3, 5.2],
    target: [-0.3, 1.18, -0.3],
    fov: 38,
    desk: { x: 0.8, z: 0.9, facing: Math.PI },
    shelf: { x: -2.1, z: 1, facing: Math.PI },
    front: { x: -1.7, z: 1.3, facing: 0.35 },
    aisle: 1.65,
  },
  researcher: {
    camera: [3.5, 2.85, 4],
    target: [0, 1.2, 0.05],
    fov: 36,
    desk: { x: 0.8, z: -0.35, facing: 0 },
    shelf: { x: -1.7, z: -1.45, facing: Math.PI },
    front: { x: 1.9, z: -0.2, facing: 0.6 },
    aisle: -0.95,
  },
  chief: {
    camera: [3.5, 3.2, 4.2],
    target: [0, 1.05, 0.05],
    fov: 38,
    desk: { x: 0, z: -0.45, facing: 0 },
    shelf: { x: -2.1, z: -1.4, facing: Math.PI },
    front: { x: 1.65, z: -0.1, facing: 0.6 },
    aisle: -1.15,
  },
};
export function layoutFor(kind) {
  return ROOM_LAYOUTS[kind === 'jaeger' ? 'chief' : kind] || ROOM_LAYOUTS.coder;
}
