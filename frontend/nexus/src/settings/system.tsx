import {useEffect, useState} from 'react'
import {openStatusSheet} from '../status/statusEvents.ts'
import type {TabProps} from './shared'

type Gateway = TabProps['gateway']
export default function System({gateway,open}:TabProps) {
  const [health,setHealth]=useState<Awaited<ReturnType<Gateway['health']>>>()
  const [monitor,setMonitor]=useState<Awaited<ReturnType<Gateway['systemMonitor']>>>()
  const [revision,refresh]=useState(0)
  const [loading,setLoading]=useState(true)
  useEffect(()=>{
    let live=true
    setLoading(true)
    Promise.allSettled([gateway.health(),gateway.systemMonitor()]).then(([h,m])=>{
      if(!live)return
      setHealth(h.status==='fulfilled'?h.value:undefined)
      setMonitor(m.status==='fulfilled'?m.value:undefined)
      setLoading(false)
    })
    return ()=>{live=false}
  },[gateway,revision])
  const rows=[['Version',health?.version],['Configured model',health?.model],['Approval mode',health?.approvalMode]]
  const load=[['CPU',monitor?.cpuPct],['GPU',monitor?.gpuPct],['RAM',monitor?.ramPct]]
  return <>
    <section><h2>Gateway status</h2><div className="ns-card">
      <div className="ns-line">
        <strong role="status">{loading?'Checking…':health?.ok?'Healthy':health?'Degraded':'Gateway unreachable'}</strong>
        <button disabled={loading} onClick={()=>refresh(x=>x+1)}>Refresh</button>
      </div>
      {rows.map(([label,value])=>value&&<div className="ns-line" key={label}><strong>{label}</strong><span>{value}</span></div>)}
      {load.map(([label,value])=>typeof value==='number'&&<div className="ns-line" key={label}><strong>{label}</strong><span>{Math.round(value)}%</span></div>)}
      {!loading&&!monitor&&<p>Machine metrics are unavailable on this connection.</p>}
    </div></section>
    <section><h2>Inspect and manage</h2><div className="ns-card">
      <button className="ns-row" onClick={()=>openStatusSheet({section:'machines'})}>Live machine details</button>
      <button className="ns-row" onClick={()=>openStatusSheet({section:'modules'})}>Module health</button>
      <button className="ns-row" onClick={()=>open('reliability')}>Delivery history and restart controls</button>
      <button className="ns-row" onClick={()=>open('permissions')}>Permission rules</button>
      <button className="ns-row" onClick={()=>open('memory')}>Manage memory</button>
      <button className="ns-row" onClick={()=>open('backup')}>Back up preferences</button>
    </div></section>
  </>
}
