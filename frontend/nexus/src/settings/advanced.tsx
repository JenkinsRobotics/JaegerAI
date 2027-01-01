import {useState} from 'react'
import {resetSetupChecklistDismissal} from '../chat/setup-checklist-model.ts'
import {groups} from './catalog.ts'
import type {TabProps} from './shared'

const destinations=new Set(['control-plane','reliability','worktrees','subagent-resume','permissions','connectors',
  'plugins','browser','backup','sqlite-backups','system','general','keybinds'])
export default function Advanced({open}:TabProps){
  const [query,search]=useState('')
  const [notice,report]=useState('')
  const words=query.toLowerCase().trim().split(/\s+/)
  const matches=(text:string)=>words.every(word=>text.toLowerCase().includes(word))
  const rows=groups.flatMap(g=>g.rows).filter(r=>destinations.has(r.id)&&matches(r.label+' '+r.description))
  const showSetup=matches('Setup checklist onboarding')
  return <>
    <input type="search" aria-label="Search advanced settings" placeholder="Search advanced settings"
      value={query} onChange={event=>search(event.target.value)}/>
    {showSetup&&<section><h2>On this device</h2><div className="ns-card">
      <div className="ns-line"><div><strong>Setup checklist</strong><p>Show the guide again in your next empty chat.</p></div>
        <button onClick={()=>{resetSetupChecklistDismissal();report('Setup checklist restored.')}}>Show again</button></div>
      <p role="status">{notice}</p>
      <button className="ns-row" onClick={()=>open('layouts')}>Workbench layouts</button>
      <button className="ns-row" onClick={()=>open('mac')}>Mac app controls</button>
    </div></section>}
    {rows.length>0&&<section><h2>Gateway configuration</h2><div className="ns-card">
      {rows.map(row=><button className="ns-row" key={row.id} onClick={()=>open(row.id)}>
        <span><strong>{row.label}</strong><small>{row.description}</small></span>
      </button>)}
    </div></section>}
    {!showSetup&&!rows.length&&<p role="status">No matching settings.</p>}
  </>
}
