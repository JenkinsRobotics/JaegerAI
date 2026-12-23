// Swappable GlobeRenderer interface for the Worldview extension.
// Initial vertical slice uses ThreeGlobeRenderer (offline Three.js, React 18 compatible).
// Future CesiumJS implementation can implement this exact interface without changing
// Gateway contracts, agent tools, or Nexus Workbench panes.

import type { WorldviewCameraRef, WorldviewEvent } from '../gateway/worldview.ts';

export type GlobeRendererCallbacks = {
  onSelectEvent: (eventId: string) => void;
  onCameraChange?: (camera: WorldviewCameraRef) => void;
  onRenderError?: (reason: string) => void;
};

export interface GlobeRenderer {
  readonly engineId: string;
  mount(container: HTMLElement, callbacks: GlobeRendererCallbacks): Promise<void>;
  setEvents(events: WorldviewEvent[], visibleLayers: Record<string, boolean>): void;
  setSelected(eventId: string | null): void;
  focusEvent(eventId: string, opts?: { instant?: boolean }): WorldviewCameraRef | null;
  setLayerVisibility(layerId: string, visible: boolean): void;
  setReducedMotion(reduced: boolean): void;
  resize(width: number, height: number): void;
  dispose(): void;
}

/** Convert geographic (lat, lon) in degrees to a 3D unit/radius Cartesian vector (Y-up globe). */
export function latLonToCartesian(latDeg: number, lonDeg: number, radius = 1): [number, number, number] {
  const phi = ((90 - latDeg) * Math.PI) / 180;
  const theta = ((lonDeg + 180) * Math.PI) / 180;
  const x = -radius * Math.sin(phi) * Math.cos(theta);
  const y = radius * Math.cos(phi);
  const z = radius * Math.sin(phi) * Math.sin(theta);
  return [x, y, z];
}

/** Convert a 3D globe point back to approximate geographic (lat, lon) degrees. */
export function cartesianToLatLon(x: number, y: number, z: number): { latitude: number; longitude: number } {
  const r = Math.hypot(x, y, z) || 1;
  const lat = Math.asin(Math.max(-1, Math.min(1, y / r))) * (180 / Math.PI);
  const theta = Math.atan2(z, -x);
  let lon = (theta * 180) / Math.PI - 180;
  while (lon < -180) lon += 360;
  while (lon > 180) lon -= 360;
  return { latitude: Math.round(lat * 1000) / 1000, longitude: Math.round(lon * 1000) / 1000 };
}

/** Non-throwing runtime WebGL capability probe for graceful fallback to accessible list mode. */
export function detectWebGLSupport(): boolean {
  if (typeof document === 'undefined') return false;
  try {
    const canvas = document.createElement('canvas');
    const gl = canvas.getContext('webgl2') || canvas.getContext('webgl');
    return Boolean(gl);
  } catch {
    return false;
  }
}
