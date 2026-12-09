import { useEffect, useMemo, useRef, useState, type RefObject } from "react";
import type { Turn } from "../types";

export type StudioCheckpoint = {
  id: string;
  message_id: number;
  title: string;
  summary: string;
  pinned: boolean;
  project: string;
};

type RailItem = {
  id: string;
  turnId: number;
  messageId?: number;
  title: string;
  summary: string;
  project: string;
  pinned: boolean;
};

/** Nexus-style vertical tick-mark checkpoint scroll wheel for Studio Chat. */
export function StudioTopicRail({
  history,
  hiddenBefore,
  checkpoints,
  syncing,
  list,
  onRevealTurn,
  onBeforeJump,
  onTogglePin,
  onRefresh,
}: {
  history: Turn[];
  hiddenBefore: number;
  checkpoints: StudioCheckpoint[];
  syncing?: boolean;
  list: RefObject<HTMLDivElement | null>;
  onRevealTurn?: (turnId: number) => void;
  onBeforeJump?: (turnId: number) => void;
  onTogglePin?: (messageId: number) => void;
  onRefresh?: () => void;
}) {
  const [active, setActive] = useState(0);
  const [preview, setPreview] = useState<number | null>(null);
  const rail = useRef<HTMLDivElement>(null);
  const hideTimer = useRef<number | null>(null);

  const items = useMemo<RailItem[]>(() => {
    const visible = history.filter(t => t.id > hiddenBefore);
    if (!visible.length) return [];

    // Map Gateway smart/pinned checkpoints onto loaded turns while keeping every visible turn tick reachable.
    const checkpointByTurn = new Map<number, StudioCheckpoint>();
    for (const c of checkpoints) {
      const turn = visible.find(t => t.id === c.message_id || t.user_message_ids?.includes(c.message_id));
      if (turn && !checkpointByTurn.has(turn.id)) {
        checkpointByTurn.set(turn.id, c);
      }
    }
    return visible.map(t => {
      const c = checkpointByTurn.get(t.id);
      if (c) {
        return {
          id: c.id,
          turnId: t.id,
          messageId: c.message_id,
          title: c.title || t.user.slice(0, 64) || "Checkpoint",
          summary: c.summary || "",
          project: c.project || "Checkpoint",
          pinned: !!c.pinned,
        };
      }
      return {
        id: `turn-${t.id}`,
        turnId: t.id,
        messageId: t.user_message_ids?.[0],
        title: (t.user || "Turn").trim().replace(/\s+/g, " ").slice(0, 64),
        summary: "",
        project: "Turn",
        pinned: false,
      };
    });
  }, [history, hiddenBefore, checkpoints]);

  const count = items.length;
  const current = Math.min(Math.max(0, count - 1), preview ?? active);

  const cancelHide = () => {
    if (hideTimer.current !== null) {
      window.clearTimeout(hideTimer.current);
      hideTimer.current = null;
    }
  };
  const scheduleHide = () => {
    cancelHide();
    hideTimer.current = window.setTimeout(() => setPreview(null), 260);
  };

  useEffect(() => () => cancelHide(), []);

  useEffect(() => {
    const el = list.current;
    if (!el || !count) return;
    let rafId: number | null = null;
    const update = () => {
      rafId = null;
      if (el.scrollTop + el.clientHeight >= el.scrollHeight - 2) {
        setActive(count - 1);
        return;
      }
      const cutoff = el.getBoundingClientRect().top + 48;
      let index = 0;
      for (let i = 0; i < count; i++) {
        const anchor = document.getElementById(`studio-turn-${items[i].turnId}`);
        if (!anchor) continue;
        if (anchor.getBoundingClientRect().top > cutoff) break;
        index = i;
      }
      setActive(index);
    };
    const schedule = () => {
      if (rafId !== null) return;
      rafId = requestAnimationFrame(update);
    };
    update();
    el.addEventListener("scroll", schedule, { passive: true });
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(schedule) : null;
    observer?.observe(el);
    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      el.removeEventListener("scroll", schedule);
      observer?.disconnect();
    };
  }, [list, items, count]);

  function jumpTo(i: number, behavior: ScrollBehavior = "smooth") {
    cancelHide();
    setPreview(null);
    const target = items[i];
    if (!target) return;
    setActive(i);
    onBeforeJump?.(target.turnId);
    const id = `studio-turn-${target.turnId}`;
    if (!document.getElementById(id)) onRevealTurn?.(target.turnId);
    document.getElementById(id)?.scrollIntoView({ behavior, block: "start" });
  }

  function position(y: number) {
    const r = rail.current!.getBoundingClientRect();
    if (!r.height) return 0;
    return Math.max(0, Math.min(count - 1, Math.floor(((y - r.top) / r.height) * count)));
  }

  if (!count) return null;
  const shown = items[current];

  return (
    <div className="topic-gutter" onPointerEnter={cancelHide} onPointerLeave={scheduleHide}>
      <div
        ref={rail}
        className="topic-rail"
        role="slider"
        tabIndex={0}
        aria-label="Smart checkpoints"
        aria-orientation="vertical"
        aria-valuemin={1}
        aria-valuemax={count}
        aria-valuenow={current + 1}
        aria-valuetext={shown.title}
        onPointerDown={e => {
          if (e.button !== 0) return;
          cancelHide();
          e.currentTarget.setPointerCapture?.(e.pointerId);
          setPreview(position(e.clientY));
        }}
        onPointerMove={e => {
          cancelHide();
          setPreview(position(e.clientY));
        }}
        onPointerUp={e => {
          if (e.currentTarget.hasPointerCapture?.(e.pointerId)) {
            jumpTo(position(e.clientY));
          }
        }}
        onPointerCancel={() => setPreview(null)}
        onKeyDown={e => {
          if (e.key === "Escape") {
            setPreview(null);
            return;
          }
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            jumpTo(current, "auto");
            return;
          }
          const next = { ArrowDown: current + 1, ArrowUp: current - 1, Home: 0, End: count - 1 }[e.key];
          if (next !== undefined) {
            e.preventDefault();
            setPreview(Math.max(0, Math.min(count - 1, next)));
          }
        }}
      >
        {items.map((item, i) => (
          <span
            key={item.id}
            className={`${i === current ? "selected" : ""}${item.pinned ? " pinned" : ""}`}
          />
        ))}
      </div>

      {preview !== null && shown ? (
        <div
          className="topic-tip interactive"
          style={{ top: `clamp(52px, ${((current + 0.5) / count) * 100}%, calc(100% - 52px))` }}
          onPointerEnter={cancelHide}
          onPointerLeave={scheduleHide}
        >
          <div className="topic-tip-head">
            <span className="topic-project-badge">{shown.project}</span>
            <small>{current + 1}/{count}</small>
          </div>
          <button type="button" className="topic-tip-jump" onClick={() => jumpTo(current)}>
            <strong>{shown.title}</strong>
            {shown.summary && shown.summary !== shown.title ? (
              <span className="topic-tip-summary">{shown.summary}</span>
            ) : null}
          </button>
          <div className="topic-tip-actions">
            {onTogglePin && shown.messageId ? (
              <button
                type="button"
                className={`topic-tip-btn${shown.pinned ? " pinned" : ""}`}
                onClick={e => {
                  e.stopPropagation();
                  onTogglePin(shown.messageId!);
                }}
                title={shown.pinned ? "Remove pinned checkpoint" : "Keep this checkpoint permanently"}
              >
                <span>{shown.pinned ? "★ Kept" : "☆ Keep"}</span>
              </button>
            ) : null}
            {onRefresh ? (
              <button
                type="button"
                className="topic-tip-btn"
                disabled={syncing}
                onClick={e => {
                  e.stopPropagation();
                  onRefresh();
                }}
                title="Refresh AI smart checkpoints"
              >
                <span>{syncing ? "Updating…" : "↻ Sync AI"}</span>
              </button>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
