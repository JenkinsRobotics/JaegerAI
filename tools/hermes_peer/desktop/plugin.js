// Hermes Desktop SDK. Only an authenticated, bound session can dispatch work.
import { host, useValue, useQuery, ROUTES_AREA, SIDEBAR_NAV_AREA, SIDEBAR_PROFILE_GROUP_HEADER_AREA, PALETTE_AREA, openExternalLink } from '@hermes/plugin-sdk'
import { createElement as h, useState, useRef, useEffect } from 'react'

const id = 'jaeger-peer', path = '/jaeger', rpc = 'plugin.jaeger-peer.panel'
const secondary = 'var(--ui-text-secondary)', accent = 'var(--ui-accent)', line = '1px solid var(--ui-stroke-secondary)'
const row = {display:'flex', alignItems:'center', gap:12, flexWrap:'wrap'}
const meta = {color:secondary,fontSize:12,lineHeight:1.55}
const labels = {local:'Local check',assign:'Assignment',review:'Peer review',inbox:'From Jaeger',chat:'Chat'}
const states = {retry:'Retry queued',held:'Held',checked:'Source match',mismatch:'Check failed',accept:'Accepted',changes:'Changes requested',review_required:'Hermes review needed',reply_required:'Reply needed',blocked:'Blocked',failed:'Failed',overdue:'Overdue',pending:'Waiting for Jaeger…',replied:'Replied',answered:'Answered'}
const button = (label,click,selected=false,disabled=false) => h('button',{key:label,type:'button',onClick:click,disabled,'aria-pressed':['Hermes ↔ Jaeger','Chat','Assign','Request review','Backlog'].includes(label)?selected:undefined,style:{cursor:disabled?'default':'pointer',opacity:disabled ? 0.5 : 1,padding:'6px 10px',borderRadius:7,fontWeight:500,fontSize:13,background:selected?'color-mix(in srgb, var(--ui-accent) 15%, transparent)':'transparent',color:selected?accent:secondary}},label)
const text = s => h('div',{style:{whiteSpace:'pre-wrap',overflowWrap:'anywhere',lineHeight:1.6,marginTop:5}},s)
const stamp = t => new Date(t*1000).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'})
function item(t){
  const chat=t.mode==='chat'
  return h('article',{key:t.id,style:{padding:'18px 0',borderBottom:line}},
    h('div',{style:{...row,...meta,justifyContent:'space-between'}},h('strong',null,chat?'You':labels[t.mode]),stamp(t.created)),
    text(t.brief),
    h('div',{style:{...row,marginTop:16,fontSize:13}},h('strong',{style:{color:accent}},'Jaeger'),h('span',{style:meta},states[t.state]||t.state)),
    t.result&&text(t.result),
    t.evidence&&h('div',{style:{marginTop:16,paddingLeft:13,borderLeft:line}},h('strong',{style:meta},'Hermes · Evidence'),text(t.evidence)),
    !chat&&h('details',{style:{...meta,marginTop:12}},h('summary',{style:{cursor:'pointer'}},'Task details'),h('div',null,t.mode==='review'?'Owner: Hermes · Reviewer: Jaeger':'Owner: Jaeger · Reviewer: Hermes'),h('div',null,t.id),h('div',null,'Notification: '+t.wake)))
}
function handoffs(tasks){
  const next={retry:'Next eligible pass',held:'Review needed',pending:'Jaeger is next',overdue:'Hermes to investigate',blocked:'Hermes to investigate',failed:'Hermes to investigate',review_required:'Hermes to verify',reply_required:'Hermes to answer',changes:'Revision not confirmed',accept:'Review closed',answered:'Reply recorded',checked:'Automated check only',mismatch:'Needs investigation'}
  const waiting=tasks.filter(t=>!['accept','answered','checked'].includes(t.state)).length
  const message=(who,body,right=false)=>body&&h('div',{style:{marginTop:12,marginLeft:right?'8%':0,marginRight:right?0:'8%',border:line,borderRadius:12,padding:'10px 14px',background:right?'color-mix(in srgb, var(--ui-accent) 6%, transparent)':'transparent'}},h('strong',{style:{...meta,color:right?accent:secondary}},who),text(body))
  return h('div',{'aria-label':'Peer conversation'},
    h('div',{style:{...meta,padding:'12px 0'}},`Recent handoffs · ${waiting} open · Newest first. Checks are not approvals.`),
    !tasks.length&&h('p',null,'No shared work yet. Direct messages stay in Chat.'),
    ...tasks.map(t=>{
      const incoming=t.mode==='inbox',local=t.mode==='local'
      return h('article',{key:t.id,style:{padding:'12px 0 20px',borderTop:line}},
        h('div',{style:{...row,...meta,justifyContent:'space-between'}},h('strong',null,states[t.state]||t.state),stamp(t.created)),
        !incoming&&message(local?'Hermes · Scheduled check':t.mode==='review'?'Via Hermes · Review request':'Via Hermes · Assignment',t.brief),
        message(local?'Jaeger · Local worker':'Jaeger',t.result,true),
        message(local?'Hermes · Automated verification':incoming?'Hermes · Reply':'Hermes · Evidence',t.evidence),
        h('div',{style:{...row,...meta,marginTop:9,justifyContent:'space-between'}},next[t.state]||'Check record',
          h('details',null,h('summary',{style:{cursor:'pointer'}},'Receipt'),h('code',null,t.id),h('div',null,'Notification: '+t.wake))))
    }))
}
function backlogRows(rows,propose,busy){
  return h('div',null,
    h('p',{style:{...meta,padding:'14px 0'}},`${rows.filter(r=>r.source==='register').length} open in the saved Hermes register${rows.some(r=>r.source==='intake')?` · ${rows.filter(r=>r.source==='intake').length} intake draft`:''}. Proposals go to Jaeger for owner review; nothing runs automatically.`),
    ...rows.map(r=>h('article',{key:r.id,style:{padding:'14px 0',borderBottom:line}},
      h('div',{style:{...row,justifyContent:'space-between'}},h('strong',null,r.title),h('span',{style:meta},r.id+' · '+(r.source==='intake'?'intake draft':r.state))),
      h('details',{style:{...meta,marginTop:8}},h('summary',{style:{cursor:'pointer'}},'Acceptance criteria'),text(r.criteria)),
      h('div',{style:{...row,marginTop:8}},r.plan?h('span',{style:meta},`Jaeger: ${r.plan.state}${r.plan.revision!==r.revision?' · source changed':''}`):
        r.source==='intake'?h('span',{style:meta},'Draft only — not proposed'):
        r.actionable?button('Propose review',()=>propose(r),false,busy):h('span',{style:meta},'On hold')))))
}
function Backlog({scope,request}){
  const lock=useRef(false), [busy,setBusy]=useState(false), [error,setError]=useState('')
  const list=useQuery({queryKey:[id,scope,'backlog'],queryFn:()=>request({action:'backlog'}),gcTime:0,retry:false,refetchInterval:30000})
  async function propose(r){
    if(lock.current)return
    lock.current=true;setBusy(true);setError('')
    try{
      const res=await request({action:'propose',id:r.id,revision:r.revision})
      if(!res.plan?.id)setError(res.error||'Missing receipt. Refresh to reconcile.')
    }catch{setError('Delivery uncertain. Check Jaeger before retrying.')}
    finally{lock.current=false;setBusy(false);if(scope===identity())void list.refetch()}
  }
  const warning=list.isError?'Backlog unavailable.':list.data?.error
  return h('div',null,button('Refresh backlog',()=>list.refetch(),false,busy||list.isFetching),
    (error||warning)&&h('p',{role:'alert'},error||warning),
    !warning&&(list.data?.rows?backlogRows(list.data.rows,propose,busy):'Loading register…'))
}
function Page({sid,scope}) {
  const [mode,setMode]=useState('work'), [draft,setDraft]=useState(''), [err,setErr]=useState(''), [busy,setBusy]=useState(false)
  const lock=useRef(false), token=useRef(null), log=useRef(null)
  const current=()=>sid && scope===identity()
  const request=async body=>{
    if(!current()) throw Error('Switch back to the linked chat.')
    const res=await host.request(rpc,{session_id:sid,...body},18000)
    if(!current()) throw Error('Chat changed.')
    return res
  }
  const q=useQuery({queryKey:[id,scope],enabled:Boolean(sid),queryFn:()=>request({action:'view'}),gcTime:0,retry:false,refetchInterval:query=>query.state.data?.tasks?.some(x=>x.state==='pending')?3500:15000})
  const d=q.data, tasks=d?.tasks||[], chat=mode==='chat', visible=tasks.filter(t=>chat?t.mode==='chat':t.mode!=='chat'&&(mode==='work'||t.mode!=='local'))
  const warning=!sid?'Select the linked Hermes conversation, then reopen Jaeger.':q.isError?'Cannot reach the Hermes bridge.':d?.error
  useEffect(()=>{const box=log.current; if(box&&chat) box.scrollTop=box.scrollHeight},[chat,visible[0]?.id,visible[0]?.state])
  async function send(){
    if(!['assign','review','chat'].includes(mode)||lock.current||!current()||!draft.trim()||!d?.online||q.isError)return
    lock.current=true;setBusy(true);setErr('')
    token.current ||= crypto.randomUUID().replaceAll('-','')
    try{
      const res=await request({action:'send',mode,brief:draft.trim(),nonce:token.current})
      if(res.error){setErr(res.error);return}
      if(!res.id)throw Error('Missing receipt')
      setDraft('');token.current=null
    }catch{setErr('Send not confirmed. Check the record before trying again.')}
    finally{lock.current=false;setBusy(false);if(current())void q.refetch()}
  }
  return h('main',{style:{height:'100%',display:'flex',flexDirection:'column',maxWidth:800,margin:'0 auto',padding:'18px clamp(14px,4vw,34px)',fontSize:14,minHeight:0}},
    h('header',{style:{...row,justifyContent:'space-between'}},
      h('div',null,h('h1',{style:{fontSize:23,fontWeight:600,letterSpacing:'-.035em',margin:0}},'Jaeger'),h('div',{style:meta},warning?'Connection unavailable':!d?'Connecting…':d.online?`JaegerAI ${d.version} · ${d.stream==='connected'?'Connected':'Event stream '+d.stream}`:'Offline · Saved activity')),
      button('Refresh',()=>q.refetch(),false,q.isFetching)),
    h('nav',{style:{...row,gap:3,borderBottom:line,padding:'15px 0 10px'}},...Object.keys({work:1,chat:1,assign:1,review:1,...(d?.shared_backlog===true?{backlog:1}:{})}).map(m=>button({work:'Hermes ↔ Jaeger',chat:'Chat',assign:'Assign',review:'Request review',backlog:'Backlog'}[m],()=>{setMode(m);setErr('');token.current=null},mode===m,busy))),
    h('section',{ref:log,'aria-label':chat?'Conversation':'Shared work',style:{flex:'1 1 auto',minHeight:0,overflowY:'auto',paddingRight:7}},
      warning?h('p',{role:'alert',style:{paddingTop:20}},warning):!d?'':mode==='work'?handoffs(visible):mode==='backlog'?h(Backlog,{scope,request}):!visible.length?h('div',{style:{margin:'10% auto',maxWidth:420}},h('h2',{style:{fontSize:18,fontWeight:550}},chat?'Talk directly to Jaeger':'No shared work yet'),h('p',{style:{color:secondary,marginTop:8,lineHeight:1.6}},chat?'This conversation has its own history in JaegerAI. Use Assign or Request review to involve Hermes.':'Assignments and reviews appear here with their status and evidence.')):(chat?[...visible].reverse():visible).map(item)),
    mode!=='work'&&mode!=='backlog'&&!warning&&d&&h('footer',{style:{paddingTop:12}},
      !chat&&h('div',{style:{...meta,marginBottom:7}},mode==='review'?'Jaeger checks your evidence. Hermes verifies the verdict.':'Jaeger analyzes the brief. Hermes reviews the result.'),
      err&&h('div',{role:'alert',style:{paddingBottom:7}},err),
      h('div',{style:{border:line,borderRadius:14,padding:12}},
        h('textarea',{'aria-label':'Message Jaeger',rows:3,style:{width:'100%',display:'block',resize:'vertical',padding:4,maxHeight:180,background:'transparent',lineHeight:1.5},placeholder:chat?'Message Jaeger…':mode==='review'?'Describe the result, evidence and acceptance criteria…':'Give Jaeger a focused analysis task…',value:draft,maxLength:2500,disabled:busy,onChange:e=>{setDraft(e.target.value);token.current=null;setErr('')},onKeyDown:e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing){e.preventDefault();void send()}}}),
        h('div',{style:{...row,justifyContent:'space-between'}},h('span',{style:meta},`${d.model} · Text only · Tools off`),button(busy?'Sending…':chat?'Send':mode==='assign'?'Assign to Jaeger':'Send for review',send,true,busy||!draft.trim()||!d.online))))
  )
}
const identity=()=>JSON.stringify([host.state.connectionId.get(),host.state.profile.get(),host.state.focusedSessionId.get()||host.state.activeSessionId.get()])
function Scoped(){
  const connection=useValue(host.state.connectionId),profile=useValue(host.state.profile),focused=useValue(host.state.focusedSessionId),active=useValue(host.state.activeSessionId)
  const sid=focused||active,scope=JSON.stringify([connection,profile,sid])
  return h(Page,{key:scope,scope,sid})
}
// The native Jaeger client owns its card. Link directly to server history only on this Mac.
function peerRow({connectionId,profile}) {
  if (profile!=='jaeger' || (connectionId && connectionId!=='local')) return null
  const local=['app:','file:'].includes(location.protocol) || ['localhost','127.0.0.1','[::1]'].includes(location.hostname)
  if (!local) return null
  const label='Open original Jaeger history in browser'
  return h('button',{type:'button',title:label,'aria-label':label,
    onClick:()=>openExternalLink('http://127.0.0.1:33418/#/sess_jaeger_chat'),
    style:{...row,width:'100%',minHeight:44,padding:'6px 12px',cursor:'pointer',color:'inherit',textAlign:'left',borderBottom:line}},
    h('span',{style:meta},'Original Jaeger history ↗'))
}
export default {id,name:'Jaeger',register(ctx){
  ctx.register({id:'jaeger-peer-row',area:SIDEBAR_PROFILE_GROUP_HEADER_AREA,data:{render:peerRow}})
  ctx.register({id:'page',area:ROUTES_AREA,data:{path},render:()=>h(Scoped)})
  ctx.register({id:'nav',area:SIDEBAR_NAV_AREA,data:{path,label:'Jaeger',codicon:'robot'}})
  ctx.register({id:'open',area:PALETTE_AREA,data:{id:'jaeger.open',label:'Open Jaeger',keywords:['JaegerAI','ARES','peer review'],run:()=>host.navigate(path)}})
}}