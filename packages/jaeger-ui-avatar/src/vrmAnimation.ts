/**
 * VRMA (.vrma) motion-capture animation loader for @pixiv/three-vrm.
 *
 * Ported cleanly from semperai/amica (MIT) VRMAnimationLoaderPlugin so
 * JaegerAI's native 3D VRM avatar stage can play real .vrma motion-capture
 * clips (idle_loop, greeting, dance, peaceSign, etc.) on VRM 0.x & 1.0 rigs.
 */

import * as THREE from "three";
import { GLTFLoader, type GLTF, type GLTFParser } from "three/examples/jsm/loaders/GLTFLoader.js";
import { VRMHumanBoneParentMap, type VRM, type VRMExpressionManager, type VRMHumanBoneName } from "@pixiv/three-vrm";

const MAT4_IDENTITY = new THREE.Matrix4();
const _v3A = new THREE.Vector3();
const _quatA = new THREE.Quaternion();
const _quatB = new THREE.Quaternion();
const _quatC = new THREE.Quaternion();

function arrayChunk<T extends ArrayLike<number>>(arr: T, size: number): number[][] {
  const out: number[][] = [];
  for (let i = 0; i < arr.length; i += size) {
    const chunk: number[] = [];
    for (let j = 0; j < size && i + j < arr.length; j += 1) {
      chunk.push(arr[i + j]);
    }
    out.push(chunk);
  }
  return out;
}

export class VRMAnimation {
  duration = 0.0;
  restHipsPosition = new THREE.Vector3();
  humanoidTracks: {
    translation: Map<VRMHumanBoneName, THREE.VectorKeyframeTrack>;
    rotation: Map<VRMHumanBoneName, THREE.QuaternionKeyframeTrack>;
  } = {
    translation: new Map(),
    rotation: new Map(),
  };
  expressionTracks: Map<string, THREE.NumberKeyframeTrack> = new Map();
  lookAtTrack: THREE.QuaternionKeyframeTrack | null = null;

  createAnimationClip(vrm: VRM): THREE.AnimationClip {
    const tracks: THREE.KeyframeTrack[] = [];
    tracks.push(...this.createHumanoidTracks(vrm));
    if (vrm.expressionManager) {
      tracks.push(...this.createExpressionTracks(vrm.expressionManager));
    }
    return new THREE.AnimationClip("VRMA_Clip", this.duration, tracks);
  }

  createHumanoidTracks(vrm: VRM): THREE.KeyframeTrack[] {
    const humanoid = vrm.humanoid;
    const metaVersionZero = String(vrm.meta?.metaVersion ?? "") === "0";
    const tracks: THREE.KeyframeTrack[] = [];

    for (const [name, origTrack] of this.humanoidTracks.rotation.entries()) {
      const nodeName = humanoid.getNormalizedBoneNode(name)?.name;
      if (!nodeName || origTrack.values.length % 4 !== 0) continue;

      const newValues: number[] = [];
      let sign = metaVersionZero ? -1 : 1;
      let opposite = 1;
      let prevQ = new THREE.Quaternion();

      for (let i = 0; i < origTrack.values.length; i += 4) {
        const q = new THREE.Quaternion(
          origTrack.values[i],
          origTrack.values[i + 1],
          origTrack.values[i + 2],
          origTrack.values[i + 3],
        );
        if (prevQ.dot(q) < 0 && metaVersionZero) {
          sign *= -1;
          opposite *= -1;
        }
        newValues.push(
          sign * origTrack.values[i],
          opposite * origTrack.values[i + 1],
          sign * origTrack.values[i + 2],
          opposite * origTrack.values[i + 3],
        );
        prevQ = q;
      }
      const track = origTrack.clone();
      track.values = new Float32Array(newValues);
      track.name = `${nodeName}.quaternion`;
      tracks.push(track);
    }

    for (const [name, origTrack] of this.humanoidTracks.translation.entries()) {
      const nodeName = humanoid.getNormalizedBoneNode(name)?.name;
      if (!nodeName) continue;
      const animationY = this.restHipsPosition.y;
      const humanoidY = humanoid.getNormalizedAbsolutePose().hips?.position?.[1];
      const scale = humanoidY && animationY ? humanoidY / animationY : 1;
      const track = origTrack.clone();
      track.values = Float32Array.from(
        Array.from(origTrack.values).map((v, i) => (metaVersionZero && i % 3 !== 1 ? -v : v) * scale),
      );
      track.name = `${nodeName}.position`;
      tracks.push(track);
    }

    return tracks;
  }

  createExpressionTracks(expressionManager: VRMExpressionManager): THREE.KeyframeTrack[] {
    const tracks: THREE.KeyframeTrack[] = [];
    for (const [name, origTrack] of this.expressionTracks.entries()) {
      const trackName = expressionManager.getExpressionTrackName(name);
      if (trackName) {
        const track = origTrack.clone();
        track.name = trackName;
        tracks.push(track);
      }
    }
    return tracks;
  }
}

export class VRMAnimationLoaderPlugin {
  readonly parser: GLTFParser;
  readonly name = "VRMC_vrm_animation";

