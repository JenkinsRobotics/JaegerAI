import { useState } from 'react';
import type { SessionSummary } from '../gateway/types.ts';

type Props = {
  agents: {id:string; label:string}[];
  sessions: SessionSummary[];
  start: (id:string,title:string)=>Promise<void>;
  open: (id:string)=>void;
};
export function SessionChooser({agents,sessions,start,open}:Props) {
  const [agent,setAgent]=useState(agents[0].id);
  const [title,setTitle]=useState('');
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const folders = new Set(sessions.map(s=>s.workspace).filter(Boolean));
  async function create(name:string) {
    if (busy) return;
    setBusy(true);
    setError('');
    try { await start(agent,name); }
    catch { setError('Session not confirmed. Check the chat list before retrying.'); }
    finally { setBusy(false); }
  }
  return <>
    <strong className="nx-direct-heading">New session</strong>
    <select aria-label="Agent" value={agent} disabled={busy} onChange={e=>setAgent(e.target.value)}>
      {agents.map(a=><option key={a.id} value={a.id}>{a.label}</option>)}
    </select>
    <form onSubmit={e=>{e.preventDefault(); if(title.trim()) void create(title.trim());}}>
      <input aria-label="Task name" maxLength={190} placeholder="Task name" value={title} onChange={e=>setTitle(e.target.value)} />
      <button disabled={busy||!title.trim()}>Create task session</button>
    </form>
    <button disabled={busy} onClick={()=>void create('')}>Quick chat · saved</button>
    {error && <span role="alert">{error}</span>}
    {folders.size>0 && <strong>By working folder</strong>}
    {[...folders].map(folder=><details key={folder}>
      <summary style={{overflowWrap:'anywhere'}}>{folder}</summary>
      {sessions.filter(s=>s.workspace===folder).map(s=><button key={s.sessionId} disabled={busy} onClick={()=>open(s.sessionId)}>{s.title}</button>)}
    </details>)}
  </>;
}
