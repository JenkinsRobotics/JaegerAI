import { useCallback, useEffect, useRef, useState, type MutableRefObject } from "react";
import { ScrollFollowMachine, isNearBottom, type ScrollFollowEvent, type ScrollFollowState } from "./scrollFollow";

export interface PrependAnchor {
  transactionId: string;
  firstVisibleId?: string;
  offsetTop: number;
  scrollHeight: number;
  scrollTop: number;
}

export interface ScrollSnapshot {
  scrollTop: number;
  isPinnedToBottom: boolean;
}

export interface UseStickToBottomOptions {
  /** Distance from bottom (px) considered pinned when scrolling back down (default: 24). */
  thresholdPx?: number;
  /** Initial pinned state (default: true). */
  initialPinned?: boolean;
  /** Optional scroll behavior for explicit Jump to Latest clicks (auto-downgraded under prefers-reduced-motion). */
  jumpBehavior?: ScrollBehavior;
}

export interface UseStickToBottomResult {
  scrollRef: (node: HTMLDivElement | null) => void;
  contentRef: (node: HTMLDivElement | null) => void;
  viewportRef: MutableRefObject<HTMLDivElement | null>;
  contentElementRef: MutableRefObject<HTMLDivElement | null>;
  scrollState: ScrollFollowState;
  isPinnedToBottom: boolean;
  isNewContentBelow: boolean;
  showJumpButton: boolean;
  scrollToBottom: (behavior?: ScrollBehavior) => void;
  notifyContentAppended: () => void;
  capturePrependAnchor: (firstVisibleId?: string, transactionId?: string) => PrependAnchor | null;
  restorePrependAnchor: (anchor: PrependAnchor | null) => void;
  saveScrollSnapshot: () => ScrollSnapshot;
  restoreScrollSnapshot: (snapshot: ScrollSnapshot) => void;
}

function isReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
  try {
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  } catch {
    return false;
  }
}

function scheduleGuardRelease(release: () => void): void {
  if (typeof requestAnimationFrame === "function") {
    requestAnimationFrame(() => release());
  } else {
    setTimeout(release, 16);
  }
}

