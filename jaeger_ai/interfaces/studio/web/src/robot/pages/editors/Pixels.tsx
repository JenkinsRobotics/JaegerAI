// A bitmap drawn as a grid to paint on: press to flip a pixel, drag to carry that same change across others.
import { useRef } from 'react';
import { lit, set, type Bitmap } from './bitmap.ts';

export function Pixels({ bitmap, onChange }: { bitmap: Bitmap; onChange: (b: Bitmap) => void }) {
  const painting = useRef<boolean | null>(null);
  const cell = Math.max(4, Math.min(22, Math.floor(640 / bitmap.width)));
  const at = (e: React.PointerEvent) => { const d = (e.target as HTMLElement).dataset; return d.x === undefined ? null : [+d.x, +d.y!] as const; };
  const paint = (e: React.PointerEvent) => { const p = at(e); if (p && painting.current !== null && lit(bitmap, p[0], p[1]) !== painting.current) onChange(set(bitmap, p[0], p[1], painting.current)); };
  return (
    <div className="pixels" role="img" aria-label={`${bitmap.width} by ${bitmap.height} bitmap`} style={{ gridTemplateColumns: `repeat(${bitmap.width}, ${cell}px)`, ['--cell' as string]: `${cell}px` }}
      onPointerDown={e => { const p = at(e); if (!p) return; painting.current = !lit(bitmap, p[0], p[1]); paint(e); }}
      onPointerMove={paint} onPointerUp={() => { painting.current = null; }} onPointerLeave={() => { painting.current = null; }}>
      {Array.from({ length: bitmap.width * bitmap.height }, (_, i) => { const x = i % bitmap.width, y = Math.floor(i / bitmap.width); return <i key={i} data-x={x} data-y={y} className={lit(bitmap, x, y) ? 'on' : ''} />; })}
    </div>
  );
}
