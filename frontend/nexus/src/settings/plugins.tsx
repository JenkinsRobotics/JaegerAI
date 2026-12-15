import { useEffect, useRef, useState } from 'react'
import type { TabProps } from './shared'

type Row = Record<string, unknown>
const record = (v: unknown): v is Row => !!v && typeof v === 'object' && !Array.isArray(v)
const text = (v: unknown) => typeof v === 'string' ? v : ''
const strings = (v: unknown): string[] => Array.isArray(v) ? v.filter(x => typeof x === 'string') : []
const failed = (r: Row) => r.ok === false || r.available === false || r.success === false || !!r.error
const sensitive = /password|secret|token|credential|api[_-]?key|private[_-]?key|authorization/i
function protectedValue(v: unknown): boolean {
  return !!v && typeof v === 'object' && Object.entries(v).some(([k, value]) => sensitive.test(k) || protectedValue(value))
}
function rows(v: unknown): Row[] {
  if (!Array.isArray(v) || !v.every(record)) throw Error()
  return v
}
function fields(page: Row) {
  return rows(page.settings_schema ?? []).map(field => {
    const key = text(field.key)
    const type = text(field.type)
    const blocked = sensitive.test(key) || sensitive.test(text(field.label)) || field.secret || field.env ||
      protectedValue(field.value) || !['boolean', 'number', 'enum', 'json', 'string'].includes(type)
    const raw = blocked || field.value == null ? '' : type === 'json' ? JSON.stringify(field.value, null, 2) : String(field.value)
    return { key, type, raw, blocked: !!blocked, choices: strings(field.choices),
      label: text(field.label) || key.replaceAll('_', ' '), description: text(field.description) }
  })
}
function catalog(result: Row) {
  if (failed(result)) throw Error()
  const plugins = rows(result.plugins ?? result.entries).map(entry => {
    const key = text(entry.key) || text(entry.id)
    const pages = [entry, ...rows(entry.children ?? [])].map((page, i) => {
      const id = i ? text(page.id) : ''
      const schema = fields(page)
      if (!key || (i && !id) || schema.some(f => !f.key) || new Set(schema.map(f => f.key)).size !== schema.length) throw Error()
      return { id, title: text(page.title) || text(page.name) || id || key, description: text(page.description), schema }
    })
    return { key, pages }
  })
  return { plugins, profile: text(result.profile), profiles: strings(result.profiles) }
}

type Catalog = ReturnType<typeof catalog>
type Field = ReturnType<typeof fields>[number]
function parse(field: Field, raw: string) {
  if (field.blocked) throw Error()
  switch (field.type) {
    case 'boolean': return raw === 'true'
    case 'number': if (!raw.trim() || !Number.isFinite(Number(raw))) throw Error(); return Number(raw)
    case 'enum': if (!field.choices.includes(raw)) throw Error(); return raw
    case 'json': {
      const value: unknown = JSON.parse(raw)
      if (!value || typeof value !== 'object' || protectedValue(value)) throw Error()
      return value
    }
    case 'string': return raw
    default: throw Error()
  }
}

