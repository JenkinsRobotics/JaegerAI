// Hardware Dynamic Island / iPhone Duo Camera & Status-Cluster Obstruction Sensor.
// Detects which physical screen edge ('right' | 'left' | 'top' | 'bottom' | 'none') hosts the
// camera cutout / Dynamic Island / trailing Duo clock+battery cluster by combining CSS
// `env(safe-area-inset-*)` with native iOS bridge properties (`--jaeger-native-safe-area-*`,
// `--jaeger-status-trailing`, `--jaeger-status-island-bottom`), and computes exact icon clearance.

export type ObstructionEdge = 'right' | 'left' | 'top' | 'bottom' | 'none';

export interface HardwareObstructionInput {
  width: number;
  height: number;
  safeTop: number;
  safeRight: number;
  safeBottom: number;
  safeLeft: number;
  statusTrailing: number;
  statusIslandBottom: number;
  nativeIOS?: boolean;
}

export interface HardwareObstructionSpec {
  edge: ObstructionEdge;
  /** Width of the side rail column hosting a right/left camera + status island (px). */
  sideColumnWidthPx: number;
  /** Vertical top clearance (px) so rail icons start below a right/left Dynamic Island + clock/battery ring. */
  sideClearTopPx: number;
}

const SIDE_CAMERA_THRESHOLD_PX = 38;
const TOP_ISLAND_THRESHOLD_PX = 38;
// Ordinary portrait insets reach 64px. The unfolded widget reports a much taller band.
const CORNER_WIDGET_BAND_PX = 80;
const BOTTOM_CAMERA_THRESHOLD_PX = 48; // Normal home indicator is 20–34px; >=48px means rotated camera/island.

export function resolveHardwareObstruction(input: HardwareObstructionInput): HardwareObstructionSpec {
  const w = Math.max(1, input.width || 0);
  const h = Math.max(1, input.height || 0);
  const top = Math.max(0, input.safeTop || 0);
  const right = Math.max(0, input.safeRight || 0, input.statusTrailing || 0);
  const bottom = Math.max(0, input.safeBottom || 0);
  const left = Math.max(0, input.safeLeft || 0);
  const islandBottom = Math.max(0, input.statusIslandBottom || 0);

  const isCompactCover = w < 600 && h >= 500;
  const isShortLandscape = h < 500 && w <= 960;

  // Compute safe vertical clearance below a side-mounted Duo Dynamic Island + Clock + Battery ring:
  // - On Duo External Cover (466×678 logical / 704×1024 physical):
  //     idle Dynamic Island + clock + ring reaches ~162px (24%);
  //     expanded Live Activity pill + clock + ring reaches ~246px (36.3%).
  //   Clearing ~37.5% (capped at 254px and leaving >=210px for rail buttons) guarantees zero overlap
  //   both when idle and when Live Activities expand mid-turn.
  // - On Duo Internal Unfolded (>=600px, e.g. 932×655 / 1024×720):
  //     top-corner clock + ring reaches ~112px (17%), or ~176px with Live Activity.
  //   Clearing ~26% (capped at 184px and leaving >=316px for the 9 Studio rail icons) fits all icons cleanly.
  const computeSideClearTop = (): number => {
    if (isShortLandscape) {
      return Math.max(8, top);
    }
    if (isCompactCover) {
      const target = Math.max(islandBottom > 0 ? islandBottom + 14 : 0, Math.min(254, Math.round(h * 0.375)));
      return Math.max(148, Math.min(target, Math.max(148, h - 210)));
    }
    const target = Math.max(islandBottom > 0 ? islandBottom + 12 : 0, Math.min(184, Math.round(h * 0.26)));
    return Math.max(120, Math.min(target, Math.max(120, h - 318)));
  };

  if (right >= SIDE_CAMERA_THRESHOLD_PX && right >= left) {
    return {
      edge: 'right',
      sideColumnWidthPx: Math.round(Math.max(56, right)),
      sideClearTopPx: computeSideClearTop(),
    };
  }

  if (left >= SIDE_CAMERA_THRESHOLD_PX) {
    return {
      edge: 'left',
      sideColumnWidthPx: Math.round(Math.max(56, left)),
      sideClearTopPx: computeSideClearTop(),
    };
  }

  // Unfolded portrait can report the corner widget as a full top band.
  // The shell already reserves that band, so only clear the remaining height.
  if (input.nativeIOS && w >= 600 && h >= w &&
      (top >= CORNER_WIDGET_BAND_PX || islandBottom > top)) {
    return {
      edge: 'right',
      sideColumnWidthPx: 86,
      sideClearTopPx: Math.max(12, computeSideClearTop() - top),
    };
  }

  if (top >= TOP_ISLAND_THRESHOLD_PX) {
    return {
      edge: 'top',
      sideColumnWidthPx: 56,
      sideClearTopPx: Math.round(top + 10),
    };
  }

  if (bottom >= BOTTOM_CAMERA_THRESHOLD_PX) {
    return {
      edge: 'bottom',
      sideColumnWidthPx: 56,
      sideClearTopPx: 12,
    };
  }

  return {
    edge: 'none',
    sideColumnWidthPx: 56,
    sideClearTopPx: 12,
  };
}

