// A pack's files, by folder. Pictures, videos, sounds and text open in the preview above the list; models and code
// are listed by name only.
import { useEffect, useState } from 'react';
import { said } from '../../api.ts';
import { fileUrl, packFiles, type PackFile } from '../../packs.ts';

const KINDS: [PackFile['kind'] | 'all', string][] = [['all', 'All'], ['picture', 'Pictures'], ['video', 'Videos'], ['sound', 'Sounds'], ['model', 'Models'], ['text', 'Text']];
const size = (bytes: number) => (bytes < 1024 ? `${bytes} B` : bytes < 1048576 ? `${(bytes / 1024).toFixed(0)} KB` : `${(bytes / 1048576).toFixed(1)} MB`);

function Preview({ pack, file }: { pack: string; file: PackFile }) {
  const url = fileUrl(pack, file.path), [text, setText] = useState('');
  useEffect(() => { let live = true; setText(''); if (file.kind === 'text') fetch(url).then(r => { if (!r.ok) throw new Error('Unavailable'); return r.text(); }).then(t => { if (live) setText(t.slice(0, 20000)); }, () => { if (live) setText('Could not be read.'); }); return () => { live = false; }; }, [url, file.kind]);
  return (
    <figure className="demo-preview">
      {file.kind === 'picture' ? <img src={url} alt={file.path} /> : file.kind === 'video' ? <video src={url} controls loop muted autoPlay />
        : file.kind === 'sound' ? <audio src={url} controls /> : <pre>{text}</pre>}
      <figcaption>{file.path} · {size(file.bytes)}</figcaption>
    </figure>
  );
}

export function PackFiles({ pack }: { pack: string }) {
  const [files, setFiles] = useState<PackFile[]>([]), [kind, setKind] = useState<PackFile['kind'] | 'all'>('all'), [open, setOpen] = useState<PackFile | null>(null), [note, setNote] = useState('');
  useEffect(() => { let live = true; setFiles([]); setOpen(null); setNote(''); setKind('all'); packFiles(pack).then(rows => { if (live) setFiles(rows); }, e => { if (live) setNote(said(e)); }); return () => { live = false; }; }, [pack]);
  const shown = files.filter(f => kind === 'all' || f.kind === kind);
  const folders = [...new Set(shown.map(f => f.path.split('/').slice(0, -1).join('/')))];
  return (
    <div className="demo-files">
      <div className="demo-buttons" role="group" aria-label="Kind of file">{KINDS.filter(([k]) => k === 'all' || files.some(f => f.kind === k)).map(([k, label]) => (
        <button key={k} aria-pressed={kind === k} onClick={() => setKind(k)}>{label}</button>))}</div>
      {note ? <p className="demo-dim" role="alert">{note}</p> : <p className="demo-dim">{shown.length} files · {size(shown.reduce((sum, f) => sum + f.bytes, 0))}</p>}
      {open ? <Preview pack={pack} file={open} /> : null}
      {folders.map(folder => (
        <details key={folder} open={folders.length < 6 || folder === ''}>
          <summary>{folder || 'Pack folder'} <small>{shown.filter(f => f.path.split('/').slice(0, -1).join('/') === folder).length}</small></summary>
          <ul>{shown.filter(f => f.path.split('/').slice(0, -1).join('/') === folder).map(f => {
            const name = f.path.split('/').pop(), can = f.kind && f.kind !== 'model';
            return <li key={f.path}>
              {can ? <button aria-pressed={open?.path === f.path} onClick={() => setOpen(f)}>{f.kind === 'picture' ? <img src={fileUrl(pack, f.path)} alt="" loading="lazy" /> : null}{name}</button> : <span>{name}</span>}
              <small>{f.kind || 'file'} · {size(f.bytes)}</small>
            </li>;
          })}</ul>
        </details>))}
    </div>
  );
}
