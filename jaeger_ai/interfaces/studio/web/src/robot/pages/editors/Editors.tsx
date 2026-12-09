// Editors: motion scripts, scenes and bitmaps. A file is checked by the reader that will play
// it; one that does not pass is not saved. Play opens it in a virtual player (a scene is performed by the avatar).
import { useEffect, useRef, useState } from 'react';
import { call, said } from '../../api.ts';
import { blank, read as readBitmap, write as writeBitmap } from './bitmap.ts';
import { Pixels } from './Pixels.tsx';
import '../pages.css';

type Row = { path: string; kind: string };
type Draft = {kind:string;open:Row;text:string;saved:string;createOnly?:boolean};
function readDraft(key:string):Draft|null{
  try {
    const value=JSON.parse(sessionStorage.getItem(key)||'null');
    return value && typeof value.kind==='string' && typeof value.open?.path==='string'
      && typeof value.open?.kind==='string' && typeof value.text==='string'
      && typeof value.saved==='string' ? value : null;
  } catch { return null; }
}
const NEW: Record<string, { folder: string; ext: string; text: string }> = {
  mscript: { folder: 'assets/mscripts', ext: '.mscript', text: "[Header start]\n! A new motion script\n[Header end]\n\n[Resources start]\n[Resources end]\n\n[Main start]\nWAIT D[1.0]\n[Main end]\n" },
  bitmap: { folder: 'assets/bitmaps', ext: '.json', text: writeBitmap(blank(16, 16)) },
  scene: { folder: 'scenes', ext: '.scene', text: '# A new scene. Steps: say, wait, hold, on, emotion, action, look, listen.\nsay Hello!\n' },
};

