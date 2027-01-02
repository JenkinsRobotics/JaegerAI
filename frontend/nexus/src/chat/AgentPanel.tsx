import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Clock, LayoutGrid, Plus, X } from 'lucide-react';
import type { Gateway, Routine } from '../gateway/index.ts';
import { PanelActions } from '../layout-editor/PanelActions.tsx';
import { TabBar } from '../ui/TabBar.tsx';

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
    <header>{onOpen ? <button type="button" className="nx-routines-link" onClick={onOpen}>Routines ›</button> : <strong>Routines</strong>}
      {gateway.createRoutine && <button type="button" className="nx-routines-add" aria-label="New routine" aria-expanded={adding} onClick={()=>setAdding(!adding)}>{adding ? <X size={15}/> : <Plus size={15}/>}</button>}
    </header>
    {adding && <form className="nx-routines-form" onSubmit={e=>{e.preventDefault(); const values = new FormData(e.currentTarget);
      const field = (s:string) => String(values.get(s) ?? '').trim();
      void change(()=>gateway.createRoutine!(field('name'),field('instruction'),field('cron')));
    }}>
      <label>Name<input name="name" required/></label><label>Instructions<textarea name="instruction" required/></label>
      <label>Local schedule (cron)<input name="cron" required placeholder="0 9 * * 1"/></label>
      <button disabled={pending}>Save disabled routine</button>
    </form>}
    <div className="nx-routines-card">
      {error ? <p className="nx-routines-empty" role="alert">{error} <button type="button" onClick={()=>reload(x=>x+1)}>Refresh</button></p>
        : !rows ? <p className="nx-routines-empty">Loading routines…</p>
        : !rows.length ? <p className="nx-routines-empty">No routines yet. Click + to create one.</p>
        : rows.map(row => <div className="nx-routine" key={row.id}>
            <Clock size={15} className="nx-routine-icon" aria-hidden="true"/>
            <span title={row.name}>{row.name}</span>
            <button type="button" role="switch" aria-label={row.name} aria-checked={row.enabled}
              disabled={pending || !gateway.enableRoutine}
              onClick={()=>void change(()=>gateway.enableRoutine!(row.id,!row.enabled))}/>
          </div>)}
    </div>
  </section>;
}

export function AgentSummary({name, online, status, avatarSrc = 'jaeger-mark.svg'}: {
  name: string; online: boolean; status: string; avatarSrc?: string;
}) {
  return (
    <div className="nx-overview-hero">
      <div className="nx-overview-avatar-wrap">
        <img className="nx-agent-photo" src={avatarSrc} alt="" />
      </div>
      <h2 className="nx-overview-name">{name}</h2>
      <div className="nx-agent-status" data-online={online}>{status}</div>
    </div>
  );
}

export function AgentOverviewPane({
  gateway,
  name = 'Jaeger',
  online = true,
  status = 'Ready',
  avatarSrc = 'jaeger-mark.svg',
  onOpenRoutines,
  onAddPane,
  hideHeader = false,
}: {
  gateway: Gateway;
  name?: string;
  online?: boolean;
  status?: string;
  avatarSrc?: string;
  onOpenRoutines?: () => void;
  onAddPane?: () => void;
  hideHeader?: boolean;
}) {
  return (
    <aside className="nx-overview-pane" aria-label="Agent overview">
      {!hideHeader && (
        <header className="nx-overview-bar">
          <TabBar
            tabs={[{ id: 'overview', label: 'Overview', icon: <LayoutGrid size={14} aria-hidden="true" /> }]}
            active="overview"
            onSelect={() => {}}
            ariaLabel="Agent overview tabs"
            className="nx-overview-tabbar"
          />
          <div className="nx-overview-bar-tools">
            {onAddPane && (
              <button type="button" className="nx-overview-tool-btn" aria-label="Customize layout" title="Layouts" onClick={onAddPane}>
                <Plus size={15} aria-hidden="true" />
              </button>
            )}
            <PanelActions label="Overview actions" />
          </div>
        </header>
      )}
      <div className="nx-overview-scroll">
        <AgentSummary name={name} online={online} status={status} avatarSrc={avatarSrc} />
        <Routines gateway={gateway} onOpen={onOpenRoutines} />
      </div>
    </aside>
  );
}

export function Drawer({label,close,children,left=false}:{label:string;close:()=>void;children:ReactNode;left?:boolean}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(()=>{const el=ref.current!;el.showModal();return ()=>el.close();},[]);
  return <dialog ref={ref} className="nx-agent-dialog" data-left={left} aria-label={label} onCancel={close}
    onClick={e=>{const rect=e.currentTarget.getBoundingClientRect(); if(e.target===ref.current && (e.clientX<rect.left || e.clientX>rect.right)) close();}}>
    <button className="nx-panel-close" aria-label={`Close ${label}`} onClick={close}><X size={16}/></button>{children}
  </dialog>;
}
