import { useCallback, useEffect, useRef, useState, type MutableRefObject } from "react";

export type ScrollFollowState =
  | "FOLLOWING"
  | "USER_PAUSED"
  | "NEW_CONTENT_BELOW"
  | "JUMPING_TO_BOTTOM";

export type ScrollFollowEvent =
  | { type: "USER_SCROLL_UP" }
  | { type: "REACHED_BOTTOM" }
  | { type: "CONTENT_APPENDED" }
  | { type: "JUMP_REQUESTED" };

export class ScrollFollowMachine {
  private _state: ScrollFollowState;

  constructor(initial: ScrollFollowState = "FOLLOWING") {
    this._state = initial;
  }

  get state(): ScrollFollowState {
    return this._state;
  }

  get shouldAutoScroll(): boolean {
    return this._state === "FOLLOWING" || this._state === "JUMPING_TO_BOTTOM";
  }

  transition(event: ScrollFollowEvent): ScrollFollowState {
    switch (event.type) {
      case "USER_SCROLL_UP":
        this._state = "USER_PAUSED";
        return this._state;
      case "REACHED_BOTTOM":
        this._state = "FOLLOWING";
        return this._state;
      case "CONTENT_APPENDED":
        if (this._state === "USER_PAUSED") {
          this._state = "NEW_CONTENT_BELOW";
        }
        return this._state;
      case "JUMP_REQUESTED":
        this._state = "JUMPING_TO_BOTTOM";
        return this._state;
    }
  }
}

export interface ScrollSnapshot {
  scrollTop: number;
  isPinnedToBottom: boolean;
}

export interface PrependAnchor {
  transactionId: string;
  firstVisibleId?: string;
  offsetTop: number;
  scrollHeight: number;
  scrollTop: number;
}

export interface UseStickToBottomOptions {
  thresholdPx?: number;
  initialPinned?: boolean;
  jumpBehavior?: ScrollBehavior;
  onScrollStateChange?: (snapshot: ScrollSnapshot) => void;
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
  unpin: () => void;
  notifyContentAppended: () => void;
  capturePrependAnchor: (firstVisibleId?: string, transactionId?: string) => PrependAnchor | null;
  restorePrependAnchor: (anchor: PrependAnchor | null) => void;
  saveScrollSnapshot: () => ScrollSnapshot;
  restoreScrollSnapshot: (snapshot: ScrollSnapshot) => void;
}

