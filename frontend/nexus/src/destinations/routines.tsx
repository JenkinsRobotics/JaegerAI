// Adapted from Hermes Desktop app/routines (Nous Research, MIT; notice in routines.css).
import {useEffect, useRef, useState} from 'react';
import {ChevronRight, Pause, Pencil, Play, Plus, RefreshCw, X} from 'lucide-react';
import type {Routine, RoutineCatchUpStatus, RoutineDeliverTo, RoutineDeliveryChannel, RoutineIncident, RoutineRunsReport} from '../gateway/types';
import type {PageProps} from './shared';
import './routines.css';

// Optional gateway extension: read('routines') => {routines: Info[], templates?: Template[]}.
// Only UI-safe strings, no raw logs/config. action('routines', run|stop|edit, {id,...draft})
// must return {ok:true}; edit replaces only name, instruction and local cron.
type Draft = {
  name:string;
  instruction:string;
  cron:string;
  deliverTo?:RoutineDeliverTo;
  deliveryChannel?:RoutineDeliveryChannel;
  deliveryRecipient?:string;
};
type Template = {name:string; instruction:string; cron:string; category:string};
type Info = Partial<Draft> & {id:string; agent?:string; schedule?:string; delivery?:string;
  delivery_channel?:string; delivery_recipient?:string;
  last?:string; next?:string; status?:'failed'|'delivery'|'overdue'|'running'|'finished';
  actions?:string[]; runs?:{when:string; duration?:string; outcome:string; sid?:string}[]};
const DELIVERY_CHANNELS: {value: RoutineDeliveryChannel; label: string; placeholder: string}[] = [
  {value: 'local_log', label: 'Local log', placeholder: 'routine-log'},
  {value: 'imessage', label: 'iMessage', placeholder: '+15551234567 or Apple ID'},
  {value: 'telegram', label: 'Telegram', placeholder: 'chat_id or @handle'},
  {value: 'discord', label: 'Discord', placeholder: 'channel_id or #channel'},
  {value: 'slack', label: 'Slack', placeholder: '#channel or C01234567'},
  {value: 'webhook', label: 'Webhook', placeholder: 'https://example.com/hook'},
  {value: 'email', label: 'Email', placeholder: 'recipient@example.com'},
];
function formatDelivery(row: Routine, info?: Info): string | undefined {
  if (info?.delivery) return info.delivery;
  if (row.deliverTo === 'channel') {
    const ch = info?.delivery_channel || row.deliveryChannel || '';
    const rcpt = info?.delivery_recipient || row.deliveryRecipient || '';
    return ch && rcpt ? `Channel (${ch}: ${rcpt})` : 'Channel';
  }
  if (row.deliverTo === 'main_chat') return 'Main chat';
  if (row.deliverTo === 'bot_dm') return 'Bot direct messages';
  if (row.deliverTo === 'silent') return 'Silent';
  return undefined;
}
type Extra = {destinations?:{
  read(id:string):Promise<Record<string,unknown>>;
  action(id:string,action:string,input:Record<string,unknown>):Promise<Record<string,unknown>>;
}};
const labels = {failed:'Failed', delivery:'Not delivered', overdue:'Overdue', running:'Running', finished:'Finished'};
const groups = ['Needs attention','Scheduled','Paused','Finished'];
const description = 'Let an agent do something on its own at the times you choose, and send you the results.';
const unavailable = 'Unavailable';
function group(row:Routine, info?:Info) {
  if (info?.status === 'finished') return 3;
  if (info?.status && info.status !== 'running') return 0;
  return row.enabled ? 1 : 2;
}
function matches(query:string, text:string) {
  return query.toLowerCase().trim().split(/\s+/).every(word=>text.toLowerCase().includes(word));
}