function findAnchorElement(viewport: HTMLElement, id: string): HTMLElement | null {
  const escaped = id.replace(/\\/g, "\\\\").replace(/"/g, '\\"');
  return (
    viewport.querySelector<HTMLElement>(`[data-client-key="${escaped}"]`) ??
    viewport.querySelector<HTMLElement>(`[data-history-id="${escaped}"]`) ??
    viewport.querySelector<HTMLElement>(`[data-message-id="${escaped}"]`)
  );
}

export function useStickToBottom(options: UseStickToBottomOptions = {}): UseStickToBottomResult {
  const thresholdPx = options.thresholdPx ?? 24;
  const initialPinned = options.initialPinned ?? true;
  const defaultJumpBehavior = options.jumpBehavior ?? "smooth";

  const machineRef = useRef<ScrollFollowMachine>(
    new ScrollFollowMachine(initialPinned ? "FOLLOWING" : "USER_PAUSED"),
  );
  const [scrollState, setScrollState] = useState<ScrollFollowState>(machineRef.current.state);

  const viewportRef = useRef<HTMLDivElement | null>(null);
  const contentElementRef = useRef<HTMLDivElement | null>(null);
  const [viewportNode, setViewportNode] = useState<HTMLDivElement | null>(null);
  const [contentNode, setContentNode] = useState<HTMLDivElement | null>(null);

  const programmaticGuardRef = useRef(false);
  const userScrollUpIntentRef = useRef(false);
  const lastScrollTopRef = useRef(0);
  const lastTouchYRef = useRef<number | null>(null);
  const prevScrollHeightRef = useRef(0);
  const prependTxCounterRef = useRef(0);

  const dispatch = useCallback((event: ScrollFollowEvent): ScrollFollowState => {
    const prev = machineRef.current.state;
    const next = machineRef.current.transition(event);
    if (next !== prev) {
      setScrollState(next);
    }
    return next;
  }, []);

  const runGuardedScroll = useCallback((fn: (el: HTMLDivElement) => void) => {
    const el = viewportRef.current;
    if (!el) return;
    programmaticGuardRef.current = true;
    fn(el);
    lastScrollTopRef.current = el.scrollTop;
    prevScrollHeightRef.current = el.scrollHeight;
    scheduleGuardRelease(() => {
      programmaticGuardRef.current = false;
    });
  }, []);

  const scrollToBottom = useCallback(
    (behavior?: ScrollBehavior) => {
      const el = viewportRef.current;
      if (!el) return;
      userScrollUpIntentRef.current = false;
      const effectiveBehavior: ScrollBehavior = isReducedMotion()
        ? "auto"
        : (behavior ?? defaultJumpBehavior);

      if (effectiveBehavior === "smooth" && typeof el.scrollTo === "function") {
        dispatch({ type: "JUMP_REQUESTED" });
        runGuardedScroll((target) => {
          target.scrollTo({ top: target.scrollHeight, behavior: "smooth" });
        });
        if (isNearBottom(el, thresholdPx)) {
          dispatch({ type: "REACHED_BOTTOM" });
        }
      } else {
        dispatch({ type: "JUMP_REQUESTED" });
        runGuardedScroll((target) => {
          target.scrollTop = target.scrollHeight;
        });
        dispatch({ type: "REACHED_BOTTOM" });
      }
    },
    [defaultJumpBehavior, dispatch, runGuardedScroll, thresholdPx],
  );

  const notifyContentAppended = useCallback(() => {
    const el = viewportRef.current;
    if (!el) {
      if (!machineRef.current.shouldAutoScroll) dispatch({ type: "CONTENT_APPENDED" });
      return;
    }
    if (machineRef.current.shouldAutoScroll) {
      runGuardedScroll((target) => {
        target.scrollTop = target.scrollHeight;
      });
      if (machineRef.current.state === "JUMPING_TO_BOTTOM" && isNearBottom(el, thresholdPx)) {
        dispatch({ type: "REACHED_BOTTOM" });
      }
    } else {
      dispatch({ type: "CONTENT_APPENDED" });
    }
  }, [dispatch, runGuardedScroll, thresholdPx]);

  const scrollRef = useCallback((node: HTMLDivElement | null) => {
    viewportRef.current = node;
    setViewportNode(node);
    if (node) {
      lastScrollTopRef.current = node.scrollTop;
      prevScrollHeightRef.current = node.scrollHeight;
    }
  }, []);

  const contentRef = useCallback((node: HTMLDivElement | null) => {
    contentElementRef.current = node;
    setContentNode(node);
  }, []);

  useEffect(() => {
    const el = viewportNode;
    if (!el) return;

    lastScrollTopRef.current = el.scrollTop;
    prevScrollHeightRef.current = el.scrollHeight;

    const onWheel = (e: WheelEvent) => {
      if (e.deltaY < 0) {
        programmaticGuardRef.current = false;
        userScrollUpIntentRef.current = true;
      } else if (e.deltaY > 0) {
        userScrollUpIntentRef.current = false;
      }
    };

    const onTouchStart = (e: TouchEvent) => {
      lastTouchYRef.current = e.touches[0]?.clientY ?? null;
    };

    const onTouchMove = (e: TouchEvent) => {
      const currentY = e.touches[0]?.clientY;
      if (currentY === undefined) return;
      if (lastTouchYRef.current !== null) {
        if (currentY > lastTouchYRef.current + 2) {
          programmaticGuardRef.current = false;
          userScrollUpIntentRef.current = true;
        } else if (currentY < lastTouchYRef.current - 2) {
          userScrollUpIntentRef.current = false;
        }
      }
      lastTouchYRef.current = currentY;
    };

    const onPointerDown = (e: PointerEvent) => {
      const rect = el.getBoundingClientRect();
      const onScrollbar = e.target === el || e.clientX >= rect.left + el.clientWidth - 20;
      if (onScrollbar) {
        programmaticGuardRef.current = false;
        userScrollUpIntentRef.current = true;
      }
    };

    const onKeyDown = (e: KeyboardEvent) => {
      if (
        e.key === "ArrowUp" ||
        e.key === "PageUp" ||
        e.key === "Home" ||
        (e.key === " " && e.shiftKey)
      ) {
        programmaticGuardRef.current = false;
        userScrollUpIntentRef.current = true;
      } else if (
        e.key === "ArrowDown" ||
        e.key === "PageDown" ||
        e.key === "End" ||
        (e.key === " " && !e.shiftKey)
      ) {
        userScrollUpIntentRef.current = false;
      }
    };

    const onScroll = () => {
      if (programmaticGuardRef.current) {
        lastScrollTopRef.current = el.scrollTop;
        return;
      }
      const prevTop = lastScrollTopRef.current;
      const nextTop = el.scrollTop;
      lastScrollTopRef.current = nextTop;

      const scrolledUp = nextTop < prevTop - 1;
      const scrolledDown = nextTop > prevTop + 1;
      const distFromBottom = el.scrollHeight - nextTop - el.clientHeight;
      const nearBottom = distFromBottom <= thresholdPx;

      if ((userScrollUpIntentRef.current && scrolledUp && distFromBottom > 4) || (scrolledUp && !nearBottom)) {
        dispatch({ type: "USER_SCROLL_UP" });
        return;
      }
      if (nearBottom && (!userScrollUpIntentRef.current || scrolledDown)) {
        userScrollUpIntentRef.current = false;
        dispatch({ type: "REACHED_BOTTOM" });
      }
    };

    el.addEventListener("wheel", onWheel, { passive: true });
    el.addEventListener("touchstart", onTouchStart, { passive: true });
    el.addEventListener("touchmove", onTouchMove, { passive: true });
    el.addEventListener("pointerdown", onPointerDown, { passive: true });
    el.addEventListener("keydown", onKeyDown);
    el.addEventListener("scroll", onScroll, { passive: true });

    return () => {
      el.removeEventListener("wheel", onWheel);
      el.removeEventListener("touchstart", onTouchStart);
      el.removeEventListener("touchmove", onTouchMove);
      el.removeEventListener("pointerdown", onPointerDown);
      el.removeEventListener("keydown", onKeyDown);
      el.removeEventListener("scroll", onScroll);
    };
  }, [dispatch, thresholdPx, viewportNode]);

  useEffect(() => {
    const el = viewportNode;
    if (!el || typeof ResizeObserver === "undefined") return;

    const handleResize = () => {
      const prevHeight = prevScrollHeightRef.current;
      const nextHeight = el.scrollHeight;
      prevScrollHeightRef.current = nextHeight;

      if (machineRef.current.shouldAutoScroll) {
        runGuardedScroll((target) => {
          target.scrollTop = target.scrollHeight;
        });
        if (machineRef.current.state === "JUMPING_TO_BOTTOM" && isNearBottom(el, thresholdPx)) {
          dispatch({ type: "REACHED_BOTTOM" });
        }
      } else if (nextHeight > prevHeight + 1) {
        dispatch({ type: "CONTENT_APPENDED" });
      }
    };

    const observer = new ResizeObserver(handleResize);
    if (contentNode) observer.observe(contentNode);
    observer.observe(el);

    return () => {
      observer.disconnect();
    };
  }, [contentNode, dispatch, runGuardedScroll, thresholdPx, viewportNode]);

  const capturePrependAnchor = useCallback(
    (firstVisibleId?: string, transactionId?: string): PrependAnchor | null => {
      const el = viewportRef.current;
      if (!el) return null;
      const txId = transactionId ?? `prepend_${++prependTxCounterRef.current}`;
      let resolvedId = firstVisibleId;
      let offsetTop = 0;

      if (resolvedId) {
        const node = findAnchorElement(el, resolvedId);
        if (node) {
          offsetTop = node.getBoundingClientRect().top - el.getBoundingClientRect().top;
        }
      } else {
        const vpTop = el.getBoundingClientRect().top;
        const candidates = el.querySelectorAll<HTMLElement>(
          "[data-client-key], [data-history-id], [data-message-id]",
        );
        for (const candidate of candidates) {
          const rect = candidate.getBoundingClientRect();
          if (rect.bottom > vpTop + 1) {
            resolvedId =
              candidate.dataset.clientKey ??
              candidate.dataset.historyId ??
              candidate.dataset.messageId;
            offsetTop = rect.top - vpTop;
            break;
          }
        }
      }

      return {
        transactionId: txId,
        firstVisibleId: resolvedId,
        offsetTop,
        scrollHeight: el.scrollHeight,
        scrollTop: el.scrollTop,
      };
    },
    [],
  );

  const restorePrependAnchor = useCallback(
    (anchor: PrependAnchor | null) => {
      const el = viewportRef.current;
      if (!el || !anchor) return;
      runGuardedScroll((target) => {
        if (anchor.firstVisibleId) {
          const node = findAnchorElement(target, anchor.firstVisibleId);
          if (node) {
            const currentOffset = node.getBoundingClientRect().top - target.getBoundingClientRect().top;
            target.scrollTop = Math.max(0, target.scrollTop + (currentOffset - anchor.offsetTop));
            return;
          }
        }
        const delta = target.scrollHeight - anchor.scrollHeight;
        target.scrollTop = Math.max(0, anchor.scrollTop + delta);
      });
    },
    [runGuardedScroll],
  );

  const saveScrollSnapshot = useCallback((): ScrollSnapshot => {
    const el = viewportRef.current;
    return {
      scrollTop: el ? el.scrollTop : 0,
      isPinnedToBottom: machineRef.current.shouldAutoScroll,
    };
  }, []);

  const restoreScrollSnapshot = useCallback(
    (snapshot: ScrollSnapshot) => {
      userScrollUpIntentRef.current = false;
      if (snapshot.isPinnedToBottom) {
        dispatch({ type: "REACHED_BOTTOM" });
        runGuardedScroll((target) => {
          target.scrollTop = target.scrollHeight;
        });
      } else {
        dispatch({ type: "USER_SCROLL_UP" });
        runGuardedScroll((target) => {
          target.scrollTop = Math.max(0, snapshot.scrollTop);
        });
      }
    },
    [dispatch, runGuardedScroll],
  );

  const isPinnedToBottom = scrollState === "FOLLOWING" || scrollState === "JUMPING_TO_BOTTOM";
  const isNewContentBelow = scrollState === "NEW_CONTENT_BELOW";
  const showJumpButton = scrollState === "USER_PAUSED" || scrollState === "NEW_CONTENT_BELOW";

  return {
    scrollRef,
    contentRef,
    viewportRef,
    contentElementRef,
    scrollState,
    isPinnedToBottom,
    isNewContentBelow,
    showJumpButton,
    scrollToBottom,
    notifyContentAppended,
    capturePrependAnchor,
    restorePrependAnchor,
    saveScrollSnapshot,
    restoreScrollSnapshot,
  };
}
