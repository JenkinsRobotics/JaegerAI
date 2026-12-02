// Nexus control-center layout using the existing Agent service and theme.
import { useEffect, useRef, useState } from "react";
import {usePreferences} from "./settings/preferences";
import { api } from "./api";
import "./menu.css";
import { menuBridge as bridge, openFloating, openPage } from "./desktopBridge";
import { CompactMenu } from "./menu/CompactMenu";
import type { Settings, State } from "./types";
type Device={cpu_percent?:number;gpu_percent?:number;ram_percent?:number;ram_used_gb?:number;ram_total_gb?:number;swap_used_gb?:number;hostname?:string;pressure?:string;thermal?:string;telemetry_error?:string;modules?:{name:string;version:string|null}[]};
type Task={id:string;task:string;status:string};
function Metric({name,value}:{name:string;value?:number}) {
  const known=typeof value==='number' && Number.isFinite(value);
  const percentage=known?Math.max(0,Math.min(100,value)):0;
  return <div className="control-metric"><div><span>{name}</span><strong>{known?`${Math.round(value)}%`:'—'}</strong></div><div className="control-bar" aria-hidden="true"><i className={percentage>=90?'critical':percentage>=75?'warm':''} style={{width:`${percentage}%`}}/></div></div>;
}
export function Menu() {
  const preview = new URLSearchParams(location.search).get('preview') === '1';
  const [state,setState]=useState<State>({status:'connecting',model:'',queued:0,robot_name:'Jaeger',ready:false,provider:'',voice:false});
  const [device,setDevice]=useState<Device>({}),[tasks,setTasks]=useState<Task[]>([]),[settings,setSettings]=useState<Settings|null>(null);
  usePreferences(settings?.app);
  const compact = (preview ? new URLSearchParams(location.search).get("style") : settings?.appearance.menu_style) === "compact";
  const [error,setError]=useState(''),[connectionError,setConnectionError]=useState(''),[pending,setPending]=useState(false);
  const root=useRef<HTMLDivElement>(null);
  const [inputMode,setInputMode]=useState("pointer");
  useEffect(()=>{
    let active=true,refreshing=false;
    const refresh=async()=>{
      if(refreshing)return; refreshing=true;
      try {
        const [s,d,t,c]=await Promise.all([api<State>('/api/state'),api<Device>('/api/device'),api<Task[]>('/api/tasks'),api<Settings>('/api/settings')]);
        if(active){setState(s);setDevice(d);setTasks(t);setSettings(c);setConnectionError('');}
      }catch(e){if(active)setConnectionError(String(e));}finally{refreshing=false;}
    };
    void refresh();const timer=setInterval(refresh,2500);
    return()=>{active=false;clearInterval(timer);};
  },[]);
  useEffect(()=>{
    if(!root.current||(!bridge()&&!preview)||typeof ResizeObserver==='undefined')return;
    const observer=new ResizeObserver(()=>{if(root.current){const height=Math.ceil(root.current.getBoundingClientRect().height);if(preview)parent.postMessage({type:'jaeger-menu-preview-size',height},location.origin);else bridge()?.postMessage({type:'resize',height});}});
    observer.observe(root.current);return()=>observer.disconnect();
  },[compact]);
  async function action(path:string,body:unknown={}) {
    setError('');setPending(true);
    try{await api(path,body);return true;}catch(e){setError(String(e));return false;}finally{setPending(false);}
  }
  const online=!connectionError&&['ready','working'].includes(state.status);
  const activeTasks=tasks.filter(t=>['queued','running','working'].includes(t.status));
  const version=device.modules?.find(m=>m.name==='jaeger-agent')?.version;
  const local=['llama_cpp','mlx'].includes(state.provider||''),native=Boolean(bridge());
  return <div className={`menu-surface ${compact ? "compact-menu" : ""}`} ref={root} data-input={inputMode} onClickCapture={e=>{if(preview){e.preventDefault();e.stopPropagation();}}} onPointerDown={()=>setInputMode("pointer")} onKeyDown={e=>{if(e.key==="Tab"||e.key.startsWith("Arrow"))setInputMode("keyboard");}} aria-label={compact ? "Lilith compact menu" : "Jaeger AI control center"}>
    {compact ? <CompactMenu state={state} settings={settings} offline={!!connectionError} pending={pending} action={action}/> : <>
    <header className="control-head"><img src={`/api/identity/app.png?icon=${settings?.appearance.app_icon||'legacy'}${settings?.appearance.app_icon==='avatar'?`&frame=${Math.floor(Date.now()/2500)}`:''}`} alt=""/><div><strong>Jaeger AI <i className={`control-dot ${online?'online':''}`}/></strong><small title={state.model}>{connectionError?'Disconnected':`${local?'Local · ':''}${state.model||state.status}`}</small></div><button className="control-pill" onClick={()=>openPage('chat')}>Open</button></header>
    <button className="control-ask" onClick={()=>native?bridge()?.postMessage({action:'quick_ask'}):window.open('/?surface=quick','jaeger-quick-ask','width=700,height=680')}><span>Ask Jaeger anything…</span><span aria-hidden="true">↗</span></button>
    {(error||connectionError)&&<p className="control-error" role="alert">{error||connectionError}</p>}
    <section className="control-card" aria-label="System usage"><div className="control-card-heading"><span title={device.hostname}>{device.hostname?.split('.')[0]||'This robot'}{device.pressure?` · ${device.pressure}`:''}</span><button onClick={()=>openPage('device')}>Details</button></div><div className="control-metrics"><Metric name="CPU" value={device.cpu_percent}/>{device.gpu_percent!==undefined&&<Metric name="GPU" value={device.gpu_percent}/>}<Metric name="RAM" value={device.ram_percent}/></div><div className="control-meta"><span>{device.ram_used_gb!==undefined?`${device.ram_used_gb} / ${device.ram_total_gb} GB`:(device.telemetry_error||'Reading system usage…')}{device.swap_used_gb!==undefined?` · Swap ${device.swap_used_gb} GB`:''}</span><span>{connectionError?'Offline':state.status}</span></div></section>
    {activeTasks.length>0&&<section className="control-card" aria-label="Active work"><div className="control-card-heading"><span>Active work · {activeTasks.length}</span><button onClick={()=>openPage('tasks')}>View all</button></div>{activeTasks.slice(0,3).map(t=><button className="control-task" key={t.id} onClick={()=>openPage('tasks')}><span>{t.task}</span><small>{t.status}</small></button>)}</section>}
    <div className="control-tiles">
      <button className={settings?.voice.enabled&&settings.voice.speak_replies!==false?'on':''} onClick={()=>openPage('voice')}><strong>Voice <span>{settings?.voice.enabled&&settings.voice.speak_replies!==false?'On':'Off'}</span></strong><small>{settings?.voice.microphone_enabled?'Microphone enabled':'Microphone off'}</small></button>
      <button className={online?'on':''} onClick={()=>openPage('tasks')}><strong>Primary agent <span>{online?'Online':'Status'}</span></strong><small>{state.queued} queued · {activeTasks.length} active</small></button>
      <button onClick={()=>openPage('models')}><strong>Models <span>›</span></strong><small>Choose model and provider</small></button>
      <button onClick={()=>openPage('device')}><strong>This robot <span>›</span></strong><small>Devices, modules and health</small></button>
    </div>
    <details className="control-more"><summary>More controls</summary><div className="control-links"><button onClick={()=>openPage('integrations')}>Integrations</button><button onClick={()=>openPage('settings-home')}>Settings</button><button onClick={()=>openPage('appearance')}>Appearance</button><button onClick={()=>openPage('rich-tui')}>Rich TUI</button><button onClick={()=>void openFloating()}>Floating Input</button><button onClick={()=>native?bridge()?.postMessage({action:'browser'}):openPage('chat')}>Open in browser ↗</button>{native&&<button onClick={()=>bridge()?.postMessage({action:'hide'})}>Hide app window</button>}</div></details>
    <footer className="control-foot"><span>{version?`v${version}`:'Jaeger AI'}</span><div><button disabled={pending||['starting','working'].includes(state.status)} onClick={()=>action('/api/start')}>Start / reload</button><button disabled={pending} onClick={()=>action('/api/stop')}>Stop agent work</button>{native&&<button onClick={()=>bridge()?.postMessage({action:'quit'})}>Quit</button>}</div></footer>
    </>}
    {compact && (error||connectionError) && <p className="control-error" role="alert">{error||connectionError}</p>}
  </div>;
}
