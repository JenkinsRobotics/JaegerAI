// Adapted from Hermes Desktop app/routines (Nous Research, MIT; notice in routines.css).
import {useEffect, useRef, useState} from 'react';
import {ChevronRight, Copy, KeyRound, Pause, Pencil, Play, Plus, RefreshCw, Send, X} from 'lucide-react';
import type {Routine, RoutineCatchUpStatus, RoutineControlsPatch, RoutineDeliverTo, RoutineDeliveryChannel, RoutineEventActivationResult, RoutineEventSource, RoutineIncident, RoutineRunsReport, RoutineTriggerType} from '../gateway/types';
import type {PageProps} from './shared';
import './routines.css';

// Optional gateway extension: read('routines') => {routines: Info[], templates?: Template[]}.
// Only UI-safe strings, no raw logs/config. action('routines', run|stop|edit, {id,...draft})
// must return {ok:true}; edit replaces only name, instruction and local cron.
type Draft = {
  name:string;
  instruction:string;
  cron:string;
  triggerType?:RoutineTriggerType;
  eventSource?:string;
  eventFilter?:string;
  deliverTo?:RoutineDeliverTo;
  deliveryChannel?:RoutineDeliveryChannel;
  deliveryRecipient?:string;
  activeHours?:string;
  activeDays?:string;
  cooldownS?:number | null;
  maxRuns?:number | null;
  expiresAt?:number | null;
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
  {value: 'matrix', label: 'Matrix', placeholder: '!room_id:server or @user:server'},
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
function formatTrigger(row: Routine, info?: Info): string {
  if (row.triggerType === 'webhook') return 'Inbound webhook';
  if (row.triggerType === 'event') {
    const src = row.eventSource || '*';
    return row.eventFilter ? `Event: ${src} (${row.eventFilter})` : `Event: ${src}`;
  }
  return info?.schedule || info?.cron || row.cronExpr || 'Schedule unavailable';
}
type Extra = {destinations?:{
  read(id:string):Promise<Record<string,unknown>>;
  action(id:string,action:string,input:Record<string,unknown>):Promise<Record<string,unknown>>;
}};
const labels = {failed:'Failed', delivery:'Not delivered', overdue:'Overdue', running:'Running', finished:'Finished'};
const LIFECYCLE_LABELS: Record<string, string> = {
  active: 'Active',
  paused: 'Paused',
  outside_window: 'Outside window',
  cooldown: 'Cooldown',
  disabled: 'Disabled',
  expired: 'Expired',
};
const groups = ['Needs attention','Scheduled','Paused','Finished'];
const description = 'Let an agent do something on its own at the times you choose, and send you the results.';
const unavailable = 'Unavailable';
function group(row:Routine, info?:Info) {
  if (info?.status === 'finished' || row.lifecycleStatus === 'expired') return 3;
  if (info?.status && info.status !== 'running') return 0;
  if (row.lifecycleStatus === 'paused' || row.lifecycleStatus === 'disabled' || !row.enabled) return 2;
  return 1;
}
function lifecycleLabel(row: Routine, info?: Info): string {
  if (info?.status) return labels[info.status];
  if (row.lifecycleStatus && LIFECYCLE_LABELS[row.lifecycleStatus]) return LIFECYCLE_LABELS[row.lifecycleStatus];
  return row.enabled ? 'On' : 'Paused';
}
function toLocalDateTimeInput(ts: number | null | undefined): string {
  if (!ts || !Number.isFinite(ts)) return '';
  const d = new Date(ts * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return [d.getFullYear(), pad(d.getMonth() + 1), pad(d.getDate())].join('-') + 'T' + [pad(d.getHours()), pad(d.getMinutes())].join(':');
}
function fromLocalDateTimeInput(value: string): number | null {
  const clean = value.trim();
  if (!clean) return null;
  const ms = Date.parse(clean);
  return Number.isFinite(ms) ? Math.floor(ms / 1000) : null;
}
function formatTimingWindow(row: Routine): string | undefined {
  const parts: string[] = [];
  if (row.activeHours) parts.push(row.activeHours);
  if (row.activeDays) parts.push(row.activeDays);
  if (typeof row.cooldownS === 'number' && row.cooldownS > 0) parts.push(String(row.cooldownS) + 's cooldown');
  return parts.length ? parts.join(' · ') : undefined;
}
function matches(query:string, text:string) {
  return query.toLowerCase().trim().split(/\s+/).every(word=>text.toLowerCase().includes(word));
}

export default function Page({gateway,go,back,routineId,onOpenRoutine,onReturn,section,createRequest}:PageProps & {
  section?: string; createRequest?: number;
  routineId?: string;
  onOpenRoutine?: (id: string, label: string) => void;
  onReturn?: () => void;
}) {
  const api = (gateway as PageProps['gateway'] & Extra).destinations;
  const [rows,setRows] = useState<Routine[]|null>(null);
  const [infos,setInfos] = useState(new Map<string,Info>());
  const [template,setTemplate] = useState<Template>();
  const [templates,setTemplates] = useState<Template[]>([]);
  const [incidents,setIncidents] = useState<RoutineIncident[]>([]);
  const [catchUp,setCatchUp] = useState<RoutineCatchUpStatus|null>(null);
  const [eventSources,setEventSources] = useState<RoutineEventSource[]>([]);
  const [id,select] = useState(routineId ?? '');
  const showList = () => onReturn ? onReturn() : select('');
  const [query,search] = useState('');
  const [sheet,open] = useState<'new'|'edit'|null>(null);
  const [busy,setBusy] = useState(true);
  const [error,setError] = useState('');
  const [revision,reload] = useState(0);
  const [revealedToken,setRevealedToken] = useState<{routineId:string;routineName:string;token:string}|null>(null);
  const [copiedToken,setCopiedToken] = useState(false);
  useEffect(() => {
    if (createRequest && gateway.createRoutine) open('new');
  }, [createRequest, gateway]);
  const [eventOpen,setEventOpen] = useState(false);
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
        const [incList, cu, srcList] = await Promise.all([
          gateway.listRoutineIncidents?.('open', 50).catch(()=>[] as RoutineIncident[]),
          gateway.getRoutineCatchUp?.().catch(()=>null),
          gateway.listRoutineEventSources?.().catch(()=>[] as RoutineEventSource[]),
        ]);
        if(!active) return;
        if(Array.isArray(incList)) setIncidents(incList);
        setCatchUp(cu ?? null);
        if(Array.isArray(srcList)) setEventSources(srcList);
      } catch { /* H10 incident/catch-up panels are optional. */ }
    }
    void load(); return ()=>{active=false};
  },[gateway,api,revision]);
  async function change(work:()=>Promise<unknown>) {
    if(busy) return;
    setBusy(true); setError('');
    try { await work(); open(null); refresh(); }
    catch {setBusy(false); setError('Change not confirmed. Refresh before trying again.');}
  }
  function copyToken(token: string) {
    try { void navigator.clipboard?.writeText(token); setCopiedToken(true); setTimeout(()=>setCopiedToken(false), 1800); } catch {}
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
  const create=<button className="primary" disabled={busy||!gateway.createRoutine} title={!gateway.createRoutine?'Creation unavailable':undefined} onClick={()=>{setTemplate(undefined);setError('');open('new')}}><Plus size={16}/>New automation</button>;
  const retry=<button aria-label="Refresh routines" title="Refresh routines" disabled={busy} onClick={refresh}><RefreshCw size={15}/></button>;
  const searching=(rows?.length??0)>=9;
  const visible=rows?.filter(x => {
    const paused = !x.enabled || x.lifecycleStatus === 'paused';
    switch (section) {
      case 'routines': return !paused && x.lifecycleStatus !== 'expired' && !['event','webhook'].includes(x.triggerType ?? '');
      case 'schedules': return !['event','webhook'].includes(x.triggerType ?? '');
      case 'events': return x.triggerType === 'event';
      case 'webhooks': return x.triggerType === 'webhook';
      case 'paused': return paused;
      case 'missed': return [...(catchUp?.overdue ?? []), ...(catchUp?.planned ?? [])].some(r => r.routineKey === x.id);
      case 'retry': return group(x,infos.get(x.id)) === 0 || incidents.some(i => i.routineKey === x.id);
      default: return true;
    }
  }).filter(x=>!searching || matches(query,[x.name,infos.get(x.id)?.agent,infos.get(x.id)?.schedule,infos.get(x.id)?.cron].join(' ')));
  return <div className="nd-routines" onKeyDown={e=>{
    if(e.key!=='Escape'||sheet||e.defaultPrevented) return;
    e.stopPropagation(); if(id) showList(); else if(query) search(''); else back();
  }}>
    <div className="stage" key={row?.id??'list'}>
      {row && <nav><button onClick={showList}>Routines</button> / <span>{row.name}</span></nav>}
      <header><div><div className="title"><h1>{row?.name??'Automations'}</h1>
        {row && <span className={row.lifecycleStatus==='expired'?'chip bad':(row.lifecycleStatus==='paused'||row.lifecycleStatus==='outside_window'||row.lifecycleStatus==='cooldown')?'chip warn':'chip'}>{lifecycleLabel(row,info)}</span>}</div>
        {!row && !!rows?.length && <p>{description}</p>}</div>
        <div className="actions">{row ? <>
          <button className="primary" disabled={busy||!allow(run)} title={allow(run)?'Control this run':'Run control unavailable'} onClick={()=>void act(run)}>{run==='stop'?'Stop':row.enabled?'Run now':'Run routine'}</button>
          {info?.status!=='finished' && <button disabled={busy||!gateway.enableRoutine} title={gateway.enableRoutine?toggle:'Scheduling unavailable'} aria-label={toggle} onClick={()=>void change(()=>gateway.enableRoutine!(row.id,!row.enabled))}>{row.enabled?<Pause size={16}/>:<Play size={16}/>}</button>}
          <button aria-label="Edit" title={edit?'Edit':'Editing unavailable'} disabled={busy||!edit} onClick={()=>{setError('');open('edit')}}><Pencil size={16}/></button>
        </> : !!rows?.length && create}{rows && retry}</div>
      </header>
      {!sheet && error && <div role="alert">{error} <button disabled={busy} onClick={refresh}>Retry</button></div>}
      {revealedToken && (
        <section className="card token-banner" role="status" aria-label="One-time webhook token">
          <div>
            <strong>Webhook token for {revealedToken.routineName} (shown once)</strong>
            <small>Endpoint: <code>POST /v1/routines/{revealedToken.routineId}/webhook</code> · Send via <code>Authorization: Bearer</code>, <code>X-Routine-Token</code>, or HMAC-SHA256 <code>X-Jaeger-Signature-256</code>.</small>
            <code className="secret-value">{revealedToken.token}</code>
          </div>
          <div className="actions">
            <button type="button" onClick={()=>copyToken(revealedToken.token)}><Copy size={14}/>{copiedToken?'Copied':'Copy token'}</button>
            <button type="button" aria-label="Dismiss token" onClick={()=>setRevealedToken(null)}><X size={14}/>Dismiss</button>
          </div>
        </section>
      )}
      {row ? <Detail gateway={gateway} info={info} row={row} go={go} busy={busy} onChanged={refresh} retry={allow('run')&&!busy?()=>void act('run'):undefined}
        onRotateToken={row.triggerType==='webhook' && gateway.rotateRoutineWebhookToken && !busy ? ()=>void change(async()=>{
          const res = await gateway.rotateRoutineWebhookToken!(row.id);
          if (res.webhookToken) setRevealedToken({routineId: res.routine.id, routineName: res.routine.name, token: res.webhookToken});
        }) : undefined}/> :
       !rows ? busy && <div className="card skeleton" role="status" aria-label="Loading routines">{[0,1,2,3].map(i=><i key={i}/>)}</div> :
       section === 'templates' ? <div className="sections">
          <h2>Automation templates</h2>
          {!templates.length && <p>No templates available.</p>}
          {templates.map(t => <button key={t.name} className="row" disabled={!gateway.createRoutine}
            onClick={() => { setTemplate(t); open('new'); }}><span>{t.name}</span><small>{t.category}</small></button>)}
        </div> :
       !rows.length ? <div className="empty"><h2>No routines yet</h2><p>{description}</p>{create}</div> :
       <div className="sections">
        {section === 'runs' && <p>Select an automation to inspect its run history and open linked chats.</p>}
        {section === 'retry' && <p>Review failed runs and open incidents. Select an automation to retry a failed run or adjust its cooldown.</p>}
        {section === 'missed' && !catchUp && <p>Catch-up status unavailable.</p>}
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
        {section === 'events' && gateway.activateEventRoutines && (
          <EventActivator
            open={eventOpen}
            onToggle={()=>setEventOpen(v=>!v)}
            activate={gateway.activateEventRoutines}
            eventSources={eventSources}
            onActivated={refresh}
          />
        )}
        {searching && <input type="search" aria-label="Search routines" placeholder="Search routines" value={query} onChange={e=>search(e.target.value)}/>}
        {!visible?.length && <p>No matching automations.</p>}
        {groups.map((name,index)=>{
          const items=visible?.filter(x=>group(x,infos.get(x.id))===index);
          return items?.length ? <section key={name}><h2>{name}<small>{items.length}</small></h2><div className="card">
            {items.map(x=>{
              const meta=infos.get(x.id);
              const badge = meta?.status ? labels[meta.status] : (x.lifecycleStatus && x.lifecycleStatus !== 'active' && x.lifecycleStatus !== 'disabled' ? LIFECYCLE_LABELS[x.lifecycleStatus] : '');
              const timing = formatTimingWindow(x);
              return <button key={x.id} className="row" onClick={()=>onOpenRoutine ? onOpenRoutine(x.id, x.name) : select(x.id)}>
                <span className="copy"><span>{x.name}</span><small>{formatTrigger(x,meta)}{timing ? ' · ' + timing : ''}</small></span>
                {badge && index!==3 && <span className={x.lifecycleStatus==='expired'?'chip bad':(x.lifecycleStatus==='paused'||x.lifecycleStatus==='outside_window'||x.lifecycleStatus==='cooldown')?'chip warn':'chip'}>{badge}</span>}
                {meta?.agent && <code>{meta.agent}</code>}<ChevronRight size={16}/>
              </button>
            })}
          </div></section>:null;
        })}
       </div>}
    </div>
    {sheet && <Sheet seed={template} initial={sheet==='edit' && row?{name:row.name,instruction:info!.instruction!,cron:info!.cron!}:undefined}
      templates={templates} eventSources={eventSources} busy={busy} error={error} close={()=>{open(null);setTemplate(undefined);setError('')}}
      save={draft=>sheet==='edit'
        ? void act('edit',{name:draft.name,instruction:draft.instruction,cron:draft.cron})
        : void change(async()=>{
            const res = await gateway.createRoutine!(draft.name,draft.instruction,draft.cron,{
              triggerType:draft.triggerType,
              eventSource:draft.eventSource,
              eventFilter:draft.eventFilter,
              deliverTo:draft.deliverTo,
              deliveryChannel:draft.deliveryChannel,
              deliveryRecipient:draft.deliveryRecipient,
              activeHours:draft.activeHours,
              activeDays:draft.activeDays,
              cooldownS:draft.cooldownS,
              maxRuns:draft.maxRuns,
              expiresAt:draft.expiresAt,
            });
            if (res?.webhookToken) {
              setRevealedToken({routineId: res.routine.id, routineName: res.routine.name, token: res.webhookToken});
            }
          })}/>}
  </div>;
}