function parsePx(val: string | null | undefined): number {
  if (!val) return 0;
  const n = parseFloat(val);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

export function installHardwareObstructionSensor(
  root: HTMLElement | null = typeof document !== 'undefined' ? document.documentElement : null,
): () => void {
  if (typeof window === 'undefined' || typeof document === 'undefined' || !root) {
    return () => {};
  }

  // Hidden zero-layout probe element so WebKit's live `env(safe-area-inset-*)` values can be read in JS
  // even in Safari / Home-Screen PWA or before `jaeger:ios-scene` arrives.
  const probe = document.createElement('div');
  probe.setAttribute('aria-hidden', 'true');
  probe.style.cssText =
    'position:fixed;top:0;left:0;width:0;height:0;pointer-events:none;visibility:hidden;' +
    'padding-top:env(safe-area-inset-top,0px);' +
    'padding-right:env(safe-area-inset-right,0px);' +
    'padding-bottom:env(safe-area-inset-bottom,0px);' +
    'padding-left:env(safe-area-inset-left,0px);';
  (document.body || root).appendChild(probe);

  const sync = () => {
    const cs = window.getComputedStyle(probe);
    const envTop = parsePx(cs.paddingTop);
    const envRight = parsePx(cs.paddingRight);
    const envBottom = parsePx(cs.paddingBottom);
    const envLeft = parsePx(cs.paddingLeft);

    const nativeTop = parsePx(root.style.getPropertyValue('--jaeger-native-safe-area-top'));
    const nativeRight = parsePx(root.style.getPropertyValue('--jaeger-native-safe-area-right'));
    const nativeBottom = parsePx(root.style.getPropertyValue('--jaeger-native-safe-area-bottom'));
    const nativeLeft = parsePx(root.style.getPropertyValue('--jaeger-native-safe-area-left'));
    const statusTrailing = parsePx(root.style.getPropertyValue('--jaeger-status-trailing'));
    const statusIslandBottom = parsePx(root.style.getPropertyValue('--jaeger-status-island-bottom'));

    const vv = window.visualViewport;
    const width = Math.round(vv?.width || window.innerWidth || 1024);
    const height = Math.round(vv?.height || window.innerHeight || 768);

    // Match the CSS layout viewport, not the keyboard-reduced visual viewport.
    const nativeIOS = root.dataset.jaegerHost === 'ios';
    const inner = nativeIOS && window.innerWidth >= 600 && window.innerHeight >= 500;
    const spec = resolveHardwareObstruction({
      nativeIOS,
      width: inner ? window.innerWidth : width,
      height: inner ? window.innerHeight : height,
      safeTop: Math.max(envTop, nativeTop),
      safeRight: Math.max(envRight, nativeRight),
      safeBottom: Math.max(envBottom, nativeBottom),
      safeLeft: Math.max(envLeft, nativeLeft),
      statusTrailing,
      statusIslandBottom,
    });

    root.dataset.islandEdge = spec.edge;
    root.style.setProperty('--jg-island-col-w', `${spec.sideColumnWidthPx}px`);
    root.style.setProperty('--jg-island-clear-top', `${spec.sideClearTopPx}px`);
  };

  sync();
  window.addEventListener('resize', sync, { passive: true });
  window.addEventListener('orientationchange', sync, { passive: true });
  window.addEventListener('jaeger:ios-scene', sync);
  window.visualViewport?.addEventListener('resize', sync, { passive: true });

  return () => {
    window.removeEventListener('resize', sync);
    window.removeEventListener('orientationchange', sync);
    window.removeEventListener('jaeger:ios-scene', sync);
    window.visualViewport?.removeEventListener('resize', sync);
    probe.remove();
  };
}