  constructor(parser: GLTFParser) {
    this.parser = parser;
  }

  async afterRoot(gltf: GLTF): Promise<void> {
    const defGltf = gltf.parser.json as Record<string, any>;
    const extUsed: string[] | undefined = defGltf.extensionsUsed;
    if (!extUsed || !extUsed.includes(this.name)) return;
    const defExt = defGltf.extensions?.[this.name];
    if (!defExt?.humanoid?.humanBones) return;

    const humanoidIndexToName = new Map<number, VRMHumanBoneName>();
    const exprIndexToName = new Map<number, string>();
    for (const [boneName, bone] of Object.entries<any>(defExt.humanoid.humanBones)) {
      if (typeof bone?.node === "number") {
        humanoidIndexToName.set(bone.node, boneName as VRMHumanBoneName);
      }
    }
    for (const group of [defExt.expressions?.preset, defExt.expressions?.custom]) {
      if (!group) continue;
      for (const [exprName, expr] of Object.entries<any>(group)) {
        if (typeof expr?.node === "number") exprIndexToName.set(expr.node, exprName);
      }
    }

    gltf.scene.updateWorldMatrix(false, true);
    const threeNodes: THREE.Object3D[] = await gltf.parser.getDependencies("node");
    const worldMatrixMap = new Map<string, THREE.Matrix4>();
    for (const [boneName, bone] of Object.entries<any>(defExt.humanoid.humanBones)) {
      const node = threeNodes[bone.node];
      if (!node) continue;
      worldMatrixMap.set(boneName, node.matrixWorld);
      if (boneName === "hips") {
        worldMatrixMap.set("hipsParent", node.parent?.matrixWorld ?? MAT4_IDENTITY);
      }
    }

    const hipsNodeIdx = defExt.humanoid.humanBones.hips?.node;
    if (typeof hipsNodeIdx !== "number") return;
    const hips: THREE.Object3D = await gltf.parser.getDependency("node", hipsNodeIdx);
    const restHipsPosition = hips.getWorldPosition(new THREE.Vector3());

    const animations: VRMAnimation[] = gltf.animations.map((clip, iAnim) => {
      const defAnim = defGltf.animations[iAnim];
      const result = new VRMAnimation();
      result.duration = clip.duration;
      result.restHipsPosition = restHipsPosition.clone();

      (defAnim.channels as any[]).forEach((ch, iCh) => {
        const nodeIdx: number | undefined = ch.target?.node;
        const path: string | undefined = ch.target?.path;
        const origTrack = clip.tracks[iCh];
        if (nodeIdx == null || !origTrack) return;

        const boneName = humanoidIndexToName.get(nodeIdx);
        if (boneName != null) {
          let parentBone: string | null = VRMHumanBoneParentMap[boneName] ?? null;
          while (parentBone != null && !worldMatrixMap.has(parentBone)) {
            parentBone = VRMHumanBoneParentMap[parentBone as VRMHumanBoneName] ?? null;
          }
          parentBone ??= "hipsParent";

          if (path === "translation") {
            const hipsParentMat = worldMatrixMap.get("hipsParent") ?? MAT4_IDENTITY;
            const vals = arrayChunk(origTrack.values, 3).flatMap((v) =>
              _v3A.fromArray(v).applyMatrix4(hipsParentMat).toArray(),
            );
            const t = origTrack.clone() as THREE.VectorKeyframeTrack;
            t.values = new Float32Array(vals);
            result.humanoidTracks.translation.set(boneName, t);
          } else if (path === "rotation") {
            const worldMat = worldMatrixMap.get(boneName) ?? MAT4_IDENTITY;
            const parentMat = worldMatrixMap.get(parentBone) ?? MAT4_IDENTITY;
            _quatA.setFromRotationMatrix(worldMat).normalize().invert();
            _quatB.setFromRotationMatrix(parentMat).normalize();
            const vals = arrayChunk(origTrack.values, 4).flatMap((q) =>
              _quatC.fromArray(q).premultiply(_quatB).multiply(_quatA).toArray(),
            );
            const t = origTrack.clone() as THREE.QuaternionKeyframeTrack;
            t.values = new Float32Array(vals);
            result.humanoidTracks.rotation.set(boneName, t);
          }
          return;
        }

        const exprName = exprIndexToName.get(nodeIdx);
        if (exprName != null && path === "translation") {
          const times = origTrack.times;
          const values = new Float32Array(origTrack.values.length / 3);
          for (let i = 0; i < values.length; i += 1) values[i] = origTrack.values[3 * i];
          result.expressionTracks.set(exprName, new THREE.NumberKeyframeTrack(`${exprName}.weight`, times, values));
        }
      });

      return result;
    });

    gltf.userData.vrmAnimations = animations;
  }
}

export async function loadVRMAnimation(url: string): Promise<VRMAnimation | null> {
  const loader = new GLTFLoader();
  loader.register((parser) => new VRMAnimationLoaderPlugin(parser));
  const gltf = await loader.loadAsync(url);
  const anims = gltf.userData.vrmAnimations as VRMAnimation[] | undefined;
  return anims?.[0] ?? null;
}
