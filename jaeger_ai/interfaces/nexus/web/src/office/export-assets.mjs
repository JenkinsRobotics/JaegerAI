/** Rebuild portable GLB room assets and the shared robot/clip library. */
import { mkdir, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { Canvas, ImageData } from '@napi-rs/canvas';
globalThis.OffscreenCanvas = Canvas;
globalThis.ImageData = ImageData;
Canvas.prototype.convertToBlob = async function () {
  return new Blob([this.toBuffer('image/png')], { type: 'image/png' });
};
import * as THREE from 'three';
import { GLTFExporter } from 'three/addons/exporters/GLTFExporter.js';
import { buildRoom } from './room.js';
import { materials, palette } from './primitives.js';
import { buildRobot } from './robot.js';
// GLTFExporter consumes browser Blob readers; Node supplies the same byte data.
globalThis.FileReader = class {
  readAsArrayBuffer(blob) {
    blob.arrayBuffer().then((result) => {
      this.result = result;
      this.onloadend?.();
    });
  }
  readAsDataURL(blob) {
    blob.arrayBuffer().then((result) => {
      this.result = 'data:' + blob.type + ';base64,' + Buffer.from(result).toString('base64');
      this.onloadend?.();
    });
  }
};
const directory = fileURLToPath(new URL('../../public/office/models/', import.meta.url));
await mkdir(directory, { recursive: true });
const exporter = new GLTFExporter();
async function save(name, group, animations = []) {
  group.traverse((obj) => {
    for (const material of Array.isArray(obj.material) ? obj.material : [obj.material]) {
      if (!material) continue;
      for (const value of Object.values(material)) {
        if (value?.isTexture && typeof value.image?.data === 'function')
          Object.defineProperty(value.image, 'data', { value: undefined });
      }
    }
  });
  const data = await exporter.parseAsync(group, {
    binary: true,
    animations,
    onlyVisible: false,
  });
  await writeFile(directory + '/' + name + '.glb', Buffer.from(data));
  console.log(name, Math.round(data.byteLength / 1024) + ' KB');
}
for (const kind of ['chief', 'coder', 'ops', 'researcher', 'creator']) {
  await save(kind + '-room', buildRoom(palette(kind), materials(), kind).group);
}
const robot = buildRobot(palette('coder'), materials());
robot.update({ x: 0, z: 0, facing: 0, action: 'idle', walking: false, seated: false }, 0, true);
function rotate(node, axis, values, times) {
  const quats = values.flatMap((a) => new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(...axis), a).toArray());
  return new THREE.QuaternionKeyframeTrack(node + '.quaternion', times, quats);
}
const clips = [
  new THREE.AnimationClip('walk', 1, [
    rotate('Arm_L', [1, 0, 0], [-0.5, 0.5, -0.5], [0, 0.5, 1]),
    rotate('Arm_R', [1, 0, 0], [0.5, -0.5, 0.5], [0, 0.5, 1]),
    rotate('Leg_L', [1, 0, 0], [0.45, -0.45, 0.45], [0, 0.5, 1]),
    rotate('Leg_R', [1, 0, 0], [-0.45, 0.45, -0.45], [0, 0.5, 1]),
  ]),
  new THREE.AnimationClip('type', 0.5, [
    rotate('Arm_L', [1, 0, 0], [-1, -1.2, -1], [0, 0.25, 0.5]),
    rotate('Arm_R', [1, 0, 0], [-1.2, -1, -1.2], [0, 0.25, 0.5]),
  ]),
  new THREE.AnimationClip('read', 3, [
    rotate('Arm_L', [1, 0, 0], [-1.15, -1.2, -1.15], [0, 1.5, 3]),
    rotate('Head', [1, 0, 0], [0.05, 0.14, 0.05], [0, 1.5, 3]),
  ]),
  new THREE.AnimationClip('think', 4, [rotate('Head', [0, 0, 1], [-0.08, 0.08, -0.08], [0, 2, 4])]),
  new THREE.AnimationClip('rest', 4, [
    rotate('Body', [1, 0, 0], [-0.12, -0.12], [0, 4]),
    new THREE.VectorKeyframeTrack('Body.position', [0, 4], [0, 0.035, 0, 0, 0.035, 0]),
    new THREE.VectorKeyframeTrack('Body.scale', [0, 2, 4], [1, 1, 1, 1.015, 1.025, 1.015, 1, 1, 1]),
  ]),
];
for (const name of ['Book', 'SleepMarks']) {
  const prop = robot.group.getObjectByName(name);
  prop.visible = true;
  prop.scale.setScalar(0);
  for (const clip of clips) {
    const show = (name === 'Book' && clip.name === 'read') || (name === 'SleepMarks' && clip.name === 'rest') ? 1 : 0;
    clip.tracks.push(
      new THREE.VectorKeyframeTrack(name + '.scale', [0, clip.duration], [show, show, show, show, show, show]),
    );
  }
}
for (const clip of clips.filter((c) => ['type', 'rest'].includes(c.name))) {
  for (const side of ['L', 'R']) {
    clip.tracks.push(rotate('Leg_' + side, [1, 0, 0], [-1.08, -1.08], [0, clip.duration]));
    clip.tracks.push(rotate('Knee_' + side, [1, 0, 0], [1.08, 1.08], [0, clip.duration]));
  }
}
await save('shared-robot', robot.group, clips);
await writeFile(
  directory + '/manifest.json',
  JSON.stringify(
    {
      format: 'gltf/2.0',
      rooms: ['chief', 'coder', 'ops', 'researcher', 'creator'],
      robot: 'shared-robot.glb',
      clips: clips.map((c) => c.name),
      source: 'src/office/',
      palette: 'Specialist accent colors are applied by the shared rig.',
    },
    null,
    2,
  ) + '\n',
);
