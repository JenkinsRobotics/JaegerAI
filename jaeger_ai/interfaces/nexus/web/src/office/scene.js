/** One disposable, capped renderer per visible scene. No models or inference. */
import * as THREE from 'three';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { layoutFor } from './layouts.js';
import { ActorMotion } from './behavior.ts';
import { buildRoom } from './room.js';
import { materials, palette } from './primitives.js';
import { buildRobot } from './robot.js';
import { loadRoom, disposeObject, disposeMaterials } from './assets.js';
import { roomShading } from './shading.js';
export async function prepareRooms(desks) {
  return Promise.all(desks.map((d) => loadRoom(d.botId).catch(() => null)));
}
export function disposeRooms(rooms) {
  rooms.forEach((room) => {
    if (room) disposeObject(room.group);
  });
}

export class OfficeScene {
  constructor(
    element,
    desks,
    {
      compact = false,
      roomAssets = /** @type {Awaited<ReturnType<typeof prepareRooms>>} */ ([]),
      mode = 'auto',
      onSelect = (_id) => {},
      onError = () => {},
    } = {},
  ) {
    this.element = element;
    this.desks = desks;
    this.compact = compact;
    this.onSelect = onSelect;
    this.mode = mode;
    this.visible = true;
    this.disposed = false;
    this.frame = 0;
    this.last = 0;
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0xc8ccc8);
    this.layout = layoutFor(desks[0]?.botId);
    this.camera = compact
      ? new THREE.PerspectiveCamera(this.layout.fov, 1, 0.1, 100)
      : new THREE.OrthographicCamera(-4, 4, 3, -3, 0.1, 120);
    this.renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: false,
      powerPreference: 'low-power',
    });
    this.renderer.setPixelRatio(Math.min(devicePixelRatio || 1, compact ? 1.5 : 1.25));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1;
    const pmrem = new THREE.PMREMGenerator(this.renderer),
      environment = new RoomEnvironment();
    this.environment = pmrem.fromScene(environment, 0.04);
    this.scene.environment = this.environment.texture;
    this.scene.environmentIntensity = 0.35;
    environment.dispose();
    pmrem.dispose();
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFShadowMap;
    this.renderer.domElement.setAttribute('aria-hidden', 'true');
    element.appendChild(this.renderer.domElement);
    this.scene.add(new THREE.HemisphereLight(0xe8f6ff, 0x756b5b, 0.45));
    const light = new THREE.DirectionalLight(0xffecd3, 3.5);
    light.position.set(3, 12, 8);
    light.castShadow = true;
    light.shadow.mapSize.set(compact ? 1024 : 1024, compact ? 1024 : 1024);
    const extent = compact ? 5 : 15;
    Object.assign(light.shadow.camera, {
      left: -extent,
      right: extent,
      top: extent,
      bottom: -extent,
      near: 0.1,
      far: 50,
    });
    light.shadow.bias = -0.0005;
    this.scene.add(light);
    const fill = new THREE.DirectionalLight(0xc0dded, 0.6);
    fill.position.set(-6, 3, -4);
    this.scene.add(fill);
    const mat = materials();
    this.actors = new Map();
    this.ownedMaterials = new Set();
    const cols = compact ? 1 : Math.min(3, Math.ceil(Math.sqrt(desks.length)));
    const rows = Math.ceil(desks.length / cols);
    this.width = cols * 6.6;
    this.depth = rows * 5.6;
    desks.forEach((desk, i) => {
      const room = roomAssets[i] || buildRoom(palette(desk.botId), mat, desk.botId),
        robot = buildRobot(palette(desk.botId), mat);
      room.group.position.set(((i % cols) - (cols - 1) / 2) * 6.6, 0, (Math.floor(i / cols) - (rows - 1) / 2) * 5.6);
      room.group.add(robot.group);
      this.scene.add(room.group);
      room.group.traverse((obj) => {
        obj.userData.deskId = desk.id;
        if (obj.isMesh) {
          obj.castShadow = !obj.material.transparent;
          obj.receiveShadow = true;
        }
      });
      const actor = { room, robot, motion: new ActorMotion(layoutFor(desk.botId)) };
      this.actors.set(desk.id, actor);
      room.group.traverse((obj) => {
        if (obj.material) this.ownedMaterials.add(obj.material);
      });
    });
    this.shading = compact ? roomShading(this.renderer, this.scene, this.camera) : null;
    this.reduced = matchMedia('(prefers-reduced-motion: reduce)');
    this.resize = () => {
      const { width, height } = element.getBoundingClientRect();
      if (!width || !height) return;
      this.renderer.setSize(width, height, false);
      this.shading?.resize(width, height);
      const aspect = width / height;
      if (this.compact) {
        this.camera.aspect = aspect;
        this.camera.position.set(...this.layout.camera);
        this.camera.lookAt(...this.layout.target);
        this.camera.updateProjectionMatrix();
        this.draw(true);
        return;
      }
      this.camera.position.set(12, 11, 16);
      this.camera.lookAt(0, 0.65, 0);
      this.camera.updateMatrixWorld(true);
      const bounds = new THREE.Box3().setFromObject(this.scene),
        points = [];
      for (const x of [bounds.min.x, bounds.max.x])
        for (const y of [bounds.min.y, bounds.max.y])
          for (const z of [bounds.min.z, bounds.max.z])
            points.push(new THREE.Vector3(x, y, z).applyMatrix4(this.camera.matrixWorldInverse));
      const minX = Math.min(...points.map((p) => p.x)),
        maxX = Math.max(...points.map((p) => p.x)),
        minY = Math.min(...points.map((p) => p.y)),
        maxY = Math.max(...points.map((p) => p.y));
      const vertical = Math.max((maxY - minY) * 1.06 + (this.compact ? 0 : 0.8), ((maxX - minX) * 1.06) / aspect);
      const cx = (minX + maxX) / 2,
        cy = (minY + maxY) / 2 - (this.compact ? 0 : 0.35);
      this.camera.left = cx - (vertical * aspect) / 2;
      this.camera.right = cx + (vertical * aspect) / 2;
      this.camera.top = cy + vertical / 2;
      this.camera.bottom = cy - vertical / 2;
      this.camera.updateProjectionMatrix();
      this.draw(true);
    };
    this.resizeObserver = new ResizeObserver(this.resize);
    this.resizeObserver.observe(element);
    this.intersection = new IntersectionObserver((entries) => {
      this.visible = entries[0]?.isIntersecting ?? false;
      this.start();
    });
    this.intersection.observe(element);
    this.onVisibility = () => this.start();
    document.addEventListener('visibilitychange', this.onVisibility);
    this.onMotion = () => {
      this.draw(true);
      this.start();
    };
    this.reduced.addEventListener('change', this.onMotion);
    this.onContextLost = (event) => {
      event.preventDefault();
      onError();
    };
    this.renderer.domElement.addEventListener('webglcontextlost', this.onContextLost);
    this.pointer = new THREE.Vector2();
    this.raycaster = new THREE.Raycaster();
    this.onClick = (event) => {
      const rect = element.getBoundingClientRect();
      this.pointer.set(
        ((event.clientX - rect.left) / rect.width) * 2 - 1,
        (-(event.clientY - rect.top) / rect.height) * 2 + 1,
      );
      this.raycaster.setFromCamera(this.pointer, this.camera);
      const hit = this.raycaster.intersectObjects(this.scene.children, true).find((hit) => hit.object.userData.deskId);
      if (hit) this.onSelect(hit.object.userData.deskId);
    };
    this.renderer.domElement.addEventListener('click', this.onClick);
    this.resize();
    this.start();
  }
  limited() {
    return this.mode === 'off' || this.mode === 'reduced' || (this.mode === 'auto' && this.reduced.matches);
  }
  update(desks, mode) {
    this.desks = desks;
    this.mode = mode;
    this.draw(true);
    this.start();
  }
  draw(force = false, stamp = performance.now()) {
    if (this.disposed) return;
    const reduced = this.limited(),
      elapsed = stamp / 1000,
      dt = this.last ? Math.min((stamp - this.last) / 1000, 0.1) : 0.033;
    if (!force && stamp - this.last < 1000 / (this.compact ? 12 : 24)) return;
    this.last = stamp;
    this.desks.forEach((desk, i) => {
      const actor = this.actors.get(desk.id);
      if (!actor) return;
      const pose = actor.motion.update(desk.sceneAction, elapsed, dt, reduced);
      actor.robot.update(pose, elapsed + i * 1.33, reduced);
      if (actor.room.screen)
        actor.room.screen.material.emissiveIntensity = ['sleeping', 'offline', 'stopped'].includes(desk.sceneAction)
          ? 0.04
          : 0.25;
    });
    if (this.shading) this.shading.draw();
    else this.renderer.render(this.scene, this.camera);
    this.element.dataset.ready = 'true';
  }
  needsAnimation() {
    return [...this.actors.values()].some(
      (a) =>
        a.motion.pose.walking ||
        a.motion.inTransit ||
        ['typing', 'researching', 'thinking', 'waiting', 'sleeping'].includes(a.motion.action),
    );
  }
  start() {
    cancelAnimationFrame(this.frame);
    this.frame = 0;
    if (this.disposed || !this.visible || document.hidden) return;
    this.draw(true);
    if (this.limited() || !this.needsAnimation()) return;
    const tick = (stamp) => {
      if (this.disposed || !this.visible || document.hidden) return;
      this.draw(false, stamp);
      if (this.needsAnimation()) this.frame = requestAnimationFrame(tick);
    };
    this.frame = requestAnimationFrame(tick);
  }
  dispose() {
    this.disposed = true;
    delete this.element.dataset.ready;
    cancelAnimationFrame(this.frame);
    this.resizeObserver.disconnect();
    this.intersection.disconnect();
    document.removeEventListener('visibilitychange', this.onVisibility);
    this.reduced.removeEventListener('change', this.onMotion);
    this.renderer.domElement.removeEventListener('click', this.onClick);
    this.renderer.domElement.removeEventListener('webglcontextlost', this.onContextLost);
    const geometries = new Set(),
      mats = new Set(this.ownedMaterials);
    this.scene.traverse((obj) => {
      if (obj.geometry) geometries.add(obj.geometry);
      if (obj.material) mats.add(obj.material);
    });
    geometries.forEach((g) => g.dispose());
    disposeMaterials(mats);
    this.environment.dispose();
    this.shading?.dispose();
    this.renderer.dispose();
    this.renderer.forceContextLoss();
    this.renderer.domElement.remove();
    this.actors.clear();
  }
}
