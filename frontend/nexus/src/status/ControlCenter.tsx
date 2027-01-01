import { useEffect, useState, type ReactNode } from 'react';
import { Activity, Bot, ChevronDown, Cpu, GripVertical, LayoutGrid, Maximize2, Minimize2, Pin, Shield, SlidersHorizontal, Workflow, Boxes } from 'lucide-react';
import { useLiveWorkFeed } from '../work/useLiveWorkFeed.ts';
import type { StatusBarProps } from './StatusBar.tsx';
import { openStatusSheet } from './statusEvents.ts';
import { agentKey, initial, keys, restore, reorder, toggle, widgets, type Widget } from './instruments.ts';
import { Portrait, SessionAccess } from './AgentInstrument.tsx';
import './control-center.css';

const icons = {ares:Bot, alpha:Bot, access:Shield, model:Workflow, machine:Cpu, runs:Activity, modules:Boxes};
const storage = 'nexus.instruments.v1';
const dragType = 'application/x-nexus-instrument';
type Props = Pick<StatusBarProps,'bar'|'sid'|'page'|'showWork'> & {access:ReactNode; close:()=>void};

function Machine({monitor}: {monitor:Props['bar']['facts']['monitor']}) {
  const [history, record] = useState<number[]>([]);
  useEffect(()=>{
    const cpu = monitor?.cpuPct;
    record(last=>cpu == null ? [] : [...last.slice(-39),cpu]);
  },[monitor]);
  const values = {CPU:monitor?.cpuPct, GPU:monitor?.gpuPct, RAM:monitor?.ramPct};
  return <button className="cc-machine" type="button" title="Inspect machines" onClick={()=>openStatusSheet({section:'machines'})}>
    {Object.entries(values).map(([label,value])=><span key={label}>
      <svg viewBox="0 0 40 40" aria-hidden="true"><circle cx="20" cy="20" r="17"/>
        {value!=null && <circle cx="20" cy="20" r="17" pathLength="100" strokeDasharray={`${Math.max(0,Math.min(100,value))} 100`}/>}</svg>
      <b>{value==null?'—':`${Math.round(value)}%`}</b>{label}</span>)}
    {history.length>1 && <svg className="cc-trace" viewBox="0 0 195 32" preserveAspectRatio="none" aria-label="CPU sample history">
      <polyline points={history.map((n,i)=>`${i*195/(history.length-1)},${31-n*.3}`).join(' ')}/></svg>}
  </button>;
}

