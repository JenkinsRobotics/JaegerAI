import { useEffect, useRef, useState } from "react";

export interface ViewportSegmentRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

export type ViewportSegmentMode = "single" | "horizontal" | "vertical";

export interface ViewportSegmentsState {
  mode: ViewportSegmentMode;
  segments: ViewportSegmentRect[];
  hingeGap: number;
  isDualSegment: boolean;
}

export interface UseViewportSegmentsOptions {
  /** Whether to sync data-viewport-segments and --jg-seg* CSS variables to target (default: true). */
  syncToRoot?: boolean;
  /** Target element for CSS variable & attribute sync (defaults to document.documentElement). */
  target?: HTMLElement | null;
}

interface RawSegmentLike {
  left?: number;
  x?: number;
  top?: number;
  y?: number;
  width?: number;
  height?: number;
}

interface ExtendedVisualViewport extends VisualViewport {
  readonly segments?: ReadonlyArray<RawSegmentLike> | null;
}

interface ExtendedWindow extends Window {
  getWindowSegments?: () => ReadonlyArray<RawSegmentLike>;
}

const SINGLE_STATE: ViewportSegmentsState = {
  mode: "single",
  segments: [],
  hingeGap: 0,
  isDualSegment: false,
};

function normalizeRect(raw: RawSegmentLike): ViewportSegmentRect | null {
  const width = typeof raw.width === "number" ? raw.width : 0;
  const height = typeof raw.height === "number" ? raw.height : 0;
  if (width <= 0 || height <= 0) return null;
  const left = typeof raw.left === "number" ? raw.left : typeof raw.x === "number" ? raw.x : 0;
  const top = typeof raw.top === "number" ? raw.top : typeof raw.y === "number" ? raw.y : 0;
  return { left, top, width, height };
}

function readJsSegments(): ViewportSegmentRect[] {
  if (typeof window === "undefined") return [];
  const vv = window.visualViewport as ExtendedVisualViewport | null | undefined;
  const win = window as ExtendedWindow;
  const raw =
    (vv && Array.isArray(vv.segments) ? vv.segments : null) ??
    (typeof win.getWindowSegments === "function" ? win.getWindowSegments() : null);

  if (!raw || !Array.isArray(raw)) return [];
  const rects: ViewportSegmentRect[] = [];
  for (const item of raw) {
    const rect = normalizeRect(item);
    if (rect) rects.push(rect);
  }
  return rects;
}

function safeMatchMedia(query: string): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
  try {
    return window.matchMedia(query).matches;
  } catch {
    return false;
  }
}

function parseCssPx(el: HTMLElement | null, prop: string): number | null {
  if (!el) return null;
  const inlineVal = el.style.getPropertyValue(prop).trim();
  const raw = inlineVal || (typeof getComputedStyle === "function" ? getComputedStyle(el).getPropertyValue(prop).trim() : "");
  if (!raw) return null;
  const parsed = Number.parseFloat(raw);
  return Number.isFinite(parsed) ? parsed : null;
}

function classifyFromRects(rects: ViewportSegmentRect[]): ViewportSegmentsState {
  if (rects.length < 2) return SINGLE_STATE;
  const [a, b] = rects;
  const dx = Math.abs(b.left - a.left);
  const dy = Math.abs(b.top - a.top);

  if (dx >= dy) {
    const sorted = a.left <= b.left ? [a, b] : [b, a];
    const hingeGap = Math.max(0, Math.round(sorted[1].left - (sorted[0].left + sorted[0].width)));
    return { mode: "horizontal", segments: sorted, hingeGap, isDualSegment: true };
  }

  const sorted = a.top <= b.top ? [a, b] : [b, a];
  const hingeGap = Math.max(0, Math.round(sorted[1].top - (sorted[0].top + sorted[0].height)));
  return { mode: "vertical", segments: sorted, hingeGap, isDualSegment: true };
}

function readViewportSegments(
  target: HTMLElement | null,
  managedByHook: boolean,
): {
  state: ViewportSegmentsState;
  fromJsRects: boolean;
} {
  if (typeof window === "undefined") {
    return { state: SINGLE_STATE, fromJsRects: false };
  }

  const jsRects = readJsSegments();
  if (jsRects.length >= 2) {
    return { state: classifyFromRects(jsRects), fromJsRects: true };
  }

  // Only treat data-viewport-segments as an external emulation signal when the hook
  // did not itself write that attribute and JS segments did not explicitly report 1 segment.
  const attrMode =
    !managedByHook && jsRects.length !== 1 ? target?.getAttribute("data-viewport-segments") : null;
  if (attrMode === "horizontal" || safeMatchMedia("(horizontal-viewport-segments: 2)")) {
    const hingeGap = parseCssPx(target, "--jg-hinge-gap") ?? 0;
    const seg0W = parseCssPx(target, "--jg-seg0-width");
    const seg1L = parseCssPx(target, "--jg-seg1-left");
    const seg1W = parseCssPx(target, "--jg-seg1-width");
    const h = window.innerHeight || 0;
    const segments =
      seg0W !== null && seg1W !== null
        ? [
            { left: 0, top: 0, width: seg0W, height: h },
            { left: seg1L ?? seg0W + hingeGap, top: 0, width: seg1W, height: h },
          ]
        : [];
    return {
      state: { mode: "horizontal", segments, hingeGap, isDualSegment: true },
      fromJsRects: false,
    };
  }

  if (attrMode === "vertical" || safeMatchMedia("(vertical-viewport-segments: 2)")) {
    const hingeGap = parseCssPx(target, "--jg-hinge-gap") ?? 0;
    const seg0H = parseCssPx(target, "--jg-seg0-height");
    const seg1T = parseCssPx(target, "--jg-seg1-top");
    const seg1H = parseCssPx(target, "--jg-seg1-height");
    const w = window.innerWidth || 0;
    const segments =
      seg0H !== null && seg1H !== null
        ? [
            { left: 0, top: 0, width: w, height: seg0H },
            { left: 0, top: seg1T ?? seg0H + hingeGap, width: w, height: seg1H },
          ]
        : [];
    return {
      state: { mode: "vertical", segments, hingeGap, isDualSegment: true },
      fromJsRects: false,
    };
  }

  return { state: SINGLE_STATE, fromJsRects: false };
}

