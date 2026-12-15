// Adapted from Hermes Agent desktop app/agent-settings/{directory,overview}.tsx
// Copyright (c) 2025 Nous Research. MIT notice in agents.css.
import React, {useEffect, useRef, useState} from 'react';
import type {PageProps} from './shared';
import './agents.css';

type Agent = {id:string; name:string};
type RecordData = Record<string,unknown>;
const record = (v:unknown):v is RecordData => !!v && typeof v==='object' && !Array.isArray(v);
const text = (v:unknown) => typeof v==='string' ? v.trim() : '';
// Optional destinations.read('agents', {}) -> {sections:string[], agents:[{id, machine, isDefault, section}]}.
// read('agents',{agentId}) -> {agentId, overview:{[field below]: safe display label or count}}.
// Never return raw instructions, credentials, provider configuration or transcripts.
// action('agents','createSection',{name}) -> {section:name}; 'importAgent',{} opens a
// host-owned picker and confirmation, returning {agentId} or {cancelled:true}.
const groups = [
  ['Who it is', [['name','Name'],['instructions','Instructions'],['style','Conversation style'],['voice','Voice']]],
  ['How it thinks', [['model','AI model'],['memory','Memory'],['usage','Usage']]],
  ['What it can use', [['connections','Connected apps'],['skills','Skills'],['actions','Actions'],['plugins','Plugins'],['browser','Browser'],['messaging','Messaging']]],
  ['How it works on its own', [['routines','Routines'],['approvals','Approvals']]],
  ['Advanced', [['workspace','Workspace'],['limits','Limits']]],
] as const;

function Overview({agent,gateway}:{agent:Agent;gateway:PageProps['gateway']}) {
  const [data,setData]=useState<RecordData|null>();
  const [attempt,retry]=useState(0);
  useEffect(()=>{
    let active=true;
    setData(undefined);
    async function load(){
      try {
        const result=await gateway.destinations?.read('agents',{agentId:agent.id});
        if(result?.agentId!==agent.id || !record(result.overview)) throw Error();
        if(active) setData(result.overview);
      } catch { if(active) setData(null); }
    }
    void load();
    return ()=>{active=false};
  },[gateway,agent.id,attempt]);
  return <div className="agent-overview-stack">
    {groups.map(([title,fields])=>{
      const rows=fields.map(([key,label])=>{
        const v=key==='name'?agent.name:data?.[key];
        const value=typeof v==='number' && Number.isFinite(v)?String(v):text(v);
        return value && <div key={key} className="agent-overview-row">{label}<span className="agent-overview-row-value" title={value}>{value}</span></div>;
      });
      return rows.some(Boolean) && <section key={title}><h2>{title}</h2>{rows}</section>;
    })}
    {!data && <div role="status">{data===undefined?'Loading agent details…':<>Additional agent details unavailable. <button onClick={()=>retry(i=>i+1)}>Retry</button></>}</div>}
  </div>;
}

