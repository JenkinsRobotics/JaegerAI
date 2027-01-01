// Adapted from Hermes Agent v1.0.3 app/settings/settings-home.tsx (MIT).
import {useEffect,useState,useRef,type ComponentType,type ReactNode} from 'react';
import {groups} from './catalog';
import type {TabProps} from './shared';
import {Glyph} from './Glyph';
import './settings.css';
import Billing from './billing';
import Usage from './usage';
import Sessions from './sessions';
import Backup from './backup';
import Models from './models';
import Providers from './providers';
import Appearance from './appearance';
import Notifications from './notifications';
import Keybinds from './keybinds';
import Gateway from './gateway';
import System from './system';
import About from './about';
import Plugins from './plugins';
import Advanced from './advanced';
import Approvals from './approvals';
import Permissions from './permissions';
import Pairing from './pairing';
import Connectors from './connectors';
import ControlPlane from './control-plane';
import Vault from './vault';
import Browser from './browser';
import Reliability from './reliability';
import Worktrees from './worktrees';
import SubagentResume from './subagent-resume';
import MailSteward from './mail-steward';
import Memory from './memory';
import { AgentPersonaEditor } from './agent-persona';
import General from './general';
import Integrations from './integrations';
import Tools from './tools';
import Skills from './skills';
import { SqliteBackupsSection } from './sqlite-backups';
import { openStatusSheet } from '../status/statusEvents.ts';

const pages:Record<string,ComponentType<TabProps>>={billing:Billing,usage:Usage,sessions:Sessions,backup:Backup,models:Models,providers:Providers,appearance:Appearance,notifications:Notifications,keybinds:Keybinds,gateway:Gateway,system:System,about:About,plugins:Plugins,advanced:Advanced,approvals:Approvals,permissions:Permissions,pairing:Pairing,connectors:Connectors,'control-plane':ControlPlane,vault:Vault,browser:Browser,reliability:Reliability,worktrees:Worktrees,'subagent-resume':SubagentResume,'mail-steward':MailSteward,memory:Memory,general:General,workspace:General,integrations:Integrations,tools:Tools,skills:Skills,'sqlite-backups':SqliteBackupsSection};
const docs='https://github.com/JenkinsRobotics/JaegerAI#readme';
// Render the same settings control inside a destination without mounting another navigation stack.
export function DestinationSetting({ id, gateway, open }: TabProps & { id: string }) {
  const Page = pages[id];
  return <section className="ns jg-extension-manager"><div className="ns-scroll"><div className="ns-content">
    {Page && <Page gateway={gateway} open={open} />}
  </div></div></section>;
}

