// Match _canonical_ws's aiohttp max_msg_size (12 MiB exclusive) and MAX_RUN_IMAGE_BYTES (6 MiB decoded).
export const FRAME_LIMIT = 12 * 1024 * 1024;
const PER_IMAGE_LIMIT = 7_500_000;
const GATEWAY_NATIVE_RE = /^data:image\/(jpeg|jpg|png|webp|gif);base64,/i;
const tooLarge = 'Photos do not fit this message. Try fewer photos or a smaller JPEG.';

function needsTranscode(src: string, budget: number): boolean {
  return !GATEWAY_NATIVE_RE.test(src) || src.length > budget;
}

async function reducePhoto(src: string, budget: number): Promise<string> {
  if (!needsTranscode(src, budget)) return src;
  if (!/^data:image\/[a-z0-9.+-]+;base64,/i.test(src)) throw Error(tooLarge);
  if (typeof Image === 'undefined' || typeof document === 'undefined') return src;
  const image = new Image();
  image.src = src;
  try { await image.decode(); } catch { throw Error('Cannot decode this photo. Export it as JPEG and try again.'); }
  const canvas = document.createElement('canvas');
  try {
    const ctx = canvas.getContext('2d');
    if (!ctx) throw Error(tooLarge);
    const longest = Math.max(image.naturalWidth, image.naturalHeight);
    for (let edge = Math.min(longest, 2560); edge >= 256; edge *= 0.75) {
      canvas.width = Math.max(1, Math.round(image.naturalWidth * edge / longest));
      canvas.height = Math.max(1, Math.round(image.naturalHeight * edge / longest));
      ctx.fillStyle = '#fff';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
      const result = canvas.toDataURL('image/jpeg', 0.85);
      if (result.startsWith('data:image/jpeg;base64,') && result.length <= budget) return result;
    }
    throw Error(tooLarge);
  } finally { canvas.width = canvas.height = 0; }
}

export async function fitPhotos(prompt: string, images: string[]): Promise<string[]> {
  if (!images.length) return images;
  const available = FRAME_LIMIT - 4096 - new TextEncoder().encode(JSON.stringify(prompt)).length;
  const totalTooBig = images.reduce((sum, src) => sum + src.length, 0) > available;
  const anyNeedsWork = totalTooBig || images.some((src) => needsTranscode(src, PER_IMAGE_LIMIT));
  if (!anyNeedsWork) return images;
  const budget = Math.min(PER_IMAGE_LIMIT, Math.floor(available / images.length));
  if (budget < 16384) throw Error(tooLarge);
  const fitted: string[] = [];
  for (const src of images) fitted.push(await reducePhoto(src, budget));
  return fitted;
}
