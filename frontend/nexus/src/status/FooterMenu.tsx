import {useEffect,useLayoutEffect,useRef,useState,type ReactNode} from 'react';
import {createPortal} from 'react-dom';
import {Check,ChevronRight,Copy,FolderOpen,RefreshCw,X} from 'lucide-react';
import type {FooterAPI,TrayNotice,ApprovalChoice,EstopStatus} from '../gateway/index.ts';
import {workspaceLabel,versionChipLabel} from './model.ts';

export type Panel='notifications'|'account'|'workspace'|'approvals'|'estop'|'client'|'backend'|'customize';
export type Target={panel:Panel;anchor:HTMLElement};
type Props={target:Target;close:()=>void;api?:FooterAPI;cwd:string;sid:string|null;mode:string;version:string;account:string;
 estop?:EstopStatus|null;onSetEstop?:(active:boolean,reason?:string)=>Promise<void>;
 refresh:()=>void;intro:()=>void;files:()=>void;customize:ReactNode};
const modes: [ApprovalChoice,string,string][]=[
 ['manual','Manual','Ask before actions that require approval'],
 ['smart','Smart','Automatically assess actions and ask when needed'],
 ['off','Off','Run without approval prompts']
];
export function FooterMenu({target:{anchor,panel},close,api,cwd,sid,mode,version,account,estop,onSetEstop,refresh,intro,files,customize}:Props){
 const box=useRef<HTMLDivElement>(null),alive=useRef(true);
 const [notice,tell]=useState(''),[busy,wait]=useState(false),[confirm,ask]=useState(false);
 const [items,setItems]=useState<TrayNotice[]|null>(null);
 const [projects,setProjects]=useState<{name:string;path:string}[]>([]);
 const [release,setRelease]=useState<Awaited<ReturnType<FooterAPI['updates']>>|null>(null);
 const [path,enter]=useState(''),[changing,edit]=useState(false),[estopReason,setEstopReason]=useState('');
 const tray=panel==='notifications',side=tray||panel==='account';
 const exit=useRef(close);exit.current=close;
 useLayoutEffect(()=>{
   const el=box.current!;
   function place(){const b=anchor.getBoundingClientRect();
     el.style.left=Math.max(6,Math.min(innerWidth-el.offsetWidth-6,side?b.right:b.right-el.offsetWidth))+'px';
     el.style.bottom=Math.max(6,Math.min(innerHeight-el.offsetHeight-6,side?innerHeight-b.bottom:innerHeight-b.top+6))+'px';}
   function outside(e:Event){if(!el.contains(e.target as Node)&&!anchor.contains(e.target as Node))exit.current();}
   function keys(e:KeyboardEvent){
     if(e.key==='Escape'){e.preventDefault();e.stopImmediatePropagation();exit.current();anchor.focus();return;}
     if(e.target instanceof HTMLInputElement||!['ArrowUp','ArrowDown'].includes(e.key))return;
     const nodes=Array.from(el.querySelectorAll<HTMLButtonElement>('button:enabled'));if(!nodes.length)return;
     e.preventDefault();e.stopPropagation();const i=nodes.indexOf(document.activeElement as HTMLButtonElement);
     nodes[(i+(e.key==='ArrowDown'?1:-1)+nodes.length)%nodes.length].focus();
   }
   place();const ro=new ResizeObserver(place);ro.observe(el);el.focus({preventScroll:true});
   window.addEventListener('resize',place);window.addEventListener('keydown',keys,true);document.addEventListener('pointerdown',outside,true);document.addEventListener('focusin',outside,true);
   return()=>{ro.disconnect();window.removeEventListener('resize',place);window.removeEventListener('keydown',keys,true);document.removeEventListener('pointerdown',outside,true);document.removeEventListener('focusin',outside,true);};
 },[anchor,side]);
 async function run(job:()=>Promise<void>,error:string){
   if(busy)return;wait(true);tell('');try{await job();}catch(e){if(alive.current)tell(e instanceof Error&&e.message?e.message:error);}finally{if(alive.current)wait(false);}
 }
 function check(){if(panel==='client'||panel==='backend')void run(async()=>setRelease(await api!.updates(panel)),'Update checks are not connected to Jaeger yet.');}
 useEffect(()=>{
   alive.current=true;
   if(tray)void run(async()=>setItems(await api!.notifications()),'Jaeger’s notification feed is not connected yet.');
   if(panel==='workspace')void run(async()=>setProjects((await api!.projects()).slice(0,8)),'Project list unavailable.');
   return()=>{alive.current=false;};
 },[]);
 function change(value:string){void run(async()=>{await api!.change(sid,value);if(alive.current){refresh();close();}},'Workspace change not confirmed by Jaeger.');}
 function approval(value:ApprovalChoice){
   if(value==='off'&&!confirm){ask(true);return;}
   ask(false);void run(async()=>{await api!.approval(value);if(alive.current){refresh();close();}},'Jaeger did not confirm a change. Approval mode is controlled by the gateway.');
 }
 function read(id?:string){void run(async()=>{
   if(id)await api!.dismiss(id);else await api!.markRead((items??[]).filter(n=>n.unread).map(n=>n.id));
   setItems(await api!.notifications());refresh();
 },'Unable to refresh notifications.');}
 return createPortal(<div className="nx-foot-menu" ref={box} role="dialog" tabIndex={-1} aria-label={panel} data-slot={tray?'notification-tray':panel}>
   {tray&&<><h2>Notifications</h2>
    {items?.length===0&&<p>Nothing new right now.</p>}
    {items?.map(n=><article key={n.id}><button disabled={busy} aria-label="Dismiss" onClick={()=>read(n.id)}><X/></button><strong>{n.title}</strong>{n.unread&&<small>New</small>}<p>{n.body}</p></article>)}
    <button onClick={intro}>Open introduction<ChevronRight/></button>
    {items?.some(n=>n.unread)&&<button disabled={busy} onClick={()=>read()}>Mark all read</button>}
    <small>Updates stay here until you clear them.</small></>}
   {panel==='account'&&<><h2>{account||'Sign in to Jaeger'}</h2>
    {!account&&<><p>Continue in your browser to connect your Jaeger account.</p><button disabled={busy} onClick={()=>void run(async()=>{const url=await api!.signIn();if(alive.current)location.assign(url);},'Account sign-in is not connected to Jaeger yet.')}>Sign in<ChevronRight/></button></>}
    <button onClick={close}>Close</button></>}
   {panel==='workspace'&&<><h3>Workspace</h3><p>{cwd||'No workspace reported'}</p>
    {projects.map(p=><button disabled={busy||p.path===cwd} key={p.path} onClick={()=>change(p.path)}>{p.name||workspaceLabel(p.path)}{p.path===cwd&&<Check/>}</button>)}
    <button onClick={()=>edit(!changing)}>Change workspace…<FolderOpen/></button>
    {changing&&<form onSubmit={e=>{e.preventDefault();change(path.trim());}}><input autoFocus value={path} aria-label="Folder path" placeholder="Folder path" onChange={e=>enter(e.target.value)}/><button disabled={busy||!path.trim()}>Open folder</button></form>}
    <hr/><button disabled={!cwd} onClick={()=>void run(async()=>{await navigator.clipboard.writeText(cwd);tell('Path copied.');},'Clipboard access unavailable.')}>Copy path<Copy/></button>
    <button disabled={!cwd||busy} onClick={()=>void run(async()=>{await api!.reveal(cwd);if(alive.current)close();},'Reveal in Finder requires the local Jaeger gateway.')}>Reveal in Finder</button>
    <button disabled={!cwd} onClick={files}>Reveal in sidebar</button></>}
   {panel==='approvals'&&<><h3>Approval mode</h3><small>Changes Gateway access across chats. Individual tool grants stay separate.</small><hr/><div role="radiogroup" aria-label="Approval mode">
     {modes.map(([value,label,description])=><button key={value} disabled={busy} role="radio" aria-checked={mode===label} onClick={()=>approval(value)}><span>{label}<small>{description}</small></span>{mode===label&&<Check/>}</button>)}
    </div>{!modes.some(m=>m[1]===mode)&&<small>Current gateway policy: {mode}</small>}
    {confirm&&<><hr/><p>Grant full access and turn off approval prompts across this profile?</p><button onClick={()=>approval('off')}>Turn off prompts</button><button onClick={()=>ask(false)}>Cancel</button></>}</>}
   {(panel==='client'||panel==='backend')&&<><h2>{panel==='client'?'Client':'Backend'} updates</h2><p>{versionChipLabel(panel,version)}</p>
     {release&&<><strong>{release.available?'Available: '+release.latest:'Up to date'}</strong><p>{release.notes}</p></>}
     <button disabled={busy} onClick={check}>Check for updates<RefreshCw/></button>
     {release?.available&&<button disabled={busy} onClick={()=>{if(!confirm)return ask(true);void run(async()=>{await api!.apply(panel,release.latest);tell('Update requested.');ask(false);},'Update request was not confirmed.');}}>{confirm?'Confirm update':'Update '+panel}</button>}
     <button onClick={close}>Close</button></>}
   {panel==='estop'&&<><h3>Emergency Stop</h3><hr/>
     {estop?.active
       ? <><strong>Active — dispatch &amp; routines paused</strong>
           {estop.reason&&<p>Reason: {estop.reason}</p>}
           {!confirm
             ? <button disabled={busy||!onSetEstop} onClick={()=>ask(true)}>Release E-Stop</button>
             : <><hr/><p>Resume autonomous dispatch and routines?</p>
                 <button disabled={busy} onClick={()=>{ask(false);void run(async()=>{await onSetEstop!(false);if(alive.current)close();},'E-Stop release failed.');}}>Confirm release</button>
                 <button disabled={busy} onClick={()=>ask(false)}>Cancel</button></>}</>
       : <><p>Standby — autonomous dispatch and routines enabled.</p>
           <form onSubmit={e=>{e.preventDefault();if(!onSetEstop)return;void run(async()=>{await onSetEstop(true,estopReason);if(alive.current){setEstopReason('');close();}},'Failed to engage E-Stop.');}}>
             <input value={estopReason} aria-label="E-Stop reason" placeholder="Optional reason" onChange={e=>setEstopReason(e.target.value)}/>
             <button type="submit" data-danger="true" disabled={busy||!onSetEstop}>Engage E-Stop</button>
           </form></>}
     <small>Engaging E-Stop pauses autonomous dispatch and routine triggers until an owner releases it.</small></>}
   {panel==='customize'&&customize}
   {(busy||notice)&&<p role="status">{busy?'Loading…':notice}</p>}
 </div>,document.body);
}
