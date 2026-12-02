// A packed monochrome bitmap, as the engine's bitmap player reads it: rows of bytes, the leftmost pixel in the high bit.
export type Bitmap = { type: 'monochrome_packed'; width: number; height: number; data: number[] };

export const perRow = (width: number) => Math.ceil(width / 8);
export const blank = (width: number, height: number): Bitmap => ({ type: 'monochrome_packed', width, height, data: new Array(perRow(width) * height).fill(0) });
export const lit = (b: Bitmap, x: number, y: number) => ((b.data[y * perRow(b.width) + (x >> 3)] ?? 0) >> (7 - (x & 7)) & 1) === 1;
export function set(b: Bitmap, x: number, y: number, on: boolean): Bitmap {
  const data = b.data.slice(), at = y * perRow(b.width) + (x >> 3), bit = 1 << (7 - (x & 7));
  data[at] = on ? data[at] | bit : data[at] & ~bit;
  return { ...b, data };
}
/** The file's text as a bitmap, or null when it is not one this editor can draw. */
export function read(text: string): Bitmap | null {
  try {
    const b = JSON.parse(text);
    return b?.type === 'monochrome_packed' && b.width > 0 && b.height > 0 && Array.isArray(b.data) && b.data.length === perRow(b.width) * b.height ? b : null;
  } catch { return null; }
}
export const write = (b: Bitmap) => JSON.stringify(b, null, 2) + '\n';
