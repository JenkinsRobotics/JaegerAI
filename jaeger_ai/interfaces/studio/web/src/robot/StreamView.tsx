// A stream, painted pixel for pixel: the same wire frames a display driver reads (8 bytes: width, height, frame
// number; then three bytes a pixel). `order` is the colour order of those bytes, so a panel's stream shows true.
import { useEffect, useRef, useState } from 'react';
import './stream.css';

const RETRY_MS = 1500;

async function* frames(url: string, signal: AbortSignal) {
  const reply = await fetch(url, { signal });
  if (!reply.ok || !reply.body) throw new Error((await reply.json().catch(() => ({}))).error ?? 'There is no stream to show.');
  const reader = reply.body.getReader();
  let held = new Uint8Array(0);
  const need = async (n: number) => {
    while (held.length < n) {
      const { done, value } = await reader.read();
      if (done || !value) return null;
      const joined = new Uint8Array(held.length + value.length); joined.set(held); joined.set(value, held.length); held = joined;
    }
    const part = held.slice(0, n); held = held.slice(n); return part;
  };
  try { for (;;) {
    const head = await need(8); if (!head) return;
    const v = new DataView(head.buffer), width = v.getUint16(0, true), height = v.getUint16(2, true);
    if (width > 4096 || height > 4096) throw new Error('Invalid stream dimensions');
    const bytes = await need(width * height * 3); if (!bytes) return;
    yield { width, height, bytes };
  } } finally { await reader.cancel().catch(() => undefined); reader.releaseLock(); }
}

export function usePageVisible() {
  const [visible, setVisible] = useState(!document.hidden);
  useEffect(() => {
    const update = () => setVisible(!document.hidden);
    document.addEventListener('visibilitychange', update);
    return () => document.removeEventListener('visibilitychange', update);
  }, []);
  return visible;
}

export function StreamView({ url, order = 'RGB', label }: { url: string; order?: string; label: string }) {
  const visible = usePageVisible();
  const canvas = useRef<HTMLCanvasElement>(null);
  const [note, setNote] = useState('Waiting for the stream…');
  useEffect(() => {
    if (!visible) return;
    const stop = new AbortController(), at = [order.indexOf('R'), order.indexOf('G'), order.indexOf('B')];
    (async () => {
      while (!stop.signal.aborted) {            // a stream that ends (the app restarted, a setting changed its size) is read again
        try {
          for await (const { width, height, bytes } of frames(url, stop.signal)) {
            const c = canvas.current; if (!c || !width) continue;
            if (c.width !== width || c.height !== height) { c.width = width; c.height = height; }
            const g = c.getContext('2d')!, image = g.createImageData(width, height), px = image.data;
            for (let i = 0, o = 0; i < bytes.length; i += 3, o += 4) { px[o] = bytes[i + at[0]]; px[o + 1] = bytes[i + at[1]]; px[o + 2] = bytes[i + at[2]]; px[o + 3] = 255; }
            g.putImageData(image, 0, 0); setNote(`${width} × ${height}`);
          }
          if (!stop.signal.aborted) setNote('The stream ended. Connecting again…');
        } catch (e) { if (!stop.signal.aborted) setNote(e instanceof Error ? e.message : String(e)); }
        await new Promise(resolve => setTimeout(resolve, RETRY_MS));
      }
    })();
    return () => stop.abort();
  }, [url, order, visible]);
  return <figure className="stream-view"><canvas ref={canvas} aria-label={label} /><figcaption>{note}</figcaption></figure>;
}
