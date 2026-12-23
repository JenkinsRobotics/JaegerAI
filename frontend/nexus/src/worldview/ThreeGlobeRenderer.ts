// Lazy-loaded offline Three.js implementation of `GlobeRenderer` (Option A initial slice).
// Zero external tile/imagery downloads, idle & hidden-tab render pause, prefers-reduced-motion
// camera snap, and deterministic GPU resource disposal on unmount.

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type ThreeAny = any;
import type { WorldviewCameraRef, WorldviewEvent } from '../gateway/worldview.ts';
import { cartesianToLatLon, latLonToCartesian, type GlobeRenderer, type GlobeRendererCallbacks } from './renderer.ts';

// Compact offline continental outlines ([lat, lon] polylines) — zero external map tile requests.
const CONTINENT_POLYLINES: [number, number][][] = [
  // North America
  [[60, -162], [69, -140], [60, -110], [50, -60], [42, -70], [26, -80], [20, -96], [14, -88], [22, -106], [33, -117], [48, -124], [60, -148], [60, -162]],
  // South America
  [[10, -75], [5, -52], [-8, -35], [-23, -43], [-38, -58], [-54, -68], [-42, -74], [-18, -71], [-4, -81], [10, -75]],
  // Europe
  [[36, -9], [43, -9], [49, -4], [54, 8], [60, 5], [70, 26], [60, 30], [46, 30], [38, 24], [41, 12], [36, -5], [36, -9]],
  // Africa
  [[35, -6], [32, 12], [31, 32], [12, 44], [-2, 41], [-26, 33], [-34, 20], [-18, 12], [4, 9], [6, -10], [15, -17], [35, -6]],
  // Asia
  [[42, 28], [55, 40], [68, 70], [72, 130], [62, 165], [45, 142], [35, 140], [22, 114], [10, 106], [8, 77], [24, 67], [26, 50], [36, 36], [42, 28]],
  // Australia
  [[-12, 131], [-18, 146], [-28, 153], [-38, 145], [-34, 115], [-22, 114], [-12, 131]],
  // Japan arc
  [[44, 145], [39, 141], [35, 140], [32, 131]],
  // Iceland
  [[66, -24], [66, -14], [63.5, -15], [63.5, -23], [66, -24]],
];

const GLOBE_RADIUS = 1.0;
const MIN_CAM_DIST = 1.55;
const MAX_CAM_DIST = 4.2;

function markerColorForEvent(ev: WorldviewEvent, selected: boolean): number {
  if (selected) return 0x38bdf8; // vivid focus cyan
  if (ev.freshness_status === 'stale') return 0xd97706; // amber stale indicator
  if (ev.verification_status === 'unverified' || !ev.source.available) return 0xf43f5e; // unverified / missing source rose
  if (ev.freshness_status === 'unknown') return 0x94a3b8; // unknown timestamp slate
  return 0x22d3ee; // fixture seismic teal
}

export class ThreeGlobeRenderer implements GlobeRenderer {
  readonly engineId = 'threejs';

  private THREE: ThreeAny = null;
  private container: HTMLElement | null = null;
  private callbacks: GlobeRendererCallbacks | null = null;
  private renderer: ThreeAny = null;
  private scene: ThreeAny = null;
  private camera: ThreeAny = null;
  private markerGroup: ThreeAny = null;
  private selectionRing: ThreeAny = null;

  private events: WorldviewEvent[] = [];
  private visibleLayers: Record<string, boolean> = {};
  private selectedEventId: string | null = null;
  private reducedMotion = false;

  private camDir: ThreeAny = null;
  private targetDir: ThreeAny = null;
  private camDistance = 2.65;
  private targetDistance = 2.65;

  private rafId: number | null = null;
  private dirty = false;
  private dragging = false;
  private movedDuringDrag = false;
  private lastPointer = { x: 0, y: 0 };
  private disposed = false;

  private markerMeshes: Map<string, ThreeAny> = new Map();
  private cleanupListeners: (() => void)[] = [];

