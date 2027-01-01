import {WorkerPairEditor} from './WorkerPairEditor.tsx';
import {useState,useRef,useEffect} from 'react';
import {Star, ListFilter,Search,ChevronDown,ChevronRight,Undo2, RefreshCw, Check, Settings} from 'lucide-react';
import type {ChatState} from './state.ts';
import {modelSearchKey,rankModels,type Order} from './bar.ts';
function saved(key:string){try{return localStorage.getItem('nexus.mp.'+key);}catch{return null;}}
function useList(key:string){
  const [items,set]=useState<string[]>(()=>{try{const a=JSON.parse(localStorage.getItem('nexus.models.'+key)||'[]');return Array.isArray(a)?a.filter(i=>typeof i==='string'):[];}catch{return [];}});
  return [items,(next:string[])=>{set(next);try{localStorage.setItem('nexus.models.'+key,JSON.stringify(next));}catch{}}] as const;
}
import {providerName,selectable,modelTitle} from '../gateway/modelCatalog.ts';
import type {ModelInfo} from '../gateway/index.ts';
import type {ComposerProps} from './Composer.tsx';
import {type Effort,effortLevels,fullEffortLabel} from './composer-model.ts';

// Adapted from the Hermes desktop model-catalog-menu (v0e collapsible providers, JK quota meter, oq options submenu).
function usageText(model?:ModelInfo){
  const u=model?.usage;
  if(!u)return '';
  const reset=u.resets_at?new Date(u.resets_at):null;
  const resetPart=reset&&Number.isFinite(reset.valueOf())?' · resets '+reset.toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'}):'';
  if(typeof u.five_hour_remaining_percent==='number'&&typeof u.weekly_remaining_percent==='number'){
    return `5h ${Math.round(u.five_hour_remaining_percent)}% · Wk ${Math.round(u.weekly_remaining_percent)}% left${resetPart}`;
  }
  return `${Math.round(u.remaining_percent)}% left${resetPart}`;
}
type Props={state:ChatState;pick:ComposerProps['onPickModel'];follow?:ComposerProps['onDefault'];refresh:ComposerProps['onRefresh'];close:()=>void;effort:Effort};
export function BarModels({state,pick,follow,refresh,close,effort}:Props){
  const [q,search]=useState(''),[provider,filter]=useState(''),[panel,show]=useState('');
  const [order,sort]=useState<Order>((saved('order') as Order)||'curated'),[only,favs]=useState(saved('only')==='true'),[busy,wait]=useState(false),[error,fail]=useState('');
  const [favorites,star]=useList('favorites'),[recent,remember]=useList('recent'),[hidden,hide]=useList('hidden'),[collapsed,setCollapsed]=useList('collapsed');
  const [detail,inspect]=useState('');
  const [highlighted,highlight]=useState('');
  const list=useRef<HTMLDivElement>(null);
  useEffect(()=>{try{for(const [k,v] of Object.entries({order,only}))localStorage.setItem('nexus.mp.'+k,String(v));}catch{}},[order,only]);
  useEffect(()=>{highlight('');if(list.current)list.current.scrollTop=0;},[q,provider,order,only,panel,detail]);
  useEffect(()=>{
    if(highlighted)list.current?.querySelector('[data-highlighted="true"]')?.scrollIntoView({block:'nearest'});
  },[highlighted,favorites]);
  const active=state.routing?.primary;
  const allRaw = state.models;
  const currentModel = allRaw.find(m => m.id === active);
  const editing=panel==='edit';
  const eligible=allRaw.filter(selectable);
  const providers=new Map(eligible.map(m=>[m.provider||'Other',providerName(m)]));
  const effectiveProvider=provider&&providers.has(provider)?provider:'';
  const selected=allRaw.find(m=>m.id===detail);
  useEffect(()=>{
    if(!detail)return;
    function back(e:KeyboardEvent){
      if(e.key!=='Escape'&&e.key!=='ArrowLeft')return;
      e.stopPropagation();e.preventDefault();inspect('');fail('');
    }
    window.addEventListener('keydown',back,true);return()=>window.removeEventListener('keydown',back,true);
  },[detail]);
  const rows=rankModels(eligible.filter(m=>editing||m.id===active||!hidden.includes(m.id)),q,editing?'':effectiveProvider,recent,only&&!editing?favorites:null,order,state.routing);
  const groups=new Map<string,ModelInfo[]>();
  for(const m of rows){
    const name=!editing&&favorites.includes(m.id)?'Favorites':providerName(m);
    if(!groups.has(name))groups.set(name,[]);
    if(m.id===active&&!q&&order==='alpha')groups.get(name)!.unshift(m);
    else groups.get(name)!.push(m);
  }
  const names=[...groups.keys()].sort((a,b)=>Number(b==='Favorites')-Number(a==='Favorites')||Number(groups.get(b)!.some(m=>m.id===active))-Number(groups.get(a)!.some(m=>m.id===active)));
  const isSearching=q.trim().length>0;
  const isCollapsed=(name:string)=>!isSearching&&!editing&&name!=='Favorites'&&collapsed.includes(name);
  const visible=names.flatMap(name=>isCollapsed(name)?[]:groups.get(name)!);
  const toggle=(ls:string[],id:string)=>ls.includes(id)?ls.filter(i=>i!==id):[...ls,id];
  async function choose(id:string){
    if(busy)return;
    wait(true);fail('');
    try{if(await pick(id)){remember([id,...recent.filter(x=>x!==id)].slice(0,50));close();}else fail('Jaeger did not confirm the model change.');}finally{wait(false);}
  }
  function section(name:string){inspect('');show(panel===name?'':name);fail('');}
  async function action(fn:()=>Promise<void>,error:string){
    if(busy)return;
    wait(true);fail('');try{await fn();}catch{fail(error);}finally{wait(false);}
  }
  function details(m:ModelInfo){
    const levels=effortLevels(m);
    return <div className="mp-detail">
      <button autoFocus onClick={()=>{inspect('');fail('');}}>‹　{m.label}</button>
      <small>{providerName(m)}</small>
      <small>{m.id}</small>
      {m.provider==='agy-gemini' && m.id.includes('orchestrator') && <small>Antigravity pairs its own planner and executor. Choose a single model to pair workers in Jaeger.</small>}
      {!!m.capabilities?.context_tokens && <small>Context window · {m.capabilities.context_tokens.toLocaleString()} tokens</small>}
      <small>{levels.length ? 'Reasoning · '+levels.map(fullEffortLabel).join(', ') : 'No adjustable effort reported'}</small>
      {m.id!==active && selectable(m) && <button disabled={busy} onClick={()=>void choose(m.id)}>Use in this chat</button>}
    </div>;
  }
  function row(m:ModelInfo){
    const fav=favorites.includes(m.id),current=m.id===active;
    const level=current&&effortLevels(m).length?effort:null;
    const toggleFav=()=>star(toggle(favorites,m.id));
    const more=()=>{show('');fail('');inspect(m.id);};
    return <div className="nb-model" key={m.id} data-current={current} onKeyDown={e=>{if(e.key==='ArrowRight'&&!editing)more();}}>
      {editing?<><label><input type="checkbox" disabled={current} checked={current||!hidden.includes(m.id)} onChange={()=>hide(toggle(hidden,m.id))}/>{m.label}</label></>:<>
      <button className="mp-star" aria-label={`${fav?'Remove from favorites':'Add to favorites'}: ${m.label}`} aria-pressed={fav} title="Favorite · ⇧ Click" onClick={toggleFav}><Star fill={fav?'currentColor':'none'}/></button>
      <button className="mp-pick" data-highlighted={m.id===highlighted}
        style={m.id===highlighted?{outline:'2px solid currentColor',outlineOffset:'-2px'}:undefined} disabled={busy} aria-pressed={current} onClick={e=>e.shiftKey?toggleFav():void choose(m.id)}>
        <span title={modelTitle(m)}>{fav ? modelTitle(m) : m.label}</span>
        {level&&<em>{fullEffortLabel(level)}</em>}{current&&<Check/>}
      </button>
      <button aria-haspopup="dialog" aria-label={'Details for '+m.label} className="mp-more" onClick={more}><ChevronRight/></button></>}
    </div>;
  }
  return <div className="mp" onKeyDown={e=>{if(e.key==='ArrowLeft'&&detail)inspect('');}}>
    <div className="mp-scope">
      <strong>{state.routing?.session_model ? 'This chat' : state.routing?.agent_model ? 'Agent default' : 'Gateway default'}</strong>
      <span title={currentModel ? modelTitle(currentModel) : active}>{currentModel ? modelTitle(currentModel) : active || 'Choose a model'}{active && active!=='auto' && (state.models.length>0 && (!currentModel || !selectable(currentModel))) && ' · Unavailable'}</span>
    </div>
    {panel!=='pair' && <div className="nb-search">
      <div className="mp-field"><Search/><input aria-label="Search models" placeholder="Search models" value={q} onChange={e=>{search(e.target.value);inspect('');}} onKeyDown={e=>{
        if(busy||editing||selected||e.nativeEvent.isComposing)return;
        if(modelSearchKey(e.key,e.shiftKey,visible,highlighted,highlight,id=>star(toggle(favorites,id)),choose)){
          e.preventDefault();e.stopPropagation();
        }
      }}/></div>
      <button aria-label="Filter" aria-expanded={panel==='filter'} data-applied={only||order!=='curated'} onClick={()=>section('filter')}><ListFilter/>Filter</button>
      <div className="mp-provider"><select aria-label="Filter provider" value={effectiveProvider} onChange={e=>{filter(e.target.value);show('');inspect('');}}><option value="">All providers</option>{[...providers].map(([id,name])=><option key={id} value={id}>{name}</option>)}</select><ChevronDown/></div>
    </div>}
    <div className="mp-list" ref={list} data-slot="model-catalog-menu">
    {panel==='pair' ? <WorkerPairEditor key={state.sessionId} {...{state,pick,refresh,close}} back={()=>section('pair')}/> : <>
    <button className="mp-pair-trigger" onClick={()=>{inspect('');section('pair');}} disabled={busy}>
      {state.routing?.worker_pair ? 'Planner and executor · On' : 'Pair models for this chat'}<ChevronRight/>
    </button>
    {panel==='filter'&&<fieldset><label><input type="checkbox" checked={only} onChange={()=>favs(!only)}/> Favorites only</label>
      {([['curated','Catalog order'],['recent','Most recently used'],['alpha','Alphabetical order'],['coding','Coding tasks'],['everyday','Everyday tasks']] as const).map(([id,label])=><label key={id}><input type="radio" name="nx-order" checked={order===id} onChange={()=>sort(id)}/> {label}</label>)}
      <small>Uses task scores when available, otherwise Jaeger’s configured model.</small></fieldset>}
    {editing&&<small>Checked models appear in this picker.</small>}
    {selected?details(selected):names.map(name=>{
      const models=groups.get(name)!;
      const usageModel=name==='Favorites'?undefined:models.find(m=>m.usage);
      const meter=usageModel?usageText(usageModel):'';
      const pct=usageModel?.usage?.remaining_percent;
      const groupCollapsed=isCollapsed(name);
      const collapsible=!isSearching&&!editing&&name!=='Favorites';
      return <section key={name} className="mp-group" data-collapsed={groupCollapsed||undefined}>
        {collapsible?<button type="button" className="mp-title mp-title-btn" aria-expanded={!groupCollapsed} onClick={()=>setCollapsed(toggle(collapsed,name))}>
          {groupCollapsed?<ChevronRight className="mp-chev"/>:<ChevronDown className="mp-chev"/>}
          <span title={name}>{name}</span>
          <em className="mp-count">{models.length}</em>
        </button>:<div className="mp-title"><span title={name}>{name}</span><em className="mp-count">{models.length}</em></div>}
        {!groupCollapsed&&meter&&<div className="mp-quota" data-low={typeof pct==='number'&&pct<=25?true:undefined}>
          <div className="mp-quota-track"><div className="mp-quota-fill" style={{width:`${Math.max(0,Math.min(100,pct??0))}%`}}/></div>
          <small>{meter}</small>
        </div>}
        {!groupCollapsed&&models.map(row)}
      </section>;
    })}
    {!selected&&!rows.length&&<small>No models found</small>}</>}
    </div>
    {error&&<div className="mp-error" role="alert">{error}</div>}
    {panel!=='pair'&&<footer>
      <button disabled={busy||!state.routing?.session_model} onClick={()=>void action(async()=>{if(!await follow?.())throw Error();close();},'Could not restore the default. Refresh to check.')}><Undo2/>Use {state.routing?.agent_model?'agent':'gateway'} default</button>
      <button disabled={busy} onClick={()=>void action(refresh,'Could not refresh models.')}><RefreshCw className={busy?'mp-spin':''}/>Refresh models</button>
      <button onClick={()=>{search('');section('edit');}}><Settings/>{editing?'Done':'Edit models…'}</button>
    </footer>}
  </div>;
}
