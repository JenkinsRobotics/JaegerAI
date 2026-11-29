import { useEffect, useRef, useState, type RefObject } from 'react';
import type { Topic } from './topics.ts';

export function TopicRail({ topics, list, jump }: { topics: Topic[]; list: RefObject<HTMLDivElement>; jump: (index: number) => void }) {
  const [active, setActive] = useState(0), [preview, setPreview] = useState<number | null>(null);
  const rail = useRef<HTMLDivElement>(null);
  const count = topics.length;
  const current = Math.min(Math.max(0, count - 1), preview ?? active);
  useEffect(() => {
    const el = list.current;
    if (!el || !count) return;
    const update = () => {
      if (el.scrollTop + el.clientHeight >= el.scrollHeight - 2) { setActive(count - 1); return; }
      const cutoff = el.getBoundingClientRect().top + 32;
      let index = 0;
      for (let i = 1; i < count; i++) {
        const anchor = el.querySelector<HTMLElement>(`[data-turn="${topics[i].start}"]`);
        if (!anchor) continue;
        if (anchor.getBoundingClientRect().top > cutoff) break;
        index = i;
      }
      setActive(index);
    };
    update();
    el.addEventListener('scroll', update, {passive:true});
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => { el.removeEventListener('scroll', update); observer.disconnect(); };
  }, [list, topics, count]);
  function choose(i: number) { setPreview(null); jump(topics[i].start); }
  function position(y: number) {
    const r = rail.current!.getBoundingClientRect();
    return Math.max(0, Math.min(count - 1, Math.floor((y - r.top) / r.height * count)));
  }
  if (!count) return null;
  return <div className="topic-gutter"><div ref={rail} className="topic-rail" role="slider" tabIndex={0}
    aria-label="Conversation topics" aria-orientation="vertical" aria-valuemin={1} aria-valuemax={count}
    aria-valuenow={current+1} aria-valuetext={topics[current].title}
    onPointerDown={e => { if (e.button !== 0) return; e.currentTarget.setPointerCapture(e.pointerId); setPreview(position(e.clientY)); }}
    onPointerMove={e => setPreview(position(e.clientY))}
    onPointerUp={e => { if (e.currentTarget.hasPointerCapture(e.pointerId)) choose(position(e.clientY)); }}
    onPointerCancel={() => setPreview(null)} onPointerLeave={e => { if (!e.currentTarget.hasPointerCapture(e.pointerId)) setPreview(null); }}
    onBlur={() => setPreview(null)}
    onKeyDown={e => {
      if (e.key === 'Escape') { setPreview(null); return; }
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); choose(current); return; }
      const i = {ArrowDown:current+1, ArrowUp:current-1, Home:0, End:count-1}[e.key];
      if (i !== undefined) { e.preventDefault(); setPreview(Math.max(0, Math.min(count-1,i))); }
    }}>
    {topics.map((t,i) => <span key={t.start} className={i === current ? 'selected' : ''}/>)}
    {preview !== null && <div className="topic-tip" style={{top:`clamp(36px, ${(current+.5)/count*100}%, calc(100% - 36px))`}}>
      <small>Topic {current+1} of {count} · {topics[current].turns} {topics[current].turns === 1 ? 'turn' : 'turns'}</small>
      <strong>{topics[current].title}</strong>
    </div>}
  </div></div>;
}
