/** Views sharing one row. Resizing preserves the widths of all other panes. */
import { useEffect, useRef, useState, type PointerEvent, type ReactNode } from "react";
export type Pane = { id: string; title: string; content: ReactNode };
const MIN = 0.15;
export function Panes({ id, panes }: { id: string; panes: Pane[] }) {
  const key = `panes-${id}`;
  const [weights, setWeights] = useState<Record<string, number>>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(key) || "{}");
      return saved && typeof saved === "object" && !Array.isArray(saved)
        ? Object.fromEntries(Object.entries(saved).filter((entry): entry is [string, number] => typeof entry[1] === "number" && Number.isFinite(entry[1]) && entry[1] > 0)) : {};
    } catch { return {}; }
  });
  const row = useRef<HTMLDivElement>(null), release = useRef<(() => void) | undefined>(undefined);
  useEffect(() => () => release.current?.(), []);
  const weight = (pane: Pane) => weights[pane.id] ?? 1;
  const total = panes.reduce((sum, pane) => sum + weight(pane), 0);
  const resized = (left: Pane, right: Pane, amount: number) => {
    const a = weight(left), b = weight(right), least = Math.min(total * MIN, (a + b) / 2);
    const shift = Math.max(least - a, Math.min(b - least, amount));
    return { ...weights, [left.id]: a + shift, [right.id]: b - shift };
  };
  const save = (next: Record<string, number>) => {
    try { localStorage.setItem(key, JSON.stringify(next)); } catch { /* device preference */ }
  };
  const drag = (left: Pane, right: Pane) => (down: PointerEvent<HTMLDivElement>) => {
    down.preventDefault(); release.current?.();
    const width = row.current?.clientWidth || 1, start = down.clientX, bar = down.currentTarget;
    bar.focus(); bar.setPointerCapture(down.pointerId);
    let next = weights;
    const move = (e: globalThis.PointerEvent) => {
      next = resized(left, right, ((e.clientX - start) / width) * total); setWeights(next);
    };
    const up = () => {
      bar.removeEventListener("pointermove", move); bar.removeEventListener("lostpointercapture", up);
      bar.removeEventListener("pointerup", up); bar.removeEventListener("pointercancel", up);
      if (bar.hasPointerCapture(down.pointerId)) bar.releasePointerCapture(down.pointerId);
      save(next); release.current = undefined;
    };
    release.current = up;
    bar.addEventListener("pointermove", move); bar.addEventListener("pointerup", up);
    bar.addEventListener("pointercancel", up); bar.addEventListener("lostpointercapture", up);
  };
  return <div className="panes" ref={row}>
    {panes.map((pane, i) => <div key={pane.id} className="pane-slot" style={{ flex: `${weight(pane)} 1 0` }}>
      {i ? <div className="pane-split" role="separator" tabIndex={0} aria-orientation="vertical"
        aria-valuenow={Math.round(weight(panes[i - 1]) / total * 100)} aria-valuemin={0} aria-valuemax={100}
        aria-label={`Resize ${panes[i - 1].title} and ${pane.title}`} onPointerDown={drag(panes[i - 1], pane)}
        onKeyDown={e => {
          if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
          e.preventDefault(); const next = resized(panes[i - 1], pane, total * (e.key === "ArrowRight" ? .03 : -.03));
          setWeights(next); save(next);
        }} /> : null}
      <section className="pane" aria-label={pane.title}><div className="pane-body">{pane.content}</div></section>
    </div>)}
  </div>;
}
