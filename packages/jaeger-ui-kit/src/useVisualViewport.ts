import { useEffect, useState } from "react";

export interface VisualViewportState {
  height: number;
  width: number;
  offsetTop: number;
  offsetLeft: number;
  scale: number;
  keyboardInset: number;
  isKeyboardOpen: boolean;
}

export interface UseVisualViewportOptions {
  /** Whether to sync --jg-vvh, --jg-keyboard-inset, and data-keyboard-open to target (default: true). */
  syncToRoot?: boolean;
  /** Target element for CSS variable & attribute sync (defaults to document.documentElement). */
  target?: HTMLElement | null;
  /** Minimum visible-height loss (px) above which the keyboard is considered open (default: 100). */
  keyboardThresholdPx?: number;
}

function readVisualViewport(keyboardThresholdPx: number): VisualViewportState {
  if (typeof window === "undefined") {
    return {
      height: 0,
      width: 0,
      offsetTop: 0,
      offsetLeft: 0,
      scale: 1,
      keyboardInset: 0,
      isKeyboardOpen: false,
    };
  }

  const vv = window.visualViewport;
  const innerHeight = window.innerHeight || 0;
  const innerWidth = window.innerWidth || 0;

  if (!vv) {
    return {
      height: innerHeight,
      width: innerWidth,
      offsetTop: 0,
      offsetLeft: 0,
      scale: 1,
      keyboardInset: 0,
      isKeyboardOpen: false,
    };
  }

  const height = Math.max(0, Math.round(vv.height));
  const width = Math.max(0, Math.round(vv.width));
  const offsetTop = Math.max(0, Math.round(vv.offsetTop));
  const offsetLeft = Math.max(0, Math.round(vv.offsetLeft));
  const scale = typeof vv.scale === "number" && Number.isFinite(vv.scale) ? vv.scale : 1;
  const keyboardInset = Math.max(0, Math.round(innerHeight - vv.height - vv.offsetTop));
  // Safari can pan the viewport after focusing an input, leaving little space below it.
  // Use the lost height to detect the keyboard, and exclude zoom-only height changes.
  const isKeyboardOpen = Math.abs(scale - 1) < 0.01 && innerHeight - vv.height >= keyboardThresholdPx;

  return {
    height,
    width,
    offsetTop,
    offsetLeft,
    scale,
    keyboardInset,
    isKeyboardOpen,
  };
}

function statesEqual(a: VisualViewportState, b: VisualViewportState): boolean {
  return (
    a.height === b.height &&
    a.width === b.width &&
    a.offsetTop === b.offsetTop &&
    a.offsetLeft === b.offsetLeft &&
    a.scale === b.scale &&
    a.keyboardInset === b.keyboardInset &&
    a.isKeyboardOpen === b.isKeyboardOpen
  );
}

function syncVarsToElement(el: HTMLElement, state: VisualViewportState): void {
  if (state.height > 0) {
    el.style.setProperty("--jg-vvh", `${state.height}px`);
  } else {
    el.style.removeProperty("--jg-vvh");
  }
  el.style.setProperty("--jg-keyboard-inset", `${state.keyboardInset}px`);
  el.style.setProperty("--jg-viewport-offset-top", `${state.offsetTop}px`);
  el.setAttribute("data-keyboard-open", state.isKeyboardOpen ? "true" : "false");
}

export function useVisualViewport(options: UseVisualViewportOptions = {}): VisualViewportState {
  const syncToRoot = options.syncToRoot ?? true;
  const keyboardThresholdPx = options.keyboardThresholdPx ?? 100;
  const explicitTarget = options.target ?? null;

  const [state, setState] = useState<VisualViewportState>(() =>
    readVisualViewport(keyboardThresholdPx),
  );

  useEffect(() => {
    if (typeof window === "undefined") return;

    const target = explicitTarget ?? (typeof document !== "undefined" ? document.documentElement : null);

    const update = () => {
      const next = readVisualViewport(keyboardThresholdPx);
      setState((prev) => (statesEqual(prev, next) ? prev : next));
      if (syncToRoot && target) {
        syncVarsToElement(target, next);
      }
    };

    update();

    const vv = window.visualViewport;
    vv?.addEventListener("resize", update, { passive: true });
    vv?.addEventListener("scroll", update, { passive: true });
    window.addEventListener("resize", update, { passive: true });
    window.addEventListener("orientationchange", update, { passive: true });

    return () => {
      vv?.removeEventListener("resize", update);
      vv?.removeEventListener("scroll", update);
      window.removeEventListener("resize", update);
      window.removeEventListener("orientationchange", update);
    };
  }, [explicitTarget, keyboardThresholdPx, syncToRoot]);

  return state;
}