function formatWhen(ts: number | null): string {
  if (!ts) return '—';
  try { return new Date(ts * 1000).toLocaleString(); } catch { return '—'; }
}

function Detail({gateway,row,info,go,busy,onChanged,retry,onRotateToken}:{gateway:PageProps['gateway'];row:Routine;info?:Info;go:PageProps['go'];busy:boolean;onChanged:()=>void;retry?:()=>void;onRotateToken?:()=>void}) {
  const [expanded,expand]=useState(false);
  const [h10,setH10]=useState<RoutineRunsReport|null>(null);
  const [activeHours,setActiveHours]=useState(row.activeHours||'');
  const [activeDays,setActiveDays]=useState(row.activeDays||'');
  const [cooldownText,setCooldownText]=useState(typeof row.cooldownS==='number'?String(row.cooldownS):'');
  const [maxRunsText,setMaxRunsText]=useState(typeof row.maxRuns==='number'?String(row.maxRuns):'');
  const [expiresText,setExpiresText]=useState(toLocalDateTimeInput(row.expiresAt));
  const [savingControls,setSavingControls]=useState(false);
  const [controlsErr,setControlsErr]=useState('');
  useEffect(()=>{
    setActiveHours(row.activeHours||'');
    setActiveDays(row.activeDays||'');
    setCooldownText(typeof row.cooldownS==='number'?String(row.cooldownS):'');
    setMaxRunsText(typeof row.maxRuns==='number'?String(row.maxRuns):'');
    setExpiresText(toLocalDateTimeInput(row.expiresAt));
    setControlsErr('');
  },[row.id,row.activeHours,row.activeDays,row.cooldownS,row.maxRuns,row.expiresAt]);
  useEffect(()=>{
    let active=true;
    setH10(null);
    if(Array.isArray(info?.runs) || !gateway.getRoutineRuns) return ()=>{active=false};
    void gateway.getRoutineRuns(row.id, 30).then(r=>{if(active) setH10(r)}).catch(()=>{/* optional H10 fallback */});
    return ()=>{active=false};
  },[gateway,row.id,info?.runs]);
  const text=info?.instruction||unavailable;
  const long=text.length>640||text.split('\n').length>8;
  const timingSummary = formatTimingWindow(row);
  const runsSummary = typeof row.maxRuns === 'number'
    ? String(row.runCount ?? 0) + ' / ' + String(row.maxRuns)
    : (typeof row.runCount === 'number' && row.runCount > 0 ? String(row.runCount) : undefined);
  const facts:[string, string | undefined][]=[
    [row.triggerType==='webhook'||row.triggerType==='event'?'Trigger':'Frequency', formatTrigger(row,info)],
    ['Last ran',info?.last],
    ['Next run',row.lifecycleStatus==='expired'?'Expired':row.lifecycleStatus==='paused'&&row.pausedUntil?('Paused until ' + formatWhen(row.pausedUntil)):(row.triggerType==='webhook'||row.triggerType==='event'?(row.enabled?'Waiting for trigger':'Paused'):(row.enabled?info?.next:'Paused'))],
    ['Send results to',formatDelivery(row,info)],
    ...(timingSummary ? [['Timing window', timingSummary] as [string, string]] : []),
    ...(row.expiresAt ? [['Expires at', formatWhen(row.expiresAt)] as [string, string]] : []),
    ...(runsSummary ? [['Runs', runsSummary] as [string, string]] : []),
  ];
  const hasG4Controls = !!(gateway.pauseRoutine || gateway.resumeRoutine || gateway.updateRoutineControls);
  async function runControl(work: () => Promise<unknown>) {
    if (savingControls || busy) return;
    setSavingControls(true); setControlsErr('');
    try { await work(); onChanged(); }
    catch (e) { setControlsErr(e instanceof Error ? e.message : 'Could not update routine controls.'); }
    finally { setSavingControls(false); }
  }
  async function saveTimingControls() {
    if (!gateway.updateRoutineControls) return;
    const cooldownVal = cooldownText.trim();
    const cooldownS = cooldownVal === '' ? null : Number(cooldownVal);
    if (cooldownS !== null && (!Number.isFinite(cooldownS) || cooldownS < 0)) {
      setControlsErr('Cooldown must be a non-negative number of seconds.');
      return;
    }
    const maxRunsVal = maxRunsText.trim();
    const maxRuns = maxRunsVal === '' ? null : Number(maxRunsVal);
    if (maxRuns !== null && (!Number.isInteger(maxRuns) || maxRuns < 1)) {
      setControlsErr('Max runs must be a positive integer.');
      return;
    }
    const patch: RoutineControlsPatch = {
      activeHours: activeHours.trim(),
      activeDays: activeDays.trim(),
      cooldownS,
      maxRuns,
      expiresAt: fromLocalDateTimeInput(expiresText),
    };
    await runControl(() => gateway.updateRoutineControls!(row.id, patch));
  }
  const healthClass = h10 ? (h10.health.state==='ok'?'chip':h10.health.state==='degraded'?'chip warn':'chip bad') : 'chip';
  return <div className="sections">
    {group(row,info)===0 && <div role="alert">{labels[info!.status!]} {retry && <button onClick={retry}>Retry</button>}</div>}
    <section className="card summary"><div><h2>Instruction</h2><p className={long&&!expanded?'fold':''}>{text}</p>
      {long && <button aria-expanded={expanded} onClick={()=>expand(!expanded)}>{expanded?'Collapse':'Expand'}</button>}</div>
      <dl>{facts.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value||unavailable}</dd></div>)}</dl>
    </section>
    {hasG4Controls && (
      <section className="card timing-box" aria-label="Timing window and lifecycle controls">
        <div className="event-bar-head">
          <div>
            <h2>Timing window &amp; pause/expiry</h2>
            <small>Restrict active hours/days, enforce cooldowns, pause temporarily, or set automatic expiry.</small>
          </div>
          <div className="actions">
            {gateway.pauseRoutine && row.lifecycleStatus !== 'expired' && <>
              <button type="button" disabled={savingControls||busy} onClick={()=>void runControl(()=>gateway.pauseRoutine!(row.id,{durationS:3600}))}>Pause 1h</button>
              <button type="button" disabled={savingControls||busy} onClick={()=>void runControl(()=>gateway.pauseRoutine!(row.id,{durationS:86400}))}>Pause 24h</button>
            </>}
            {gateway.resumeRoutine && (row.lifecycleStatus==='paused' || row.lifecycleStatus==='disabled' || row.lifecycleStatus==='expired' || !row.enabled) && (
              <button type="button" className="primary" disabled={savingControls||busy} onClick={()=>void runControl(()=>gateway.resumeRoutine!(row.id,{clearExpiry:row.lifecycleStatus==='expired'}))}>
                {row.lifecycleStatus==='expired' ? 'Resume & clear expiry' : 'Resume'}
              </button>
            )}
          </div>
        </div>
        {gateway.updateRoutineControls && (
          <div className="timing-grid">
            <label>Active hours<input placeholder="09:00-17:00" value={activeHours} onChange={e=>setActiveHours(e.target.value)}/></label>
            <label>Active days<input placeholder="mon-fri or weekdays" value={activeDays} onChange={e=>setActiveDays(e.target.value)}/></label>
            <label>Cooldown (s)<input type="number" min={0} placeholder="300" value={cooldownText} onChange={e=>setCooldownText(e.target.value)}/></label>
            <label>Max runs<input type="number" min={1} placeholder="Unlimited" value={maxRunsText} onChange={e=>setMaxRunsText(e.target.value)}/></label>
            <label>Expires at<input type="datetime-local" value={expiresText} onChange={e=>setExpiresText(e.target.value)}/></label>
            <div className="timing-save">
              <button type="button" className="primary" disabled={savingControls||busy} onClick={()=>void saveTimingControls()}>Save timing</button>
            </div>
          </div>
        )}
        {controlsErr && <p role="alert">{controlsErr}</p>}
      </section>
    )}
    {row.triggerType==='webhook' && (
      <section className="card webhook-box" aria-label="Webhook ingress">
        <div>
          <h2>Webhook ingress</h2>
          <p><code>POST /v1/routines/{row.id}/webhook</code></p>
          <small>Accepts <code>Authorization: Bearer &lt;token&gt;</code>, <code>X-Routine-Token</code>, or HMAC-SHA256 <code>X-Jaeger-Signature-256</code> / <code>X-Hub-Signature-256</code>.</small>
        </div>
        {onRotateToken && (
          <button type="button" onClick={onRotateToken}><KeyRound size={15}/>Rotate token</button>
        )}
      </section>
    )}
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

