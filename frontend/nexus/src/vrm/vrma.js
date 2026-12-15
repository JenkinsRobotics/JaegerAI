// Universal VRMA (.vrma) & Mixamo (.fbx) animation retargeter for any VRM 0.x / 1.0 humanoid.
// Adapted cleanly from semperai/amica (MIT) & @pixiv/three-vrm-animation so ANY VRM character card
// can play shared motion-capture clips with zero per-model re-rigging.
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { FBXLoader } from 'three/addons/loaders/FBXLoader.js';
import { VRMHumanBoneParentMap } from '@pixiv/three-vrm';

const MAT4_ID = new THREE.Matrix4();
const _v3 = new THREE.Vector3();
const _qA = new THREE.Quaternion();
const _qB = new THREE.Quaternion();
const _qC = new THREE.Quaternion();

export const MIXAMO_VRM_RIG_MAP = {
  mixamorigHips: 'hips',
  mixamorigSpine: 'spine',
  mixamorigSpine1: 'chest',
  mixamorigSpine2: 'upperChest',
  mixamorigNeck: 'neck',
  mixamorigHead: 'head',
  mixamorigLeftShoulder: 'leftShoulder',
  mixamorigLeftArm: 'leftUpperArm',
  mixamorigLeftForeArm: 'leftLowerArm',
  mixamorigLeftHand: 'leftHand',
  mixamorigLeftHandThumb1: 'leftThumbMetacarpal',
  mixamorigLeftHandThumb2: 'leftThumbProximal',
  mixamorigLeftHandThumb3: 'leftThumbDistal',
  mixamorigLeftHandIndex1: 'leftIndexProximal',
  mixamorigLeftHandIndex2: 'leftIndexIntermediate',
  mixamorigLeftHandIndex3: 'leftIndexDistal',
  mixamorigLeftHandMiddle1: 'leftMiddleProximal',
  mixamorigLeftHandMiddle2: 'leftMiddleIntermediate',
  mixamorigLeftHandMiddle3: 'leftMiddleDistal',
  mixamorigLeftHandRing1: 'leftRingProximal',
  mixamorigLeftHandRing2: 'leftRingIntermediate',
  mixamorigLeftHandRing3: 'leftRingDistal',
  mixamorigLeftHandPinky1: 'leftLittleProximal',
  mixamorigLeftHandPinky2: 'leftLittleIntermediate',
  mixamorigLeftHandPinky3: 'leftLittleDistal',
  mixamorigRightShoulder: 'rightShoulder',
  mixamorigRightArm: 'rightUpperArm',
  mixamorigRightForeArm: 'rightLowerArm',
  mixamorigRightHand: 'rightHand',
  mixamorigRightHandThumb1: 'rightThumbMetacarpal',
  mixamorigRightHandThumb2: 'rightThumbProximal',
  mixamorigRightHandThumb3: 'rightThumbDistal',
  mixamorigRightHandIndex1: 'rightIndexProximal',
  mixamorigRightHandIndex2: 'rightIndexIntermediate',
  mixamorigRightHandIndex3: 'rightIndexDistal',
  mixamorigRightHandMiddle1: 'rightMiddleProximal',
  mixamorigRightHandMiddle2: 'rightMiddleIntermediate',
  mixamorigRightHandMiddle3: 'rightMiddleDistal',
  mixamorigRightHandRing1: 'rightRingProximal',
  mixamorigRightHandRing2: 'rightRingIntermediate',
  mixamorigRightHandRing3: 'rightRingDistal',
  mixamorigRightHandPinky1: 'rightLittleProximal',
  mixamorigRightHandPinky2: 'rightLittleIntermediate',
  mixamorigRightHandPinky3: 'rightLittleDistal',
  mixamorigLeftUpLeg: 'leftUpperLeg',
  mixamorigLeftLeg: 'leftLowerLeg',
  mixamorigLeftFoot: 'leftFoot',
  mixamorigLeftToeBase: 'leftToes',
  mixamorigRightUpLeg: 'rightUpperLeg',
  mixamorigRightLeg: 'rightLowerLeg',
  mixamorigRightFoot: 'rightFoot',
  mixamorigRightToeBase: 'rightToes',
};

function chunk(arr, size) {
  const out = [];
  for (let i = 0; i < arr.length; i += size) {
    const row = [];
    for (let j = 0; j < size && i + j < arr.length; j += 1) row.push(arr[i + j]);
    out.push(row);
  }
  return out;
}