  async mount(container: HTMLElement, callbacks: GlobeRendererCallbacks): Promise<void> {
    this.container = container;
    this.callbacks = callbacks;
    this.disposed = false;

    const THREE = await import('three');
    if (this.disposed) return;
    this.THREE = THREE;

    const width = Math.max(container.clientWidth || 320, 200);
    const height = Math.max(container.clientHeight || 260, 180);

    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'low-power' });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(width, height, false);
    renderer.domElement.className = 'wv-canvas';
    renderer.domElement.setAttribute('aria-label', 'Interactive 3D Worldview globe');
    renderer.domElement.dataset.renderer = 'threejs';
    container.innerHTML = '';
    container.appendChild(renderer.domElement);
    this.renderer = renderer;

    const scene = new THREE.Scene();
    this.scene = scene;

    const camera = new THREE.PerspectiveCamera(42, width / height, 0.1, 20);
    const [ix, iy, iz] = latLonToCartesian(22, 160, 1);
    this.camDir = new THREE.Vector3(ix, iy, iz).normalize();
    this.targetDir = this.camDir.clone();
    camera.position.copy(this.camDir).multiplyScalar(this.camDistance);
    camera.lookAt(0, 0, 0);
    this.camera = camera;

    scene.add(new THREE.AmbientLight(0xdbeafe, 0.85));
    const keyLight = new THREE.DirectionalLight(0xffffff, 0.9);
    keyLight.position.set(4, 3, 5);
    scene.add(keyLight);

    // Base Earth sphere (offline shaded procedural surface)
    const globeGeo = new THREE.SphereGeometry(GLOBE_RADIUS, 48, 36);
    const globeMat = new THREE.MeshPhongMaterial({
      color: 0x0f172a,
      emissive: 0x081020,
      specular: 0x1e3a5f,
      shininess: 18,
    });
    scene.add(new THREE.Mesh(globeGeo, globeMat));

    // Subtle atmosphere halo
    const haloGeo = new THREE.SphereGeometry(GLOBE_RADIUS * 1.03, 36, 24);
    const haloMat = new THREE.MeshBasicMaterial({
      color: 0x38bdf8,
      transparent: true,
      opacity: 0.08,
      side: THREE.BackSide,
    });
    scene.add(new THREE.Mesh(haloGeo, haloMat));

    this.buildGraticule(THREE, scene);
    this.buildContinentOutlines(THREE, scene);

    this.markerGroup = new THREE.Group();
    scene.add(this.markerGroup);

    const ringGeo = new THREE.RingGeometry(0.036, 0.052, 24);
    const ringMat = new THREE.MeshBasicMaterial({ color: 0x38bdf8, side: THREE.DoubleSide, transparent: true, opacity: 0.92 });
    const ring = new THREE.Mesh(ringGeo, ringMat);
    ring.visible = false;
    scene.add(ring);
    this.selectionRing = ring;

    this.bindInputListeners(renderer.domElement);
    this.rebuildMarkers();
    this.requestRender();
  }

  private buildGraticule(THREE: ThreeAny, scene: ThreeAny): void {
    const graticuleMat = new THREE.LineBasicMaterial({ color: 0x334155, transparent: true, opacity: 0.42 });
    const equatorMat = new THREE.LineBasicMaterial({ color: 0x475569, transparent: true, opacity: 0.65 });
    const r = GLOBE_RADIUS * 1.002;

    for (let lat = -60; lat <= 60; lat += 30) {
      const pts: ThreeAny[] = [];
      for (let lon = -180; lon <= 180; lon += 6) {
        const [x, y, z] = latLonToCartesian(lat, lon, r);
        pts.push(new THREE.Vector3(x, y, z));
      }
      const geo = new THREE.BufferGeometry().setFromPoints(pts);
      scene.add(new THREE.Line(geo, lat === 0 ? equatorMat : graticuleMat));
    }

    for (let lon = -180; lon < 180; lon += 30) {
      const pts: ThreeAny[] = [];
      for (let lat = -84; lat <= 84; lat += 6) {
        const [x, y, z] = latLonToCartesian(lat, lon, r);
        pts.push(new THREE.Vector3(x, y, z));
      }
      const geo = new THREE.BufferGeometry().setFromPoints(pts);
      scene.add(new THREE.Line(geo, graticuleMat));
    }
  }

  private buildContinentOutlines(THREE: ThreeAny, scene: ThreeAny): void {
    const landMat = new THREE.LineBasicMaterial({ color: 0x64748b, transparent: true, opacity: 0.85 });
    const r = GLOBE_RADIUS * 1.005;
    for (const poly of CONTINENT_POLYLINES) {
      const pts = poly.map(([lat, lon]) => {
        const [x, y, z] = latLonToCartesian(lat, lon, r);
        return new THREE.Vector3(x, y, z);
      });
      const geo = new THREE.BufferGeometry().setFromPoints(pts);
      scene.add(new THREE.Line(geo, landMat));
    }
  }

  private bindInputListeners(canvas: HTMLCanvasElement): void {
    const onPointerDown = (e: PointerEvent) => {
      this.dragging = true;
      this.movedDuringDrag = false;
      this.lastPointer = { x: e.clientX, y: e.clientY };
      canvas.setPointerCapture?.(e.pointerId);
    };
    const onPointerMove = (e: PointerEvent) => {
      if (!this.dragging || !this.THREE || !this.camDir || !this.targetDir) return;
      const dx = e.clientX - this.lastPointer.x;
      const dy = e.clientY - this.lastPointer.y;
      if (Math.abs(dx) > 2 || Math.abs(dy) > 2) this.movedDuringDrag = true;
      this.lastPointer = { x: e.clientX, y: e.clientY };
      const yaw = -dx * 0.0065;
      const pitch = -dy * 0.0065;
      const qYaw = new this.THREE.Quaternion().setFromAxisAngle(new this.THREE.Vector3(0, 1, 0), yaw);
      this.camDir.applyQuaternion(qYaw);
      const right = new this.THREE.Vector3().crossVectors(new this.THREE.Vector3(0, 1, 0), this.camDir).normalize();
      if (right.lengthSq() > 0.0001) {
        const nextDir = this.camDir.clone().applyQuaternion(new this.THREE.Quaternion().setFromAxisAngle(right, pitch));
        if (Math.abs(nextDir.y) < 0.96) this.camDir.copy(nextDir);
      }
      this.camDir.normalize();
      this.targetDir.copy(this.camDir);
      this.requestRender();
    };
    const onPointerUp = (e: PointerEvent) => {
      const wasClick = this.dragging && !this.movedDuringDrag;
      this.dragging = false;
      canvas.releasePointerCapture?.(e.pointerId);
      if (wasClick) this.pickMarkerAt(e.clientX, e.clientY);
    };
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      this.targetDistance = Math.max(MIN_CAM_DIST, Math.min(MAX_CAM_DIST, this.targetDistance + e.deltaY * 0.0018));
      this.requestRender();
    };
    const onVisibility = () => {
      if (document.hidden && this.rafId !== null) {
        cancelAnimationFrame(this.rafId);
        this.rafId = null;
      } else if (!document.hidden && this.dirty) {
        this.requestRender();
      }
    };

    canvas.addEventListener('pointerdown', onPointerDown);
    canvas.addEventListener('pointermove', onPointerMove);
    canvas.addEventListener('pointerup', onPointerUp);
    canvas.addEventListener('wheel', onWheel, { passive: false });
    document.addEventListener('visibilitychange', onVisibility);

    this.cleanupListeners.push(() => {
      canvas.removeEventListener('pointerdown', onPointerDown);
      canvas.removeEventListener('pointermove', onPointerMove);
      canvas.removeEventListener('pointerup', onPointerUp);
      canvas.removeEventListener('wheel', onWheel);
      document.removeEventListener('visibilitychange', onVisibility);
    });
  }

  private pickMarkerAt(clientX: number, clientY: number): void {
    if (!this.THREE || !this.renderer || !this.camera || !this.markerGroup) return;
    const rect = this.renderer.domElement.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const ndc = new this.THREE.Vector2(
      ((clientX - rect.left) / rect.width) * 2 - 1,
      -((clientY - rect.top) / rect.height) * 2 + 1,
    );
    const raycaster = new this.THREE.Raycaster();
    raycaster.setFromCamera(ndc, this.camera);
    const hits = raycaster.intersectObjects(this.markerGroup.children, false);
    if (hits.length > 0) {
      const eventId = hits[0].object.userData?.eventId;
      if (typeof eventId === 'string' && eventId) {
        this.callbacks?.onSelectEvent(eventId);
      }
    }
  }

  private rebuildMarkers(): void {
    if (!this.THREE || !this.markerGroup) return;
    const THREE = this.THREE;
    for (const child of [...this.markerGroup.children]) {
      const mesh = child as ThreeAny;
      mesh.geometry?.dispose();
      if (Array.isArray(mesh.material)) mesh.material.forEach((m: ThreeAny) => m.dispose());
      else mesh.material?.dispose();
      this.markerGroup.remove(mesh);
    }
    this.markerMeshes.clear();

    for (const ev of this.events) {
      if (this.visibleLayers[ev.layer_id] === false) continue;
      const selected = ev.event_id === this.selectedEventId;
      const mag = typeof ev.metadata?.magnitude === 'number' ? ev.metadata.magnitude : 4.8;
      const radius = Math.max(0.018, Math.min(0.04, 0.015 + (mag - 3.5) * 0.006)) * (selected ? 1.25 : 1);
      const geo = new THREE.SphereGeometry(radius, 14, 14);
      const mat = new THREE.MeshBasicMaterial({ color: markerColorForEvent(ev, selected) });
      const mesh = new THREE.Mesh(geo, mat);
      const [x, y, z] = latLonToCartesian(ev.latitude, ev.longitude, GLOBE_RADIUS * 1.022);
      mesh.position.set(x, y, z);
      mesh.userData = { eventId: ev.event_id, layerId: ev.layer_id };
      this.markerGroup.add(mesh);
      this.markerMeshes.set(ev.event_id, mesh);
    }
    this.updateSelectionRing();
    this.requestRender();
  }

  private updateSelectionRing(): void {
    if (!this.selectionRing || !this.THREE) return;
    const mesh = this.selectedEventId ? this.markerMeshes.get(this.selectedEventId) : undefined;
    if (!mesh) {
      this.selectionRing.visible = false;
      return;
    }
    const pos = mesh.position.clone().normalize().multiplyScalar(GLOBE_RADIUS * 1.03);
    this.selectionRing.position.copy(pos);
    this.selectionRing.lookAt(pos.clone().multiplyScalar(2));
    this.selectionRing.visible = true;
  }

  setEvents(events: WorldviewEvent[], visibleLayers: Record<string, boolean>): void {
    this.events = events;
    this.visibleLayers = { ...visibleLayers };
    this.rebuildMarkers();
  }

  setSelected(eventId: string | null): void {
    this.selectedEventId = eventId;
    this.rebuildMarkers();
  }

  setLayerVisibility(layerId: string, visible: boolean): void {
    this.visibleLayers = { ...this.visibleLayers, [layerId]: visible };
    this.rebuildMarkers();
  }

  setReducedMotion(reduced: boolean): void {
    this.reducedMotion = Boolean(reduced);
  }

  focusEvent(eventId: string, opts?: { instant?: boolean }): WorldviewCameraRef | null {
    const ev = this.events.find((item) => item.event_id === eventId);
    if (!ev) return null;
    this.selectedEventId = eventId;
    this.rebuildMarkers();
    if (this.THREE && this.camDir && this.targetDir) {
      const [x, y, z] = latLonToCartesian(ev.latitude, ev.longitude, 1);
      this.targetDir.set(x, y, z).normalize();
      this.targetDistance = 2.15;
      if (this.reducedMotion || opts?.instant) {
        this.camDir.copy(this.targetDir);
        this.camDistance = this.targetDistance;
      }
      this.requestRender();
    }
    return {
      latitude: ev.latitude,
      longitude: ev.longitude,
      altitude_m: 2_150_000,
      heading_deg: 0,
      pitch_deg: -45,
    };
  }

  resize(width: number, height: number): void {
    if (!this.renderer || !this.camera || width <= 0 || height <= 0) return;
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(width, height, false);
    this.requestRender();
  }

  private requestRender(): void {
    if (this.disposed || !this.renderer || !this.scene || !this.camera) return;
    this.dirty = true;
    if (document.hidden || this.rafId !== null) return;
    this.rafId = requestAnimationFrame(this.tick);
  }

  private tick = (): void => {
    this.rafId = null;
    if (this.disposed || document.hidden || !this.renderer || !this.scene || !this.camera || !this.camDir || !this.targetDir) return;

    let animating = false;
    const angleDiff = this.camDir.angleTo(this.targetDir);
    if (angleDiff > 0.0025) {
      if (this.reducedMotion) {
        this.camDir.copy(this.targetDir);
      } else {
        this.camDir.lerp(this.targetDir, 0.16).normalize();
        animating = true;
      }
    } else {
      this.camDir.copy(this.targetDir);
    }

    const distDiff = Math.abs(this.camDistance - this.targetDistance);
    if (distDiff > 0.005) {
      if (this.reducedMotion) {
        this.camDistance = this.targetDistance;
      } else {
        this.camDistance += (this.targetDistance - this.camDistance) * 0.16;
        animating = true;
      }
    } else {
      this.camDistance = this.targetDistance;
    }

    this.camera.position.copy(this.camDir).multiplyScalar(this.camDistance);
    this.camera.lookAt(0, 0, 0);
    this.renderer.render(this.scene, this.camera);

    const geoPos = cartesianToLatLon(this.camDir.x, this.camDir.y, this.camDir.z);
    if (this.renderer.domElement) {
      this.renderer.domElement.dataset.focusLat = String(geoPos.latitude);
      this.renderer.domElement.dataset.focusLon = String(geoPos.longitude);
      this.renderer.domElement.dataset.selectedEvent = this.selectedEventId ?? '';
    }

    this.dirty = animating;
    if (animating) {
      this.rafId = requestAnimationFrame(this.tick);
    }
  };

  dispose(): void {
    this.disposed = true;
    if (this.rafId !== null) {
      cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    for (const off of this.cleanupListeners) off();
    this.cleanupListeners = [];

    if (this.scene) {
      this.scene.traverse((obj: ThreeAny) => {
        obj?.geometry?.dispose?.();
        if (Array.isArray(obj?.material)) obj.material.forEach((m: ThreeAny) => m?.dispose?.());
        else obj?.material?.dispose?.();
      });
    }
    this.markerMeshes.clear();
    if (this.renderer) {
      this.renderer.dispose();
      this.renderer.forceContextLoss?.();
      this.renderer.domElement?.remove();
    }
    this.renderer = null;
    this.scene = null;
    this.camera = null;
    this.markerGroup = null;
    this.selectionRing = null;
    this.container = null;
    this.callbacks = null;
  }
}
