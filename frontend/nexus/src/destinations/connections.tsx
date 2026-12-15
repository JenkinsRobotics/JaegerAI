/* Adapted from Hermes Desktop ConnectionsView, ConnectionsDirectoryRedesign and ConnectionSheet.
MIT License

Copyright (c) 2025 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
import {useEffect, useRef, useState} from 'react';
import {ChevronLeft, RefreshCw, Search, SlidersHorizontal, X} from 'lucide-react';
import type {PageProps} from './shared';
import './connections.css';

// destinations.read('connections') -> {connections: App[]} in display order.
// Only public catalog text, masked account labels and tool metadata; never auth material.
// action('connections', verb, {id, toolId?, enabled?}) -> {ok:true}, then reread.
// Connect/reconnect must be gateway-managed, without client-supplied credentials.
const states = {connected:'Connected', available:'Not connected', connecting:'Connecting',
  expired:'Expired', broken:'Needs attention', off:'Off', unknown:'Unknown'};
type Tool = {id:string; name:string; description?:string; enabled:boolean; editable?:boolean};
type Verb = 'connect'|'reconnect'|'disconnect'|'add';
type App = {id:string; name:string; category:string; subgroup?:string; description?:string;
  state:keyof typeof states; suggested?:boolean; actions?:Verb[]; accounts?:string[]; tools?:Tool[]};
const verbs:Record<Verb,string> = {connect:'Connect', reconnect:'Reconnect', disconnect:'Disconnect', add:'Add'};
const text = (v:unknown):v is string => typeof v==='string' && !!v.trim();
function valid(a:App) {
  return a && text(a.id) && text(a.name) && text(a.category) && Object.hasOwn(states,a.state) &&
    [a.description,a.subgroup].every(x=>x===undefined || typeof x==='string') &&
    (a.actions===undefined || Array.isArray(a.actions) && a.actions.every(x=>text(x)&&Object.hasOwn(verbs,x))) &&
    (a.accounts===undefined || Array.isArray(a.accounts) && a.accounts.every(text)) &&
    (a.tools===undefined || Array.isArray(a.tools) && a.tools.every(t=>t && text(t.id) && text(t.name) &&
      typeof t.enabled==='boolean' && (t.description===undefined || typeof t.description==='string')));
}
function groups(apps:App[], category:string, query:string, status:string) {
  const search=query.trim().toLowerCase();
  const filtered=!!(status || search || category);
  const sections:{title:string; rows:App[]; more:boolean; total:number}[]=[];
  const add=(title:string,rows:App[],limit=rows.length)=>{
    if(rows.length) sections.push({title,rows:rows.slice(0,limit),more:rows.length>limit,total:rows.length});
  };
  const matches=apps.filter(a=>(!category || category===a.category) &&
    (!status || (status==='Connected' ? a.state==='connected' : ['available','off','expired','broken'].includes(a.state))) &&
    [a.name,a.description,a.category,a.subgroup].some(x=>x?.toLowerCase().includes(search)));
  if(!filtered) add('Connected',matches.filter(a=>a.state==='connected'));
  const grouped=new Map<string,App[]>();
  for(const a of matches){
    if(!filtered && (a.state==='connected' || (a.suggested && a.category!=='Google'))) continue;
    const key=category ? a.subgroup || category : a.category;
    if(!grouped.has(key)) grouped.set(key,[]);
    grouped.get(key)!.push(a);
  }
  if(!filtered){
    add('Google',grouped.get('Google')||[],6);
    grouped.delete('Google');
    add('Suggested for you',matches.filter(a=>a.suggested && a.category!=='Google' && a.state!=='connected'));
  }
  for(const [name,rows] of grouped) add(name,rows,filtered ? rows.length : /engineering|productivity/i.test(name)?6:4);
  return sections;
}

function Detail({app,close,busy,run,error}:{app:App;close:()=>void;busy:boolean;error:string;
  run:(verb:Verb|'setTool',tool?:Tool)=>void}) {
  const dialog=useRef<HTMLDialogElement>(null);
  const [confirm,setConfirm]=useState(false);
  const [query,setQuery]=useState('');
  useEffect(()=>{
    const el=dialog.current!;
    el.showModal();
    return ()=>el.close();
  },[]);
  return <dialog className="conn-sheet" ref={dialog} aria-labelledby="conn-name" onCancel={close}
    onClick={e=>{if(e.target===dialog.current && e.clientX<e.currentTarget.getBoundingClientRect().left) close();}}>
    <header className="conn-sheet-header">
      <button className="close" aria-label="Close" onClick={close}><X size={18}/></button>
      <div className="line"><span className="conn-sheet-logo">{app.name[0]}</span>
        <div className="conn-sheet-heading"><h2 id="conn-name" className="conn-sheet-title">{app.name}</h2>
          <span>{states[app.state]}</span></div></div>
      {app.description && <p>{app.description}</p>}
    </header>
    <div className="body">
      {error && <p role="alert">{error}</p>}
      <section className="panel"><h3>Accounts</h3>
        {app.accounts?.map((label,i)=><p key={i}>{label}</p>)}
        {!app.accounts?.length && <p>{states[app.state]}</p>}
        {!app.actions?.length ? <p>Account controls unavailable.</p> : confirm ? <div>
          <p>Disconnect {app.name}? Jaeger will lose access to this app.</p>
          <div className="line"><button disabled={busy} onClick={()=>setConfirm(false)}>Cancel</button>
          <button disabled={busy} onClick={()=>{setConfirm(false);run('disconnect');}}>Disconnect</button></div>
        </div> : <div className="line">{app.actions.map(v=><button key={v} disabled={busy}
          onClick={()=>v==='disconnect'?setConfirm(true):run(v)}>{verbs[v]}</button>)}</div>}
      </section>
      <section className="panel"><h3>Tools</h3>
        {!app.tools ? <p>Tool details unavailable.</p> : !app.tools.length ? <p>No tools listed.</p> : <>
          <p>{app.tools.filter(t=>t.enabled).length} of {app.tools.length} on</p>
          <label className="conn-search"><Search size={16}/><input aria-label="Search tools" placeholder="Search tools" value={query} onChange={e=>setQuery(e.target.value)}/></label>
          {app.tools.filter(t=>[t.name,t.description].some(x=>x?.toLowerCase().includes(query.trim().toLowerCase()))).map(t=>
            <label key={t.id} className="line tool"><span>{t.name}<small>{t.description}</small></span>
              <input type="checkbox" role="switch" checked={t.enabled} disabled={busy || t.editable!==true} onChange={()=>run('setTool',t)}/></label>)}
          <p className="no-tools">No matching tools.</p></>}
      </section>
    </div>
  </dialog>;
}

export default function Page({gateway,back}:PageProps) {
  const api=gateway.destinations;
  const [apps,setApps]=useState<App[]>();
  const [loading,setLoading]=useState(true);
  const [error,setError]=useState('');
  const [version,reload]=useState(0);
  const [id,select]=useState('');
  const [category,setCategory]=useState('');
  const [query,setQuery]=useState('');
  const [status,setStatus]=useState('');
  const [busy,setBusy]=useState(false);
  const search=useRef<HTMLInputElement>(null);
  const page=useRef<HTMLDivElement>(null);
  const app=apps?.find(a=>a.id===id);
  useEffect(()=>{
    let live=true;
    setLoading(true);setError('');
    async function load(){
      try {
        const data=await api?.read('connections');
        const rows=data?.connections;
        if(data?.ok===false || !Array.isArray(rows) || !rows.every(valid) || new Set(rows.map(a=>a.id)).size!==rows.length) throw Error();
        if(live) setApps(rows);
      } catch {if(live) setError('Connections unavailable.');}
      finally {if(live) setLoading(false);}
    }
    void load();return ()=>{live=false;};
  },[api,version]);
  useEffect(()=>{
    function shortcut(e:KeyboardEvent){
      if(!app && e.key==='/' && !e.defaultPrevented && !e.repeat && !e.altKey && !e.ctrlKey && !e.metaKey &&
        !(e.target instanceof Element && e.target.closest('input,textarea,select,[contenteditable]'))){
        e.preventDefault();search.current?.focus();
      }
    }
    window.addEventListener('keydown',shortcut);return ()=>window.removeEventListener('keydown',shortcut);
  },[app]);
  async function run(verb:Verb|'setTool',tool?:Tool){
    if(!app || !api || busy || loading) return;
    setBusy(true);setError('');
    try {
      const result=await api.action('connections',verb,{id:app.id,...(tool?{toolId:tool.id,enabled:!tool.enabled}:{})});
      if(result.ok!==true) throw Error();
      setLoading(true);reload(v=>v+1);
    } catch {setError('Change not confirmed. Refresh connections to check the current status.');}
    finally {setBusy(false);}
  }
  const sections=groups(apps||[],category,query,status);
  function navigate(name:string){setCategory(name);page.current?.scrollTo(0,0);}
  return <div className="nd-connections"><div className="conn-page" ref={page}>
    <header className="conn-header"><button className="crumb" onClick={()=>category?navigate(''):back()}><ChevronLeft size={15}/>{category?'Connections':'Back'}</button>
      <h1 className="conn-title">{category||'Connections'}</h1>
      {!category && <p className="conn-subtitle">Connect the apps you already use with Jaeger.</p>}
    </header>
    <div className="conn-toolbar">
      <label className="conn-search"><Search size={16}/><input ref={search} type="search" placeholder={category?`Search ${category}`:'Search connections'} aria-label="Search connections" value={query} onChange={e=>setQuery(e.target.value)}/><kbd>/</kbd></label>
      <label className="filters"><SlidersHorizontal size={16}/><select aria-label="Filter by status" value={status} onChange={e=>setStatus(e.target.value)}>
        <option value="">Filters</option><option>Connected</option><option>Not connected</option></select></label>
      <button aria-label="Refresh connections" disabled={busy||loading} onClick={()=>reload(v=>v+1)}><RefreshCw size={15}/></button>
    </div>
    {error && !app && <div role="alert" className="panel">{error} {apps && 'Showing last known results.'} <button onClick={()=>reload(v=>v+1)}>Try again</button></div>}
    {loading && <div role="status">Loading connections…</div>}
    {apps && !sections.length && <div className="panel">{query||status ? <>No connections match. <button onClick={()=>{setQuery('');setStatus('');}}>Clear all</button></> : 'No connections listed.'}</div>}
    <div className="conn-sections">{sections.map(({title,rows,more,total},index)=><section key={index}>
      <div className="line section-head"><h2>{title}</h2>{more && <button className="conn-section-link" onClick={()=>navigate(title)}>See all {total}</button>}</div>
      <div className="panel conn-grid">{rows.map(a=><div className="conn-app-row" key={a.id}>
        <button className="conn-app-trigger" onClick={()=>select(a.id)}><span className="conn-logo-tile">{a.name[0]}</span>
          <span className="conn-app-text"><span className="conn-app-name">{a.name}</span><span className="conn-app-desc">{a.description||states[a.state]}</span></span></button>
        <button className="conn-cta-btn" onClick={()=>select(a.id)}>{a.state==='connected'?'Manage':a.actions?.includes('reconnect')?'Reconnect':a.actions?.includes('connect')?'Connect':a.actions?.includes('add')?'Add':'Details'}</button>
      </div>)}</div>
    </section>)}</div>
    {app && <Detail key={app.id} app={app} busy={busy||loading} error={error} run={run} close={()=>select('')}/>}
  </div></div>;
}