function EventActivator({open,onToggle,activate,eventSources,onActivated}:{
  open:boolean;
  onToggle:()=>void;
  activate:NonNullable<PageProps['gateway']['activateEventRoutines']>;
  eventSources:RoutineEventSource[];
  onActivated:()=>void;
}) {
  const [eventSource,setEventSource]=useState('');
  const [eventType,setEventType]=useState('');
  const [payloadText,setPayloadText]=useState('{}');
  const [running,setRunning]=useState(false);
  const [err,setErr]=useState('');
  const [result,setResult]=useState<RoutineEventActivationResult|null>(null);

  async function submit(dryRun: boolean) {
    if (running) return;
    const src = eventSource.trim();
    if (!src) { setErr('Event source is required.'); return; }
    let payload: Record<string,unknown> = {};
    const raw = payloadText.trim();
    if (raw) {
      try {
        const parsed = JSON.parse(raw);
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
          setErr('Payload must be a JSON object.');
          return;
        }
        payload = parsed as Record<string,unknown>;
      } catch {
        setErr('Payload must be valid JSON.');
        return;
      }
    }
    setRunning(true); setErr('');
    try {
      const res = await activate({eventSource: src, eventType: eventType.trim(), payload, dryRun});
      setResult(res);
      if (!dryRun && res.triggeredCount > 0) onActivated();
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Event activation failed.');
    } finally {
      setRunning(false);
    }
  }

  return <section className="card event-bar" aria-label="Inbound event activation">
    <div className="event-bar-head">
      <div>
        <strong>Inbound event activation</strong>
        <small>Preview or dispatch an event payload to enabled event-triggered routines.</small>
      </div>
      <button type="button" onClick={onToggle}>{open ? 'Hide' : 'Test event'}</button>
    </div>
    {open && <div className="event-form">
      <div className="event-fields">
        <label>Event source
          <input list="routine-event-source-options" placeholder="gmail, slack, github, linear" value={eventSource} onChange={e=>setEventSource(e.target.value)}/>
          <datalist id="routine-event-source-options">
            {eventSources.map(s=><option key={s.id} value={s.id}>{s.label}</option>)}
          </datalist>
        </label>
        <label>Event type (optional)
          <input list="routine-event-type-options" placeholder="message.received, pr.opened" value={eventType} onChange={e=>setEventType(e.target.value)}/>
          <datalist id="routine-event-type-options">
            {(eventSources.find(s=>s.id===eventSource.trim().toLowerCase())?.eventTypes || []).map(t=><option key={t} value={t}/>)}
          </datalist>
        </label>
      </div>
      <label>JSON payload (optional)<textarea rows={3} value={payloadText} onChange={e=>setPayloadText(e.target.value)}/></label>
      {err && <p role="alert">{err}</p>}
      <div className="actions">
        <button type="button" disabled={running || !eventSource.trim()} onClick={()=>void submit(true)}>Dry run</button>
        <button type="button" className="primary" disabled={running || !eventSource.trim()} onClick={()=>void submit(false)}><Send size={14}/>Activate event</button>
      </div>
      {result && <div className="event-result" role="status">
        <small>
          {result.dryRun ? 'Dry run' : 'Activated'} for <code>{result.eventSource}</code>{result.eventType ? <> (<code>{result.eventType}</code>)</> : null}:{' '}
          {result.matchedCount} matched{result.dryRun ? '' : `, ${result.triggeredCount} triggered`}.
        </small>
        {result.matched.length > 0 && <ul>
          {result.matched.map(m=><li key={m.routineId}><strong>{m.name}</strong> <small>{m.eventSource}{m.eventFilter ? ` · ${m.eventFilter}` : ''}</small></li>)}
        </ul>}
        {result.errors.length > 0 && <p role="alert">{result.errors.map(e=>`${e.name}: ${e.error}`).join(' · ')}</p>}
      </div>}
    </div>}
  </section>;
}