function statesEqual(a: ViewportSegmentsState, b: ViewportSegmentsState): boolean {
  if (a.mode !== b.mode || a.hingeGap !== b.hingeGap || a.isDualSegment !== b.isDualSegment) {
    return false;
  }
  if (a.segments.length !== b.segments.length) return false;
  for (let i = 0; i < a.segments.length; i++) {
    const s0 = a.segments[i];
    const s1 = b.segments[i];
    if (s0.left !== s1.left || s0.top !== s1.top || s0.width !== s1.width || s0.height !== s1.height) {
      return false;
    }
  }
  return true;
}

const SEGMENT_VARS = [
  "--jg-seg0-width",
  "--jg-seg1-left",
  "--jg-seg1-width",
  "--jg-seg0-height",
  "--jg-seg1-top",
  "--jg-seg1-height",
  "--jg-hinge-gap",
] as const;

function clearManagedSegmentSync(el: HTMLElement): void {
  el.removeAttribute("data-viewport-segments");
  for (const prop of SEGMENT_VARS) {
    el.style.removeProperty(prop);
  }
}

function applyManagedSegmentSync(el: HTMLElement, state: ViewportSegmentsState): void {
  if (state.mode === "horizontal" && state.segments.length >= 2) {
    const [seg0, seg1] = state.segments;
    el.setAttribute("data-viewport-segments", "horizontal");
    el.style.setProperty("--jg-seg0-width", `${Math.round(seg0.width)}px`);
    el.style.setProperty("--jg-seg1-left", `${Math.round(seg1.left)}px`);
    el.style.setProperty("--jg-seg1-width", `${Math.round(seg1.width)}px`);
    el.style.setProperty("--jg-hinge-gap", `${state.hingeGap}px`);
    return;
  }
  if (state.mode === "vertical" && state.segments.length >= 2) {
    const [seg0, seg1] = state.segments;
    el.setAttribute("data-viewport-segments", "vertical");
    el.style.setProperty("--jg-seg0-height", `${Math.round(seg0.height)}px`);
    el.style.setProperty("--jg-seg1-top", `${Math.round(seg1.top)}px`);
    el.style.setProperty("--jg-seg1-height", `${Math.round(seg1.height)}px`);
    el.style.setProperty("--jg-hinge-gap", `${state.hingeGap}px`);
  }
}

export function useViewportSegments(options: UseViewportSegmentsOptions = {}): ViewportSegmentsState {
  const syncToRoot = options.syncToRoot ?? true;
  const explicitTarget = options.target ?? null;
  const managedByHookRef = useRef(false);

  const [state, setState] = useState<ViewportSegmentsState>(() => {
    const initialTarget =
      explicitTarget ?? (typeof document !== "undefined" ? document.documentElement : null);
    return readViewportSegments(initialTarget, false).state;
  });

  useEffect(() => {
    if (typeof window === "undefined") return;
    const target = explicitTarget ?? (typeof document !== "undefined" ? document.documentElement : null);
    let observer: MutationObserver | null = null;

    const update = () => {
      const { state: next, fromJsRects } = readViewportSegments(target, managedByHookRef.current);
      setState((prev) => (statesEqual(prev, next) ? prev : next));

      if (syncToRoot && target) {
        if (fromJsRects && next.isDualSegment) {
          managedByHookRef.current = true;
          applyManagedSegmentSync(target, next);
          observer?.takeRecords();
        } else if (managedByHookRef.current && !fromJsRects) {
          managedByHookRef.current = false;
          clearManagedSegmentSync(target);
          observer?.takeRecords();
        }
      }
    };

    update();

    const vv = window.visualViewport;
    vv?.addEventListener("resize", update, { passive: true });
    window.addEventListener("resize", update, { passive: true });
    window.addEventListener("orientationchange", update, { passive: true });

    const hMql = typeof window.matchMedia === "function" ? window.matchMedia("(horizontal-viewport-segments: 2)") : null;
    const vMql = typeof window.matchMedia === "function" ? window.matchMedia("(vertical-viewport-segments: 2)") : null;
    hMql?.addEventListener?.("change", update);
    vMql?.addEventListener?.("change", update);

    if (target && typeof MutationObserver !== "undefined") {
      observer = new MutationObserver(() => update());
      observer.observe(target, { attributes: true, attributeFilter: ["data-viewport-segments", "style"] });
    }

    return () => {
      vv?.removeEventListener("resize", update);
      window.removeEventListener("resize", update);
      window.removeEventListener("orientationchange", update);
      hMql?.removeEventListener?.("change", update);
      vMql?.removeEventListener?.("change", update);
      observer?.disconnect();
      if (syncToRoot && target && managedByHookRef.current) {
        managedByHookRef.current = false;
        clearManagedSegmentSync(target);
      }
    };
  }, [explicitTarget, syncToRoot]);

  return state;
}