export default function Page({gateway,go,back}:PageProps) {
  const api = (gateway as PageProps['gateway'] & Extra).destinations;
  const [rows,setRows] = useState<Routine[]|null>(null);
  const [infos,setInfos] = useState(new Map<string,Info>());
  const [templates,setTemplates] = useState<Template[]>([]);
  const [incidents,setIncidents] = useState<RoutineIncident[]>([]);
  const [catchUp,setCatchUp] = useState<RoutineCatchUpStatus|null>(null);
  const [id,select] = useState('');
  const [query,search] = useState('');
  const [sheet,open] = useState<'new'|'edit'|null>(null);
  const [busy,setBusy] = useState(true);
  const [error,setError] = useState('');
  const [revision,reload] = useState(0);
  const refresh = () => {setBusy(true); setError(''); reload(x=>x+1)};
  useEffect(()=>{
    let active=true;
    setBusy(true);
    setInfos(new Map()); setTemplates([]);
    async function load() {
      try {
        const list=await gateway.listRoutines?.();
        if (!Array.isArray(list)) throw Error();
        if (!active) return;
        setRows(list);
        select(prev=>list.some(row=>row.id===prev)?prev:'');
        setError('');
      } catch {
        if(active) setError('Could not load routines.');
        return;
      } finally { if(active) setBusy(false); }
      try {
        const data=await api?.read('routines');
        if(!active) return;
        if(Array.isArray(data?.routines)) setInfos(new Map(data.routines.filter(x=>typeof x?.id==='string').map(x=>[x.id,x])));
        if(Array.isArray(data?.templates)) setTemplates(data.templates.filter(t=>t && [t.name,t.instruction,t.cron,t.category].every(v=>typeof v==='string')));
      } catch { /* Base list and enable controls work without extended metadata. */ }
      try {
        const [incList, cu] = await Promise.all([
          gateway.listRoutineIncidents?.('open', 50).catch(()=>[] as RoutineIncident[]),
          gateway.getRoutineCatchUp?.().catch(()=>null),
        ]);
        if(!active) return;
        if(Array.isArray(incList)) setIncidents(incList);
        setCatchUp(cu ?? null);
      } catch { /* H10 incident/catch-up panels are optional. */ }
    }
    void load(); return ()=>{active=false};
  },[gateway,api,revision]);
  async function change(work:()=>Promise<void>) {
    if(busy) return;
    setBusy(true); setError('');
    try { await work(); open(null); refresh(); }
    catch {setBusy(false); setError('Change not confirmed. Refresh before trying again.');}
  }
  const row=rows?.find(x=>x.id===id);
  const info=infos.get(id);
  const allow=(action:string)=>!!api?.action && info?.actions?.includes(action);
  const act=(action:string,draft?:Draft)=>change(async()=>{
    if(!allow(action) || (await api!.action('routines',action,{id,...draft})).ok!==true) throw Error();
  });
  const run=info?.status==='running'?'stop':'run';
  const toggle=row?.enabled?'Pause':'Resume';
  const edit=allow('edit') && info?.instruction && info.cron;
  const create=<button className="primary" disabled={busy||!gateway.createRoutine} title={!gateway.createRoutine?'Creation unavailable':undefined} onClick={()=>{setError('');open('new')}}><Plus size={16}/>New routine</button>;
  const retry=<button aria-label="Refresh routines" title="Refresh routines" disabled={busy} onClick={refresh}><RefreshCw size={15}/></button>;
  const searching=(rows?.length??0)>=9;
  const visible=rows?.filter(x=>!searching || matches(query,[x.name,infos.get(x.id)?.agent,infos.get(x.id)?.schedule,infos.get(x.id)?.cron].join(' ')));
  return <div className="nd-routines" onKeyDown={e=>{
    if(e.key!=='Escape'||sheet||e.defaultPrevented) return;
    e.stopPropagation(); if(id) select(''); else if(query) search(''); else back();
  }}>
    <div className="stage" key={row?.id??'list'}>
      {row && <nav><button onClick={()=>select('')}>Routines</button> / <span>{row.name}</span></nav>}
      <header><div><div className="title"><h1>{row?.name??'Routines'}</h1>
        {row && <span className="chip">{info?.status?labels[info.status]:row.enabled?'On':'Paused'}</span>}</div>
        {!row && !!rows?.length && <p>{description}</p>}</div>
        <div className="actions">{row ? <>
          <button className="primary" disabled={busy||!allow(run)} title={allow(run)?'Control this run':'Run control unavailable'} onClick={()=>void act(run)}>{run==='stop'?'Stop':row.enabled?'Run now':'Run routine'}</button>
          {info?.status!=='finished' && <button disabled={busy||!gateway.enableRoutine} title={gateway.enableRoutine?toggle:'Scheduling unavailable'} aria-label={toggle} onClick={()=>void change(()=>gateway.enableRoutine!(row.id,!row.enabled))}>{row.enabled?<Pause size={16}/>:<Play size={16}/>}</button>}
          <button aria-label="Edit" title={edit?'Edit':'Editing unavailable'} disabled={busy||!edit} onClick={()=>{setError('');open('edit')}}><Pencil size={16}/></button>
        </> : !!rows?.length && create}{rows && retry}</div>
      </header>
      {!sheet && error && <div role="alert">{error} <button disabled={busy} onClick={refresh}>Retry</button></div>}
      {row ? <Detail gateway={gateway} info={info} row={row} go={go} retry={allow('run')&&!busy?()=>void act('run'):undefined}/> :
       !rows ? busy && <div className="card skeleton" role="status" aria-label="Loading routines">{[0,1,2,3].map(i=><i key={i}/>)}</div> :
       !rows.length ? <div className="empty"><h2>No routines yet</h2><p>{description}</p>{create}</div> :
       <div className="sections">
        {catchUp && (catchUp.overdue.length > 0 || catchUp.planned.length > 0) && (
          <section className="card catchup-bar" aria-label="Missed-run catch-up">
            <div>
              <strong>Missed-run catch-up</strong>
              <small>
                {catchUp.overdue.length > 0 ? String(catchUp.overdue.length) + ' overdue' : 'No unplanned overdue runs'}
                {catchUp.planned.length > 0 ? ' · ' + String(catchUp.planned.length) + ' staggered catch-up planned' : ''}
              </small>
            </div>
            {catchUp.overdue.length > 0 && gateway.planRoutineCatchUp && (
              <button className="primary" disabled={busy} onClick={()=>void change(async()=>{await gateway.planRoutineCatchUp!()})}>
                Plan catch-up
              </button>
            )}
          </section>
        )}
        {incidents.length > 0 && (
          <section aria-label="Open routine incidents">
            <h2>Open incidents<small>{incidents.length}</small></h2>
            <div className="card">
              {incidents.map(inc=>(
                <div key={inc.incidentId} className="incident-row">
                  <div className="copy">
                    <span>{inc.routineKey}</span>
                    <small className="incident-meta">
                      <span className="chip warn">{inc.failureType}</span>
                      <span>{inc.occurrences}x</span>
                      {inc.error && <span>{inc.error}</span>}
                    </small>
                  </div>
                  {gateway.closeRoutineIncident && (
                    <button disabled={busy} onClick={()=>void change(async()=>{await gateway.closeRoutineIncident!(inc.incidentId)})}>
                      Close
                    </button>
                  )}
                </div>
              ))}
            </div>
          </section>
        )}
        {searching && <input type="search" aria-label="Search routines" placeholder="Search routines" value={query} onChange={e=>search(e.target.value)}/>}
        {!visible?.length && <p>No routines match your search.</p>}
        {groups.map((name,index)=>{
          const items=visible?.filter(x=>group(x,infos.get(x.id))===index);
          return items?.length ? <section key={name}><h2>{name}<small>{items.length}</small></h2><div className="card">
            {items.map(x=>{
              const meta=infos.get(x.id);
              return <button key={x.id} className="row" onClick={()=>select(x.id)}>
                <span className="copy"><span>{x.name}</span><small>{meta?.schedule||meta?.cron||'Schedule unavailable'}</small></span>
                {meta?.status && index!==3 && <span className="chip">{labels[meta.status]}</span>}
                {meta?.agent && <code>{meta.agent}</code>}<ChevronRight size={16}/>
              </button>
            })}
          </div></section>:null;
        })}
       </div>}
    </div>
    {sheet && <Sheet initial={sheet==='edit' && row?{name:row.name,instruction:info!.instruction!,cron:info!.cron!}:undefined}
      templates={templates} busy={busy} error={error} close={()=>{open(null);setError('')}}
      save={draft=>sheet==='edit'
        ? void act('edit',{name:draft.name,instruction:draft.instruction,cron:draft.cron})
        : void change(()=>gateway.createRoutine!(draft.name,draft.instruction,draft.cron,{
            deliverTo:draft.deliverTo,
            deliveryChannel:draft.deliveryChannel,
            deliveryRecipient:draft.deliveryRecipient,
          }))}/>}
  </div>;
}