export default function Page({gateway, open}: TabProps) {
  type PluginClient = {
    read(tab: string): Promise<Row>
    action(tab: string, action: string, input?: Row): Promise<Row>
  }
  const api = (gateway as TabProps['gateway'] & {settings?: PluginClient})?.settings
  const generation = useRef(0)
  const [snapshot, setSnapshot] = useState<{api: typeof api, data: Catalog}>()
  const [retry, setRetry] = useState(0)
  const [busy, setBusy] = useState(true)
  const [message, setMessage] = useState('')
  const [selection, setSelection] = useState<{key: string, page: string}>()
  const [draft, setDraft] = useState<Record<string, string>>({})
  const data = snapshot?.api === api ? snapshot?.data : undefined
  const plugin = data?.plugins.find(p => p.key === selection?.key)
  const page = plugin?.pages.find(p => p.id === selection?.page)
  const changed = page?.schema.filter(f => !f.blocked && Object.hasOwn(draft, f.key) && draft[f.key] !== f.raw) ?? []

  useEffect(() => {
    let active = true
    setBusy(true); setSnapshot(undefined); setSelection(undefined); setDraft({}); setMessage('')
    async function load() {
      try {
        if (!api) throw Error()
        const data = catalog(await api.read('plugins'))
        if (active) setSnapshot({api, data})
      } catch {
        if (active) setMessage('Plugin settings are unavailable.')
      } finally { if (active) setBusy(false) }
    }
    void load()
    return () => { active = false; generation.current++ }
  }, [api, retry])

  function select(key?: string, page = '') {
    setSelection(key ? {key, page} : undefined); setDraft({}); setMessage('')
  }

  async function act(action: 'manage' | 'profile' | 'settings', profile = data?.profile) {
    if (busy) return
    const owner = generation.current
    const input: Row = profile ? {profile} : {}
    if (action === 'settings') {
      if (!plugin || !page || !changed.length) return
      const values: Row = Object.create(null)
      for (const field of changed) {
        try { values[field.key] = parse(field, draft[field.key]) }
        catch { setMessage(`Check ${field.label}. Enter a valid ${field.type} without credentials.`); return }
      }
      Object.assign(input, {key: plugin.key, values}, page.id ? {page: page.id} : {})
    }
    setBusy(true); setMessage('')
    try {
      if (!api) throw Error()
      const result = await api.action('plugins', action, input)
      if (owner !== generation.current) return
      if (failed(result)) throw Error()
      if (action === 'manage') {
        if (result.tab !== 'integrations' && result.tab !== 'tools') throw Error()
        open(result.tab); return
      }
      const next = catalog(action === 'profile' ? result : await api.read('plugins'))
      if (owner !== generation.current) return
      if (next.profile !== (profile ?? '')) throw Error()
      setSnapshot({api, data: next}); setDraft({})
      if (action === 'profile') select()
      else {
        const refreshed = next.plugins.find(p => p.key === plugin?.key)?.pages.find(p => p.id === page?.id)
        if (!refreshed) select()
        if (!refreshed || changed.some(f => refreshed.schema.find(x => x.key === f.key)?.raw !== draft[f.key])) {
          setMessage('Changes could not be confirmed. Review the latest settings.')
        }
      }
    } catch {
      if (owner !== generation.current) return
      setMessage(action === 'manage' ? 'Plugin management is unavailable.' : action === 'profile' ? 'This profile is unavailable.' : 'Could not confirm the save. Your edits are still here.')
    } finally { if (owner === generation.current) setBusy(false) }
  }

  return <section>
    <h2>{page?.title ?? 'Plugin settings'}</h2>
    <div className="ns-card">
      <div className="ns-line">
        <div><strong>{page ? plugin?.pages[0].title : 'Manage plugins'}</strong>
          <p>{page ? page.description : 'Choose a plugin to configure its settings.'}</p></div>
        {page ? <><button disabled={busy} onClick={() => select()}>All plugins</button>
          <button disabled={busy || !changed.length} onClick={() => void act('settings')}>Save</button></>
          : <button disabled={busy} onClick={() => void act('manage')}>Manage plugins →</button>}
      </div>
      {data?.profile && <div className="ns-line"><strong>Profile</strong>
        <select aria-label="Profile" disabled={busy || !data.profiles.length} value={data.profile} onChange={e => void act('profile', e.target.value)}>
          {[...new Set([data.profile, ...data.profiles])].map(p => <option key={p}>{p}</option>)}
        </select></div>}
      {busy && <p role="status">{data ? 'Updating…' : 'Loading plugin settings…'}</p>}
      {message && <div className="ns-line"><p role="alert">{message}</p>{!data && <button onClick={() => setRetry(x => x + 1)}>Retry</button>}</div>}
      {!page && data?.plugins.length === 0 && <p>No plugins provide settings for this profile.</p>}
      {!page && data?.plugins.map(({key, pages}) => <div className="ns-line" key={key}>
        <div><strong>{pages[0].title}</strong><p>{pages.length === 1 ? '1 page' : `${pages.length} pages`}</p></div>
        <button disabled={busy} onClick={() => select(key)}>Open</button>
      </div>)}
      {plugin && plugin.pages.length > 1 && <div className="ns-line"><strong>Settings page</strong>
        <select aria-label="Settings page" disabled={busy} value={page?.id} onChange={e => select(plugin.key, e.target.value)}>
          {plugin.pages.map(p => <option key={p.id} value={p.id}>{p.title}</option>)}
        </select></div>}
      {page && !page.schema.length && <p>This plugin page is unavailable in Jaeger.</p>}
      {page?.schema.map(field => {
        const {key, type, label, choices} = field
        const raw = Object.hasOwn(draft, key) ? draft[key] : field.raw
        const props = {'aria-label': label, disabled: busy}
        const edit = (value: string) => { setDraft({...draft, [key]: value}); setMessage('') }
        return <div key={key} className="ns-line">
          <div><strong>{label}</strong><p>{field.description}</p></div>
          {field.blocked ? <span>Unavailable here</span> :
            type === 'boolean' && raw !== '' ? <input {...props} type="checkbox" checked={raw === 'true'} onChange={e => edit(String(e.target.checked))}/> :
            type === 'enum' || type === 'boolean' ? <select {...props} value={raw} onChange={e => edit(e.target.value)}>
              {!raw && <option value="" disabled>Choose…</option>}
              {(type === 'boolean' ? ['true','false'] : choices).map(c => <option key={c}>{c}</option>)}
            </select> : type === 'json' ? <textarea {...props} rows={5} value={raw} onChange={e => edit(e.target.value)}/> :
            <input {...props} type={type === 'number' ? 'number' : 'text'} value={raw} onChange={e => edit(e.target.value)}/>}
        </div>
      })}
    </div>
  </section>
}
