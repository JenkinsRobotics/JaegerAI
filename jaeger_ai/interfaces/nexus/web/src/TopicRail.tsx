import { useEffect, useRef, useState, type RefObject } from 'react';
import { Bookmark, RefreshCw } from 'lucide-react';
import type { Topic } from './topics.ts';

export function TopicRail({
  topics,
  activeProject,
  syncing,
  list,
  jump,
  onTogglePin,
  onRefresh,
}: {
  topics: Topic[];
  activeProject?: string;
  syncing?: boolean;
  list: RefObject<HTMLDivElement>;
  jump: (topic: Topic) => void;
  onTogglePin?: (topic: Topic) => void;
  onRefresh?: () => void;
}) {
  const [active, setActive] = useState(0);
  const [preview, setPreview] = useState<number | null>(null);
  const rail = useRef<HTMLDivElement>(null);
  const hideTimer = useRef<number | null>(null);
  const count = topics.length;
  const current = Math.min(Math.max(0, count - 1), preview ?? active);

  const cancelHide = () => {
    if (hideTimer.current) {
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
    const update = () => {
      if (el.scrollTop + el.clientHeight >= el.scrollHeight - 2) { setActive(count - 1); return; }
      const cutoff = el.getBoundingClientRect().top + 32;
      let index = 0;
      for (let i = 0; i < count; i++) {
        const t = topics[i];
        if (t.start < 0) continue;
        const anchor = el.querySelector<HTMLElement>(`[data-turn="${t.start}"]`);
        if (!anchor) continue;
        if (anchor.getBoundingClientRect().top > cutoff) break;
        index = i;
      }
      setActive(index);
    };
    update();
    el.addEventListener('scroll', update, { passive: true });
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => { el.removeEventListener('scroll', update); observer.disconnect(); };
  }, [list, topics, count]);

  function choose(i: number) {
    cancelHide();
    setPreview(null);
    if (topics[i]) jump(topics[i]);
  }
  function position(y: number) {
    const r = rail.current!.getBoundingClientRect();
    return Math.max(0, Math.min(count - 1, Math.floor((y - r.top) / r.height * count)));
  }

  if (!count) return null;
  const shown = topics[current];

  return (
    <div className="topic-gutter" onPointerEnter={cancelHide} onPointerLeave={scheduleHide}>
      <div
        ref={rail}
        className="topic-rail"
        role="slider"
        tabIndex={0}
        aria-label={activeProject ? `Smart checkpoints · ${activeProject}` : 'Smart checkpoints'}
        aria-orientation="vertical"
        aria-valuemin={1}
        aria-valuemax={count}
        aria-valuenow={current + 1}
        aria-valuetext={shown.title}
        onPointerDown={e => {
          if (e.button !== 0) return;
          cancelHide();
          e.currentTarget.setPointerCapture(e.pointerId);
          setPreview(position(e.clientY));
        }}
        onPointerMove={e => {
          cancelHide();
          setPreview(position(e.clientY));
        }}
        onPointerUp={e => {
          if (e.currentTarget.hasPointerCapture(e.pointerId)) choose(position(e.clientY));
        }}
        onPointerCancel={() => setPreview(null)}
        onKeyDown={e => {
          if (e.key === 'Escape') { setPreview(null); return; }
          if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); choose(current); return; }
          const i = { ArrowDown: current + 1, ArrowUp: current - 1, Home: 0, End: count - 1 }[e.key];
          if (i !== undefined) { e.preventDefault(); setPreview(Math.max(0, Math.min(count - 1, i))); }
        }}
      >
        {topics.map((t, i) => (
          <span
            key={t.id ?? `${t.messageId ?? t.start}-${i}`}
            className={`${i === current ? 'selected' : ''}${t.pinned ? ' pinned' : ''}`}
          />
        ))}
      </div>
      {preview !== null && shown ? (
        <div
          className="topic-tip interactive"
          style={{ top: `clamp(52px, ${(current + 0.5) / count * 100}%, calc(100% - 52px))` }}
          onPointerEnter={cancelHide}
          onPointerLeave={scheduleHide}
        >
          <div className="topic-tip-head">
            <span className="topic-project-badge">{shown.project || activeProject || 'Checkpoint'}</span>
            <small>{current + 1}/{count} · {shown.turns} {shown.turns === 1 ? 'turn' : 'turns'}</small>
          </div>
          <button type="button" className="topic-tip-jump" onClick={() => choose(current)}>
            <strong>{shown.title}</strong>
            {shown.summary && shown.summary !== shown.title ? <span className="topic-tip-summary">{shown.summary}</span> : null}
          </button>
          <div className="topic-tip-actions">
            {onTogglePin && shown.messageId ? (
              <button
                type="button"
                className={`topic-tip-btn${shown.pinned ? ' pinned' : ''}`}
                onClick={e => { e.stopPropagation(); onTogglePin(shown); }}
                title={shown.pinned ? 'Remove pinned checkpoint' : 'Keep this checkpoint permanently'}
              >
                <Bookmark size={12} aria-hidden="true" />
                <span>{shown.pinned ? 'Kept' : 'Keep'}</span>
              </button>
            ) : null}
            {onRefresh ? (
              <button
                type="button"
                className="topic-tip-btn"
                disabled={syncing}
                onClick={e => { e.stopPropagation(); onRefresh(); }}
                title="Refresh AI smart checkpoints"
              >
                <RefreshCw size={12} className={syncing ? 'spin' : ''} aria-hidden="true" />
                <span>{syncing ? 'Updating…' : 'Sync AI'}</span>
              </button>
            ) : null}
            {shown.start < 0 ? <small className="topic-older-tag">Click to load older</small> : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
