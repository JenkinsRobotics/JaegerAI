import { useEffect, useState } from 'react'
import type { ModelInfo, RoutingInfo } from '../gateway/types'
import type { TabProps } from './shared'

type Agent = { id: string; name: string }
type Choice = { provider: string; model: string }
type Data = Record<string, unknown>
const empty = { provider: '', model: '' }
const more = [
  ['auxiliary', 'Auxiliary models', 'Vision, compression, web extraction and background tasks'],
  ['delegation', 'Delegation', 'Model, provider and routing rules for delegated subagents'],
  ['moa', 'Mixture of agents', 'Combine reference models with an aggregator preset'],
]

function choice(value: unknown): Choice | undefined {
  const row = value as Data | null
  if (typeof row?.provider === 'string' && typeof row.model === 'string' && row.provider && row.model)
    return { provider: row.provider, model: row.model }
}

function Picker({ models, label, value, change }: {
  models: ModelInfo[]; label: string; value: Choice; change: (next: Choice) => void
}) {
  const providers = new Map(models.map(m => [m.provider, m.providerLabel || m.provider]))
  const options = models.filter(m => m.provider === value.provider)
  return <>
    <select aria-label={`${label} provider`} value={value.provider}
      onChange={e => change({ provider: e.target.value, model: '' })}>
      <option value="" disabled>Choose provider</option>
      {value.provider && !providers.has(value.provider) && <option>{value.provider}</option>}
      {[...providers].map(([id, name]) => <option key={id} value={id}>{name}</option>)}
    </select>
    <select aria-label={`${label} model`} value={value.model} disabled={!value.provider}
      onChange={e => change({ ...value, model: e.target.value })}>
      <option value="" disabled>Choose model</option>
      {value.model && !options.some(m => m.id === value.model) && <option>{value.model}</option>}
      {options.map(m => <option key={m.id} value={m.id}>{m.label || m.id}</option>)}
    </select>
  </>
}

export default function Page({gateway, open}: TabProps) {
  const [models, setModels] = useState<ModelInfo[]>([])
  const [agents, setAgents] = useState<Agent[]>([])
  const [routing, setGatewaySnapshot] = useState<RoutingInfo>()
  const [id, setId] = useState('')
  const [loading, setLoading] = useState(true)
  const [refresh, setRefresh] = useState(0)
  const [busy, setBusy] = useState(false)
  const agent = agents.find(a => a.id === id)

  useEffect(() => {
    let active = true
    setLoading(true)
    setId('')
    Promise.allSettled([
      Promise.resolve().then(() => gateway?.listModels(refresh > 0)),
      Promise.resolve().then(() => gateway?.getRouting()),
      Promise.resolve().then(() => gateway?.navigation?.agents()),
    ]).then(([catalog, route, roster]) => {
      if (!active) return
      setModels(catalog.status === 'fulfilled' && Array.isArray(catalog.value)
        ? catalog.value.filter(m => m?.id && m.provider) : [])
      setGatewaySnapshot(route.status === 'fulfilled' ? route.value : undefined)
      setAgents(roster.status === 'fulfilled' && Array.isArray(roster.value) ? roster.value : [])
      setLoading(false)
    })
    return () => { active = false }
  }, [gateway, refresh])

  return <>
    <section><h2>Model scope</h2><div className="ns-card">
      <div className="ns-line"><div><strong>Agent</strong>
        <p>{loading ? 'Loading…' : agents.length ? 'Changes apply only to the selected agent.' : 'Agent list unavailable.'}</p></div>
        <select aria-label="Agent" value={id} disabled={busy || loading || !agents.length} onChange={e => setId(e.target.value)}>
          <option value="">Jaeger gateway (read only)</option>
          {agents.map(a => <option key={a.id} value={a.id}>{a.name} ({a.id})</option>)}
        </select>
        <button disabled={busy || loading} onClick={() => setRefresh(v => v + 1)}>Refresh</button>
      </div>
      <div className="ns-line"><div><strong>Providers</strong>
        <p>{!loading && !models.length ? 'Provider catalog unavailable.' : 'Manage provider connections.'}</p></div>
        <button disabled={busy} onClick={() => open('providers')}>Manage providers</button></div>
    </div></section>
    {!loading && <Editor key={id} gateway={gateway} agent={agent} models={models} routing={routing} busy={busy} setBusy={setBusy} />}
  </>
}