function formatWhen(ts: number | null): string {
  if (!ts) return '—';
  try { return new Date(ts * 1000).toLocaleString(); } catch { return '—'; }
}

function Detail({gateway,row,info,go,retry}:{gateway:PageProps['gateway'];row:Routine;info?:Info;go:PageProps['go'];retry?:()=>void}) {
  const [expanded,expand]=useState(false);
  const [h10,setH10]=useState<RoutineRunsReport|null>(null);
  useEffect(()=>{
    let active=true;
    setH10(null);
    if(Array.isArray(info?.runs) || !gateway.getRoutineRuns) return ()=>{active=false};
    void gateway.getRoutineRuns(row.id, 30).then(r=>{if(active) setH10(r)}).catch(()=>{/* optional H10 fallback */});
    return ()=>{active=false};
  },[gateway,row.id,info?.runs]);
  const text=info?.instruction||unavailable;
  const long=text.length>640||text.split('\n').length>8;
  const facts=[['Frequency',info?.schedule||info?.cron],['Last ran',info?.last],['Next run',row.enabled?info?.next:'Paused'],['Send results to',formatDelivery(row,info)]];
  const healthClass = h10 ? (h10.health.state==='ok'?'chip':h10.health.state==='degraded'?'chip warn':'chip bad') : 'chip';
  return <div className="sections">
    {group(row,info)===0 && <div role="alert">{labels[info!.status!]} {retry && <button onClick={retry}>Retry</button>}</div>}
    <section className="card summary"><div><h2>Instruction</h2><p className={long&&!expanded?'fold':''}>{text}</p>
      {long && <button aria-expanded={expanded} onClick={()=>expand(!expanded)}>{expanded?'Collapse':'Expand'}</button>}</div>
      <dl>{facts.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value||unavailable}</dd></div>)}</dl>
    </section>
    <section><h2>Run history{h10 && <small><span className={healthClass}>{h10.health.state}</span></small>}</h2><div className="card history">
      {Array.isArray(info?.runs) ? (!info.runs.length ? <p>No runs yet.</p> :
       <table><thead><tr><th>When</th><th>Duration</th><th>Outcome</th></tr></thead><tbody>
        {info.runs.map((run,i)=><tr key={i}><td>{run.sid?<button onClick={()=>go('chat',run.sid)}>{run.when}<ChevronRight size={14}/></button>:run.when}</td><td>{run.duration||'—'}</td><td>{run.outcome}</td></tr>)}
       </tbody></table>) :
       h10 ? (!h10.runs.length ? <p>No runs yet.</p> :
       <table><thead><tr><th>When</th><th>Trigger</th><th>Duration</th><th>Outcome</th></tr></thead><tbody>
        {h10.runs.map(run=><tr key={run.jobId}><td>{formatWhen(run.startedAt ?? run.dueAt)}</td><td>{run.trigger}</td><td>{run.durationS !== null ? String(run.durationS) + 's' : '—'}</td><td>{run.status + (run.summary ? ' · ' + run.summary : '')}</td></tr>)}
       </tbody></table>) :
       <p>Run history unavailable.</p>}
    </div></section>
  </div>;
}

