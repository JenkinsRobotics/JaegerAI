import { useEffect, useRef, useState } from 'react';

type Item = { id: string; filename: string; preview_url: string; size_bytes: number };
const cap = 24 * 1024 * 1024;
const supported = /\.(jpe?g|png|webp|gif|heic|heif|bmp|avif|mp4|mov|m4v|webm|mkv|mp3|m4a|wav|ogg|aac|flac|md|txt|json|csv|py|ts|tsx|js|swift|yaml|yml|toml|log)$/i;

export function ComposerInputs({ kind, onClose, onAttach }: {
  kind: 'library' | 'sketch'; onClose: () => void; onAttach: (f: File) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const pointer = useRef<number | null>(null);
  const [drawn, setDrawn] = useState(false);
  const [items, setItems] = useState<Item[]>([]);
  const [query, setQuery] = useState('');
  const [busy, setBusy] = useState(kind === 'library');
  const [error, setError] = useState('');
  const active = useRef(true);

  useEffect(() => {
    const panel = dialog.current;
    panel?.showModal();
    return () => panel?.close();
  }, []);

  useEffect(() => {
    active.current = true;
    const cancel = new AbortController();
    if (kind === 'library') {
      fetch('/workspace-api/v1/artifacts?limit=150', { signal: cancel.signal }).then(async r => {
        if (!r.ok) throw new Error('Could not open the file library.');
        const data = await r.json();
        const items: Item[] = data.artifacts || [];
        setItems(items.filter(i => supported.test(i.filename) && i.size_bytes <= cap &&
          i.preview_url.startsWith('/v1/artifacts/file?')));
      }).catch(e => { if (!cancel.signal.aborted) setError(e.message); })
        .finally(() => { if (!cancel.signal.aborted) setBusy(false); });
    }
    return () => { active.current = false; cancel.abort(); };
  }, [kind]);

  async function pick(item: Item) {
    setBusy(true); setError('');
    try {
      const r = await fetch('/workspace-api' + item.preview_url, { redirect: 'error' });
      if (!r.ok || Number(r.headers.get('Content-Length')) > cap) throw new Error('Could not attach this file.');
      const blob = await r.blob();
      if (blob.size > cap) throw new Error('This file exceeds the 24 MiB limit.');
      if (active.current) { onAttach(new File([blob], item.filename, { type: blob.type })); onClose(); }
    } catch (e) { if (active.current) setError((e as Error).message); }
    finally { if (active.current) setBusy(false); }
  }

  function point(e: React.PointerEvent<HTMLCanvasElement>) {
    const bounds = e.currentTarget.getBoundingClientRect();
    return [(e.clientX - bounds.left) * e.currentTarget.width / bounds.width,
      (e.clientY - bounds.top) * e.currentTarget.height / bounds.height] as const;
  }

  return <dialog ref={dialog} className="compose-input-dialog" aria-label={kind === 'sketch' ? 'Sketch' : 'Add from library'}
    onCancel={e => { e.preventDefault(); onClose(); }}>
    <header><h3>{kind === 'sketch' ? 'Sketch' : 'Add from library'}</h3><button type="button" onClick={onClose}>Close</button></header>
    {kind === 'sketch' ? <>
      <p>Draw with a mouse, trackpad, or touch. Your sketch attaches as a photo.</p>
      <canvas ref={canvas} width={800} height={420} aria-label="Drawing canvas"
        onPointerDown={e => {
          if (pointer.current !== null || e.button !== 0) return;
          const c = e.currentTarget, ctx = c.getContext('2d');
          if (!ctx) return;
          if (!drawn) { ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, c.width, c.height); }
          pointer.current = e.pointerId;
          c.setPointerCapture(e.pointerId);
          const [x, y] = point(e);
          ctx.lineWidth = 4; ctx.lineCap = 'round'; ctx.lineJoin = 'round'; ctx.strokeStyle = '#141414';
          ctx.fillStyle = '#141414'; ctx.beginPath(); ctx.arc(x, y, 2, 0, 2 * Math.PI); ctx.fill();
          ctx.beginPath(); ctx.moveTo(x, y); setDrawn(true);
        }}
        onPointerMove={e => {
          if (pointer.current !== e.pointerId) return;
          const ctx = e.currentTarget.getContext('2d');
          const [x, y] = point(e);
          ctx?.lineTo(x, y); ctx?.stroke(); ctx?.beginPath(); ctx?.moveTo(x, y);
        }}
        onLostPointerCapture={() => { pointer.current = null; }} />
      <footer><button type="button" disabled={!drawn} onClick={() => {
        canvas.current?.getContext('2d')?.clearRect(0, 0, 800, 420); setDrawn(false);
      }}>Clear</button>
      <button type="button" disabled={!drawn} onClick={() => canvas.current?.toBlob(blob => {
        if (blob && active.current) { onAttach(new File([blob], 'sketch.png', { type: 'image/png' })); onClose(); }
      })}>Attach sketch</button></footer>
    </> : <>
      <input aria-label="Filter library files" placeholder="Filter by filename" value={query} onChange={e => setQuery(e.target.value)} />
      {busy && <p role="status">Loading…</p>}
      {!busy && items.length === 0 && <p>No supported files in your library.</p>}
      <ul>{items.filter(i => i.filename.toLowerCase().includes(query.toLowerCase())).map(item =>
        <li key={item.id}><button type="button" disabled={busy} onClick={() => void pick(item)}>{item.filename}</button></li>)}</ul>
    </>}
    {error && <p role="alert">{error}</p>}
  </dialog>;
}
