import {Eye,EyeOff,RefreshCw,ChevronsDownUp} from 'lucide-react';
import {useEffect,useRef,useState} from 'react';
import type {Gateway} from '../gateway/index.ts';
import '@xterm/xterm/css/xterm.css';

type API=NonNullable<Gateway['workspace']>;
type Entry=Awaited<ReturnType<API['list']>>[number];
type Props={api:API;sid:string|null};
export function WorkspaceTool({api,sid,review,reveal}:Props & {review:boolean;reveal?:{path:string}}){
  const [ignored,showIgnored]=useState(false);
  const [cwd,setCwd]=useState('');
  useEffect(()=>{if(!review)void api.defaultCwd?.().then(setCwd).catch(()=>setCwd(''));},[api,review,sid]);
  const [trail,setTrail]=useState<Entry[]>([]);
  useEffect(()=>{if(reveal)setTrail([{name:reveal.path.split('/').pop()||'Workspace',path:reveal.path,directory:true}]);},[reveal]);
  const [rev,refresh]=useState(0);
  const [data,setData]=useState<Entry[]|string>('');
  useEffect(()=>{
    let active=true;
    const cur=trail.at(-1);
    setData('Loading…');
    const task=review ? sid ? api.diff(sid) : Promise.resolve('Select a chat to review changes.')
      : cur && !cur.directory ? api.read(cur.path) : api.list(cur?.path??cwd,ignored);
    task.then(result=>{if(active)setData(result || (review?'No changes':'Empty file'));},e=>{if(active)setData(e.status===404?'No workspace available.':e.message);});
    return ()=>{active=false;};
  },[api,trail,sid,review,rev,cwd,ignored]);
  return <div className="nx-tool">
    {!!trail.length && <button onClick={()=>setTrail(trail.slice(0,-1))}>← {trail.at(-1)?.name}</button>}
    <header className="nx-tree-actions">
      <span title={cwd}>{review?'Review':cwd.split('/').pop()||'Files'}</span>
      {!review&&<button title={ignored?'Hide gitignored files':'Show gitignored files'} aria-label={ignored?'Hide gitignored files':'Show gitignored files'} aria-pressed={ignored} onClick={()=>showIgnored(!ignored)}>{ignored?<EyeOff size={15}/>:<Eye size={15}/>}</button>}
      <button title="Refresh" aria-label={review?'Refresh changes':'Refresh tree'} onClick={()=>refresh(n=>n+1)}><RefreshCw size={15}/></button>
      {!review&&<button title="Collapse all folders" aria-label="Collapse all folders" onClick={()=>setTrail([])}><ChevronsDownUp size={15}/></button>}
    </header>
    {!review&&cwd&&<small title={cwd}>{cwd}</small>}
    {typeof data==='string'?<pre>{data}</pre>:data.length?data.map(e=><button key={e.path} onClick={()=>setTrail([...trail,e])}>{e.directory?'▸ ':''}{e.name}</button>):'Empty folder'}
  </div>;
}
export function Shell({api,sid}:Props){
  const host=useRef<HTMLDivElement>(null);
  const [start,setStart]=useState(false);
  const [message,setMessage]=useState('Full access shell in this Build chat. Closing the pane ends the shell.');
  useEffect(()=>{
    if(!start||!sid)return;
    let disposed=false,cleanup=()=>{};
    async function connect(id:string){
      const [{Terminal},{FitAddon}]=await Promise.all([import('@xterm/xterm'),import('@xterm/addon-fit')]);
      if(disposed)return;
      const term=new Terminal({fontSize:12,theme:{background:'#0d0d20'},cursorBlink:true});
      const fit=new FitAddon();term.loadAddon(fit);term.open(host.current!);fit.fit();
      cleanup=()=>term.dispose();
      const ws=await api.terminal(id,term.cols,term.rows);
      if(disposed){ws.close();return;}
      ws.binaryType='arraybuffer';
      const ro=new ResizeObserver(()=>{if(!disposed)fit.fit();});
      cleanup=()=>{ro.disconnect();ws.close();term.dispose();};
      ws.onopen=()=>{if(disposed)return;ro.observe(host.current!);term.focus();};
      ws.onmessage=e=>{if(!disposed && e.data instanceof ArrayBuffer)term.write(new Uint8Array(e.data));};
      ws.onclose=()=>{if(!disposed){setStart(false);setMessage('Terminal disconnected.');}};
      term.onData(d=>{if(ws.readyState===1)ws.send(d);});
      term.onResize(({cols,rows})=>{if(ws.readyState===1)ws.send(`\x1b[RESIZE:${cols};${rows}]`);});
    }
    connect(sid).catch(e=>{if(!disposed){setMessage(e.message);setStart(false);}});
    return ()=>{disposed=true;cleanup();};
  },[api,sid,start]);
  return start?<div style={{height:'100%',overflow:'hidden'}} ref={host}/>:<div className="nx-tool">{sid?<>{message}<button onClick={()=>setStart(true)}>Start terminal</button></>:'Open a Build chat to start a terminal.'}</div>;
}