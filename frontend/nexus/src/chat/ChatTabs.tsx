import {openChatTabs} from './openChatTabs.ts';
import {useEffect,useLayoutEffect,useRef,useState,useSyncExternalStore} from 'react';
import {Pin, Plus, X} from 'lucide-react';
import {AgentBlobAvatar, GroupClusterAvatar} from './AgentBlobAvatar.tsx';
import type {ChatController} from './controller.ts';
import type {ChatState} from './state.ts';
import type {SessionExportFile} from '../gateway/index.ts';
import {lineageRows,type LineageRow} from './search-helpers.ts';
import {summarizeCompressResult} from './context-helpers.ts';

function download(file:SessionExportFile){
  const url=URL.createObjectURL(new Blob([file.text],{type:file.mime+';charset=utf-8'}));
  const a=document.createElement('a');a.href=url;a.download=file.filename;document.body.appendChild(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

// Tabs are local views. Closing a tab must never delete its session.
export function ChatTabs({state,controller,chats,agent,rewind,review,tasks}:{state:ChatState;controller:ChatController;chats:()=>void;agent:()=>void;rewind?:()=>void;review?:()=>void;tasks?:()=>void}){
  const id=state.sessionId||'';
  const opened=useSyncExternalStore(openChatTabs.subscribe,openChatTabs.snapshot,openChatTabs.snapshot);
  const titles=useRef(new Map<string,string>());
  useLayoutEffect(()=>{
    for(const session of state.sessions) if(opened.includes(session.sessionId)) titles.current.set(session.sessionId,session.title || 'Untitled chat');
    for(const key of titles.current.keys()) if(!opened.includes(key))titles.current.delete(key);
  },[opened,state.sessions]);
  const [mode,setMode]=useState<'actions'|'rename'|'delete'|'branches'>('actions');
  const [branches,setBranches]=useState<LineageRow[]|null>(null);
  const [message,report]=useState('');
  const pop=useRef<HTMLDivElement>(null),strip=useRef<HTMLDivElement>(null);
  const validOpened=opened.filter(Boolean);
  const tabs=id?(validOpened.includes(id)?validOpened:[...validOpened,id]):validOpened;
  const current=state.sessions.find(s=>s.sessionId===id);
  const active=()=>strip.current?.querySelector<HTMLElement>('[aria-selected=true]');
  const close=()=>pop.current?.hidePopover();
  useLayoutEffect(()=>{
    pop.current?.setAttribute('popover','auto');
    close();
    if(id)openChatTabs.open(id);
    active()?.scrollIntoView({block:'nearest',inline:'nearest'});
  },[id]);
  useEffect(()=>{
    if(!state.sessionsLoaded)return;
    const known=new Set(state.sessions.map(s=>s.sessionId));
    for(const key of validOpened){
      if(key!==id&&!known.has(key))openChatTabs.close(key);
    }
  },[state.sessionsLoaded,state.sessions,id,validOpened]);
  useEffect(()=>{
    const escape=(e:KeyboardEvent)=>{if(e.key==='Escape'&&pop.current?.matches(':popover-open')){
      e.preventDefault();e.stopImmediatePropagation();close();active()?.focus();
    }};
    window.addEventListener('keydown',escape,true);window.addEventListener('resize',close);
    return()=>{window.removeEventListener('keydown',escape,true);window.removeEventListener('resize',close);};
  },[]);
  function actions(){
    const el=pop.current,b=active()?.getBoundingClientRect();if(!el||!b)return;
    setMode('actions');report('');el.style.left=Math.max(6,Math.min(b.left,innerWidth-238))+'px';el.style.top=b.bottom+6+'px';
    el.showPopover();requestAnimationFrame(()=>el.querySelector('button')?.focus());
  }
  function openBranches(){
    setMode('branches');setBranches(null);report('');
    void controller.sessionLineage(id).then(lineage=>{
      if(lineage)setBranches(lineageRows(lineage));
      else{setBranches([]);report('Branches are unavailable on this gateway.');}
    });
  }
  function select(key:string){
    if(key===id){actions();return;}
    if(key)void controller.selectSession(key);
  }
  function remove(key:string){
    if(key===id){
      const next=tabs.find(k=>k&&k!==key);if(!next||state.pending)return;
      void controller.selectSession(next);
    }
    openChatTabs.close(key);
  }
  return <div className="nx-session-tabs" data-zone-tabstrip="">
    <div ref={strip} role="tablist" aria-label="Chat tabs">{tabs.map((key,i)=>{
      const session=state.sessions.find(s=>s.sessionId===key);
      const status=controller.tabStatus(key);
      const title=session?.title || titles.current.get(key) || 'Untitled chat';
      const isGroup=Boolean(session?.isGroup || key.startsWith('group'));
      const agentId=(session as {agentId?:string|null}|undefined)?.agentId;
      return <div key={key} role="presentation" className="nx-session-tab-wrap" data-active={key===id || undefined}>
        <button type="button" role="tab" title={title} aria-label={status ? `${title}, ${status}` : title} aria-selected={key===id} tabIndex={key===id?0:-1}
          onClick={()=>select(key)} onContextMenu={e=>{if(key===id){e.preventDefault();actions();}}}
          onKeyDown={e=>{
            if(['ArrowLeft','ArrowRight','Home','End'].includes(e.key)&&tabs.length>1){
              e.preventDefault();const pos=e.key==='Home'?0:e.key==='End'?tabs.length-1:(i+(e.key==='ArrowLeft'?-1:1)+tabs.length)%tabs.length;
              if(pos!==i){select(tabs[pos]);requestAnimationFrame(()=>active()?.focus());}
            }
          }}>
          {isGroup ? <GroupClusterAvatar size={15} /> : <AgentBlobAvatar agentId={agentId} name={title} isPrimary={!agentId || agentId === 'jaeger' || agentId === 'default'} size={15} />}
          {status&&<span aria-hidden="true" title={status}>{status==='Unread'?'●':'…'}</span>}{session?.pinned&&<Pin size={13}/>}<span>{title}</span>
        </button>
        {tabs.length>1&&key&&<button type="button" className="nx-session-tab-close" aria-label={'Close tab '+title} disabled={!!state.pending&&key===id}
          onKeyDown={e=>e.stopPropagation()} onClick={e=>{e.stopPropagation();remove(key);}}><X size={14}/></button>}
      </div>;
    })}
      <button type="button" className="nx-session-tab-new" aria-label="New chat tab" title="New chat"
        onClick={()=>void controller.newSession()}><Plus size={15}/></button>
    </div>
    <div ref={pop} className="nx-chat-tab-menu" role="dialog" aria-label="Chat actions" onKeyDown={e=>e.stopPropagation()}>
      {mode==='actions'&&<>
        <button disabled={!!state.pending} onClick={()=>{close();void controller.newSession();}}>New chat</button>
        <button onClick={()=>{close();chats();}}>Open chat list</button>
        <button onClick={()=>{close();agent();}}>Agent details</button>
        {id&&<><button onClick={()=>setMode('rename')}>Rename chat</button>
          <button disabled={!!state.pending} onClick={()=>{close();void controller.branchSession(id);}}>Branch chat</button>
          <button disabled={!!state.pending || !!state.openRequest || state.connection !== 'open' || state.healthFailed}
            onClick={()=>{close();void controller.send('/fresh');}}>Fresh session</button>
          <button disabled={!!state.pending || !!state.openRequest || state.connection !== 'open' || state.healthFailed}
            onClick={async()=>{try{const r=await controller.compressSession(id);if(!r)report('Checkpoint compaction is unavailable on this gateway.');else report(summarizeCompressResult(r));}catch(e){report(e instanceof Error?e.message:'Could not create checkpoint.');}}}>Continue with checkpoint</button>
          <button onClick={openBranches}>Branches…</button>
          {review&&<button onClick={()=>{close();review();}}>Review changes…</button>}
          {tasks&&<button onClick={()=>{close();tasks();}}>Background tasks…</button>}
          {rewind&&<button disabled={!!state.pending} onClick={()=>{close();rewind();}}>Rewind…</button>}
          <button onClick={async()=>{const file=await controller.exportSession(id,'md');if(file){download(file);close();}else report('Export is unavailable on this gateway.');}}>Export chat (Markdown)</button>
          <button onClick={async()=>{if(await controller.pinChat(id,!current?.pinned))close();else report('Chat pinning is unavailable on this gateway.');}}>{current?.pinned?'Unpin chat':'Pin chat'}</button>
          <button onClick={async()=>{try{await navigator.clipboard.writeText(id);close();}catch{report('Clipboard unavailable.');}}}>Copy session ID</button>
          <button disabled={!!state.pending} onClick={()=>setMode('delete')}>Delete chat…</button></>}
        {message&&<p role="status">{message}</p>}
      </>}
      {mode==='rename'&&<form onSubmit={e=>{e.preventDefault();const value=String(new FormData(e.currentTarget).get('title')).trim();if(value){close();void controller.renameSession(id,value);}}}>
        <input name="title" aria-label="Chat title" required autoFocus defaultValue={current?.title} onFocus={e=>e.target.select()}/><button>Save</button></form>}
      {mode==='branches'&&<div className="nx-chat-branches" aria-label="Chat branches">
        {branches===null&&<p role="status">Loading branches…</p>}
        {branches?.map(row=><button key={row.sessionId} data-relation={row.relation} style={{paddingLeft:9+row.depth*12}}
          disabled={row.relation==='current'||!!row.missing||!!state.pending} aria-current={row.relation==='current'?'page':undefined}
          title={row.relation==='branch'?'Branch of this chat':row.relation==='ancestor'?'Parent chat':'Open chat'}
          onClick={()=>{close();void controller.selectSession(row.sessionId);}}>
          {row.relation==='branch'?'↳ ':''}{row.title}{row.relation==='current'&&<small> · open</small>}</button>)}
        {branches?.length===1&&<p>No parents or branches yet. Use Branch chat to make one.</p>}
        {message&&<p role="status">{message}</p>}
      </div>}
      {mode==='delete'&&<><p>Delete “{current?.title}” permanently?</p><button disabled={!!state.pending} onClick={()=>{close();void controller.deleteSession(id);}}>Delete chat</button></>}
      {mode!=='actions'&&<button onClick={close}>Cancel</button>}
    </div>
  </div>;
}