function Editor({ gateway, agent, models, routing, busy, setBusy }: {
  gateway: TabProps['gateway']; agent?: Agent; models: ModelInfo[]; routing?: RoutingInfo
  busy: boolean; setBusy: (busy: boolean) => void
}) {
  const [snapshot, setSnapshot] = useState<Data>()
  const [draft, setDraft] = useState<Choice>(empty)
  const [rows, setRows] = useState<Choice[]>([])
  const [notice, setNotice] = useState('')
  const [detail, setDetail] = useState('')
  const [context, setContext] = useState('')
  const settings = gateway?.settings
  const agentId = agent?.id
  const main = choice(snapshot?.main)
  const applied = models.find(m => m.id === main?.model && m.provider === main?.provider)
  const caps = applied?.capabilities
  const fallbacks = snapshot?.fallbacks
  const editable = Array.isArray(fallbacks) && fallbacks.every(item => choice(item))
  const valid = (c: Choice) => models.some(m => m.id === c.model && m.provider === c.provider)
  const describe = (c: Choice) => `${c.provider} / ${c.model}`
  const title = agent ? `${agent.name} (${agent.id})` : 'Jaeger gateway'

  // The gateway route is not an agent default. Only accept a matching scoped snapshot.
  async function readScope() {
    if (!settings || !agentId) throw Error()
    const result = await settings.action('models', 'get-agent-models', { agent_id: agentId })
    if (result.agent_id !== agentId || result.ok === false || result.error) throw Error()
    return result
  }
  function display(data: Data) {
    setSnapshot(data)
    setDraft(choice(data.main) ?? empty)
    setRows(Array.isArray(data.fallbacks) ? data.fallbacks.map(item => choice(item) ?? empty) : [])
    setContext(typeof data.model_context_length === 'number' ? String(data.model_context_length) : '')
  }
  useEffect(() => {
    if (!agentId) return
    let active = true
    setNotice('Loading agent settings…')
    readScope().then(data => {
      if (active) { display(data); setNotice('') }
    }).catch(() => { if (active) setNotice('Model settings unavailable for this agent.') })
    return () => { active = false }
  }, [agentId, settings])

  async function apply(field: string, value: unknown, description: string) {
    if (!agentId || !settings || !snapshot || busy) return
    if (!window.confirm(`${title} only: ${description}?`)) return
    setBusy(true)
    setDetail('')
    setNotice('Checking agent settings…')
    try {
      const result = await settings.action('models', 'update-agent-model', {
        agent_id: agentId, field, value,
      })
      if (result.ok !== true || result.agent_id !== agentId || result.error) throw Error()
      const fresh = await readScope()
      display(fresh)
      const actual = field === 'main' ? choice(fresh.main) : field === 'fallbacks' && Array.isArray(fresh.fallbacks)
        ? fresh.fallbacks.map(choice) : fresh[field]
      setNotice(JSON.stringify(actual) === JSON.stringify(value) ? 'Agent setting confirmed.' : 'Change not confirmed. Showing current settings.')
    } catch { setNotice('Change unavailable or unconfirmed. Refresh to check the agent’s settings.') }
    finally { setBusy(false) }
  }

  function preference(field: string, label: string, values?: string[]) {
    const current = snapshot?.[field]
    if (!values?.length) return null
    return <div className="ns-line"><div><strong>{label}</strong></div>
      <select aria-label={label} disabled={busy} value={typeof current === 'string' ? current : ''}
        onChange={e => void apply(field, e.target.value, `Set ${label} to ${e.target.value}`)}>
        <option value="" disabled>Not reported</option>
        {typeof current === 'string' && !values.includes(current) && <option>{current}</option>}
        {values.map(v => <option key={v}>{v}</option>)}
      </select></div>
  }

  async function showDetail(key: string) {
    setDetail(key)
    if (!agentId || !settings) { setNotice('Select an agent with model settings access.'); return }
    setBusy(true)
    setNotice('Loading…')
    try {
      const data = await settings.action('models', key, { agent_id: agentId })
      if (data.agent_id !== agentId || data.ok !== true || data.error || typeof data.summary !== 'string' || !data.summary) throw Error()
      setNotice(data.summary)
    } catch { setNotice('These settings are unavailable for this agent.') }
    finally { setBusy(false) }
  }

  return <>
    <section><h2>Main model</h2><div className="ns-card">
      <div className="ns-line"><div><strong>{title}</strong>
        <p>{agent ? main ? describe(main) : 'Main model not reported' : routing?.primary || 'Gateway model unavailable'}</p></div></div>
      {agent && <div className="ns-line"><div><strong>Provider and model</strong><p>Review the selection before applying.</p></div>
        <fieldset disabled={busy || !snapshot}><Picker models={models} label="Main" value={draft} change={setDraft} /></fieldset>
        <button disabled={busy || !snapshot || !valid(draft) || (main?.model === draft.model && main.provider === draft.provider)}
          onClick={() => void apply('main', draft, `Use ${describe(draft)} as the main model`)}>Apply</button></div>}
      {!detail && notice && <div className="ns-line" role="status">{notice}</div>}
    </div></section>
    <section><h2>Fallback models</h2><div className="ns-card">
      {editable ? <>
        {rows.map((row, index) => {
          const label = `Fallback ${index + 1}`
          function move(delta: number) {
            const next = [...rows]
            next.splice(index, 1)
            next.splice(index + delta, 0, row)
            setRows(next)
          }
          return <div className="ns-line" key={index}><div><strong>{label}</strong></div>
            <fieldset disabled={busy}>
              <Picker label={label} models={models} value={row} change={next => setRows(rows.map((r,i) => index === i ? next : r))} />
              <button aria-label={`Move ${label} up`} disabled={!index} onClick={() => move(-1)}>↑</button>
              <button aria-label={`Move ${label} down`} disabled={index === rows.length - 1} onClick={() => move(1)}>↓</button>
              <button aria-label={`Remove ${label}`} onClick={() => setRows(rows.filter((_,i) => i !== index))}>Remove</button>
            </fieldset></div>
        })}
        <div className="ns-line"><div><strong>Try in order</strong><p>{rows.length ? 'First available model wins.' : 'No fallback selected.'}</p></div>
          <button disabled={busy || !models.length} onClick={() => setRows([...rows, empty])}>Add fallback</button>
          <button disabled={busy || !rows.every(valid) || JSON.stringify(rows) === JSON.stringify(fallbacks.map(choice))}
            onClick={() => void apply('fallbacks', rows, rows.length ? `Set fallback order to ${rows.map(describe).join(' → ')}` : 'Remove all fallbacks')}>Apply fallbacks</button></div>
      </> : <div className="ns-line"><div><strong>{title}</strong><p>{(!agent && routing?.fallback) || 'Fallback settings unavailable'}</p></div></div>}
    </div></section>
    <section><h2>Model defaults</h2><div className="ns-card">
      {preference('reasoning_effort', 'Reasoning effort', caps?.reasoning_efforts)}
      {preference('service_tier', 'Speed', caps?.service_tiers ?? (caps?.fast ? ['normal', 'fast'] : undefined))}
      <div className="ns-line"><div><strong>Context window</strong>
        <p>{caps?.context_tokens ? `Model limit: ${caps.context_tokens} tokens` : agent ? 'Model limit not reported.' : 'Select an agent to edit defaults.'}</p></div>
        {snapshot && <><input aria-label="Context window in tokens" type="number" min={1} max={caps?.context_tokens} disabled={busy}
          value={context} onChange={e => setContext(e.target.value)} />
          <button disabled={busy || !Number.isSafeInteger(+context) || +context < 1 || +context === snapshot.model_context_length || +context > (caps?.context_tokens ?? Infinity)}
            onClick={() => void apply('model_context_length', +context, `Set context window to ${context} tokens`)}>Apply</button></>}
      </div>
    </div></section>
    <section><h2>More model settings</h2><div className="ns-card">
      {more.map(([key, name, description]) => <div className="ns-line" key={key}>
        <div><strong>{name}</strong><p>{description}</p>{detail === key && <p role="status">{notice}</p>}</div>
        <button aria-label={`Open ${name}`} disabled={busy} onClick={() => void showDetail(key)}>Open</button>
      </div>)}
    </div></section>
  </>
}
