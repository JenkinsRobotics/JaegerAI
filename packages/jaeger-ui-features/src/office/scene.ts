import * as THREE from "three";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import type { ActorMotion, MotionRules } from "./behavior";
import type { FloorPlan, Handoff } from "./floor";
import { advanceOfficeActor, getOfficeActor } from "./floorActors";
import { buildFloorGeometry } from "./floorGeometry";
import type { RenderStyle } from "./illustration";
import { buildObservatoryOfficer } from "./observatoryOfficer";
import { materials, palette } from "./primitives";
import { buildRobot } from "./robot";
import { hasObservatoryOfficer, type OfficeTheme } from "./theme";
import type { MotionMode, SceneDesk } from "./useSceneDesks";
import { disposeMaterials } from "./assets";

let cachedSoftwareRenderer: boolean | null = null;

function detectSoftwareRenderer(renderer: THREE.WebGLRenderer): boolean {
  if (cachedSoftwareRenderer !== null) return cachedSoftwareRenderer;
  try {
    const gl = renderer.getContext();
    const dbg = gl && gl.getExtension("WEBGL_debug_renderer_info");
    const name = gl
      ? String((dbg && gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL)) || gl.getParameter(gl.RENDERER) || "")
      : "";
    cachedSoftwareRenderer = /swiftshader|llvmpipe|softpipe|software|mesa offscreen|basic render driver/i.test(name);
  } catch {
    cachedSoftwareRenderer = false;
  }
  return cachedSoftwareRenderer;
}

export type SceneOptions = {
  compact?: boolean;
  floor: FloorPlan;
  handoff?: Handoff;
  selectedId?: string;
  mode?: MotionMode;
  style?: RenderStyle;
  theme?: OfficeTheme;
  rules?: MotionRules;
  motions?: Map<string, ActorMotion>;
  onSelect?: (id: string) => void;
  onError?: () => void;
};

export class OfficeScene {
  private element: HTMLElement;
  private desks: SceneDesk[];
  private compact: boolean;
  private onSelect: (id: string) => void;
  private mode: MotionMode;
  private style: RenderStyle;
  private rules: MotionRules;
  private floor: FloorPlan;
  private handoff?: Handoff;
  private selectedId?: string;
  private visible = true;
  private disposed = false;
  private frame = 0;
  private timer = 0;
  private last = 0;
  private lastRenderMs = 0;
  private lastLayoutKey = "";
  private scene: THREE.Scene;
  private camera: THREE.PerspectiveCamera | THREE.OrthographicCamera;
  private renderer: THREE.WebGLRenderer;
  private software: boolean;
  private environment: THREE.WebGLRenderTarget | null;
  private actors: Map<string, { robot: ReturnType<typeof buildRobot>; motion: ActorMotion }>;
  private ownedMaterials: Set<THREE.Material>;
  private geometry: ReturnType<typeof buildFloorGeometry>;
  private selection?: THREE.Mesh;
  private reduced: MediaQueryList;
  private resize: () => void;
  private resizeObserver: ResizeObserver;
  private intersection: IntersectionObserver;
  private onVisibility: () => void;
  private onMotion: () => void;
  private onContextLost: (e: Event) => void;
  private pointer: THREE.Vector2;
  private raycaster: THREE.Raycaster;
  private onClick: (e: MouseEvent) => void;

