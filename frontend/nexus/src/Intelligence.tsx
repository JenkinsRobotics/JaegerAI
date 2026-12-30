import { useEffect, useRef, useState } from 'react'
import type { Gateway, GrokSignInStatus, GuidedLesson, PlanSummary } from './gateway/types.ts'
import './intelligence.css'

export function Intelligence({gateway, onStart}: {gateway:Gateway; onStart?:(prompt:string)=>void}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [visible, setVisible] = useState(false)
  const [revision, refresh] = useState(0)
  const [result, setResult] = useState<PlanSummary>()
  const [lessons, setLessons] = useState<GuidedLesson[]>([])
  const [missing, setMissing] = useState<string[]>([])
  const [usageByProvider, setUsageByProvider] = useState<Record<string, {requests:number;tokens_in:number;tokens_out:number}>>({})
  const [url, setUrl] = useState('')
  const [grokFlow, setGrokFlow] = useState<GrokSignInStatus>()
  const [devices, setDevices] = useState<{device_id:string;name:string;revoked:boolean;expired:boolean}[]>([])
  const [pairing, showPairing] = useState<{device_id:string;pair_token:string}>()
  const [policy, setPolicy] = useState<{camera_enabled:boolean;microphone_enabled:boolean}>()
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [lesson, choose] = useState<GuidedLesson>()
  const [prompt, edit] = useState('')
  const plan = result?.connections.find(c => c.provider_id === 'chatgpt')
  const verified = plan?.qualified && plan.status === 'connected'
  const grokConn = result?.connections.find(c => c.provider_id === 'grok')
  const grokOauthConnected = result?.grok_sign_in?.connected === true
  const advisories = result?.pool_advisories ?? []
  const usageMap = usageByProvider
  const chatgptUsage = usageMap.chatgpt
  const usage = chatgptUsage ? `${chatgptUsage.requests} requests · ${chatgptUsage.tokens_in} input tokens · ${chatgptUsage.tokens_out} output tokens` : 'No recorded requests'
  useEffect(() => {
    if (!visible) return
    let active = true
    let timer: ReturnType<typeof setTimeout>
    async function update() {
      try {
        const [summary, tasks, state, totals] = await Promise.all([
          gateway.planSummary!(), gateway.guidedLessons!(), gateway.setupReadiness!(), gateway.planUsage!()
        ])
        if (!active) return
        setResult(summary)
        setMissing(state.missing)
        setLessons(tasks.lessons)
        const byProv: Record<string, {requests:number;tokens_in:number;tokens_out:number}> = {}
        for (const row of totals.by_provider) byProv[row.provider_id] = row
        setUsageByProvider(byProv)
        if (summary.grok_sign_in?.user_code) setGrokFlow(summary.grok_sign_in)
        else if (summary.grok_sign_in?.connected) setGrokFlow(undefined)
        if (['waiting','checking'].includes(summary.sign_in) || summary.grok_sign_in?.status === 'pending') timer = setTimeout(update, 1800)
        else setUrl('')
      } catch {
        if (active) setMessage('Could not read setup status. Open Jaeger on this Mac and try again.')
      }
    }
    void update()
    void gateway.chatPhones?.().then(data=>{if(active)setDevices(data.devices)}).catch(()=>setMessage('Phone setup unavailable.'))
    void gateway.mediaPolicy?.().then(data=>{if(active)setPolicy(data.policy)}).catch(()=>setMessage('Media preferences unavailable.'))
    return () => { active=false; clearTimeout(timer) }
  }, [gateway, revision, visible])
  async function run(action:()=>Promise<void>) {
    setMessage(''); setBusy(true)
    try { await action() }
    catch { setMessage('Unable to finish. Check your account, connection and permissions on this Mac.') }
    finally { setBusy(false); refresh(v=>v+1) }
  }
  if (!gateway.planSummary) return null
  return <div className="ja-intelligence">
    <button type="button" onClick={()=>{setVisible(true);dialog.current?.showModal()}}>
      {onStart ? 'Set up JaegerAI or try a guided task' : 'Manage intelligence and usage'}
    </button>
    <dialog ref={dialog} onClose={()=>{setVisible(false);showPairing(undefined);setUrl('');setGrokFlow(undefined)}} aria-label="Set up JaegerAI">
      <header><strong>JaegerAI · Getting started</strong>
        <button type="button" onClick={()=>dialog.current?.close()}>Close</button>
      </header>
      <div role="status">{message}</div>
      {missing.includes('owner_identity') && <section>
        <h3>What should I call you?</h3>
        <input value={name} placeholder="Your name" aria-label="Your name" onChange={e=>setName(e.target.value)} />
        <button type="button" disabled={busy || !name.trim()} onClick={()=>run(async()=>{await gateway.saveOwnerName!(name.trim())})}>Save</button>
      </section>}
      <section>
        <h3>Connect your intelligence</h3>
        <p>ChatGPT plan access is experimental. Sign-in checks the plan with two short requests and makes it your default when verified. The test uses a temporary value. No personal files are sent.</p>
        {verified && <p>Connected · {plan.model_id}</p>}
        {plan?.suspended && <p>Plan paused. Check your usage before verifying again. {plan.quota_reset_at ? new Date(plan.quota_reset_at*1000).toLocaleString() : 'Reset time unavailable.'}</p>}
        {result?.sign_in === 'failed' && !verified && <p>Verification failed. Check that you granted plan access and your subscription supports tools.</p>}
        {result?.sign_in === 'checking' && <p>Verifying a tool call…</p>}
        {url ? <a href={url} target="_blank" rel="noreferrer">Continue with ChatGPT</a> : !verified &&
          <button disabled={busy} onClick={()=>run(async()=>{
            const link = new URL((await gateway.planLogin!()).url)
            if (link.origin !== 'https://auth.openai.com') throw Error('Unexpected sign-in origin')
            setUrl(link.href)
          })}>Start sign-in</button>}
        {(plan?.qualified || result?.sign_in==='failed') && <>
          <button disabled={busy} onClick={()=>run(async()=>{await gateway.planVerify!()})}>Verify again</button>
          <button disabled={busy} onClick={()=>run(async()=>{
            const disconnected = await gateway.planLogout!()
            setMessage(disconnected.remote_revoked ? 'Signed out.' : 'Signed out locally. Revoke access in ChatGPT settings too.')
          })}>Disconnect</button>
        </>}
        <p>Recorded plan usage in the last 24 hours · {usage}. Check remaining allowance in your provider account. API keys are billed separately.</p>
      </section>
      <section>
        <h3>Subscription pools &amp; tier monitoring</h3>
        {advisories.length ? advisories.map(adv => {
          const u = usageMap[adv.provider_id]
          const resetText = adv.resets_at ? ` · resets ${new Date(adv.resets_at * 1000).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}` : ''
          return <div key={adv.provider_id}>
            <p><strong>{adv.label}</strong> · {adv.status}{typeof adv.remaining_percent === 'number' ? ` · ${Math.round(adv.remaining_percent)}% left` : ''}{resetText}</p>
            <p>{adv.recommendation}{u ? ` (24h: ${u.requests} req · ${u.tokens_in + u.tokens_out} tok)` : ''}</p>
          </div>
        }) : <p>Connect ChatGPT, Gemini, or Grok subscriptions to track live pool limits and tier utilization.</p>}
        {gateway.grokLogin && !grokOauthConnected && <>
          {grokFlow?.user_code && grokFlow.verification_uri ? (
            <p>Grok OAuth code: <code>{grokFlow.user_code}</code> — <a href={grokFlow.verification_uri_complete || grokFlow.verification_uri} target="_blank" rel="noreferrer">Authorize xAI Grok</a></p>
          ) : (
            <button type="button" disabled={busy} onClick={()=>run(async()=>{
              const info = await gateway.grokLogin!()
              setGrokFlow(info)
            })}>{grokConn?.status === 'connected' ? 'Connect native xAI Grok OAuth (all models)' : 'Sign in with xAI Grok OAuth'}</button>
          )}
        </>}
        {gateway.grokLogout && grokOauthConnected && (
          <button type="button" disabled={busy} onClick={()=>run(async()=>{
            await gateway.grokLogout!()
            setMessage('Disconnected xAI Grok OAuth.')
          })}>Disconnect xAI Grok OAuth</button>
        )}
      </section>
      {policy && <section>
        <h3>Camera and voice · Experimental</h3>
        <p>Allow capture from this Mac. You can still decline the macOS permission prompt.</p>
        {(['camera_enabled','microphone_enabled'] as const).map(key=>
          <button key={key} type="button" disabled={busy} aria-pressed={policy[key]} onClick={()=>run(async()=>{
            const next = await gateway.setMediaPolicy!({[key]:!policy[key]})
            setPolicy(next.policy)
          })}>{key==='camera_enabled'?'Camera':'Microphone'} · {policy[key]?'On':'Off'}</button>)}
      </section>}
      <section>
        <details><summary>Pair an iPhone · Experimental</summary>
          <p>This grants chat and approval access for 30 days. The App Store client still needs device testing.</p>
          <p>Use <a href="https://apps.apple.com/us/app/hermes-agent-by-nous-research/id6807440627" target="_blank" rel="noreferrer">Hermes Agent by Nous Research</a> with Tailscale on both devices. Choose a new self-hosted connection and select Direct. Keep the old connection saved.</p>
          <p>On your Mac, check <code>tailscale serve status</code> first. If port 8445 is unused, run <code>tailscale serve --https=8445 http://127.0.0.1:33419</code> after creating the phone login. Leave that window open during the trial.</p>
          <p>Enter the full private HTTPS address printed by Serve, including the port. A saved address without the port may open a different agent.</p>
          <button disabled={busy} onClick={()=>run(async()=>showPairing((await gateway.pairChatPhone!()).device))}>Create phone login</button>
          {pairing && <p>Use device ID <code>{pairing.device_id}</code> and password <code>{pairing.pair_token}</code>. This password is displayed once.</p>}
          {devices.filter(d=>!d.expired&&!d.revoked).map(d=><p key={d.device_id}>{d.name} · {d.device_id}
            <button disabled={busy} onClick={()=>run(async()=>{await gateway.revokeChatPhone!(d.device_id);showPairing(undefined)})}>Revoke</button></p>)}
        </details>
      </section>
      {onStart && <section>
        <h3>Try a guided task</h3>
        {lessons.map(task=><button key={task.id} aria-pressed={task.id===lesson?.id} onClick={()=>{choose(task);edit(task.prompt)}}>{task.title}</button>)}
        {lesson && <><p>{lesson.summary}</p>
          {lesson.id==='connect-phone' ? <p>iPhone support is still in testing. Keep your Gateway private until pairing is verified.</p> :
          <><p>May use {lesson.permissions.join(', ')}. Edit the request before sending.</p>
            <textarea rows={4} aria-label="Guided request" value={prompt} onChange={e=>edit(e.target.value)}/>
            <button disabled={!prompt.trim()} onClick={()=>{dialog.current?.close();onStart(prompt)}}>Send to current chat</button></>}
        </>}
      </section>}
    </dialog>
  </div>
}
