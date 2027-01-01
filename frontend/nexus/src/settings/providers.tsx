import { providerName, selectable } from '../gateway/modelCatalog.ts';
import { useEffect, useState } from 'react'
import { UltraSignIn } from './UltraSignIn.tsx'
import { Intelligence } from '../Intelligence.tsx'
import type { TabProps } from './shared'

type Model = Awaited<ReturnType<NonNullable<TabProps['gateway']>['listModels']>>[number]
type Provider = {
  id: string; name: string; models: Model[]; connected?: boolean; configured?: boolean;
  accountName?: string; accountEmail?: string;
  planReady?: boolean; usesKey?: boolean; external?: boolean; split?: boolean; quotaPct?: number; quotaResetAt?: number; advisory?: string;
}
const views = ['Accounts', 'API keys', 'Custom endpoints', 'Local models'] as const
type View = typeof views[number]

const PROVIDER_ID_ALIAS: Record<string, string> = { omlx_local: 'omlx', ollama_local: 'ollama' }

// Catalog membership is not evidence of a login, a saved key, or a working route.
function group(models: Model[], metadata: unknown) {
  const providers = new Map<string, Provider>()
  if (Array.isArray(metadata)) for (const row of metadata) {
    if (!row || typeof row.id !== 'string' || !row.id) continue
    providers.set(row.id, {
      id: row.id, name: providerName({ provider: row.id, providerLabel: row.label }), models: [],
      connected: typeof row.connected === 'boolean' ? row.connected : undefined,
      configured: typeof row.key_configured === 'boolean' ? row.key_configured : undefined,
      planReady: row.plan_ready === true,
      accountName: typeof row.plan_account?.name === 'string' ? row.plan_account.name : undefined,
      accountEmail: typeof row.plan_account?.email === 'string' ? row.plan_account.email : undefined,
      usesKey: row.flow === 'api_key',
      external: row.flow === 'external' || row.inherited === true, split: row.split_sign_out === true,
      quotaPct: typeof row.quota_remaining_pct === 'number' ? row.quota_remaining_pct : undefined,
      quotaResetAt: typeof row.quota_reset_at === 'number' ? row.quota_reset_at : undefined,
      advisory: typeof row.plan_advisory === 'string' && row.plan_advisory ? row.plan_advisory : undefined,
    })
  }
  for (const model of models) {
    const rawId = model.provider
    if (!rawId) continue
    const id = providers.has(rawId) ? rawId : (PROVIDER_ID_ALIAS[rawId] && providers.has(PROVIDER_ID_ALIAS[rawId]) ? PROVIDER_ID_ALIAS[rawId] : rawId)
    const provider: Provider = providers.get(id) ?? { id, name: providerName(model), models: [] }
    provider.models.push(model)
    providers.set(id, provider)
  }
  return [...providers.values()].sort((a, b) => Number(b.connected === true) - Number(a.connected === true) || a.name.localeCompare(b.name))
}

type OmlxStatus = {
  running: boolean;
  base_url: string;
  resident_models: Array<{ id?: string; bare_id?: string; pinned?: boolean; loaded_memory_gb?: number | null }>;
};
type HardwareInfo = { machine?: string; cpu_count?: number; memory_gb?: number | null; recommended_engine?: string };
type OmlxCatalogEntry = { id: string; pinned: boolean; idle_timeout?: number | null };
type AuthHealthCheck = { provider: string; status: string; detail: string };