  constructor(element: HTMLElement, desks: SceneDesk[], options: SceneOptions) {
    const {
      compact = false,
      floor,
      handoff,
      selectedId,
      mode = "auto",
      style = "standard",
      theme = "studio",
      rules = {},
      motions = new Map(),
      onSelect = () => {},
      onError = () => {},
    } = options;
    this.element = element;
    this.desks = desks;
    this.compact = compact;
    this.onSelect = onSelect;
    this.mode = mode;
    this.style = style;
    this.rules = rules;
    this.floor = floor;
    this.handoff = handoff;
    this.selectedId = selectedId;

    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(theme === "observatory" ? 0x202a39 : 0xc8ccc8);
    this.camera = compact
      ? new THREE.PerspectiveCamera(36, 1, 0.1, 100)
      : new THREE.OrthographicCamera(-4, 4, 3, -3, 0.1, 120);
    this.renderer = new THREE.WebGLRenderer({
      antialias: cachedSoftwareRenderer !== true,
      alpha: false,
      powerPreference: "low-power",
    });
    this.software = detectSoftwareRenderer(this.renderer);
    this.renderer.setPixelRatio(this.software ? 0.6 : Math.min(devicePixelRatio || 1, compact ? 1.5 : 1.25));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.renderer.toneMappingExposure = 1;
    if (this.software) {
      this.environment = null;
      this.renderer.shadowMap.enabled = false;
    } else {
      const pmrem = new THREE.PMREMGenerator(this.renderer);
      const env = new RoomEnvironment();
      this.environment = pmrem.fromScene(env, 0.04);
      this.scene.environment = this.environment.texture;
      this.scene.environmentIntensity = 0.35;
      env.dispose();
      pmrem.dispose();
      this.renderer.shadowMap.enabled = true;
      this.renderer.shadowMap.type = THREE.PCFShadowMap;
    }
    this.renderer.domElement.setAttribute("aria-hidden", "true");
    element.appendChild(this.renderer.domElement);
    this.scene.add(
      new THREE.HemisphereLight(
        0xe8f6ff,
        0x756b5b,
        this.software ? (theme === "observatory" ? 0.68 : 0.85) : theme === "observatory" ? 0.34 : 0.45,
      ),
    );
    const light = new THREE.DirectionalLight(
      theme === "observatory" ? 0xffd7a4 : 0xffecd3,
      theme === "observatory" ? 2.6 : 3.5,
    );
    light.position.set(3, 12, 8);
    light.castShadow = !this.software;
    if (!this.software) {
      light.shadow.mapSize.set(1024, 1024);
      const extent = Math.max(13, floor.bounds.bottom + 3);
      Object.assign(light.shadow.camera, {
        left: -extent,
        right: extent,
        top: extent,
        bottom: -extent,
        near: 0.1,
        far: 50,
      });
      light.shadow.bias = -0.0005;
    }
    this.scene.add(light);
    const fill = new THREE.DirectionalLight(0xc0dded, this.software ? 0.95 : 0.6);
    fill.position.set(-6, 3, -4);
    this.scene.add(fill);

    const mat = materials();
    mat.lowPoly = this.software;
    this.actors = new Map();
    this.ownedMaterials = new Set();
    this.geometry = buildFloorGeometry(floor, mat, theme);
    this.scene.add(this.geometry.root);
    if (!compact) {
      this.selection = new THREE.Mesh(
        new THREE.RingGeometry(0.54, 0.6, 36),
        new THREE.MeshBasicMaterial({ color: 0x35c7d7, transparent: true, opacity: 0.84, depthWrite: false }),
      );
      this.selection.rotation.x = -Math.PI / 2;
      this.selection.visible = false;
      this.scene.add(this.selection);
    }

    desks.forEach((desk) => {
      const robot = hasObservatoryOfficer(theme, desk.botId)
        ? buildObservatoryOfficer(mat)
        : buildRobot(palette(desk.botId), mat);
      this.scene.add(robot.group);
      robot.group.traverse((obj) => {
        obj.userData.deskId = desk.id;
        const m = obj as THREE.Mesh;
        if (m.isMesh) {
          const singleMat = Array.isArray(m.material) ? m.material[0] : m.material;
          m.castShadow = !singleMat?.transparent;
          m.receiveShadow = true;
        }
      });
      const motion = getOfficeActor(motions, desk, floor);
      robot.group.position.set(motion.pose.x, 0, motion.pose.z);
      this.actors.set(desk.id, { robot, motion });
    });

    if (this.software) {
      const downgraded = new Map<THREE.Material, THREE.Material>();
      const convert = (m: THREE.Material) => {
        const std = m as THREE.MeshStandardMaterial;
        if (!std || (!std.isMeshStandardMaterial && !(m as THREE.MeshPhysicalMaterial).isMeshPhysicalMaterial)) {
          return m;
        }
        if (downgraded.has(m)) return downgraded.get(m)!;
        const next = new THREE.MeshLambertMaterial({
          color: std.color ? std.color.clone() : 0xffffff,
          map: std.map || null,
          emissive: std.emissive ? std.emissive.clone() : 0x000000,
          emissiveMap: std.emissiveMap || null,
          emissiveIntensity: std.emissiveIntensity ?? 1,
          transparent: Boolean(std.transparent),
          opacity: std.opacity ?? 1,
          depthWrite: std.depthWrite ?? true,
          side: std.side ?? THREE.FrontSide,
        });
        downgraded.set(m, next);
        this.ownedMaterials.add(next);
        return next;
      };
      this.scene.traverse((obj) => {
        const m = obj as THREE.Mesh;
        if (!m.isMesh || !m.material) return;
        m.castShadow = false;
        m.receiveShadow = false;
        m.material = Array.isArray(m.material) ? m.material.map(convert) : convert(m.material);
      });
      downgraded.forEach((_next, old) => old.dispose());
    }

    this.reduced = matchMedia("(prefers-reduced-motion: reduce)");
    this.resize = () => {
      const { width, height } = element.getBoundingClientRect();
      if (!width || !height) return;
      const ratio =
        this.style === "pixel" ? 0.3 : this.software ? 0.6 : Math.min(devicePixelRatio || 1, compact ? 1.5 : 1.25);
      const layoutKey = `${Math.round(width)}x${Math.round(height)}@${ratio}:${this.style}`;
      if (layoutKey === this.lastLayoutKey && this.element.dataset.ready === "true") return;
      this.lastLayoutKey = layoutKey;
      if (ratio !== this.renderer.getPixelRatio()) this.renderer.setPixelRatio(ratio);
      this.renderer.setSize(width, height, false);
      const aspect = width / height;
      if (this.compact && this.camera instanceof THREE.PerspectiveCamera) {
        this.camera.aspect = aspect;
        this.camera.updateProjectionMatrix();
        this.draw(true);
        return;
      }
      this.camera.position.set(12, 11, 16);
      this.camera.lookAt(0, 0.65, 0);
      this.camera.updateMatrixWorld(true);
      const bounds = new THREE.Box3().setFromObject(this.scene);
      const points: THREE.Vector3[] = [];
      for (const x of [bounds.min.x, bounds.max.x]) {
        for (const y of [bounds.min.y, bounds.max.y]) {
          for (const z of [bounds.min.z, bounds.max.z]) {
            points.push(new THREE.Vector3(x, y, z).applyMatrix4(this.camera.matrixWorldInverse));
          }
        }
      }
      const minX = Math.min(...points.map((p) => p.x));
      const maxX = Math.max(...points.map((p) => p.x));
      const minY = Math.min(...points.map((p) => p.y));
      const maxY = Math.max(...points.map((p) => p.y));
      const vertical = Math.max((maxY - minY) * 1.06 + (this.compact ? 0 : 0.8), ((maxX - minX) * 1.06) / aspect);
      const cx = (minX + maxX) / 2;
      const cy = (minY + maxY) / 2 - (this.compact ? 0 : 0.35);
      if (this.camera instanceof THREE.OrthographicCamera) {
        this.camera.left = cx - (vertical * aspect) / 2;
        this.camera.right = cx + (vertical * aspect) / 2;
        this.camera.top = cy + vertical / 2;
        this.camera.bottom = cy - vertical / 2;
        this.camera.updateProjectionMatrix();
      }
      this.draw(true);
    };

    this.resizeObserver = new ResizeObserver(this.resize);
    this.resizeObserver.observe(element);
    this.intersection = new IntersectionObserver((entries) => {
      const nextVisible = entries[0]?.isIntersecting ?? false;
      if (nextVisible === this.visible) return;
      this.visible = nextVisible;
      this.start();
    });
    this.intersection.observe(element);
    this.onVisibility = () => this.start();
    document.addEventListener("visibilitychange", this.onVisibility);
    this.onMotion = () => {
      this.draw(true);
      this.start();
    };
    this.reduced.addEventListener("change", this.onMotion);
    this.onContextLost = (event) => {
      event.preventDefault();
      onError();
    };
    this.renderer.domElement.addEventListener("webglcontextlost", this.onContextLost);
    this.pointer = new THREE.Vector2();
    this.raycaster = new THREE.Raycaster();
    this.onClick = (event) => {
      const rect = element.getBoundingClientRect();
      this.pointer.set(
        ((event.clientX - rect.left) / rect.width) * 2 - 1,
        (-(event.clientY - rect.top) / rect.height) * 2 + 1,
      );
      this.raycaster.setFromCamera(this.pointer, this.camera);
      const hit = this.raycaster.intersectObjects(this.scene.children, true).find((h) => h.object.userData.deskId);
      if (hit) this.onSelect(String(hit.object.userData.deskId));
    };
    this.renderer.domElement.addEventListener("click", this.onClick);
    this.resize();
    this.start(false);
  }