export function ControlCenter({bar, sid, page, showWork, access, close}:Props) {
  const {snapshot,connection,refresh} = useLiveWorkFeed();
  const live = connection==='live' ? snapshot : null;
  const [layout,set] = useState(()=>{try{return restore(localStorage.getItem(storage));}catch{return initial;}});
  const [editing,edit] = useState(false);
  const [focus,inspect] = useState<Widget|null>(null);
  const {facts}=bar;
  useEffect(()=>{try{localStorage.setItem(storage,JSON.stringify(layout));}catch{/* memory only */}},[layout]);
  const cycle=(id:Widget)=>set(old=>{
    const compact=old.compact.includes(id), wide=old.wide.includes(id);
    return {...old,wide:compact?old.wide:toggle(old.wide,id),compact:compact||wide?toggle(old.compact,id):old.compact};
  });
  const flip=(field:'wide'|'hidden'|'pinned',id:Widget)=>set(old=>({...old,[field]:toggle(old[field],id)}));
  const move=(from:Widget,to:Widget)=>set(old=>({...old,order:reorder(old.order,from,to,old.pinned)}));
  const resize=(height:number)=>set(old=>({...old,height:Math.min(720,Math.max(160,height))}));
  const pinned=(id:Widget)=>layout.pinned.includes(id);
  const visible=layout.order.filter(id=>!layout.hidden.includes(id)).sort((a,b)=>Number(pinned(b))-Number(pinned(a)));
  const current=page==='chat' && sid ? live?.runs.find(run=>run.session_id===sid) : null;
  const waiting = connection==='loading'?'Connecting…':'Live feed unavailable';
  function content(id:Widget) {
    if(id==='access') return <div className="cc-access"><small>System defaults · not session grants</small>{access}</div>;
    if(id==='model') return <><strong>{facts.primaryModel || 'Unknown'}</strong><small>{facts.routingMode==='primary_fallback' ? 'Primary with fallback' : facts.routingMode==='jev' ? 'Smart routing' : facts.routingMode || 'Routing unknown'}{facts.effort && ` · ${facts.effort} effort`}</small></>;
    if(id==='machine') return <Machine monitor={facts.monitor}/>;
    if(!live) return <button onClick={refresh}>{waiting} · Retry</button>;
    if(id==='modules') return <button onClick={()=>openStatusSheet({section:'modules'})}>{live.health.enabled ? `${live.health.up} up · ${live.health.degraded} degraded · ${live.health.down} down` : 'Monitoring disabled'}</button>;
    const runs=live.runs.filter(r=>id==='runs'||agentKey(r.agent)===id).sort((a,b)=>Number(b===current)-Number(a===current));
    const agent=id==='ares'||id==='alpha';
    if(!runs.length) return agent ? <div className="cc-idle">
      <div><strong>Idle</strong><small>{id==='ares'?'Strategy & coordination':'Operations & review'}</small></div></div> :
      <><small>No active runs</small>{showWork && <button onClick={showWork}>Open work ↗</button>}</>;
    return <><button className="cc-presence" aria-expanded={focus===id} onClick={()=>inspect(focus===id?null:id)}>
      <i data-busy={runs.length>0} data-wait={runs.some(r=>r.status==='waiting_approval')}/>
      {runs.length ? `${runs.length} ${runs.length===1?'run':'runs'} · ${runs.some(r=>r.status==='waiting_approval')?'awaiting approval':runs[0].status}` : 'No active runs'}</button>
      {runs.slice(0,focus===id?undefined:1).map(run=>{
        const plan=run.plan_id && live.plans.find(p=>p.plan_id===run.plan_id);
        return <div key={run.run_id} className="cc-run"><span>{id==='runs' && `${agentKey(run.agent)} · `}{run.task || run.step_title || run.current_tool?.tool || 'Objective unavailable'}</span>
          {agent && <SessionAccess key={run.session_id} run={run}/>}
          {focus===id && <small>{run.status.replaceAll('_',' ')} · {run.current_tool?.tool || 'No reported tool'}</small>}
          {plan && plan.total>0 && <progress aria-label="Plan progress" value={plan.done} max={plan.total}/>}
        </div>;
      })}
      {id==='runs' && showWork && <button onClick={showWork}>Open work ↗</button>}</>;
  }
  return <section className="cc-panel" aria-label="Operations widgets" style={{height:layout.height}}
    onKeyDown={e=>{if(e.key==='Escape'){e.stopPropagation();if(editing)edit(false);else close();}}}>
    <div role="separator" aria-label="Resize control center" tabIndex={0} aria-valuenow={layout.height} aria-valuemin={160} aria-valuemax={720}
      onPointerDown={e=>{
        const handle=e.currentTarget;
        handle.dataset.origin=String(e.clientY+(handle.parentElement?.offsetHeight ?? layout.height));
        handle.setPointerCapture(e.pointerId);
      }}
      onPointerMove={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId))resize(Number(e.currentTarget.dataset.origin)-e.clientY);}}
      onKeyDown={e=>{if(['ArrowUp','ArrowDown'].includes(e.key)){e.preventDefault();resize(layout.height+(e.key==='ArrowUp'?24:-24));}}}/>
    <header><LayoutGrid size={15}/>Control Center <small>{page} · {connection}</small>
      <button aria-pressed={editing} onClick={()=>edit(!editing)}><SlidersHorizontal size={14}/>{editing?'Done':'Widgets'}</button>
      <button aria-label="Close control center" onClick={close}><ChevronDown size={16}/></button></header>
    {editing && <div className="cc-library">{keys.map(id=><button key={id} role="switch" aria-checked={!layout.hidden.includes(id)} onClick={()=>flip('hidden',id)}><i/>{widgets[id]}</button>)}<button onClick={()=>{set(initial);inspect(null);}}>Reset layout</button></div>}
    <div className="cc-grid">
      {!visible.length && <button onClick={()=>edit(true)}>Add widgets</button>}
      {visible.map(id=>{
        const Icon=icons[id]; const wide=layout.wide.includes(id); const compact=layout.compact.includes(id) && focus!==id;
        return <article key={id} data-widget={id} data-compact={compact} data-wide={wide || focus===id} data-current={current && agentKey(current.agent)===id || undefined}
          onDragOver={e=>{if(e.dataTransfer.types.includes(dragType))e.preventDefault();}}
          onDrop={e=>{e.preventDefault();move(e.dataTransfer.getData(dragType) as Widget,id);}}>
          <header><button draggable title="Drag or use Alt + arrows within the same pin group" aria-label={`Move ${widgets[id]}`} onDragStart={e=>e.dataTransfer.setData(dragType,id)}
            onKeyDown={e=>{if(e.altKey && ['ArrowRight','ArrowLeft'].includes(e.key)){e.preventDefault();move(id,visible[visible.indexOf(id)+(e.key==='ArrowLeft'?-1:1)]);}}}><GripVertical size={13}/></button>
            {id==='ares'||id==='alpha' ? <Portrait alpha={id==='alpha'} active={!!live?.runs.some(r=>agentKey(r.agent)===id && r.status==='running')}/> : <Icon size={16}/>}<b>{widgets[id]}</b>
            <button aria-label={`Pin ${widgets[id]}`} aria-pressed={pinned(id)} onClick={()=>flip('pinned',id)}><Pin size={13}/></button>
            <button aria-label={`Resize ${widgets[id]}`} title={compact?'Standard size':wide?'Compact size':'Expand widget'} onClick={()=>{if(focus===id)inspect(null);cycle(id);}}>{wide?<Minimize2 size={13}/>:<Maximize2 size={13}/>}</button></header>
          {compact ? <button className="cc-summary" onClick={()=>cycle(id)}>
            {id==='machine' ? `CPU ${facts.monitor?.cpuPct==null?'—':Math.round(facts.monitor.cpuPct)+'%'}` :
              id==='model' ? facts.primaryModel || 'Unknown' : id==='access' ? 'Show defaults' : !live ? waiting :
              id==='modules' ? live.health.enabled ? `${live.health.up} up` : 'Monitoring disabled' :
              `${live.runs.filter(r=>id==='runs'||agentKey(r.agent)===id).length} active`}
          </button> : content(id)}
        </article>;
      })}
    </div>
  </section>;
}
