// Match _canonical_ws's aiohttp max_msg_size (12 MiB exclusive) after JSON encoding.
export const FRAME_LIMIT = 12 * 1024 * 1024;
const tooLarge = 'Photos do not fit this message. Try fewer photos or a smaller JPEG.';

async function reducePhoto(src: string, budget: number): Promise<string> {
  if (src.length <= budget) return src;
  if (!/^data:image\/(jpeg|png|webp|heic|heif);base64,/i.test(src)) throw Error(tooLarge);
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
  if (images.reduce((sum, src) => sum + src.length, 0) <= available) return images;
  const budget = Math.floor(available / images.length);
  if (budget < 16384) throw Error(tooLarge);
  const fitted: string[] = [];
  for (const src of images) fitted.push(await reducePhoto(src, budget));
  return fitted;
}
