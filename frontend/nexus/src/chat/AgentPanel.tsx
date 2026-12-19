import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Clock, Plus, X } from 'lucide-react';
import type { Gateway, Routine } from '../gateway/index.ts';

export function Routines({gateway, onOpen}: {gateway: Gateway; onOpen?: () => void}) {
  const [rows, setRows] = useState<Routine[] | null>(null);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [adding, setAdding] = useState(false);
  const [revision, reload] = useState(0);
  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        const result = await gateway.listRoutines?.();
        if (!result) throw new Error();
        if (active) { setRows(result); setError(''); }
      } catch { if(active) setError('Could not load routines.'); }
      finally { if (active) setPending(false); }
    };
    void load();
    return () => {active = false;};
  },[gateway,revision]);
  async function change(action: () => Promise<unknown>) {
    setError(''); setPending(true);
    try { await action(); setAdding(false); reload(x => x+1); }
    catch { setError('Could not confirm that change.'); setPending(false); }
  }
  return <section className="nx-routines">
    <header>{onOpen ? <button onClick={onOpen}>Routines  ›</button> : <strong>Routines</strong>}
      {gateway.createRoutine && <button aria-label="New routine" aria-expanded={adding} onClick={()=>setAdding(!adding)}>{adding ? <X size={15}/> : <Plus size={15}/>}</button>}
    </header>
    {adding && <form onSubmit={e=>{e.preventDefault(); const values = new FormData(e.currentTarget);
      const field = (s:string) => String(values.get(s) ?? '').trim();
      void change(()=>gateway.createRoutine!(field('name'),field('instruction'),field('cron')));
    }}>
      <label>Name<input name="name" required/></label><label>Instructions<textarea name="instruction" required/></label>
      <label>Local schedule (cron)<input name="cron" required placeholder="0 9 * * 1"/></label>
      <button disabled={pending}>Save disabled routine</button>
    </form>}
    {error ? <p role="alert">{error} <button onClick={()=>reload(x=>x+1)}>Refresh</button></p> : !rows ? <p>Loading…</p> : !rows.length ? <p>No routines yet.</p> : null}
    {rows?.map(row => <div className="nx-routine" key={row.id}><Clock size={15}/><span title={row.name}>{row.name}</span>
      <button role="switch" aria-label={row.name} aria-checked={row.enabled} disabled={pending || !gateway.enableRoutine} onClick={()=>void change(()=>gateway.enableRoutine!(row.id,!row.enabled))}/></div>)}
  </section>;
}

export function Drawer({label,close,children,left=false}:{label:string;close:()=>void;children:ReactNode;left?:boolean}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(()=>{const el=ref.current!;el.showModal();return ()=>el.close();},[]);
  return <dialog ref={ref} className="nx-agent-dialog" data-left={left} aria-label={label} onCancel={close}
    onClick={e=>{const rect=e.currentTarget.getBoundingClientRect(); if(e.target===ref.current && (e.clientX<rect.left || e.clientX>rect.right)) close();}}>
    <button className="nx-panel-close" aria-label={`Close ${label}`} onClick={close}><X size={16}/></button>{children}
  </dialog>;
}
