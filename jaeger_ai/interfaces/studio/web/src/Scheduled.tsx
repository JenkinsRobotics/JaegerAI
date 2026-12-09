import {useEffect,useState} from 'react';
import { api } from "./api";
import {SettingsPage} from './SettingsPage';
import './settings/controls.css';
type Schedule={name:string;prompt:string;cron:string;status:string;next_run_at:string|null;last_run_at:string|null};
type Data={enabled:boolean;schedules:Schedule[];waiting_for:string};
const when=(time:string|null)=>time?new Date(time).toLocaleString():'—';
function toLocalInput(time: string | null) {
  if (!time) return "";
  const date = new Date(time);
  if (Number.isNaN(date.getTime())) return "";
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
    .toISOString().slice(0, 19);
}
export function Scheduled(){const[data,setData]=useState<Data>(),[error,setError]=useState(''),[busy,setBusy]=useState(false),[form,setForm]=useState(false),[editing,setEditing]=useState<Schedule>(),[name,setName]=useState(''),[prompt,setPrompt]=useState(''),[cron,setCron]=useState('0 9 * * *'),[at,setAt]=useState(''),[mode,setMode]=useState('once'),[filter,setFilter]=useState('active');
const load=()=>api<Data>('/api/schedules').then(setData);
useEffect(()=>{void load().catch(e=>setError(String(e)));const timer=setInterval(()=>void load().catch(()=>{}),5000);return()=>clearInterval(timer);},[]);
async function act(fn:()=>Promise<unknown>){setBusy(true);setError('');try{await fn();await load();}catch(e){setError(String(e));}finally{setBusy(false);}}
function edit(row?:Schedule){setEditing(row);setName(row?.name||'');setPrompt(row?.prompt||'');setMode(row&&row.cron!=='@once'?'cron':'once');setCron(row?.cron&&row.cron!=='@once'?row.cron:'0 9 * * *');setAt(row?.cron === '@once' && row.next_run_at && Date.parse(row.next_run_at) > Date.now() ? toLocalInput(row.next_run_at) : '');setForm(true);}
async function saveSchedule() {
  const original = editing?.cron === "@once" ? editing.next_run_at : null;
  const schedule = mode === "once"
    ? { at: original && at === toLocalInput(original) ? original : new Date(at).toISOString() }
    : { cron };
  await api("/api/schedules/save", { name, prompt, ...schedule });
  setForm(false);
}
return <SettingsPage title="Scheduled tasks" hint="Planned work for the primary agent, using its existing tools and permissions."><div className="page-actions"><button onClick={()=>edit()}>New scheduled task</button><button onClick={()=>{edit();setName("Weekly skill review");setPrompt("Review installed skills and recent task receipts. Identify repeated failures, missing tests and improvement opportunities. Save a review report in workspace/ and propose specific changes for approval; do not claim neural-weight training or publish changes.");setMode("cron");setCron("0 9 * * 1");}}>Skill review template</button></div>{error&&<p role="alert">{error}</p>}
<section className="settings-section"><label className="toggle"><input type="checkbox" role="switch" checked={data?.enabled||false} disabled={busy||!data} onChange={e=>{const enabled=e.target.checked;void act(()=>api('/api/settings/patch',{changes:{automation:{enabled}}}));}}/><span>Run scheduled tasks</span></label><p>Runs while this app is open and the primary agent is idle, in the selected conversation. Due tasks wait while voice mode is listening. Turn voice mode off to let scheduled work run.</p><p role="status">{data?.enabled?`Scheduler enabled · ${data.waiting_for}`:'Scheduler paused'}</p></section>
{form&&<form className="settings-section" onSubmit={e=>{e.preventDefault();void act(saveSchedule);}}><div className="setting-row"><label htmlFor="schedule-name">Name</label><input id="schedule-name" required maxLength={100} readOnly={Boolean(editing)} value={name} onChange={e=>setName(e.target.value)}/></div><label htmlFor="schedule-prompt">Task instructions</label><textarea className="settings-json" id="schedule-prompt" required maxLength={12000} value={prompt} onChange={e=>setPrompt(e.target.value)}/><div className="setting-row"><label htmlFor="schedule-mode">When</label><select id="schedule-mode" value={mode} onChange={e=>setMode(e.target.value)}><option value="once">Once</option><option value="cron">Recurring (cron)</option></select></div>{mode==='once'?<div className="setting-row"><label htmlFor="schedule-time">Date and time · this computer</label><input id="schedule-time" type="datetime-local" step={1} required value={at} onChange={e=>setAt(e.target.value)}/></div>:<div className="setting-row"><div><label htmlFor="schedule-cron">Cron expression</label><p>Minute hour day month weekday · robot local time. 0 9 * * * means daily at 9 AM.</p></div><input id="schedule-cron" required value={cron} onChange={e=>setCron(e.target.value)}/></div>}<div className="settings-buttons"><button type="submit" disabled={busy}>{editing?.status === "paused" ? "Save and resume schedule" : "Save schedule"}</button><button type="button" onClick={()=>setForm(false)}>Cancel</button></div></form>}
<section className="settings-section"><div className="settings-buttons" role="group" aria-label="Schedule filters">{['active','history','all'].map(f=><button key={f} aria-pressed={f===filter} onClick={()=>setFilter(f)}>{f==='active'?'Upcoming':f==='history'?'Completed & cancelled':'All'}</button>)}</div>{data?.schedules.filter(s=>filter==='all'||(filter==='active'?['active','paused'].includes(s.status):['done','cancelled'].includes(s.status))).map(s=><article key={s.name} className="scheduled-task"><h2>{s.name} <small>{s.status==='done'?'dispatched':s.status}</small></h2><p>{s.prompt}</p><p>{s.cron==='@once'?'Once':s.cron} · Next: {when(s.next_run_at)}<br/>Last dispatched: {when(s.last_run_at)}</p><div className="settings-buttons"><button onClick={()=>edit(s)}>Edit</button>{['active','paused'].includes(s.status)&&<><button disabled={busy} onClick={()=>void act(()=>api('/api/schedules/state',{name:s.name,status:s.status==='active'?'paused':'active'}))}>{s.status==='active'?'Pause':'Resume'}</button><button disabled={busy} onClick={()=>void act(()=>api('/api/schedules/state',{name:s.name,status:'cancelled'}))}>Cancel schedule</button></>}</div></article>)}{data&&!data.schedules.length&&<p>No schedules yet. Create a task and choose when it should run.</p>}<a href="#tasks" style={{ display: 'inline-flex', alignItems: 'center', minHeight: 28 }}>Review task results →</a></section>
</SettingsPage>;}