function isNearBottom(el: HTMLElement, thresholdPx = 24): boolean {
  return el.scrollHeight - el.scrollTop - el.clientHeight <= thresholdPx;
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

export function useStickToBottom(options: UseStickToBottomOptions = {}): UseStickToBottomResult {
  const thresholdPx = options.thresholdPx ?? 24;
  const initialPinned = options.initialPinned ?? true;
  const defaultJumpBehavior = options.jumpBehavior ?? "smooth";
  const onChangeRef = useRef(options.onScrollStateChange);
  onChangeRef.current = options.onScrollStateChange;

  const machineRef = useRef<ScrollFollowMachine>(
    new ScrollFollowMachine(initialPinned ? "FOLLOWING" : "USER_PAUSED"),
  );
  const [scrollState, setScrollState] = useState<ScrollFollowState>(machineRef.current.state);

  const viewportRef = useRef<HTMLDivElement | null>(null);
  const contentElementRef = useRef<HTMLDivElement | null>(null);
  const [viewportNode, setViewportNode] = useState<HTMLDivElement | null>(null);
  const [contentNode, setContentNode] = useState<HTMLDivElement | null>(null);

  const programmaticGuardRef = useRef(false);
  const guardSeqRef = useRef(0);
  const guardedScrollTopRef = useRef(0);
  const resizeGuardUntilRef = useRef(0);
  const userScrollUpIntentRef = useRef(false);
  const lastScrollTopRef = useRef(0);
  const lastTouchYRef = useRef<number | null>(null);
  const prevScrollHeightRef = useRef(0);
  const prevClientWidthRef = useRef(0);
  const prevClientHeightRef = useRef(0);
  const prependTxCounterRef = useRef(0);

  const emitSnapshot = useCallback(() => {
    const el = viewportRef.current;
    onChangeRef.current?.({
      scrollTop: el ? el.scrollTop : lastScrollTopRef.current,
      isPinnedToBottom: machineRef.current.shouldAutoScroll,
    });
  }, []);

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
    const seq = ++guardSeqRef.current;
    programmaticGuardRef.current = true;
    fn(el);
    guardedScrollTopRef.current = el.scrollTop;
    lastScrollTopRef.current = el.scrollTop;
    prevScrollHeightRef.current = el.scrollHeight;
    scheduleGuardRelease(() => {
      if (guardSeqRef.current === seq) {
        programmaticGuardRef.current = false;
      }
    });
  }, []);

  const unpin = useCallback(() => {
    programmaticGuardRef.current = false;
    userScrollUpIntentRef.current = true;
    dispatch({ type: "USER_SCROLL_UP" });
    emitSnapshot();
  }, [dispatch, emitSnapshot]);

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
      emitSnapshot();
    },
    [defaultJumpBehavior, dispatch, emitSnapshot, runGuardedScroll, thresholdPx],
  );

  const notifyContentAppended = useCallback(() => {
    const el = viewportRef.current;
    if (!el) {
      if (!machineRef.current.shouldAutoScroll) dispatch({ type: "CONTENT_APPENDED" });
      return;
    }
    if (machineRef.current.shouldAutoScroll) {
      runGuardedScroll((target) => {
        target.scrollTop = Math.max(0, target.scrollHeight - target.clientHeight);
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
      prevClientWidthRef.current = node.clientWidth;
      prevClientHeightRef.current = node.clientHeight;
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
    prevClientWidthRef.current = el.clientWidth;
    prevClientHeightRef.current = el.clientHeight;

    const onWheel = (e: WheelEvent) => {
      if (e.deltaY < 0) {
        resizeGuardUntilRef.current = 0;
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
          resizeGuardUntilRef.current = 0;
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
        resizeGuardUntilRef.current = 0;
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
        resizeGuardUntilRef.current = 0;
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
      const now = typeof performance !== "undefined" ? performance.now() : 0;
      const inResizeWindow = now > 0 && now <= resizeGuardUntilRef.current;
      if (programmaticGuardRef.current) {
        if (inResizeWindow || Math.abs(el.scrollTop - guardedScrollTopRef.current) <= 2) {
          lastScrollTopRef.current = el.scrollTop;
          prevScrollHeightRef.current = el.scrollHeight;
          prevClientWidthRef.current = el.clientWidth;
          prevClientHeightRef.current = el.clientHeight;
          return;
        }
        programmaticGuardRef.current = false;
      }
      const prevTop = lastScrollTopRef.current;
      const nextTop = el.scrollTop;
      const distFromBottom = el.scrollHeight - nextTop - el.clientHeight;
      const nearBottom = distFromBottom <= thresholdPx;
      const prevScrollHeight = prevScrollHeightRef.current;
      const scrolledUp = nextTop < prevTop - 2;
      const explicitProgrammaticScrollUp =
        !inResizeWindow &&
        !nearBottom &&
        (scrolledUp || (nextTop <= prevTop && el.scrollHeight <= prevScrollHeight + 1));

      if ((userScrollUpIntentRef.current && nextTop < prevTop - 1 && distFromBottom > 4) || explicitProgrammaticScrollUp) {
        lastScrollTopRef.current = nextTop;
        prevScrollHeightRef.current = el.scrollHeight;
        prevClientWidthRef.current = el.clientWidth;
        prevClientHeightRef.current = el.clientHeight;
        dispatch({ type: "USER_SCROLL_UP" });
        emitSnapshot();
        return;
      }

      const dimsChanged =
        el.clientWidth !== prevClientWidthRef.current ||
        el.clientHeight !== prevClientHeightRef.current;
      const heightShrank = el.scrollHeight < prevScrollHeight - 1;
      const layoutAdjusted = dimsChanged || heightShrank || inResizeWindow;
      if (layoutAdjusted && machineRef.current.shouldAutoScroll && !userScrollUpIntentRef.current) {
        prevClientWidthRef.current = el.clientWidth;
        prevClientHeightRef.current = el.clientHeight;
        prevScrollHeightRef.current = el.scrollHeight;
        runGuardedScroll((target) => {
          target.scrollTop = Math.max(0, target.scrollHeight - target.clientHeight);
        });
        return;
      }
      lastScrollTopRef.current = nextTop;
      prevScrollHeightRef.current = el.scrollHeight;
      prevClientWidthRef.current = el.clientWidth;
      prevClientHeightRef.current = el.clientHeight;

      const scrolledDown = nextTop > prevTop + 1;
      if (nearBottom && (!userScrollUpIntentRef.current || scrolledDown)) {
        userScrollUpIntentRef.current = false;
        dispatch({ type: "REACHED_BOTTOM" });
      }
      emitSnapshot();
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
  }, [dispatch, emitSnapshot, runGuardedScroll, thresholdPx, viewportNode]);

  useEffect(() => {
    const el = viewportNode;
    if (!el) return;

    const handleResize = () => {
      const prevHeight = prevScrollHeightRef.current;
      const nextHeight = el.scrollHeight;
      const widthChanged = el.clientWidth !== prevClientWidthRef.current;
      const clientHeightShrank = el.clientHeight < prevClientHeightRef.current - 1;
      const heightShrank = nextHeight < prevHeight - 1;
      prevScrollHeightRef.current = nextHeight;
      prevClientWidthRef.current = el.clientWidth;
      prevClientHeightRef.current = el.clientHeight;

      if (machineRef.current.shouldAutoScroll) {
        const now = typeof performance !== "undefined" ? performance.now() : 0;
        const inResizeWindow = now > 0 && now <= resizeGuardUntilRef.current;
        if (
          !inResizeWindow &&
          !widthChanged &&
          !clientHeightShrank &&
          !heightShrank &&
          el.scrollTop < lastScrollTopRef.current - 2 &&
          !isNearBottom(el, thresholdPx)
        ) {
          lastScrollTopRef.current = el.scrollTop;
          dispatch({ type: "USER_SCROLL_UP" });
          emitSnapshot();
          return;
        }
        if ((widthChanged || clientHeightShrank || heightShrank) && !userScrollUpIntentRef.current && typeof performance !== "undefined") {
          resizeGuardUntilRef.current = Math.max(resizeGuardUntilRef.current, performance.now() + (widthChanged ? 5000 : 450));
        }
        runGuardedScroll((target) => {
          target.scrollTop = Math.max(0, target.scrollHeight - target.clientHeight);
        });
        if (machineRef.current.state === "JUMPING_TO_BOTTOM" && isNearBottom(el, thresholdPx)) {
          dispatch({ type: "REACHED_BOTTOM" });
        }
      } else if (nextHeight > prevHeight + 1) {
        dispatch({ type: "CONTENT_APPENDED" });
      }
    };

    const onWindowResize = () => {
      if (machineRef.current.shouldAutoScroll && !userScrollUpIntentRef.current) {
        if (typeof performance !== "undefined") {
          resizeGuardUntilRef.current = Math.max(resizeGuardUntilRef.current, performance.now() + 5000);
        }
        prevClientWidthRef.current = el.clientWidth;
        prevClientHeightRef.current = el.clientHeight;
        runGuardedScroll((target) => {
          target.scrollTop = Math.max(0, target.scrollHeight - target.clientHeight);
        });
      }
    };

    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(handleResize) : null;
    if (contentNode) observer?.observe(contentNode);
    observer?.observe(el);
    window.addEventListener("resize", onWindowResize, { passive: true });
    window.addEventListener("orientationchange", onWindowResize, { passive: true });
    window.visualViewport?.addEventListener("resize", onWindowResize, { passive: true });

    return () => {
      observer?.disconnect();
      window.removeEventListener("resize", onWindowResize);
      window.removeEventListener("orientationchange", onWindowResize);
      window.visualViewport?.removeEventListener("resize", onWindowResize);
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
        const node = document.getElementById(resolvedId);
        if (node) {
          offsetTop = node.getBoundingClientRect().top - el.getBoundingClientRect().top;
        }
      } else {
        const vpTop = el.getBoundingClientRect().top;
        const candidates = el.querySelectorAll<HTMLElement>("[id^='studio-turn-'], .live-session-fold");
        for (const candidate of candidates) {
          const rect = candidate.getBoundingClientRect();
          if (rect.bottom > vpTop + 1 && candidate.id) {
            resolvedId = candidate.id;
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
      userScrollUpIntentRef.current = true;
      dispatch({ type: "USER_SCROLL_UP" });
      runGuardedScroll((target) => {
        if (anchor.firstVisibleId) {
          const node = document.getElementById(anchor.firstVisibleId);
          if (node) {
            const currentOffset = node.getBoundingClientRect().top - target.getBoundingClientRect().top;
            target.scrollTop = Math.max(0, target.scrollTop + (currentOffset - anchor.offsetTop));
            return;
          }
        }
        const delta = target.scrollHeight - anchor.scrollHeight;
        target.scrollTop = Math.max(0, anchor.scrollTop + delta);
      });
      emitSnapshot();
    },
    [dispatch, emitSnapshot, runGuardedScroll],
  );

  const saveScrollSnapshot = useCallback((): ScrollSnapshot => {
    const el = viewportRef.current;
    if (
      el &&
      machineRef.current.shouldAutoScroll &&
      el.scrollTop < lastScrollTopRef.current - 2 &&
      !isNearBottom(el, thresholdPx)
    ) {
      dispatch({ type: "USER_SCROLL_UP" });
    }
    return {
      scrollTop: el ? el.scrollTop : lastScrollTopRef.current,
      isPinnedToBottom: machineRef.current.shouldAutoScroll,
    };
  }, [dispatch, thresholdPx]);

  const restoreScrollSnapshot = useCallback(
    (snapshot: ScrollSnapshot) => {
      userScrollUpIntentRef.current = false;
      const el = viewportRef.current;
      const snapshotUnpinned =
        !snapshot.isPinnedToBottom ||
        (snapshot.scrollTop > 0 &&
          el !== null &&
          el.scrollHeight - el.clientHeight - snapshot.scrollTop > thresholdPx);
      if (!snapshotUnpinned) {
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
    [dispatch, runGuardedScroll, thresholdPx],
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
    unpin,
    notifyContentAppended,
    capturePrependAnchor,
    restorePrependAnchor,
    saveScrollSnapshot,
    restoreScrollSnapshot,
  };
}
