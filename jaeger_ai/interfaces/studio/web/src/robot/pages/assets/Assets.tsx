// Assets: the project's own files the engine plays, apart from avatar packs: math animations, GIFs, pictures, videos,
// motion scripts and bitmaps. Any of them opens in a virtual player. A picture can be played as one cell of a sprite sheet.
import { useEffect, useState } from 'react';
import { call, said } from '../../api.ts';
import '../pages.css';

type Asset = { path: string; kind: string; name: string; bytes: number };
const SHOWN = new Set(['gif', 'picture']);

export function Assets({ go }: { go: (id: string) => void }) {
  const [assets, setAssets] = useState<Asset[]>([]), [kind, setKind] = useState('math'), [note, setNote] = useState('');
  const [cols, setCols] = useState(1), [rows, setRows] = useState(1), [cell, setCell] = useState(0), [size, setSize] = useState(256);
  useEffect(() => { call<Asset[]>('assets').then(setAssets, e => setNote(said(e))); }, []);
  const kinds = [...new Set(assets.map(a => a.kind))];
  const play = (a: Asset) => {
    const sprite = a.kind === 'picture' && cols * rows > 1;   // one cell of a sheet, as a character's expressions pick them
    call('players', { look: `asset:${a.path}`, size, ...(sprite ? { adapter: 'sprite', params: { cell, grid: [cols, rows] } } : {}) }).then(() => go('outputs'), e => setNote(said(e)));
  };
  return (
    <div className="tool-page">
      <header><h2>Assets</h2><p>{assets.length} files the engine plays, apart from the avatar packs. Play opens one in a virtual player.</p></header>
      {note ? <p className="note" role="alert">{note}</p> : null}
      <div className="chips">{kinds.map(k => <button key={k} className={k === kind ? 'on' : ''} onClick={() => setKind(k)}>{k} · {assets.filter(a => a.kind === k).length}</button>)}</div>
      <div className="panel row">
        <label>Player size <select value={size} onChange={e => setSize(+e.target.value)}>{[64, 128, 256, 512].map(s => <option key={s} value={s}>{s} × {s}</option>)}</select></label>
        {kind === 'picture' ? <>
          <label>Sheet columns <input type="number" min={1} max={64} value={cols} onChange={e => setCols(Math.max(1, +e.target.value))} style={{ width: 70 }} /></label>
          <label>rows <input type="number" min={1} max={64} value={rows} onChange={e => setRows(Math.max(1, +e.target.value))} style={{ width: 70 }} /></label>
          <label>cell <input type="number" min={0} max={cols * rows - 1} value={cell} onChange={e => setCell(Math.min(cols * rows - 1, Math.max(0, +e.target.value)))} style={{ width: 70 }} /></label>
          <small>1 × 1 plays the whole picture; a sprite sheet plays the one cell named.</small></> : null}
      </div>
      <div className="files">{assets.filter(a => a.kind === kind).map(a => (
        <button key={a.path} className="file" onClick={() => play(a)} title={`Play ${a.path}`}>
          {SHOWN.has(a.kind) ? <img src={`assets/file?path=${encodeURIComponent(a.path)}`} alt="" loading="lazy" /> : null}
          <b>{a.name}</b><small>{a.path}</small>
        </button>))}</div>
    </div>
  );
}
