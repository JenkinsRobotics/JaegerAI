// A bitmap drawn as a grid to paint on: press to flip a pixel, drag to carry that same change across others.
import { useRef, useState, type KeyboardEvent } from 'react';
import { lit, set, type Bitmap } from './bitmap.ts';

export function Pixels({ bitmap, onChange }: { bitmap: Bitmap; onChange: (b: Bitmap) => void }) {
  const [focused, setFocused] = useState(0);
  const current = useRef(bitmap);
  current.current = bitmap;
  const painting = useRef<boolean | null>(null);
  const cell = Math.max(4, Math.min(22, Math.floor(640 / bitmap.width)));
  const count = bitmap.width * bitmap.height;
  const keyboard = (event: KeyboardEvent<HTMLDivElement>) => {
    const target = event.target as HTMLElement;
    if (target.dataset.pixel === undefined) return;
    const index = Number(target.dataset.pixel);
    const rowStart = index - index % bitmap.width;
    const rowEnd = rowStart + bitmap.width - 1;
    const destinations: Record<string, number> = {
      ArrowLeft: Math.max(rowStart, index - 1),
      ArrowRight: Math.min(rowEnd, index + 1),
      ArrowUp: index >= bitmap.width ? index - bitmap.width : index,
      ArrowDown: index + bitmap.width < count ? index + bitmap.width : index,
      Home: rowStart,
      End: rowEnd,
    };
    if (!Object.hasOwn(destinations, event.key)) return;
    event.preventDefault();
    event.currentTarget.querySelector<HTMLButtonElement>(`[data-pixel="${destinations[event.key]}"]`)?.focus();
  };
  const change = (index: number, on: boolean) => {
    const x = index % bitmap.width, y = Math.floor(index / bitmap.width);
    if (lit(current.current, x, y) === on) return;
    current.current = set(current.current, x, y, on);
    onChange(current.current);
  };
  return (
    <div className="pixels" role="group" aria-label={`${bitmap.width} by ${bitmap.height} bitmap`} aria-description="Use the arrow keys to move and Space or Enter to toggle a pixel."
      style={{ gridTemplateColumns: `repeat(${bitmap.width}, ${cell}px)`, ['--cell' as string]: `${cell}px` }}
      onKeyDown={keyboard}
      onPointerMove={event => {
        if (painting.current === null || !event.isPrimary) return;
        // Touch captures the initial button. Paint the cell under the finger.
        const target = event.pointerType === 'mouse' ? event.target as Element
          : event.currentTarget.ownerDocument.elementFromPoint(event.clientX, event.clientY);
        const pixel = target?.closest<HTMLButtonElement>('button[data-pixel]');
        if (pixel && event.currentTarget.contains(pixel)) change(Number(pixel.dataset.pixel), painting.current);
      }}
      onPointerUp={() => { painting.current = null; }} onPointerCancel={() => { painting.current = null; }} onPointerLeave={() => { painting.current = null; }}>
      {Array.from({ length: count }, (_, index) => {
        const x = index % bitmap.width, y = Math.floor(index / bitmap.width);
        return <button key={index} type="button" data-pixel={index} tabIndex={index === Math.min(focused, count - 1) ? 0 : -1}
          aria-label={`Row ${y + 1}, column ${x + 1}`} aria-pressed={lit(bitmap, x, y)}
          onFocus={() => setFocused(index)}
          onClick={event => { if (event.detail === 0) change(index, !lit(current.current, x, y)); }}
          onPointerDown={event => {
            if (event.button !== 0 || !event.isPrimary) return;
            painting.current = !lit(current.current, x, y);
            change(index, painting.current);
          }}
        />;
      })}
    </div>
  );
}