function Sheet({seed,initial,templates,eventSources,busy,error,close,save}:{seed?:Template;initial?:Draft;templates:Template[];eventSources:RoutineEventSource[];busy:boolean;error:string;close:()=>void;save:(draft:Draft)=>void}) {
  const dialog=useRef<HTMLDialogElement>(null);
  const [draft,set]=useState<Draft | undefined>(initial ?? seed);
  const [query,search]=useState('');
  const [triggerType,setTriggerType]=useState<RoutineTriggerType>(initial?.triggerType||'cron');
  const [eventSource,setEventSource]=useState(initial?.eventSource||'gmail');
  const [eventFilter,setEventFilter]=useState(initial?.eventFilter||'');
  const [frequency,choose]=useState(initial || seed ? 'Custom' : 'Daily');
  const [time,at]=useState('09:00');
  const [day,on]=useState('1');
  const [deliverTo,setDeliverTo]=useState<RoutineDeliverTo>(initial?.deliverTo||'bot_dm');
  const [deliveryChannel,setDeliveryChannel]=useState<RoutineDeliveryChannel>(initial?.deliveryChannel||'slack');
  const [deliveryRecipient,setDeliveryRecipient]=useState(initial?.deliveryRecipient||'');
  const [activeHours,setActiveHours]=useState(initial?.activeHours||'');
  const [activeDays,setActiveDays]=useState(initial?.activeDays||'');
  const [cooldownText,setCooldownText]=useState(typeof initial?.cooldownS==='number'?String(initial.cooldownS):'');
  const [maxRunsText,setMaxRunsText]=useState(typeof initial?.maxRuns==='number'?String(initial.maxRuns):'');
  const [expiresText,setExpiresText]=useState(toLocalDateTimeInput(initial?.expiresAt));
  const selectedSource = eventSources.find(s=>s.id===eventSource.trim().toLowerCase());
  useEffect(()=>{const el=dialog.current!;el.showModal();return ()=>el.close()},[]);
  const [hour,minute]=time.split(':').map(Number);
  const cron=frequency==='Custom'?draft?.cron.trim():`${minute} ${frequency==='Hourly'?'*':hour} ${frequency==='Monthly'?day:'*'} * ${frequency==='Weekly'?day:frequency==='Weekdays'?'1-5':'*'}`;
  const choices=templates.filter(t=>matches(query,t.name+' '+t.category));
  const channelSpec=DELIVERY_CHANNELS.find(c=>c.value===deliveryChannel)||DELIVERY_CHANNELS[0];
  const needsCron=(initial || triggerType==='cron') && !cron;
  const needsEventSource=!initial && triggerType==='event' && !eventSource.trim();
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
    <form onSubmit={e=>{e.preventDefault();if(draft && !needsCron && !needsEventSource && !busy && !needsRecipient)save({
      name:draft.name.trim(),
      instruction:draft.instruction.trim(),
      cron: (initial || triggerType==='cron') ? (cron || '') : '',
      ...(!initial ? {
        triggerType,
        ...(triggerType==='event' ? {eventSource:eventSource.trim(), eventFilter:eventFilter.trim()} : {}),
        deliverTo,
        ...(deliverTo==='channel' ? {deliveryChannel, deliveryRecipient:deliveryRecipient.trim()} : {}),
        ...(activeHours.trim() ? {activeHours: activeHours.trim()} : {}),
        ...(activeDays.trim() ? {activeDays: activeDays.trim()} : {}),
        ...(cooldownText.trim() && Number.isFinite(Number(cooldownText)) ? {cooldownS: Number(cooldownText)} : {}),
        ...(maxRunsText.trim() && Number.isInteger(Number(maxRunsText)) && Number(maxRunsText) > 0 ? {maxRuns: Number(maxRunsText)} : {}),
        ...(fromLocalDateTimeInput(expiresText) !== null ? {expiresAt: fromLocalDateTimeInput(expiresText)} : {}),
      } : {}),
    })}}>
      <h2>{initial?'Edit routine':'New routine'}<button type="button" aria-label="Close" disabled={busy} onClick={close}><X size={16}/></button></h2>
      {!draft ? <><p>Start from</p><button type="button" onClick={()=>set({name:'',instruction:'',cron:''})}>Blank routine<ChevronRight size={16}/></button>
        {templates.length ? <><input type="search" aria-label="Search templates" placeholder="Search templates" value={query} onChange={e=>search(e.target.value)}/>
          {!choices.length && <p>No matching templates.</p>}
          {choices.map(t=><button key={t.category+t.name} type="button" onClick={()=>{set(t);choose('Custom')}}><span>{t.name}<small>{t.category}</small></span><ChevronRight size={16}/></button>)}</>:null}</> : <>
        <label>Name<input required value={draft.name} onChange={e=>set({...draft,name:e.target.value})}/></label>
        <label>Instruction<textarea rows={5} required value={draft.instruction} onChange={e=>set({...draft,instruction:e.target.value})}/></label>
        {!initial && (
          <label>Trigger<select value={triggerType} onChange={e=>setTriggerType(e.target.value as RoutineTriggerType)}>
            <option value="cron">Schedule (cron)</option>
            <option value="webhook">Inbound webhook</option>
            <option value="event">Inbound event</option>
          </select></label>
        )}
        {(initial || triggerType==='cron') && <>
          <label>Frequency (local time)<select value={frequency} onChange={e=>{choose(e.target.value);on('1')}}>{['Hourly','Daily','Weekdays','Weekly','Monthly','Custom'].map(f=><option key={f}>{f}</option>)}</select></label>
          {frequency==='Custom'?<label>Cron expression<input required placeholder="0 9 * * 1" value={draft.cron} onChange={e=>set({...draft,cron:e.target.value})}/></label>:<>
            {frequency==='Weekly' && <label>On<select value={day} onChange={e=>on(e.target.value)}>{['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'].map((s,i)=><option key={s} value={i}>{s}</option>)}</select></label>}
            {frequency==='Monthly' && <label>Day of month<input required type="number" min={1} max={31} value={day} onChange={e=>on(e.target.value)}/></label>}
            {frequency==='Hourly'?<label>Minute of each hour<input type="number" min={0} max={59} required value={time.split(':')[1]} onChange={e=>at('09:'+e.target.value)}/></label>:<label>At<input type="time" required value={time} onChange={e=>at(e.target.value)}/></label>}
          </>}
        </>}
        {!initial && triggerType==='webhook' && (
          <p>Generates a one-time webhook secret on creation. Calls to <code>/v1/routines/&lt;id&gt;/webhook</code> accept Bearer, X-Routine-Token, or HMAC-SHA256 signatures.</p>
        )}
        {!initial && triggerType==='event' && <>
          {eventSources.length > 0 && (
            <label>Listener catalog
              <select value={selectedSource ? selectedSource.id : '__custom'} onChange={e=>{
                if (e.target.value !== '__custom') setEventSource(e.target.value);
              }}>
                {eventSources.map(s=><option key={s.id} value={s.id}>{s.label} ({s.id})</option>)}
                <option value="__custom">Custom source / wildcard (*)</option>
              </select>
            </label>
          )}
          <label>Event source<input required placeholder="gmail, slack, github, linear, or *" value={eventSource} onChange={e=>setEventSource(e.target.value)}/></label>
          <label>Event filter (optional)<input placeholder={selectedSource?.filterHints.join(', ') || 'event_type=pr.opened, repo=...'} value={eventFilter} onChange={e=>setEventFilter(e.target.value)}/></label>
          {selectedSource && selectedSource.filterHints.length > 0 && (
            <div className="hint-chips">
              {selectedSource.filterHints.map(hint=>(
                <button key={hint} type="button" onClick={()=>setEventFilter(prev=>prev.trim() ? prev.trim() + ', ' + hint : hint)}>+ {hint}</button>
              ))}
            </div>
          )}
        </>}
        {!initial && (
          <details className="timing-details">
            <summary>Timing window &amp; expiry (optional)</summary>
            <div className="timing-grid">
              <label>Active hours<input placeholder="09:00-17:00" value={activeHours} onChange={e=>setActiveHours(e.target.value)}/></label>
              <label>Active days<input placeholder="mon-fri or weekdays" value={activeDays} onChange={e=>setActiveDays(e.target.value)}/></label>
              <label>Cooldown (s)<input type="number" min={0} placeholder="300" value={cooldownText} onChange={e=>setCooldownText(e.target.value)}/></label>
              <label>Max runs<input type="number" min={1} placeholder="Unlimited" value={maxRunsText} onChange={e=>setMaxRunsText(e.target.value)}/></label>
              <label>Expires at<input type="datetime-local" value={expiresText} onChange={e=>setExpiresText(e.target.value)}/></label>
            </div>
          </details>
        )}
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
        <footer><button type="button" disabled={busy} onClick={close}>Cancel</button><button className="primary" disabled={busy||!draft.name.trim()||!draft.instruction.trim()||needsCron||needsEventSource||needsRecipient}>{initial?'Save changes':'Create routine'}</button></footer>
      </>}
    </form>
  </dialog>;
}