function Sheet({initial,templates,busy,error,close,save}:{initial?:Draft;templates:Template[];busy:boolean;error:string;close:()=>void;save:(draft:Draft)=>void}) {
  const dialog=useRef<HTMLDialogElement>(null);
  const [draft,set]=useState(initial);
  const [query,search]=useState('');
  const [frequency,choose]=useState(initial?'Custom':'Daily');
  const [time,at]=useState('09:00');
  const [day,on]=useState('1');
  const [deliverTo,setDeliverTo]=useState<RoutineDeliverTo>(initial?.deliverTo||'bot_dm');
  const [deliveryChannel,setDeliveryChannel]=useState<RoutineDeliveryChannel>(initial?.deliveryChannel||'slack');
  const [deliveryRecipient,setDeliveryRecipient]=useState(initial?.deliveryRecipient||'');
  useEffect(()=>{const el=dialog.current!;el.showModal();return ()=>el.close()},[]);
  const [hour,minute]=time.split(':').map(Number);
  const cron=frequency==='Custom'?draft?.cron.trim():`${minute} ${frequency==='Hourly'?'*':hour} ${frequency==='Monthly'?day:'*'} * ${frequency==='Weekly'?day:frequency==='Weekdays'?'1-5':'*'}`;
  const choices=templates.filter(t=>matches(query,t.name+' '+t.category));
  const channelSpec=DELIVERY_CHANNELS.find(c=>c.value===deliveryChannel)||DELIVERY_CHANNELS[0];
  const needsRecipient=!initial && deliverTo==='channel' && !deliveryRecipient.trim();
  const deliveryHint = deliverTo==='channel'
    ? (deliveryChannel==='local_log'
      ? 'Created paused. Completed runs log directly to local_log.'
      : 'Created paused. External channel results stage in Inbox Drafts for owner approval before sending.')
    : deliverTo==='main_chat'
      ? 'Created paused. Results go to Main chat.'
      : deliverTo==='silent'
        ? 'Created paused. Runs stay silent (no message delivered).'
        : 'Created paused. Results go to the bot’s direct messages.';
  return <dialog ref={dialog} aria-label={initial?'Edit routine':'New routine'} onCancel={e=>{e.preventDefault();if(!busy)close()}} onClick={e=>{if(e.target===dialog.current&&!busy)close()}}>
    <form onSubmit={e=>{e.preventDefault();if(draft && cron && !busy && !needsRecipient)save({
      name:draft.name.trim(),
      instruction:draft.instruction.trim(),
      cron,
      ...(!initial ? {
        deliverTo,
        ...(deliverTo==='channel' ? {deliveryChannel, deliveryRecipient:deliveryRecipient.trim()} : {}),
      } : {}),
    })}}>
      <h2>{initial?'Edit routine':'New routine'}<button type="button" aria-label="Close" disabled={busy} onClick={close}><X size={16}/></button></h2>
      {!draft ? <><p>Start from</p><button type="button" onClick={()=>set({name:'',instruction:'',cron:''})}>Blank routine<ChevronRight size={16}/></button>
        {templates.length ? <><input type="search" aria-label="Search templates" placeholder="Search templates" value={query} onChange={e=>search(e.target.value)}/>
          {!choices.length && <p>No matching templates.</p>}
          {choices.map(t=><button key={t.category+t.name} type="button" onClick={()=>{set(t);choose('Custom')}}><span>{t.name}<small>{t.category}</small></span><ChevronRight size={16}/></button>)}</>:null}</> : <>
        <label>Name<input required value={draft.name} onChange={e=>set({...draft,name:e.target.value})}/></label>
        <label>Instruction<textarea rows={5} required value={draft.instruction} onChange={e=>set({...draft,instruction:e.target.value})}/></label>
        <label>Frequency (local time)<select value={frequency} onChange={e=>{choose(e.target.value);on('1')}}>{['Hourly','Daily','Weekdays','Weekly','Monthly','Custom'].map(f=><option key={f}>{f}</option>)}</select></label>
        {frequency==='Custom'?<label>Cron expression<input required placeholder="0 9 * * 1" value={draft.cron} onChange={e=>set({...draft,cron:e.target.value})}/></label>:<>
          {frequency==='Weekly' && <label>On<select value={day} onChange={e=>on(e.target.value)}>{['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'].map((s,i)=><option key={s} value={i}>{s}</option>)}</select></label>}
          {frequency==='Monthly' && <label>Day of month<input required type="number" min={1} max={31} value={day} onChange={e=>on(e.target.value)}/></label>}
          {frequency==='Hourly'?<label>Minute of each hour<input type="number" min={0} max={59} required value={time.split(':')[1]} onChange={e=>at('09:'+e.target.value)}/></label>:<label>At<input type="time" required value={time} onChange={e=>at(e.target.value)}/></label>}
        </>}
        {!initial && <>
          <label>Send results to<select value={deliverTo} onChange={e=>setDeliverTo(e.target.value as RoutineDeliverTo)}>
            <option value="bot_dm">Bot direct messages</option>
            <option value="main_chat">Main chat</option>
            <option value="channel">Messaging channel</option>
            <option value="silent">Silent (log only)</option>
          </select></label>
          {deliverTo==='channel' && <>
            <label>Channel<select value={deliveryChannel} onChange={e=>setDeliveryChannel(e.target.value as RoutineDeliveryChannel)}>
              {DELIVERY_CHANNELS.map(c=><option key={c.value} value={c.value}>{c.label}</option>)}
            </select></label>
            <label>Recipient<input required placeholder={channelSpec.placeholder} value={deliveryRecipient} onChange={e=>setDeliveryRecipient(e.target.value)}/></label>
          </>}
          <p>{deliveryHint}</p>
        </>}
        {error && <p role="alert">{error}</p>}
        <footer><button type="button" disabled={busy} onClick={close}>Cancel</button><button className="primary" disabled={busy||!draft.name.trim()||!draft.instruction.trim()||!cron||needsRecipient}>{initial?'Save changes':'Create routine'}</button></footer>
      </>}
    </form>
  </dialog>;
}