class VRMAnimationClipData {
  constructor() {
    this.duration = 0;
    this.restHipsPosition = new THREE.Vector3();
    this.humanoidTracks = { translation: new Map(), rotation: new Map() };
  }

  toAnimationClip(vrm) {
    const hum = vrm.humanoid;
    const isVrm0 = String(vrm.meta?.metaVersion ?? '') === '0';
    const tracks = [];

    for (const [name, orig] of this.humanoidTracks.rotation.entries()) {
      const nodeName = hum.getNormalizedBoneNode(name)?.name;
      if (!nodeName || orig.values.length % 4 !== 0) continue;
      const vals = [];
      let sign = isVrm0 ? -1 : 1;
      let opp = 1;
      let prevQ = new THREE.Quaternion();
      for (let i = 0; i < orig.values.length; i += 4) {
        const q = new THREE.Quaternion(orig.values[i], orig.values[i + 1], orig.values[i + 2], orig.values[i + 3]);
        if (prevQ.dot(q) < 0 && isVrm0) { sign *= -1; opp *= -1; }
        vals.push(sign * orig.values[i], opp * orig.values[i + 1], sign * orig.values[i + 2], opp * orig.values[i + 3]);
        prevQ = q;
      }
      const tr = orig.clone();
      tr.values = new Float32Array(vals);
      tr.name = `${nodeName}.quaternion`;
      tracks.push(tr);
    }

    for (const [name, orig] of this.humanoidTracks.translation.entries()) {
      const nodeName = hum.getNormalizedBoneNode(name)?.name;
      if (!nodeName) continue;
      const animY = this.restHipsPosition.y;
      const humY = hum.getNormalizedAbsolutePose().hips?.position?.[1];
      const scale = humY && animY ? humY / animY : 1;
      const tr = orig.clone();
      tr.values = Float32Array.from(Array.from(orig.values).map((v, i) => (isVrm0 && i % 3 !== 1 ? -v : v) * scale));
      tr.name = `${nodeName}.position`;
      tracks.push(tr);
    }

    return new THREE.AnimationClip('VRMA_Clip', this.duration, tracks);
  }
}

class VRMAPlugin {
  constructor(parser) {
    this.parser = parser;
    this.name = 'VRMC_vrm_animation';
  }

  async afterRoot(gltf) {
    const defGltf = gltf.parser.json;
    if (!defGltf.extensionsUsed?.includes(this.name)) return;
    const ext = defGltf.extensions?.[this.name];
    if (!ext?.humanoid?.humanBones) return;

    const boneByNode = new Map();
    for (const [boneName, bone] of Object.entries(ext.humanoid.humanBones)) {
      if (typeof bone?.node === 'number') boneByNode.set(bone.node, boneName);
    }
    gltf.scene.updateWorldMatrix(false, true);
    const nodes = await gltf.parser.getDependencies('node');
    const worldMats = new Map();
    for (const [boneName, bone] of Object.entries(ext.humanoid.humanBones)) {
      const node = nodes[bone.node];
      if (!node) continue;
      worldMats.set(boneName, node.matrixWorld);
      if (boneName === 'hips') worldMats.set('hipsParent', node.parent?.matrixWorld ?? MAT4_ID);
    }
    const hipsIdx = ext.humanoid.humanBones.hips?.node;
    if (typeof hipsIdx !== 'number') return;
    const hips = await gltf.parser.getDependency('node', hipsIdx);
    const restHipsPosition = hips.getWorldPosition(new THREE.Vector3());

    gltf.userData.vrmAnimations = gltf.animations.map((clip, iAnim) => {
      const defAnim = defGltf.animations[iAnim];
      const res = new VRMAnimationClipData();
      res.duration = clip.duration;
      res.restHipsPosition = restHipsPosition.clone();
      (defAnim.channels || []).forEach((ch, iCh) => {
        const nodeIdx = ch.target?.node;
        const path = ch.target?.path;
        const orig = clip.tracks[iCh];
        if (nodeIdx == null || !orig) return;
        const boneName = boneByNode.get(nodeIdx);
        if (!boneName) return;
        let parentBone = VRMHumanBoneParentMap[boneName] ?? null;
        while (parentBone && !worldMats.has(parentBone)) parentBone = VRMHumanBoneParentMap[parentBone] ?? null;
        parentBone ??= 'hipsParent';
        if (path === 'translation') {
          const hipsParentMat = worldMats.get('hipsParent') ?? MAT4_ID;
          const vals = chunk(orig.values, 3).flatMap(v => _v3.fromArray(v).applyMatrix4(hipsParentMat).toArray());
          const tr = orig.clone();
          tr.values = new Float32Array(vals);
          res.humanoidTracks.translation.set(boneName, tr);
        } else if (path === 'rotation') {
          const worldMat = worldMats.get(boneName) ?? MAT4_ID;
          const parentMat = worldMats.get(parentBone) ?? MAT4_ID;
          _qA.setFromRotationMatrix(worldMat).normalize().invert();
          _qB.setFromRotationMatrix(parentMat).normalize();
          const vals = chunk(orig.values, 4).flatMap(q => _qC.fromArray(q).premultiply(_qB).multiply(_qA).toArray());
          const tr = orig.clone();
          tr.values = new Float32Array(vals);
          res.humanoidTracks.rotation.set(boneName, tr);
        }
      });
      return res;
    });
  }
}