  private limited() {
    return this.mode === "off" || this.mode === "reduced" || (this.mode === "auto" && this.reduced.matches);
  }

  update(
    desks: SceneDesk[],
    mode: MotionMode,
    style: RenderStyle,
    rules: MotionRules,
    floor: FloorPlan,
    handoff: Handoff | undefined,
    selectedId: string | undefined,
  ) {
    const prevTableX = this.geometry.table?.position.x;
    const changed =
      mode !== this.mode ||
      style !== this.style ||
      selectedId !== this.selectedId ||
      handoff !== this.handoff ||
      prevTableX !== floor.table.x ||
      desks !== this.desks;
    this.desks = desks;
    this.mode = mode;
    this.rules = rules;
    this.floor = floor;
    this.handoff = handoff;
    this.selectedId = selectedId;
    if (this.geometry.table) this.geometry.table.position.x = floor.table.x;
    if (style !== this.style) {
      this.style = style;
      this.resize();
      this.start(false);
      return;
    }
    if (changed) this.start(true);
  }

  private draw(force = false, stamp = performance.now()) {
    if (this.disposed) return;
    const reduced = this.limited();
    const elapsed = stamp / 1000;
    const minInterval = this.software
      ? Math.max(400, this.lastRenderMs * 3)
      : Math.max(1000 / (this.compact ? 12 : 24), this.lastRenderMs * 1.5);
    if (!force && stamp - this.last < minInterval) return;
    this.desks.forEach((desk) => {
      const actor = this.actors.get(desk.id);
      if (!actor) return;
      const pose = advanceOfficeActor(actor.motion, desk, this.floor, this.rules, this.handoff, elapsed, reduced);
      actor.robot.update(pose, elapsed, reduced);
      const screen = this.geometry.screens.get(desk.id);
      if (screen && screen.material instanceof THREE.MeshStandardMaterial) {
        screen.material.emissiveIntensity = !pose.walking && pose.action === "typing" ? 0.6 : 0.06;
      }
    });
    if (this.selection) {
      const pose = this.selectedId ? this.actors.get(this.selectedId)?.motion.pose : undefined;
      this.selection.visible = Boolean(pose);
      if (pose) this.selection.position.set(pose.x, 0.044, pose.z);
    }
    if (this.compact) {
      const pose = this.actors.values().next().value?.motion.pose;
      if (pose) {
        this.camera.position.set(pose.x - 3.65, 3.25, pose.z - 4.1);
        this.camera.lookAt(pose.x, 0.95, pose.z);
      }
    }
    const renderStart = performance.now();
    this.renderer.render(this.scene, this.camera);
    const renderEnd = performance.now();
    this.lastRenderMs = Math.max(0, renderEnd - renderStart);
    this.last = renderEnd;
    this.element.dataset.ready = "true";
  }

