// Single-source viewport size-class detector aligned 1:1 with packages/jaeger-design-tokens.
// Keeps `document.documentElement.dataset.sizeClass`, `dataset.region`, and `dataset.shortHeight` synced on resize/rotation.

import { resolveDeviceRegion } from './responsiveRegion.ts';

export type ViewportSizeClass = 'compact' | 'medium' | 'regular' | 'expanded' | 'wide';

export function resolveSizeClass(width: number): ViewportSizeClass {
  if (!Number.isFinite(width) || width <= 599) return 'compact';
  if (width <= 839) return 'medium';
  if (width <= 1199) return 'regular';
  if (width <= 1599) return 'expanded';
  return 'wide';
}

export function isShortHeightViewport(width: number, height: number): boolean {
  return Number.isFinite(width) && Number.isFinite(height) && height > 0 && height <= 499 && width <= 960;
}

export function applyViewportSizeClass(
  root: HTMLElement | null = typeof document !== 'undefined' ? document.documentElement : null,
  width: number = typeof window !== 'undefined' ? window.innerWidth : 1440,
  height: number = typeof window !== 'undefined' ? window.innerHeight : 900,
): ViewportSizeClass {
  const sc = resolveSizeClass(width);
  if (root) {
    root.dataset.sizeClass = sc;
    root.dataset.shortHeight = isShortHeightViewport(width, height) ? 'true' : 'false';
    root.dataset.region = resolveDeviceRegion(width, height);
  }
  return sc;
}

export function installViewportSizeClass(
  root: HTMLElement | null = typeof document !== 'undefined' ? document.documentElement : null,
): () => void {
  if (typeof window === 'undefined' || !root) return () => {};
  const sync = () => {
    const vv = window.visualViewport;
    const w = Math.round(vv?.width || window.innerWidth);
    const h = Math.round(vv?.height || window.innerHeight);
    applyViewportSizeClass(root, w, h);
  };
  const onIosScene = (e: Event) => {
    const detail = (e as CustomEvent<{ width?: number; height?: number }>).detail;
    if (detail && typeof detail.width === 'number' && typeof detail.height === 'number') {
      applyViewportSizeClass(root, Math.round(detail.width), Math.round(detail.height));
      return;
    }
    sync();
  };
  sync();
  window.addEventListener('resize', sync, { passive: true });
  window.addEventListener('orientationchange', sync, { passive: true });
  window.addEventListener('jaeger:ios-scene', onIosScene);
  window.visualViewport?.addEventListener('resize', sync, { passive: true });
  let ro: ResizeObserver | null = null;
  if (typeof ResizeObserver !== 'undefined') {
    ro = new ResizeObserver(sync);
    ro.observe(root);
  }
  try {
    const iosHandler = (window as unknown as {
      webkit?: { messageHandlers?: { jaegerIOS?: { postMessage?: (msg: unknown) => void } } };
    }).webkit?.messageHandlers?.jaegerIOS;
    iosHandler?.postMessage?.({ type: 'ready' });
  } catch { /* non-iOS host */ }
  return () => {
    window.removeEventListener('resize', sync);
    window.removeEventListener('orientationchange', sync);
    window.removeEventListener('jaeger:ios-scene', onIosScene);
    window.visualViewport?.removeEventListener('resize', sync);
    ro?.disconnect();
  };
}