/** Retarget a Mixamo FBX animation onto any VRM 0.x or 1.0 humanoid. */
export async function loadMixamoClipForVrm(url, vrm) {
  const loader = new FBXLoader();
  const asset = await loader.loadAsync(url);
  const clip = THREE.AnimationClip.findByName(asset.animations, 'mixamo.com') ?? asset.animations[0];
  if (!clip) return null;
  const isVrm0 = String(vrm.meta?.metaVersion ?? '') === '0';
  const tracks = [];
  const restRotationInverse = new THREE.Quaternion();
  const parentRestWorldRotation = new THREE.Quaternion();
  const q = new THREE.Quaternion();
  const vec = new THREE.Vector3();

  const motionHips = asset.getObjectByName('mixamorigHips');
  const motionHipsH = motionHips ? motionHips.position.y : 1;
  const vrmHipsY = vrm.humanoid.getNormalizedBoneNode('hips')?.getWorldPosition(vec).y ?? 1;
  const rootY = vrm.scene.getWorldPosition(new THREE.Vector3()).y;
  const hipsScale = Math.abs((vrmHipsY - rootY) / (motionHipsH || 1));

  for (const track of clip.tracks) {
    const [mixamoRigName, prop] = track.name.split('.');
    const vrmBoneName = MIXAMO_VRM_RIG_MAP[mixamoRigName];
    const vrmNodeName = vrmBoneName ? vrm.humanoid.getNormalizedBoneNode(vrmBoneName)?.name : null;
    const mixamoNode = asset.getObjectByName(mixamoRigName);
    if (!vrmNodeName || !mixamoNode) continue;

    mixamoNode.getWorldQuaternion(restRotationInverse).invert();
    if (mixamoNode.parent) mixamoNode.parent.getWorldQuaternion(parentRestWorldRotation);
    else parentRestWorldRotation.identity();

    if (track instanceof THREE.QuaternionKeyframeTrack) {
      const vals = Float32Array.from(track.values);
      for (let i = 0; i < vals.length; i += 4) {
        q.fromArray(vals, i).premultiply(parentRestWorldRotation).multiply(restRotationInverse);
        vals[i] = isVrm0 ? -q.x : q.x;
        vals[i + 1] = q.y;
        vals[i + 2] = isVrm0 ? -q.z : q.z;
        vals[i + 3] = q.w;
      }
      tracks.push(new THREE.QuaternionKeyframeTrack(`${vrmNodeName}.${prop}`, track.times, vals));
    } else if (track instanceof THREE.VectorKeyframeTrack && vrmBoneName === 'hips') {
      const vals = track.values.map((v, i) => (isVrm0 && i % 3 !== 1 ? -v : v) * hipsScale);
      tracks.push(new THREE.VectorKeyframeTrack(`${vrmNodeName}.${prop}`, track.times, vals));
    }
  }
  return new THREE.AnimationClip('Mixamo_Clip', clip.duration, tracks);
}

/** Load a .vrma or Mixamo .fbx animation clip and retarget it onto the given VRM model. */
export async function loadRetargetedClip(url, vrm) {
  if (!vrm?.humanoid) return null;
  if (/\.fbx(\?|$)/i.test(url)) return loadMixamoClipForVrm(url, vrm);
  const loader = new GLTFLoader();
  loader.register(p => new VRMAPlugin(p));
  const gltf = await loader.loadAsync(url);
  const anim = gltf.userData.vrmAnimations?.[0];
  return anim ? anim.toAnimationClip(vrm) : null;
}