export default function Page({gateway,go,back}:PageProps) {
  const nav=gateway.navigation;
  const api=gateway.destinations;
  const [roster,setRoster]=useState<Agent[]|null>();
  const [meta,setMeta]=useState(new Map<string,RecordData>());
  const [sections,setSections]=useState<string[]>([]);
  const [query,setQuery]=useState('');
  const [selected,select]=useState('');
  const [revision,refresh]=useState(0);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [mode,setMode]=useState<'agent'|'section'>('agent');
  const [name,setName]=useState('');
  const dialog=useRef<HTMLDialogElement>(null);
  const page=useRef<HTMLDivElement>(null);
  const generation=useRef(0);
  const current=roster?.find(a=>a.id===selected);
  useEffect(()=>{
    const version=++generation.current;
    setRoster(undefined); setMeta(new Map()); setSections([]);
    async function load(){
      try {
        const agents=await nav?.agents();
        if(!Array.isArray(agents)) throw Error();
        if(version===generation.current) setRoster(agents);
      } catch { if(version===generation.current) setRoster(null); }
    }
    async function labels(){
      try {
        const info=await api?.read('agents',{});
        if(!info || version!==generation.current) return;
        if(Array.isArray(info.agents)) setMeta(new Map(info.agents.filter(record).map(a=>[text(a.id),a])));
        if(Array.isArray(info.sections)) setSections([...new Set(info.sections.map(text).filter(Boolean))]);
      } catch { /* Optional machine labels must not block the roster. */ }
    }
    void load(); void labels();
    return ()=>{generation.current++};
  },[nav,api,revision]);
  useEffect(()=>{if(page.current) page.current.scrollTop=0},[selected]);
  function open(id:string){setError(''); select(id)}
  function promptFor(kind:typeof mode){
    setMode(kind);setName('');setError('');dialog.current?.showModal();
  }
  async function run(kind:'agent'|'section'|'import'|'chat'){
    if(busy) return;
    const version=generation.current;
    const label=name.trim();
    setBusy(true); setError('');
    try {
      if(kind==='chat'){
        if(!current || !nav) throw Error();
        const session=await nav.chat(current.id);
        if(!session.sessionId) throw Error();
        if(version===generation.current) go('chat',session.sessionId);
        return;
      }
      let id='';
      if(kind==='agent'){
        const created=await nav?.createAgent(label);
        if(!created?.id || created.name!==label) throw Error();
        id=created.id;
      } else if(kind==='import'){
        const result=await api?.action('agents','importAgent',{});
        if(result?.cancelled===true) return;
        id=text(result?.agentId);
        if(!id) throw Error();
      } else {
        const result=await api?.action('agents','createSection',{name:label});
        if(result?.section!==label) throw Error();
      }
      if(version!==generation.current) return;
      if(id){
        const agents=await nav?.agents();
        if(!agents?.some(a=>a.id===id)) throw Error();
        if(version!==generation.current) return;
        setRoster(agents); setQuery(''); open(id);
      } else refresh(i=>i+1);
      dialog.current?.close();
    } catch {
      if(version===generation.current) setError(kind==='chat'?'Could not open this agent’s chat.':'Could not confirm this change. Check the directory before trying again.');
    } finally {if(version===generation.current) setBusy(false)}
  }
  const needle=query.trim().toLocaleLowerCase();
  const visible=roster?.filter(a=>`${a.name} ${text(meta.get(a.id)?.machine)}`.toLocaleLowerCase().includes(needle))??[];
  const grid=(agents:Agent[])=><div className="agent-directory-grid">{agents.map(a=>{
    const info=meta.get(a.id);
    const subtitle=[info?.isDefault===true?'Default':'',text(info?.machine)].filter(Boolean).join(' · ');
    return <button key={a.id} disabled={busy} className="agent-directory-card" onClick={()=>open(a.id)}>
      <span className="orb" aria-hidden>{Array.from(a.name)[0]}</span>
      <span className="agent-directory-card-copy"><span className="agent-directory-card-name">{a.name}</span>
        {subtitle && <span className="agent-directory-card-meta">{subtitle}</span>}</span>
      <span className="agent-directory-card-chevron" aria-hidden>›</span>
    </button>;
  })}</div>;
  const prefs=<button className="agent-directory-settings-link" onClick={()=>go('settings:agents')}>Open in Settings</button>;
  return <div ref={page} className="nd-agents agent-directory-scroll"><div className="frame">
    <button className="crumb" disabled={busy} onClick={()=>current?open(''):back()}>‹ {current?'Agents':'Back'}</button>
    {current ? <>
      <header><h1><select aria-label="Switch agent" value={current.id} disabled={busy} onChange={e=>open(e.target.value)}>
        {roster?.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}
      </select></h1>{prefs}<button className="agent-open-chat" disabled={busy} onClick={()=>void run('chat')}>{busy?'Opening…':'Open chat'}</button></header>
      {error && <p role="alert">{error}</p>}
      <Overview key={current.id} gateway={gateway} agent={current}/>
    </> : <>
      <header><div><h1>Agents</h1><p>Manage your Jaeger agents and their preferences.</p></div>
        <button disabled={!api||busy} onClick={()=>promptFor('section')}>＋ New section</button>
        <button disabled={!api||busy} onClick={()=>void run('import')}>Import agent</button>
        <button disabled={!nav||busy} onClick={()=>promptFor('agent')}>＋ Create agent</button>
      </header>
      {error && !dialog.current?.open && <p role="alert">{error}</p>}
      {(roster?.length??0)>=9 && <input type="search" aria-label="Search agents" placeholder="Search" value={query} onChange={e=>setQuery(e.target.value)} onKeyDown={e=>{if(e.key==='Escape')setQuery('')}}/>}
      <div className="agent-directory-sections"><section><h2>Your agents <small>{roster && visible.length}</small></h2>
        {roster===undefined?<p role="status">Loading agents…</p>:roster===null?<p role="alert">Agent list unavailable. <button onClick={()=>refresh(i=>i+1)}>Retry</button></p>:<>
          {!visible.length && <p>{needle?'No results':'No agents yet.'}</p>}
          {needle?grid(visible):<>{grid(visible.filter(a=>!sections.includes(text(meta.get(a.id)?.section))))}
            {sections.map(section=><details key={section} open><summary>{section}</summary>{grid(visible.filter(a=>meta.get(a.id)?.section===section))}</details>)}
          </>}
        </>}
      </section><section><h2>All agents</h2><div className="agent-directory-shared-row">Agent preferences {prefs}</div></section></div>
    </>}
    <dialog ref={dialog} aria-label={`Create ${mode}`} onCancel={e=>{if(busy)e.preventDefault()}} onClose={()=>setError('')}>
      <form onSubmit={e=>{e.preventDefault(); if(name.trim()) void run(mode)}}>
        <h2>Create {mode}</h2><input required autoFocus aria-label="Name" placeholder="Name" value={name} disabled={busy} onChange={e=>setName(e.target.value)}/>
        {error && <p role="alert">{error}</p>}
        <footer><button type="button" disabled={busy} onClick={()=>dialog.current?.close()}>Cancel</button><button className="agent-open-chat" disabled={busy||!name.trim()}>{busy?'Creating…':'Create'}</button></footer>
      </form>
    </dialog>
  </div></div>;
}
