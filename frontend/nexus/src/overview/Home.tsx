import {useEffect,useState} from 'react';
import {ArrowUpRight,RefreshCw} from 'lucide-react';
import type {Gateway} from '../gateway/types.ts';
import type {AutonomyBoardState,DecisionDigest,Goal,SubagentsState} from '../Work.tsx';
import {workRequest,workSources} from '../gateway/work.ts';
import {summarize} from './summary.ts';
import './home.css';
import { PageHeader } from '../ui/PageHeader.tsx';
import { openStatusSheet } from '../status/statusEvents.ts';

async function snapshot(signal:AbortSignal){
  const [goals,board,digest,agents]=await Promise.all([
    workRequest<{goals:Goal[]}>(workSources.goals,{signal}).catch(()=>undefined),
    workRequest<AutonomyBoardState>(workSources.board,{signal}).catch(()=>undefined),
    workRequest<DecisionDigest>(workSources.digest,{signal}).catch(()=>undefined),
    workRequest<SubagentsState>(workSources.agents,{signal}).catch(()=>undefined),
  ]);
  return {goals:goals?.goals,board,digest,agents,time:new Date()};
}
export default function Home({gateway,navigate}:{gateway:Gateway;navigate:(id:string)=>void}){
  const [data,setData]=useState<Awaited<ReturnType<typeof snapshot>>>();
  const [health,setHealth]=useState<string>();
  const [refresh,reload]=useState(0);
  useEffect(()=>{
    let stopped=false;
    const controller=new AbortController();
    const timer=setTimeout(()=>controller.abort(),12000);
    setHealth(undefined);
    gateway.health().then(h=>{if(!stopped)setHealth(h.ok?`Gateway online · ${h.version}`:'Gateway degraded');}).catch(()=>{if(!stopped)setHealth('Gateway unavailable');});
    void snapshot(controller.signal).then(result=>{if(!stopped)setData(result);});
    const next=setTimeout(()=>reload(n=>n+1),30000);
    return ()=>{stopped=true;controller.abort();clearTimeout(timer);clearTimeout(next);};
  },[gateway,refresh]);
  const {active,runnable,gaps,blocked,done}=summarize(data?.goals,data?.board?.items);
  const decisions=data?.digest;
  function section(title:string,id:string,rows?:string[]){
    if (rows?.length === 0 || !rows) return null;
    return <section><h2><button onClick={()=>navigate(id)}>{title}<ArrowUpRight size={16}/></button></h2>
      <ul>{rows.map((r,i)=><li key={i}><button onClick={()=>navigate(id)}>{r}</button></li>)}</ul>
    </section>;
  }
  return <article className="nx-brief">
    <PageHeader title="Home" actions={<button type="button" onClick={()=>reload(n=>n+1)}><RefreshCw size={14}/> Refresh</button>} />
    <p role="status"><button type="button" className="jg-home-status-btn" onClick={()=>openStatusSheet({section:'overview'})}>{health??'Checking Gateway…'} · {data?('Last check ' + data.time.toLocaleTimeString()):'Checking work…'} · Open status →</button></p>
    {!!gaps?.length && <aside><strong>No ready or running assignment visible for:</strong> {gaps.map(g=>g.title).join(' · ')} <button onClick={()=>navigate('work')}>Review queue →</button></aside>}
    {!data ? <p role="status">Loading work…</p> : <>
      {(!data.goals || !data.board || !decisions || !data.agents) && <p role="status">Unavailable: {[
        !data.goals && 'objectives', !data.board && 'work', !decisions && 'decisions', !data.agents && 'agents'
      ].filter(Boolean).join(', ')}.</p>}
      {decisions && !decisions.pending_approvals?.length && !decisions.needs_decision_cards?.length && blocked?.length === 0 && <p>No pending decisions or blocked work.</p>}
    </>}
    <div className="nx-brief-grid">
      {section('Needs your attention','inbox',decisions?[...(decisions.pending_approvals??[]).map(a=>`Approval · ${a.tool_name}`),...(decisions.needs_decision_cards??[]).map(c=>c.title)]:undefined)}
      {section('Waiting, failed or in review','work',blocked?.map(t=>`${t.title} — ${t.state.replaceAll('_',' ')}`))}
      {section('Active objectives','work',active?.map(g=>g.title))}
      {section('Assignments','work',runnable?.map(t=>`${t.holder||t.for_bot||'Unassigned'} · ${t.title} — ${t.state}`))}
      {section('Running agents','office',data?.agents?.subagents?.filter(a=>a.status==='running').map(a=>`${a.role} · ${a.title||a.task}`))}
      {!!done?.length && <details><summary>Recently completed ({done.length})</summary>
        <ul>{done.map((item,i)=><li key={i}><button onClick={()=>navigate('work')}>{item.title}</button></li>)}</ul>
      </details>}

    </div>
    
  </article>;
}