export function Editors({ go, initialKind }: { go: (id: string) => void; initialKind?: string }) {
  const draftKey = 'agent-editor-draft-' + (initialKind || 'all');
  const [draft] = useState(() => readDraft(draftKey));
  const [files, setFiles] = useState<Row[]>([]), [kind, setKind] = useState(draft?.kind || initialKind || 'mscript');
  const [open, setOpen] = useState<Row | null>(draft?.open || null), [text, setText] = useState(draft?.text || ''), [saved, setSaved] = useState(draft?.saved || '');
  const [createOnly, setCreateOnly] = useState(draft?.createOnly ?? draft?.saved === '');
  const [saving, setSaving] = useState(false);
  const [note, setNote] = useState<{ text: string; ok?: boolean }>({ text: '' }), [name, setName] = useState('');
  const fileRead = useRef<AbortController | null>(null);
  const fileCheck = useRef<AbortController | null>(null);
  const unsaved = createOnly || text !== saved;
  useEffect(() => {try {if (open && unsaved) sessionStorage.setItem(draftKey, JSON.stringify({kind,open,text,saved,createOnly}));else sessionStorage.removeItem(draftKey);}catch {}}, [open,text,saved,kind,draftKey,createOnly,unsaved]);
  const mayLeave = () => !saving && (!open || !unsaved || confirm('Discard the unsaved changes in this editor?'));
  const list = () => call<Row[]>('texts').then(setFiles, e => setNote({ text: said(e) }));
  useEffect(() => {
    list();
    return () => {
      fileRead.current?.abort();
      fileCheck.current?.abort();
    };
  }, []);
  const edit = (value: string) => {
    fileRead.current?.abort();
    fileCheck.current?.abort();
    setNote({ text: '' });
    setText(value);
  };
  async function load(row: Row) {
    if (!mayLeave()) return;
    fileRead.current?.abort();
    fileCheck.current?.abort();
    const request = new AbortController();
    fileRead.current = request;
    try {
      const result = await call<{ text?: string }>(`texts/file?path=${encodeURIComponent(row.path)}`, undefined, request.signal);
      if (request.signal.aborted) return;
      if (typeof result.text !== 'string') throw new Error('The server did not return the file contents.');
      fileCheck.current?.abort();
      setOpen(row);
      setText(result.text);
      setSaved(result.text);
      setCreateOnly(false);
      setNote({ text: '' });
    } catch (error) {
      if (!request.signal.aborted) setNote({ text: said(error) });
    } finally {
      if (fileRead.current === request) fileRead.current = null;
    }
  }
  const check = async () => {
    if (!open || saving) return;
    fileCheck.current?.abort();
    const request = new AbortController();
    fileCheck.current = request;
    try {
      const result = await call<{ problem?: string }>('texts/check', { path: open.path, text }, request.signal);
      if (request.signal.aborted) return;
      if (typeof result?.problem !== 'string') throw new Error('The server did not return a validation result.');
      setNote(result.problem ? { text: result.problem } : { text: 'This file is sound.', ok: true });
    } catch (error) {
      if (!request.signal.aborted) setNote({ text: said(error) });
    } finally {
      if (fileCheck.current === request) fileCheck.current = null;
    }
  };
  const save = async () => {
    if (!open || saving) return;
    fileRead.current?.abort();
    fileCheck.current?.abort();
    setSaving(true);
    try {
      const result = await call<{ path?: string }>('texts/file', { path: open.path, text, create_only: createOnly });
      if (result?.path !== open.path) throw new Error('The server did not confirm saving this file.');
      setSaved(text);
      setCreateOnly(false);
      setNote({ text: 'Saved.', ok: true });
      void list();
    } catch (error) {
      setNote({ text: said(error) });
    } finally {
      setSaving(false);
    }
  };
  const create = () => {
    if (!mayLeave()) return;
    const template = NEW[kind];
    const clean = name.trim().toLowerCase().replace(/[^a-z0-9_]+/g, '_');
    if (!template || !clean) return;
    fileRead.current?.abort();
    fileCheck.current?.abort();
    setOpen({ path: `${template.folder}/${clean}${template.ext}`, kind });
    setText(template.text);
    setSaved('');
    setCreateOnly(true);
    setName('');
    setNote({ text: 'A new file. It is made when you save it.', ok: true });
  };
  const selectKind = (next: string) => {
    if (!mayLeave()) return;
    fileRead.current?.abort();
    fileCheck.current?.abort();
    setKind(next);
    setOpen(null);
    setText('');
    setSaved('');
  };
  const play = async () => {
    if (unsaved) return setNote({ text: 'Save it first: what plays is the saved file.' });
    try {
      if (open!.kind === 'scene') { sessionStorage.setItem('agent-stage-draft', text); return go('perform'); }
      await call('players', { look: `asset:${open!.path}`, size: 256 }); go('outputs');
    } catch (e) { setNote({ text: said(e) }); }
  };
  const kinds = initialKind ? [initialKind] : [...new Set([...Object.keys(NEW), ...files.map(f => f.kind)])], bitmap = open?.kind === 'bitmap' ? readBitmap(text) : null;
  return (
    <div className="tool-page asset-editor">
      <header><h2>{initialKind === 'scene' ? 'Scenes & interactions' : initialKind === 'bitmap' ? 'Bitmap editor' : initialKind === 'mscript' ? 'Motion sequences' : 'Editors'}</h2><p>Motion scripts, scenes and bitmaps. Each is checked by the reader that plays it before it is saved.</p></header>
      <div className="chips">{kinds.map(k => <button key={k} className={k === kind ? 'on' : ''} onClick={() => selectKind(k)}>{k} · {files.filter(f => f.kind === k).length}</button>)}</div>
      <div className="split">
        <div className="panel">
          {NEW[kind] ? <form className="row" onSubmit={e => { e.preventDefault(); create(); }}><input placeholder={`new ${kind} name`} value={name} onChange={e => setName(e.target.value)} style={{ flex: 1, minWidth: 0 }} aria-label={`New ${kind} name`} /><button className="ghost">New</button></form> : null}
          <div className="list">{files.filter(f => f.kind === kind).map(f => <button key={f.path} className={open?.path === f.path ? 'on' : ''} onClick={() => load(f)}>{f.path.split('/').pop()}<small>{f.path.split('/').slice(0, -1).join('/')}</small></button>)}</div>
        </div>
        {open ? <div className="panel">
          <h3>{open.path}{unsaved ? ' · not saved' : ''}</h3>
          {note.text ? <p className={`note ${note.ok ? 'ok' : ''}`} role="status">{note.text}</p> : null}
          {bitmap ? <Pixels bitmap={bitmap} onChange={b => edit(writeBitmap(b))} /> : null}
          {open.kind === 'bitmap' && !bitmap ? <p className="note">This file is not a whole bitmap, so it is shown as text.</p> : null}
          {!bitmap ? <textarea value={text} onChange={e => edit(e.target.value)} spellCheck={false} aria-label={open.path} /> : null}
          <div className="row" style={{ marginTop: 10 }}>
            <button className="ghost" onClick={check}>Check</button>
            <button className="primary" disabled={saving || !unsaved} onClick={save}>Save</button>
            <button className="ghost" onClick={play}>{open.kind === 'scene' ? 'Open on stage' : 'Play'}</button>
          </div>
        </div> : <p className="panel">Choose a file, or name a new one.</p>}
      </div>
    </div>
  );
}
