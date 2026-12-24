import { useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import type { SplitDirection } from './model.ts';

type Props = {
  splitId: string;
  direction: SplitDirection;
  ratio: number;
  containerRef: React.RefObject<HTMLDivElement | null>;
  onResize: (splitId: string, ratio: number) => void;
  onResetRatio?: (splitId: string) => void;
};

/**
 * Pointer-capture + keyboard-accessible splitter between two recursive Workbench branches.
 * Double-click resets to balanced ratio (0.5). Arrow keys step by 4%.
 */
export function SplitHandle({ splitId, direction, ratio, containerRef, onResize, onResetRatio }: Props) {
  const [dragging, setDragging] = useState(false);
  const startRef = useRef<{ pos: number; size: number; ratio: number } | null>(null);

  function onPointerDown(e: PointerEvent<HTMLButtonElement>) {
    if (e.button !== 0) return;
    const container = containerRef.current;
    if (!container) return;
    const rect = container.getBoundingClientRect();
    const size = direction === 'horizontal' ? rect.width : rect.height;
    if (size <= 0) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    startRef.current = {
      pos: direction === 'horizontal' ? e.clientX : e.clientY,
      size,
      ratio,
    };
    setDragging(true);
  }

  function onPointerMove(e: PointerEvent<HTMLButtonElement>) {
    if (!startRef.current || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
    const current = direction === 'horizontal' ? e.clientX : e.clientY;
    const delta = (current - startRef.current.pos) / startRef.current.size;
    onResize(splitId, startRef.current.ratio + delta);
  }

  function endDrag() {
    startRef.current = null;
    setDragging(false);
  }

  function onKeyDown(e: KeyboardEvent<HTMLButtonElement>) {
    const step = e.shiftKey ? 0.1 : 0.04;
    if (direction === 'horizontal') {
      if (e.key === 'ArrowLeft') { e.preventDefault(); onResize(splitId, ratio - step); }
      else if (e.key === 'ArrowRight') { e.preventDefault(); onResize(splitId, ratio + step); }
    } else {
      if (e.key === 'ArrowUp') { e.preventDefault(); onResize(splitId, ratio - step); }
      else if (e.key === 'ArrowDown') { e.preventDefault(); onResize(splitId, ratio + step); }
    }
    if (e.key === 'Home') { e.preventDefault(); onResize(splitId, 0.25); }
    if (e.key === 'End') { e.preventDefault(); onResize(splitId, 0.75); }
  }

  return (
    <button
      type="button"
      role="separator"
      aria-orientation={direction === 'horizontal' ? 'vertical' : 'horizontal'}
      aria-label={direction === 'horizontal' ? 'Resize horizontal split' : 'Resize vertical split'}
      aria-valuenow={Math.round(ratio * 100)}
      aria-valuemin={15}
      aria-valuemax={85}
      className="jg-wb-splitter"
      data-direction={direction}
      data-dragging={dragging || undefined}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={endDrag}
      onPointerCancel={endDrag}
      onLostPointerCapture={endDrag}
      onDoubleClick={() => onResetRatio?.(splitId)}
      onKeyDown={onKeyDown}
    />
  );
}
