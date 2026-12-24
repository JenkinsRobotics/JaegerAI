import type { SplitDirection } from './model.ts';

/** Return the next splitter ratio, or null if the key does not apply. */
export function splitKeyRatio(key: string, ratio: number, direction: SplitDirection, shift = false): number | null {
  const step = shift ? 0.1 : 0.04;
  if (key === 'Home') return 0.15;
  if (key === 'End') return 0.85;
  if (direction === 'horizontal') {
    if (key === 'ArrowLeft') return ratio - step;
    if (key === 'ArrowRight') return ratio + step;
  } else {
    if (key === 'ArrowUp') return ratio - step;
    if (key === 'ArrowDown') return ratio + step;
  }
  return null;
}
