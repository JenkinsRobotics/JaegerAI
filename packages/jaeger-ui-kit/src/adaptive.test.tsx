import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import {
  AdaptiveShellChrome,
  ContentCanvas,
  GlassChrome,
  useViewportSegments,
  useVisualViewport,
} from "./index";

type Listener = () => void;

function createMockVisualViewport(initial: {
  height: number;
  width: number;
  offsetTop?: number;
  offsetLeft?: number;
  scale?: number;
  segments?: Array<{ left: number; top: number; width: number; height: number }> | null;
}) {
  const listeners = new Map<string, Set<Listener>>();
  const state = {
    height: initial.height,
    width: initial.width,
    offsetTop: initial.offsetTop ?? 0,
    offsetLeft: initial.offsetLeft ?? 0,
    scale: initial.scale ?? 1,
    segments: initial.segments ?? null,
    addEventListener(type: string, fn: Listener) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type)!.add(fn);
    },
    removeEventListener(type: string, fn: Listener) {
      listeners.get(type)?.delete(fn);
    },
    emit(type: string) {
      for (const fn of listeners.get(type) ?? []) fn();
    },
    listenerCount(type: string) {
      return listeners.get(type)?.size ?? 0;
    },
  };
  return state;
}

describe("@jaeger/ui-kit M2.1 Liquid Glass & Adaptive Primitives", () => {
  const originalVisualViewport = Object.getOwnPropertyDescriptor(window, "visualViewport");
  const originalInnerHeight = Object.getOwnPropertyDescriptor(window, "innerHeight");
  const originalInnerWidth = Object.getOwnPropertyDescriptor(window, "innerWidth");
  const originalGetWindowSegments = (window as Window & { getWindowSegments?: unknown }).getWindowSegments;

  beforeEach(() => {
    document.documentElement.removeAttribute("data-viewport-segments");
    document.documentElement.removeAttribute("data-keyboard-open");
    document.documentElement.style.cssText = "";
  });

  afterEach(() => {
    cleanup();
    if (originalVisualViewport) {
      Object.defineProperty(window, "visualViewport", originalVisualViewport);
    } else {
      Reflect.deleteProperty(window, "visualViewport");
    }
    if (originalInnerHeight) {
      Object.defineProperty(window, "innerHeight", originalInnerHeight);
    }
    if (originalInnerWidth) {
      Object.defineProperty(window, "innerWidth", originalInnerWidth);
    }
    if (originalGetWindowSegments !== undefined) {
      (window as Window & { getWindowSegments?: unknown }).getWindowSegments = originalGetWindowSegments;
    } else {
      Reflect.deleteProperty(window, "getWindowSegments");
    }
    document.documentElement.removeAttribute("data-viewport-segments");
    document.documentElement.removeAttribute("data-keyboard-open");
    document.documentElement.style.cssText = "";
  });

  it("useVisualViewport syncs --jg-vvh, --jg-keyboard-inset, and keyboard open state", () => {
    const vv = createMockVisualViewport({ height: 844, width: 390, offsetTop: 0 });
    Object.defineProperty(window, "innerHeight", { value: 844, configurable: true });
    Object.defineProperty(window, "innerWidth", { value: 390, configurable: true });
    Object.defineProperty(window, "visualViewport", { value: vv, configurable: true });

    function Harness() {
      const vp = useVisualViewport();
      return (
        <div>
          <span data-testid="vvh">{vp.height}</span>
          <span data-testid="inset">{vp.keyboardInset}</span>
          <span data-testid="open">{String(vp.isKeyboardOpen)}</span>
        </div>
      );
    }

    const { unmount } = render(<Harness />);
    expect(screen.getByTestId("vvh").textContent).toBe("844");
    expect(screen.getByTestId("inset").textContent).toBe("0");
    expect(screen.getByTestId("open").textContent).toBe("false");
    expect(document.documentElement.style.getPropertyValue("--jg-vvh")).toBe("844px");
    expect(document.documentElement.getAttribute("data-keyboard-open")).toBe("false");

    // Soft keyboard opens (334px)
    act(() => {
      vv.height = 510;
      vv.emit("resize");
    });
    expect(screen.getByTestId("vvh").textContent).toBe("510");
    expect(screen.getByTestId("inset").textContent).toBe("334");
    expect(screen.getByTestId("open").textContent).toBe("true");
    expect(document.documentElement.style.getPropertyValue("--jg-vvh")).toBe("510px");
    expect(document.documentElement.style.getPropertyValue("--jg-keyboard-inset")).toBe("334px");
    expect(document.documentElement.getAttribute("data-keyboard-open")).toBe("true");

    // Soft keyboard closes
    act(() => {
      vv.height = 844;
      vv.emit("resize");
    });
    expect(screen.getByTestId("open").textContent).toBe("false");
    expect(document.documentElement.getAttribute("data-keyboard-open")).toBe("false");

    unmount();
    expect(vv.listenerCount("resize")).toBe(0);
    expect(vv.listenerCount("scroll")).toBe(0);
  });

  it("useViewportSegments detects horizontal and vertical dual segments and cleans up on fold", () => {
    const vv = createMockVisualViewport({
      height: 840,
      width: 760,
      segments: [
        { left: 0, top: 0, width: 370, height: 840 },
        { left: 390, top: 0, width: 370, height: 840 },
      ],
    });
    Object.defineProperty(window, "innerHeight", { value: 840, configurable: true });
    Object.defineProperty(window, "innerWidth", { value: 760, configurable: true });
    Object.defineProperty(window, "visualViewport", { value: vv, configurable: true });

    function Harness() {
      const seg = useViewportSegments();
      return (
        <div>
          <span data-testid="mode">{seg.mode}</span>
          <span data-testid="gap">{seg.hingeGap}</span>
          <span data-testid="dual">{String(seg.isDualSegment)}</span>
        </div>
      );
    }

    render(<Harness />);
    expect(screen.getByTestId("mode").textContent).toBe("horizontal");
    expect(screen.getByTestId("gap").textContent).toBe("20");
    expect(screen.getByTestId("dual").textContent).toBe("true");
    expect(document.documentElement.getAttribute("data-viewport-segments")).toBe("horizontal");
    expect(document.documentElement.style.getPropertyValue("--jg-seg0-width")).toBe("370px");
    expect(document.documentElement.style.getPropertyValue("--jg-seg1-left")).toBe("390px");
    expect(document.documentElement.style.getPropertyValue("--jg-hinge-gap")).toBe("20px");

    // Rotate to vertical tabletop dual-segment via getWindowSegments fallback
    act(() => {
      vv.segments = null;
      (window as Window & { getWindowSegments?: () => unknown[] }).getWindowSegments = () => [
        { left: 0, top: 0, width: 840, height: 370 },
        { left: 0, top: 390, width: 840, height: 370 },
      ];
      vv.emit("resize");
    });
    expect(screen.getByTestId("mode").textContent).toBe("vertical");
    expect(screen.getByTestId("gap").textContent).toBe("20");
    expect(document.documentElement.getAttribute("data-viewport-segments")).toBe("vertical");
    expect(document.documentElement.style.getPropertyValue("--jg-seg0-height")).toBe("370px");
    expect(document.documentElement.style.getPropertyValue("--jg-seg1-top")).toBe("390px");

    // Fold back to single screen
    act(() => {
      (window as Window & { getWindowSegments?: () => unknown[] }).getWindowSegments = () => [
        { left: 0, top: 0, width: 380, height: 840 },
      ];
      vv.emit("resize");
    });
    expect(screen.getByTestId("mode").textContent).toBe("single");
    expect(screen.getByTestId("dual").textContent).toBe("false");
    expect(document.documentElement.getAttribute("data-viewport-segments")).toBeNull();
  });

  it("useViewportSegments respects external [data-viewport-segments] emulation", () => {
    document.documentElement.setAttribute("data-viewport-segments", "horizontal");
    document.documentElement.style.setProperty("--jg-seg0-width", "368px");
    document.documentElement.style.setProperty("--jg-seg1-left", "392px");
    document.documentElement.style.setProperty("--jg-seg1-width", "368px");
    document.documentElement.style.setProperty("--jg-hinge-gap", "24px");

    function Harness() {
      const seg = useViewportSegments();
      return (
        <div>
          <span data-testid="mode">{seg.mode}</span>
          <span data-testid="gap">{seg.hingeGap}</span>
          <span data-testid="count">{seg.segments.length}</span>
        </div>
      );
    }

    render(<Harness />);
    expect(screen.getByTestId("mode").textContent).toBe("horizontal");
    expect(screen.getByTestId("gap").textContent).toBe("24");
    expect(screen.getByTestId("count").textContent).toBe("2");
    expect(document.documentElement.getAttribute("data-viewport-segments")).toBe("horizontal");
  });

  it("AdaptiveShellChrome enforces two-layer Liquid Glass hierarchy and empty hinge dead zone", () => {
    const vv = createMockVisualViewport({
      height: 840,
      width: 760,
      segments: [
        { left: 0, top: 0, width: 370, height: 840 },
        { left: 390, top: 0, width: 370, height: 840 },
      ],
    });
    Object.defineProperty(window, "visualViewport", { value: vv, configurable: true });
    const onViewportChange = vi.fn();

    const { container } = render(
      <AdaptiveShellChrome
        header={<span>Header Title</span>}
        sidebar={<span>Sidebar Nav</span>}
        secondary={<span>Inspector Pane</span>}
        composerDock={<span>Composer Input</span>}
        tabBar={<button type="button">Chat</button>}
        proseColumn={true}
        inspectorOpen={true}
        onViewportChange={onViewportChange}
      >
        <p>Transcript content</p>
      </AdaptiveShellChrome>,
    );

    const shellContainer = container.querySelector(".jg-shell-container");
    const root = container.querySelector(".jg-shell-root");
    expect(shellContainer).not.toBeNull();
    expect(root).not.toBeNull();
    expect(root?.parentElement).toBe(shellContainer);
    expect(root?.getAttribute("data-viewport-segments")).toBe("horizontal");
    expect(root?.getAttribute("data-inspector-open")).toBe("true");

    // Floating chrome uses .jg-glass-chrome
    expect(container.querySelector(".jg-shell-header")?.classList.contains("jg-glass-chrome")).toBe(true);
    expect(container.querySelector(".jg-shell-sidebar")?.classList.contains("jg-glass-chrome")).toBe(true);
    expect(container.querySelector(".jg-shell-tabbar")?.classList.contains("jg-glass-chrome")).toBe(true);
    expect(container.querySelector(".jg-composer-dock")?.classList.contains("jg-glass-chrome")).toBe(true);

    // Content canvas NEVER uses .jg-glass-chrome
    const primary = container.querySelector(".jg-shell-primary");
    const secondary = container.querySelector(".jg-shell-secondary");
    expect(primary?.classList.contains("jg-content-canvas")).toBe(true);
    expect(primary?.classList.contains("jg-glass-chrome")).toBe(false);
    expect(secondary?.classList.contains("jg-content-canvas")).toBe(true);
    expect(secondary?.classList.contains("jg-glass-chrome")).toBe(false);
    expect(container.querySelector(".jg-chat-prose-column")?.textContent).toContain("Transcript content");

    // Hinge dead zone is hidden from accessibility tree and contains zero interactive content
    const hinge = container.querySelector(".jg-shell-hinge");
    expect(hinge?.getAttribute("aria-hidden")).toBe("true");
    expect(hinge?.getAttribute("data-hinge-gap")).toBe("20");
    expect(hinge?.children.length).toBe(0);
    expect(hinge?.textContent).toBe("");

    expect(onViewportChange).toHaveBeenCalled();
  });

  it("GlassChrome and ContentCanvas render expected material classes", () => {
    const { container } = render(
      <div>
        <GlassChrome variant="sheet" scrollEdge={true}>
          Sheet
        </GlassChrome>
        <ContentCanvas elevated={true} proseColumn={true}>
          Prose
        </ContentCanvas>
      </div>,
    );

    const glass = container.querySelector(".jg-glass-chrome");
    expect(glass?.classList.contains("jg-glass-chrome--sheet")).toBe(true);
    expect(glass?.classList.contains("jg-glass-scroll-edge")).toBe(true);

    const canvas = container.querySelector(".jg-content-canvas");
    expect(canvas?.classList.contains("jg-content-canvas--elevated")).toBe(true);
    expect(canvas?.classList.contains("jg-chat-prose-column")).toBe(true);
    expect(canvas?.classList.contains("jg-glass-chrome")).toBe(false);
  });
});
