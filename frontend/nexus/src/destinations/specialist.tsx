import { AgentMemoryTab } from './AgentMemoryTab.tsx';
import React, {useEffect, useState} from 'react';
import type {PageProps} from './shared';
import type {BotProfileRecord, SpecialistWorkspace} from '../gateway/types';

type Props = Pick<PageProps,'gateway'|'go'>;
export const panels = ['Activity','Tasks','Memory','Skills','Files','Routines','Connections'] as const;
type Panel = typeof panels[number];
type Row = {label:string; detail:string; open?:()=>void};

export function TeamPanel({gateway:g,go,bot,view}:Props & {bot?:BotProfileRecord;view:Panel|'Group Chats'|'Projects'|'Shared Knowledge'}) {
  if (view === 'Memory' && bot) return <AgentMemoryTab agentId={bot.bot_id} agentName={bot.name} />;
  const [rows,setRows]=useState<Row[]>();
  const [space,setSpace]=useState<SpecialistWorkspace>();
  const [error,setError]=useState('');
  const [notice,setNotice]=useState('');
  const [busy,setBusy]=useState(false);
  const [revision,reload]=useState(0);
  const id=bot?.bot_id;
  useEffect(()=>{
    let active=true;
    async function load():Promise<Row[]> {
      if(view==='Group Chats' && g.navigation?.listGroups) return (await g.navigation.listGroups()).map(r=>({label:r.title,detail:`${r.memberCount} members`,open:()=>go('chat',r.sessionId)}));
      if(view==='Projects' && g.footer) return (await g.footer.projects()).map(p=>({label:p.name,detail:p.path,open:()=>void g.footer!.reveal(p.path).catch(()=>setError('Cannot reveal project.'))}));
      if(view==='Shared Knowledge' && g.listPages) return (await g.listPages()).map(p=>({label:p.title,detail:p.summary||p.botId}));
      if(!id || !bot) throw Error();
      const keys=new Set([id,...(bot.aliases||[])].map(v=>v.toLowerCase()));
      if(view==='Tasks' && g.listTaskBoard) return (await g.listTaskBoard()).filter(t=>keys.has(t.forBot.toLowerCase())||keys.has(t.holder.toLowerCase())).map(t=>({label:t.title,detail:t.humanStatus||t.state}));
      if(view==='Activity' && g.listSubagents) return (await g.listSubagents()).filter(r=>keys.has(r.role.toLowerCase())).map(r=>({label:r.title||r.agentId,detail:r.status}));
      if(view==='Connections') return [{label:bot.backend,detail:bot.acp_agent||'Execution backend'},{label:'Shared integrations',detail:'Manage connections',open:()=>go('connections')}];
      if(view==='Routines' && g.listRoutines) return (await g.listRoutines()).filter(r=>r.botId && keys.has(r.botId.toLowerCase())).map(r=>({label:r.name,detail:r.enabled?'Enabled':'Disabled',open:()=>go('routines')}));
      if(['Memory','Skills','Files'].includes(view) && g.specialistWorkspace){
        const value=await g.specialistWorkspace(id);
        if(active) setSpace(value);
        return value.files.map(label=>({label,detail:''}));
      }
      throw Error();
    }
    load().then(result=>{if(active)setRows(result)}).catch(()=>{if(active)setError(`${view} unavailable.`)});
    return ()=>{active=false};
  },[g,go,bot,id,view,revision]);

  async function save(e:React.FormEvent<HTMLFormElement>){
    e.preventDefault();
    if(!id) return;
    const form=e.currentTarget;
    const data=new FormData(form);
    const field=(key:string)=>String(data.get(key)||'').trim();
    setBusy(true);setError('');setNotice('');
    try {
      if(view==='Routines'){
        await g.createRoutine!(field('name'),field('instruction'),field('cron'),{botId:id});
        form.reset();reload(n=>n+1);setNotice('Saved disabled. Enable in Routines.');
      } else {
        const patch=view==='Memory'?{memory:field('value')}:{skills:field('value').split(/[\s,]+/).filter(Boolean)};
        setSpace(await g.specialistWorkspace!(id,patch));setNotice('Saved.');
      }
    } catch {setError('Could not save. Check the values and try again.')} finally {setBusy(false)}
  }
  return <section className="bot-team-panel" aria-label={view}>
    {error && <p role="alert">{error}</p>}
    {!rows && !error && <p role="status">Loading…</p>}
    {space && (view==='Memory'||view==='Skills') ? <form className="bot-team-panel" onSubmit={save}>
      <label>{view==='Memory'?'Reference notes for this agent':'Assigned skill names, one per line'}
        <textarea name="value" rows={6} maxLength={4000} disabled={busy} defaultValue={view==='Memory'?space.memory:space.skills.join('\n')}/></label>
      <button disabled={busy}>Save {view.toLowerCase()}</button>
    </form> : <>
      {view==='Files' && space && <code>{space.directory}</code>}
      {rows?.length===0 && <p>No {view.toLowerCase()} yet.</p>}
      {rows?.map((r,i)=><div key={i}>{r.open?<button onClick={r.open}>{r.label}</button>:<strong>{r.label}</strong>} {r.detail}</div>)}
    </>}
    {view==='Routines' && g.createRoutine && <form className="bot-team-panel" onSubmit={save}>
      <input required name="name" aria-label="Routine name" placeholder="Routine name"/>
      <input required name="instruction" aria-label="Instructions" placeholder="What should this agent do?"/>
      <input required name="cron" aria-label="Local cron schedule" placeholder="0 9 * * 1 (local time)"/>
      <button disabled={busy}>Create disabled routine</button>
    </form>}
    {notice && <p role="status">{notice}</p>}
  </section>;
}