export default function Page({gateway,open}:TabProps) {
  const client: TabProps['gateway'] & { settings?: {
    read(tab: string): Promise<Record<string, unknown>>
    action(tab: string, action: string, input?: Record<string, unknown>): Promise<Record<string, unknown>>
  } } = gateway
  const [view, setView] = useState<View>('Accounts')
  const [revision, refresh] = useState(0)
  const [loading, setLoading] = useState(Boolean(gateway))
  const [models, setModels] = useState<Model[]>([])
  const [metadata, setMetadata] = useState<Record<string, unknown>>({})
  const [adding, setAdding] = useState(false)
  const [query, setQuery] = useState('')
  const [expanded, expand] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [omlxStatus, setOmlxStatus] = useState<OmlxStatus | null>(null)
  const [hwInfo, setHwInfo] = useState<HardwareInfo | null>(null)
  const [omlxCatalog, setOmlxCatalog] = useState<OmlxCatalogEntry[]>([])
  const [authChecks, setAuthChecks] = useState<AuthHealthCheck[]>([])

  useEffect(() => {
    let active = true
    if (!gateway) return () => { active = false }
    Promise.allSettled([
      Promise.resolve().then(() => gateway.getLocalModelsStatus?.()),
      Promise.resolve().then(() => gateway.getLocalModelsHardware?.()),
      Promise.resolve().then(() => gateway.getLocalModelsCatalog?.()),
      Promise.resolve().then(() => gateway.getProvidersStatus?.()),
    ]).then(([st, hw, cat, prov]) => {
      if (!active) return
      if (st.status === 'fulfilled' && st.value?.ok) setOmlxStatus(st.value as unknown as OmlxStatus)
      if (hw.status === 'fulfilled' && hw.value?.ok) setHwInfo(hw.value as unknown as HardwareInfo)
      if (cat.status === 'fulfilled' && Array.isArray(cat.value?.models)) setOmlxCatalog(cat.value.models as OmlxCatalogEntry[])
      const authHealth = prov.status === 'fulfilled' ? (prov.value?.auth_health as { checks?: AuthHealthCheck[] } | undefined) : undefined
      if (Array.isArray(authHealth?.checks)) {
        setAuthChecks(authHealth.checks)
      }
    })
    return () => { active = false }
  }, [gateway, revision])

  async function ejectOmlx(modelId: string) {
    if (busy || !gateway?.ejectLocalModel) return
    setBusy(true)
    setNotice('')
    try {
      const d = await gateway.ejectLocalModel(modelId)
      setNotice(d?.ok ? `Unloaded ${modelId} from oMLX.` : (String(d?.error || '') || 'Failed to unload model.'))
      refresh(v => v + 1)
    } catch {
      setNotice('Failed to contact oMLX unload route.')
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    let current = true
    setLoading(true)
    setModels([])
    setMetadata({})
    async function load() {
      const [catalog, settings] = await Promise.allSettled([
        Promise.resolve().then(() => gateway?.listModels(revision > 0)),
        Promise.resolve().then(() => client?.settings?.read('providers'))
      ])
      if (!current) return
      if (catalog.status === 'fulfilled' && Array.isArray(catalog.value)) setModels(catalog.value)
      if (settings.status === 'fulfilled' && settings.value && settings.value.ok !== false) setMetadata(settings.value)
      setLoading(false)
    }
    void load()
    return () => { current = false }
  }, [gateway, revision])

  const providers = group(models, metadata.providers)
  const local = models.filter(model => model.isCloud === false)
  const endpoints = Array.isArray(metadata.endpoints) ? metadata.endpoints.filter(e => e && typeof e.id === 'string' && typeof e.name === 'string') : []
  const keys = providers.filter(p => p.usesKey)
  const others = keys.filter(p => !p.configured && `${p.name} ${p.id}`.toLowerCase().includes(query.trim().toLowerCase()))
  function show(next: View) {
    setView(next)
    setNotice('')
    setQuery('')
    setAdding(false)
    expand('')
  }

  async function action(command: string, label: string, input?: Record<string, string>, confirmName?: string) {
    if (busy || (confirmName && !window.confirm(`${label} ${confirmName}?`))) return
    setBusy(true)
    setNotice('')
    try {
      const result = await client?.settings?.action('providers', command, input)
      if (result?.ok !== true || result.available === false) {
        setNotice(command === 'connect' ? 'No active connection found. Complete provider setup first.' : 'Action unavailable on this gateway.')
      } else {
        setNotice(result.revoked === false ? 'Remote access could not be revoked.' : 'Check the refreshed provider status to confirm the change.')
        refresh(value => value + 1)
      }
    } catch {
      setNotice(`${label} is unavailable. Jaeger could not confirm the request.`)
    } finally { setBusy(false) }
  }

  function keyRow(p: Provider) {
    return <div className="ns-line" key={p.id}>
      <div><strong>{p.name}</strong><p>{p.configured === undefined ? 'Key status unavailable' : p.configured ? 'Key configured' : 'No key configured'}</p>
        {expanded === p.id && <><p>Keys are managed outside this tab. No credentials are sent here.</p>
          <button disabled={busy} onClick={() => action('manage_key', 'Manage key', {provider: p.id})}>Manage key</button></>}
      </div>
      <button aria-expanded={expanded === p.id} onClick={() => expand(expanded === p.id ? '' : p.id)}>{expanded === p.id ? 'Close' : 'Details'}</button>
    </div>
  }

  return <section>
    <h2>Jaeger providers</h2>
    {view === 'Accounts' && <Intelligence gateway={gateway} />}
    <div className="ns-card">
      <div className="ns-line" role="group" aria-label="Provider views">
        {views.map(tab => <button key={tab} aria-pressed={tab === view} onClick={() => show(tab)}>{tab}</button>)}
      </div>
      <div className="ns-line"><div><strong>{view}</strong>
        <p role="status">{!gateway ? 'Jaeger gateway unavailable.' : loading ? 'Loading providers…' : busy ? 'Waiting for Jaeger…' : notice || 'Only information reported by Jaeger is shown.'}</p></div>
        <button disabled={loading || busy || !gateway} onClick={() => { setNotice(''); refresh(value => value + 1) }}>Refresh</button>
      </div>
      {!loading && view === 'Accounts' && <>
        {!providers.length && <div className="ns-line"><p>Provider accounts unavailable.</p></div>}
        {providers.map(p => p.id === 'google-ai-ultra' ? <div className="ns-line" key={p.id}>
          <div><strong>{p.name}</strong>
            {p.planReady && p.connected && (p.accountName || p.accountEmail) &&
              <p style={{overflowWrap:'anywhere'}}><bdi>{[p.accountName,p.accountEmail].filter(Boolean).join(' · ')}</bdi></p>}
            {p.planReady
              ? <p>{p.connected ? 'Signed in' : 'Sign in with your own Google AI Ultra plan'}. Your monthly allowance is shared across eligible third-party apps and separate from Antigravity.
                  {p.connected && (p.quotaPct === undefined ? ' Allowance unknown.' : ' Last check showed ' + p.quotaPct + '% remaining.')}
                  {p.connected && p.quotaResetAt ? ' Resets ' + new Date(p.quotaResetAt * 1000).toLocaleString() : ''}</p>
              : <p>Unavailable in Jaeger AI. Google limits plan sign-in to eligible apps.</p>}
            {p.connected && p.advisory && <p role="status">{p.advisory} <a href="https://ai.dev/connect" target="_blank" rel="noopener noreferrer">Eligible apps ↗</a></p>}
            {p.planReady && !p.connected && <p>Google warns that connecting an unlisted app can permanently remove access to this feature. Check eligibility before connecting. Jaeger requests your Google profile and email to identify the account on this device. Google may use prompts, code, tool calls and replies to improve its products. Keep sensitive data out of personal plan requests. <a href="https://ai.dev/connect" target="_blank" rel="noopener noreferrer">Plan details ↗</a></p>}
            {providers.some(row => row.id === 'agy-gemini' && row.connected) &&
              <p>Gemini is available separately through your Antigravity connection.</p>}
          </div>
          {p.planReady
            ? <UltraSignIn settings={client?.settings} signedIn={!!p.connected} connected={() => refresh(value => value + 1)} />
            : <a href="https://ai.dev/connect" target="_blank" rel="noopener noreferrer">Eligible apps ↗</a>}
        </div> : <div className="ns-line" key={p.id}>
          <div><strong>{p.name}</strong><p>{p.connected === undefined ? 'Connection unknown' : p.connected ? 'Connected' : 'Not connected'}{p.external && ' · Managed externally'}{typeof p.quotaPct === 'number' && ` · ${Math.round(p.quotaPct)}% left`}{p.quotaResetAt ? ` · resets ${new Date(p.quotaResetAt * 1000).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}` : ''}</p>
            {p.id === 'agy-gemini' && p.models.some(m => m.id.includes('orchestrator')) && <p>Gemini Orchestrator models come from Antigravity and have no manual effort setting.</p>}
            {p.advisory && <p>{p.advisory}</p>}
            {p.connected && !p.models.some(selectable) && <p>No available chat models</p>}
            {!!p.models.length && <details><summary>Catalog models ({p.models.length})</summary>{p.models.map(m => <p key={m.id}>{m.label || m.id}{!selectable(m) && ' · Unavailable'}</p>)}</details>}
          </div>
          {p.usesKey ? <button onClick={() => { show('API keys'); setAdding(!p.configured); setQuery(p.name); expand(p.id) }}>API keys</button> : !p.external && (p.connected ? <div>
            {p.split && <button disabled={busy} onClick={() => action('sign_out', 'Sign out locally', {provider:p.id}, p.name)}>Sign out locally</button>}
            <button disabled={busy} onClick={() => action('disconnect', 'Disconnect', {provider:p.id}, p.name)}>Disconnect</button>
          </div> : <button disabled={busy} onClick={() => action('connect', 'Connect account', {provider:p.id})}>Recheck connection</button>)}
        </div>)}
        <div className="ns-line"><button onClick={() => { show('API keys'); setAdding(true) }}>Use an API key</button><button onClick={() => show('Local models')}>Local models</button></div>
        {!!authChecks.length && <div className="ns-line"><div><strong>Credential health</strong>
          {authChecks.map(c => <p key={c.provider}>{c.provider}: <strong>{c.status}</strong> — {c.detail}</p>)}
        </div></div>}
      </>}
      {!loading && view === 'API keys' && <>
        {!keys.some(p => p.configured) && <div className="ns-line"><p>No configured keys confirmed by Jaeger.</p></div>}
        {keys.filter(p => p.configured).map(keyRow)}
        <div className="ns-line"><button aria-expanded={adding} onClick={() => setAdding(!adding)}>{adding ? 'Cancel' : '+ Add key'}</button></div>
        {adding && <>
          <div className="ns-line"><input type="search" aria-label="Search providers" placeholder="Search providers" value={query} onChange={e => setQuery(e.target.value)} onKeyDown={e => { if (e.key === 'Escape') setQuery('') }}/><button onClick={() => show('Custom endpoints')}>Custom endpoint</button></div>
          {others.length ? others.map(keyRow) : <div className="ns-line"><p>No matching providers reported.</p></div>}
        </>}
      </>}
      {!loading && view === 'Custom endpoints' && <>
        {endpoints.map(e => <div className="ns-line" key={e.id}><div><strong>{e.name}</strong></div>
          <button disabled={busy} onClick={() => action('edit_endpoint', 'Edit endpoint', {id:e.id})}>Edit</button>
          <button disabled={busy} onClick={() => action('delete_endpoint', 'Delete endpoint', {id:e.id}, e.name)}>Delete</button>
        </div>)}
        <div className="ns-line"><div><strong>Custom endpoint</strong><p>{!Array.isArray(metadata.endpoints) ? 'Endpoint details unavailable.' : !endpoints.length ? 'No endpoints reported.' : 'Manage endpoints through Jaeger.'}</p></div>
          <button disabled={busy} onClick={() => action('add_endpoint', 'Add endpoint')}>Add endpoint</button></div>
      </>}
      {!loading && view === 'Local models' && <>
        <div className="ns-line">
          <div>
            <strong>oMLX Local Engine {omlxStatus?.running ? '· Online' : '· Checking'}</strong>
            <p>{omlxStatus?.base_url || 'http://127.0.0.1:8000'}{hwInfo?.memory_gb ? ` · ${hwInfo.memory_gb} GB unified RAM (${hwInfo.machine || 'arm64'})` : ''}</p>
          </div>
          <button onClick={() => open('models')}>Open models</button>
        </div>
        {omlxCatalog.map(m => {
          const isResident = Boolean(omlxStatus?.resident_models?.some(r => (r.bare_id || r.id || '').includes(m.id)))
          return <div className="ns-line" key={`omlx:${m.id}`}>
            <div>
              <strong>{m.id}</strong>
              <p>{m.pinned ? 'Pinned (always-on)' : `On-demand${m.idle_timeout ? ` · auto-unloads after ${m.idle_timeout}s` : ''}`} · {isResident ? 'Loaded in RAM' : 'Idle on disk'}</p>
            </div>
            {!m.pinned && isResident && <button disabled={busy} onClick={() => void ejectOmlx(m.id)}>Unload</button>}
          </div>
        })}
        {!omlxCatalog.length && local.map(m => <div className="ns-line" key={`${m.provider}:${m.id}`}><div><strong>{m.label || m.id}</strong><p>{m.providerLabel || m.provider}</p></div></div>)}
      </>}
    </div>
  </section>
}