  private needsAnimation() {
    return [...this.actors.values()].some(
      (a) =>
        a.motion.pose.walking ||
        a.motion.inTransit ||
        ["typing", "researching", "thinking", "waiting", "sleeping", "meeting"].includes(a.motion.pose.action),
    );
  }

  private start(forceDraw = true) {
    cancelAnimationFrame(this.frame);
    this.frame = 0;
    window.clearTimeout(this.timer);
    this.timer = 0;
    if (this.disposed || !this.visible || document.hidden) return;
    if (forceDraw || this.element.dataset.ready !== "true") this.draw(true);
    if (this.limited() || !this.needsAnimation()) return;
    const tick = (stamp: number) => {
      if (this.disposed || !this.visible || document.hidden) return;
      this.draw(false, stamp);
      scheduleNext();
    };
    const scheduleNext = () => {
      if (this.disposed || !this.visible || document.hidden || !this.needsAnimation()) return;
      if (this.software) {
        const delay = Math.max(350, Math.round(this.lastRenderMs * 2));
        this.timer = window.setTimeout(() => {
          this.timer = 0;
          if (!this.disposed && this.visible && !document.hidden) this.frame = requestAnimationFrame(tick);
        }, delay);
      } else {
        this.frame = requestAnimationFrame(tick);
      }
    };
    scheduleNext();
  }

  dispose() {
    this.disposed = true;
    delete this.element.dataset.ready;
    cancelAnimationFrame(this.frame);
    window.clearTimeout(this.timer);
    this.timer = 0;
    this.resizeObserver.disconnect();
    this.intersection.disconnect();
    document.removeEventListener("visibilitychange", this.onVisibility);
    this.reduced.removeEventListener("change", this.onMotion);
    this.renderer.domElement.removeEventListener("click", this.onClick);
    this.renderer.domElement.removeEventListener("webglcontextlost", this.onContextLost);
    const geometries = new Set<THREE.BufferGeometry>();
    const mats = new Set<THREE.Material>(this.ownedMaterials);
    this.scene.traverse((obj) => {
      const m = obj as THREE.Mesh;
      if (m.geometry) geometries.add(m.geometry);
      if (m.material) {
        if (Array.isArray(m.material)) m.material.forEach((mat) => mats.add(mat));
        else mats.add(m.material);
      }
    });
    geometries.forEach((g) => g.dispose());
    disposeMaterials(mats);
    this.environment?.dispose();
    this.renderer.dispose();
    this.renderer.forceContextLoss();
    this.renderer.domElement.remove();
    this.actors.clear();
  }
}
