import { useEffect, useRef, useState } from 'react'
import type { TabProps } from './shared'

type Gateway = NonNullable<TabProps['gateway']>
type Data = Record<string, unknown>
const operations = [
  ['doctor', 'Doctor', 'Check Jaeger for configuration and runtime issues.'],
  ['security_audit', 'Security audit', 'Review local security settings.'],
  ['debug_share', 'Debug share', 'Request a redacted diagnostic report for review.'],
  ['backup', 'Backup', 'Back up the Jaeger configuration on this machine.'],
] as const

function record(value: unknown): Data {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Data : {}
}
function accepted(data: Data) {
  return data.ok !== false && !data.error && data.available !== false && data.supported !== false
}

function LogLines({ gateway, file, level, query = '', recent = false }: Pick<TabProps, 'gateway'> & {
  file: string; level: string; query?: string; recent?: boolean
}) {
  const [lines, setLines] = useState<string[] | null>()
  const [cursor, setCursor] = useState(0)
  const current = useRef<HTMLElement>(null)
  useEffect(() => {
    let active = true
    setLines(undefined)
    async function load() {
      try {
        const count = recent ? 20 : 200
        const result = await gateway?.settings?.action('system', 'logs', { file, level, lines: count })
        if (!result || !accepted(result) || !Array.isArray(result.lines) || !result.lines.every(line => typeof line === 'string')) throw Error()
        const rows: string[] = result.lines.slice(-count)
        if (active) setLines(recent ? rows.map(line => line.trim())
          .filter(line => line && !/\bws (accepted|closed|response sent|ping|pong)\b/i.test(line))
          .slice(-8).map(line => line.replace(/^\d{4}-\d\d-\d\d[ T][\d:,.]+\s+/, '').replace(/^\[[^\]]+\]\s+/, '')) : rows)
      } catch { if (active) setLines(null) }
    }
    void load()
    return () => { active = false }
  }, [gateway, file, level, recent])
  useEffect(() => { setCursor(0) }, [query, lines])
  useEffect(() => { current.current?.scrollIntoView?.({ block: 'nearest' }) }, [cursor, query, lines])
  if (!lines) return <p role="status">{lines === undefined ? 'Loading…' : recent ? 'Recent activity unavailable.' : 'Logs unavailable.'}</p>
  if (!lines.length) return <p>No log entries.</p>
  const text = lines.join('\n')
  const parts = query ? text.split(new RegExp(`(${query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')})`, 'ig')) : [text]
  const matches = (parts.length - 1) / 2
  return <div style={{ minWidth: 0, width: '100%' }}>
    {query && <div className="ns-line">
      <span aria-live="polite">{matches ? `${cursor + 1} of ${matches}` : 'No matches'}</span>
      <button disabled={!matches} onClick={() => setCursor((cursor + matches - 1) % matches)}>Previous</button>
      <button disabled={!matches} onClick={() => setCursor((cursor + 1) % matches)}>Next</button>
    </div>}
    <pre style={{ maxHeight: recent ? '8rem' : '24rem', overflow: 'auto', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
      {parts.map((part, i) => i % 2 ? <mark key={i} ref={i === cursor * 2 + 1 ? current : undefined} style={{ opacity: i === cursor * 2 + 1 ? 1 : 0.6 }}>{part}</mark> : part)}
    </pre>
  </div>
}

export default function Page({gateway,open}:TabProps) {
  const [health, setHealth] = useState<Awaited<ReturnType<Gateway['health']>> | null>()
  const [monitor, setMonitor] = useState<Awaited<ReturnType<Gateway['systemMonitor']>>>()
  const [system, setSystem] = useState<Data>({})
  const [connection, setConnection] = useState('')
  const [refresh, setRefresh] = useState(0)
  const [busy, setBusy] = useState('')
  const [notice, setNotice] = useState('')
  const [expanded, setExpanded] = useState(() => typeof location !== 'undefined' && location.hash === '#logs')
  const [file, setFile] = useState('agent')
  const [level, setLevel] = useState('ALL')
  const [query, setQuery] = useState('')
  const generation = useRef(0)

  useEffect(() => {
    const reveal = () => {
      if (window.location.hash !== '#logs') return
      setExpanded(true)
      document.getElementById('logs')?.scrollIntoView?.({ block: 'start' })
    }
    reveal()
    window.addEventListener('hashchange', reveal)
    return () => window.removeEventListener('hashchange', reveal)
  }, [])
  useEffect(() => {
    setConnection(''); setBusy(''); setNotice('')
    let unsubscribe: (() => void) | undefined
    try {
      unsubscribe = gateway?.onEvent?.(event => {
        if (event.type === 'connection') {
          setConnection({ open: 'Connected', connecting: 'Connecting', closed: 'Offline' }[event.state])
          setRefresh(value => value + 1)
        }
      })
    } catch { setConnection('Unavailable') }
    return () => { generation.current++; unsubscribe?.() }
  }, [gateway])
  useEffect(() => {
    let active = true
    setHealth(undefined); setMonitor(undefined); setSystem({})
    Promise.resolve().then(() => gateway?.health()).then(value => { if (active) setHealth(value ?? null) })
      .catch(() => { if (active) setHealth(null) })
    Promise.resolve().then(() => gateway?.systemMonitor()).then(value => { if (active) setMonitor(value) })
      .catch(() => { if (active) setMonitor(null) })
    Promise.resolve().then(() => gateway?.settings?.read('system')).then(value => {
      if (active && value && accepted(value)) setSystem(value)
    }).catch(() => { if (active) setSystem({}) })
    return () => { active = false }
  }, [gateway, refresh])

  async function run(action: string, label: string, input?: Data, confirmation?: string) {
    if (busy || (confirmation && !window.confirm(confirmation))) return
    const id = generation.current
    setBusy(action); setNotice(`${label}: requesting…`)
    try {
      const result = await gateway?.settings?.action('system', action, input)
      if (id !== generation.current) return
      if (!result || !accepted(result) || result.ok !== true) throw Error()
      setNotice(`${label}: ${result.completed === true ? 'completed' : 'request accepted; completion not confirmed'}.`)
      setRefresh(value => value + 1)
    } catch {
      if (id === generation.current) setNotice(`${label} unavailable or not confirmed.`)
    } finally { if (id === generation.current) setBusy('') }
  }

  const curator = record(system.curator)
  const files = record(record(system.memory).builtin_files)
  const status = [
    ['Connection', connection || (health ? 'Gateway reachable' : health === null ? 'Unavailable' : 'Checking…')],
    ['Inference', typeof system.inference_ready === 'boolean' ? system.inference_ready ? 'Ready' : 'Not ready' : 'Unavailable'],
    ['Gateway health', health ? health.ok ? 'Healthy' : 'Degraded' : health === null ? 'Unavailable' : 'Checking…'],
    ['Version', health?.version], ['Configured model', health?.model],
    ['Active chats', typeof system.active_sessions === 'number' ? String(system.active_sessions) : null],
    ...Object.entries(record(system.gateway_platforms)).sort(([a], [b]) => a.localeCompare(b)).map(([name, info]) => {
      const state = record(info).state
      return [name, typeof state === 'string' ? state.replace(/_/g, ' ') : null]
    }),
  ]
  const load = [['CPU', monitor?.cpuPct], ['GPU', monitor?.gpuPct], ['RAM', monitor?.ramPct]]
    .filter(([, value]) => typeof value === 'number').map(([name, value]) => `${name} ${value}%`).join(' · ')
  return <>
    <section><h2>Status</h2><div className="ns-card">
      <div className="ns-line"><div><strong>{typeof system.machine_name === 'string' ? system.machine_name : 'Jaeger Gateway'}</strong><p>{load || 'Machine load unavailable'}</p></div>
        <button onClick={() => setRefresh(value => value + 1)}>Refresh</button>
        <button disabled={!!busy} onClick={() => run('restart_gateway', 'Restart gateway', undefined, 'Restart the Jaeger gateway? Active chats may be interrupted.')}>Restart gateway</button>
      </div>
      {status.map(([label, value]) => value && <div key={label} className="ns-line"><strong>{label}</strong><span>{value}</span></div>)}
      <div className="ns-line"><div style={{ minWidth: 0 }}><strong>Recent activity</strong>
        <LogLines key={refresh} gateway={gateway} file="gui" level="ALL" recent />
      </div></div>
    </div></section>
    {system.local_native === true && typeof system.gateway_autostart === 'boolean' && <section><h2>Startup</h2><div className="ns-card">
      <div className="ns-line"><strong>Start gateway at login</strong><input aria-label="Start gateway at login" type="checkbox" checked={system.gateway_autostart} disabled={!!busy} onChange={event => run('gateway_autostart', 'Startup', { enabled: event.target.checked })} /></div>
    </div></section>}
    <p role="status">{notice}</p>
    <section><h2>Troubleshooting</h2><div className="ns-card">
      {operations.map(([action, label, description]) => <div className="ns-line" key={action}>
        <div><strong>{label}</strong><p>{description}</p></div>
        <button disabled={!!busy || (action === 'backup' && system.backup_available === false)} aria-label={label}
          onClick={() => action === 'debug_share' ? run(action, label, { preview_only: true, upload: false }, 'Request a local diagnostic preview without uploading it?') : run(action, label)}>
          {busy === action ? 'Requesting…' : action === 'debug_share' ? 'Preview' : action === 'backup' && system.backup_available === false ? 'Unavailable' : 'Run'}
        </button>
      </div>)}
      <div className="ns-line"><div><strong>Curator</strong><p>{curator.enabled === false ? 'Disabled' : curator.enabled === true && typeof curator.paused === 'boolean' ? curator.paused ? 'Paused' : 'Active' : 'Status unavailable'}</p></div>
        {curator.enabled === true && typeof curator.paused === 'boolean' && <button disabled={!!busy} onClick={() => run('curator_pause', 'Curator', { paused: !curator.paused })}>{curator.paused ? 'Resume' : 'Pause'}</button>}
        <button disabled={!!busy || curator.enabled === false} onClick={() => run('run_curator', 'Curator')}>Run now</button>
      </div>
      <div className="ns-line"><strong>Memory data</strong><button onClick={() => open('memory')}>Manage memory</button></div>
      {['memory', 'user'].map(name => typeof files[name] === 'number' && <div key={name} className="ns-line">
        <div><strong>{name === 'memory' ? 'Memory file' : 'User file'}</strong><p>{String(files[name])} bytes</p></div>
        <button disabled={!!busy} onClick={() => run('reset_memory', `Reset ${name} file`, { target: name }, `Permanently clear the Jaeger ${name} file?`)}>Reset</button>
      </div>)}
    </div></section>
    <section id="logs"><h2><button aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>Logs {expanded ? '▾' : '▸'}</button></h2>
      {expanded && <div className="ns-card">
        <div className="ns-line">
          <select aria-label="Log file" value={file} onChange={event => setFile(event.target.value)}>{['agent', 'errors', 'gateway', 'desktop'].map(name => <option key={name}>{name}</option>)}</select>
          <select aria-label="Log level" value={level} onChange={event => setLevel(event.target.value)}>{['ALL', 'INFO', 'WARNING', 'ERROR'].map(name => <option key={name} value={name}>{name.toLowerCase()}</option>)}</select>
          <input type="search" placeholder="Search logs" aria-label="Search logs" value={query} onChange={event => setQuery(event.target.value)} />
        </div>
        <div className="ns-line"><LogLines key={`${file}:${level}:${refresh}`} gateway={gateway} file={file} level={level} query={query} /></div>
      </div>}
    </section>
  </>
}
