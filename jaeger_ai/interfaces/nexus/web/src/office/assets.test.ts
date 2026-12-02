import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { Canvas, loadImage } from '@napi-rs/canvas';

async function asset(name: string) {
  const data = await readFile(new URL(`../../public/office/models/${name}.glb`, import.meta.url));
  assert.equal(data.toString('ascii', 0, 4), 'glTF');
  assert.equal(data.readUInt32LE(4), 2);
  assert.equal(data.readUInt32LE(8), data.length);
  const size = data.readUInt32LE(12),
    json = JSON.parse(data.toString('utf8', 20, 20 + size));
  return { json, binary: data.subarray(28 + size) };
}
test('portable room assets embed usable wood and screen textures', async () => {
  for (const kind of ['chief', 'coder', 'ops', 'researcher', 'creator']) {
    const { json, binary } = await asset(kind + '-room');
    assert.ok(json.nodes.some((node: { name?: string }) => node.name === kind + '-room'));
    assert.ok(json.images.length > 0);
    assert.ok(json.buffers.every((buffer: { uri?: string }) => !buffer.uri));
    for (const image of json.images) {
      assert.ok(!image.uri, 'room textures must be embedded');
      const view = json.bufferViews[image.bufferView];
      const decoded = await loadImage(binary.subarray(view.byteOffset || 0, (view.byteOffset || 0) + view.byteLength));
      const canvas = new Canvas(32, 32),
        ctx = canvas.getContext('2d');
      ctx.drawImage(decoded, 0, 0, 32, 32);
      const data = ctx.getImageData(0, 0, 32, 32).data;
      assert.ok(
        data.some((value, index) => index % 4 !== 3 && value > 35),
        `${kind}: an exported texture is blank/black`,
      );
    }
  }
});
test('shared robot exports named joints and reusable motion clips', async () => {
  const { json } = await asset('shared-robot');
  const names = new Set(json.nodes.map((node: { name?: string }) => node.name));
  for (const name of ['Robot', 'Body', 'Head', 'Arm_L', 'Arm_R', 'Leg_L', 'Leg_R', 'Book', 'SleepMarks'])
    assert.ok(names.has(name), name);
  assert.deepEqual(
    json.animations.map((clip: { name: string }) => clip.name),
    ['walk', 'type', 'read', 'think', 'rest'],
  );
  for (const clip of json.animations)
    for (const channel of clip.channels) assert.ok(json.nodes[channel.target.node], 'every clip targets a real joint');
});