type Props=Pick<TabProps,'gateway'> & {request:{tab:string};close:()=>void; layouts:()=>void; legacy:{id:string;label:string;path?:string}[]; mac:ReactNode};
export function SettingsHome({request,gateway,close,layouts,legacy,mac}:Props){
  const [trail,setTrail]=useState<string[]>([]),[query,search]=useState(''),[selected,pick]=useState(0);
  const dialog=useRef<HTMLDialogElement>(null),scroll=useRef<HTMLDivElement>(null),heading=useRef<HTMLHeadingElement>(null);
  const offsets=useRef<number[]>([]);
  useEffect(()=>{
    offsets.current=[];
    setTrail(request.tab&&(Object.hasOwn(pages,request.tab)||request.tab==='agents')?[request.tab]:[]);
  },[request]);
  const [plugins,setPlugins]=useState(false);
  useEffect(()=>{let live=true;gateway.settings?.read('plugins').then(d=>{const entries=d.plugins??d.entries;if(live)setPlugins(Array.isArray(entries)&&(entries.length>0||(typeof d.catalog_count==='number'&&d.catalog_count>0)))}).catch(()=>{});return()=>{live=false}},[gateway]);
  const rows=groups.flatMap(g=>g.rows).filter(r=>plugins||r.id!=='plugins');
  const options=[...rows,...legacy.filter(l=>!rows.some(r=>r.id===l.id)),{id:'layouts',label:'Layouts'},{id:'agents',label:'Agent settings'},{id:'approvals',label:'Approvals & Auto-review'},{id:'permissions',label:'Permission rules'},{id:'pairing',label:'Channel pairing'},{id:'connectors',label:'MCP connectors'},{id:'control-plane',label:'Control plane'},{id:'vault',label:'Credential vault'},{id:'browser',label:'Supervised browser'},{id:'reliability',label:'Gateway reliability'},{id:'worktrees',label:'Worktree pool'},{id:'subagent-resume',label:'Resumable subagents'},{id:'mail-steward',label:'Automated Email Management',description:'Apple Mail accounts, organization rules, cadence, caps, and run state'},{id:'memory',label:'Memory & transparency',description:'Inspect, explain, edit, or forget what Jaeger remembers, and set project memory scope'}];
  const results=options.filter(r=>(r.label+' '+('description' in r?r.description:'')).toLowerCase().includes(query.trim().toLowerCase()));
  const current=trail.at(-1)||'',Page=pages[current],old=legacy.find(r=>r.id===current);
  function open(id:string){
    if(id==='keys')id='providers';
    if(!Object.hasOwn(pages,id)&&!options.some(o=>o.id===id)&&id!=='home')return;
    dialog.current?.close();
    if(id==='documentation'){window.open(docs,'_blank','noopener,noreferrer');return}
    if(id==='layouts'){layouts();return}
    if(!id||id==='home'){setTrail([]);return}
    if(id===current)return;
    offsets.current[trail.length]=scroll.current?.scrollTop||0;
    offsets.current.length=trail.length+1;
    setTrail([...trail,id]);
  }
  function back(){if(current)setTrail(trail.slice(0,-1));else close()}
  function show(){search('');pick(0);dialog.current?.showModal()}
  useEffect(()=>{
    heading.current?.focus({preventScroll:true});
    if(scroll.current)scroll.current.scrollTop=offsets.current[trail.length]||0;
    function key(e:KeyboardEvent){
      if(e.key.toLowerCase()==='k'&&(e.metaKey||e.ctrlKey)){e.preventDefault();e.stopPropagation();show()}
      if(e.key==='Escape'&&!document.querySelector('dialog[open],.nxle-backdrop')&&!e.defaultPrevented&&!e.isComposing){
        if(e.target instanceof Element&&e.target.closest('input,textarea,select,[role=dialog]'))return;
        back();
      }
    }
    window.addEventListener('keydown',key);return()=>window.removeEventListener('keydown',key);
  },[trail]);
  useEffect(()=>{dialog.current?.querySelector('[aria-current=true]')?.scrollIntoView({block:'nearest'})},[selected]);
  return <main className="ns" data-slot="overlay-main">
    <button className="ns-back" aria-label="Back" onClick={back}><Glyph name="arrow-left"/></button>
    <header className="ns-head" data-slot="settings-home-heading"><div className="ns-title"><h1 tabIndex={-1} ref={heading}>{options.find(o=>o.id===current)?.label||(current==='plugins'?'Plugins':'Settings')}</h1>
      <button className="ns-search" aria-label="Search settings" onClick={show}><Glyph name="search"/><span>Search settings…</span><kbd>⌘K</kbd></button></div>
      {!current&&<><p>Shared defaults. Individual agents can use different models and providers.</p><button className="ns-link" onClick={()=>open('agents')}>Go to agent settings</button> · <button className="ns-link" onClick={()=>openStatusSheet({section:'overview'})}>System health</button></>}
    </header>
    <div className="ns-scroll" ref={scroll}><div className="ns-content" key={current}>
    {!current?groups.map(group=><section key={group.title}><h2>{group.title}</h2><p>{group.description}</p>
      <div className="ns-card">{group.rows.filter(r=>rows.includes(r)).map(row=><button type="button" className="ns-row" key={row.id} data-tab={row.id} onClick={()=>open(row.id)}>
        <Glyph name={row.icon}/><span><strong>{row.label}</strong><small>{row.description}</small></span><Glyph name={row.id==='documentation'?'external-link':'chevron-right'}/>
      </button>)}</div></section>):Page?<Page gateway={gateway} open={open}/>:current==='agents'?<AgentSettings gateway={gateway} open={open}/>:current==='mac'?mac:old?<LocalSection gateway={gateway} open={open} id={current}/>:<p>This setting is unavailable.</p>}
    </div></div>
    <dialog ref={dialog} aria-label="Search settings" onClick={e=>{if(e.target===dialog.current)dialog.current.close()}}><div>
      <input type="search" autoFocus placeholder="Search settings…" aria-label="Search settings" value={query} onChange={e=>{search(e.target.value);pick(0)}} onKeyDown={e=>{
        if(e.key==='Enter'&&results[selected])open(results[selected].id);
        if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();pick(i=>(i+(e.key==='ArrowDown'?1:-1)+results.length)%(results.length||1))}
      }}/><div>{results.map((r,i)=><button key={r.id} aria-current={i===selected} onClick={()=>open(r.id)}>{r.label}</button>)}{!results.length&&<p>No settings found</p>}</div>
    </div></dialog>
  </main>
}
function AgentSettings({gateway,open}:TabProps){
  const [agents,set]=useState<{id:string;name:string}[]>();
  useEffect(()=>{gateway.navigation?.agents().then(set).catch(()=>set([]))},[gateway]);
  const controls=[
    {id:'models',label:'Models & Fallbacks',icon:'cpu'},
    {id:'providers',label:'Providers & Keys',icon:'zap'},
    {id:'skills',label:'Skills & Importers',icon:'book-open'},
    {id:'tools',label:'Tools & Execution Mode',icon:'settings-cog'},
    {id:'memory',label:'Memory & Transparency',icon:'book-open'},
    {id:'approvals',label:'Approvals & Auto-Review',icon:'zap'},
    {id:'permissions',label:'Permission Rules',icon:'settings-cog'},
    {id:'gateway',label:'Machines & Hosts',icon:'server'},
  ];
  return <section><AgentPersonaEditor gateway={gateway}/><h2>Agent Capabilities &amp; Governance</h2><div className="ns-card">
    {controls.map(r=><button key={r.id} type="button" className="ns-row" onClick={()=>open(r.id)}><Glyph name={r.icon}/><span><strong>{r.label}</strong></span><Glyph name="chevron-right"/></button>)}
  </div><h2>Registered Agents</h2><div className="ns-card">{agents?.length?agents.map(a=><div className="ns-line" key={a.id}>{a.name}</div>):<div className="ns-line">No agents loaded.</div>}</div></section>
}
function LocalSection({id,gateway,open}:TabProps & {id:string}){
  const [summary,setSummary]=useState('Loading…');
  useEffect(()=>{
    let active=true;
    async function load(){
      if(id==='workspace'&&gateway.workspace?.defaultCwd)return await gateway.workspace.defaultCwd();
      const info=await gateway.settings?.read(id);
      return typeof info?.summary==='string'?info.summary:'';
    }
    load().catch(()=>'').then(text=>{if(active)setSummary(text||'This gateway does not provide these settings yet.')});
    return ()=>{active=false};
  },[gateway,id]);
  return <section><h2>{id==='workspace'?'Workspace':'Configuration'}</h2><div className="ns-card"><div className="ns-line" role="status">{summary}</div>
    {id==='workspace'&&<button className="ns-row" onClick={()=>open('layouts')}>Layouts<Glyph name="chevron-right"/></button>}
    {id==='integrations'&&<button className="ns-row" onClick={()=>open('providers')}>Providers &amp; Keys<Glyph name="chevron-right"/></button>}
  </div></section>
}