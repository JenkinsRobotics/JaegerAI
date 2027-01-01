import { unarchiveSession } from '../gateway/rosterClient.ts'
import { useEffect, useId, useRef, useState } from 'react'
import type { TabProps } from './shared'

const archiveOptions: ReadonlyArray<{ value: number; label: string }> = [
  { value: 0, label: 'Never' },
  { value: 1, label: '24 hours' },
  { value: 3, label: '3 days' },
  { value: 7, label: '7 days' },
  { value: 30, label: '30 days' },
  { value: 60, label: '60 days' },
  { value: 90, label: '90 days' },
]
const periods = archiveOptions.map(option => option.value)
const idleHideOptions: ReadonlyArray<{ value: number; label: string }> = [
  { value: 24, label: '24 hours (Default)' },
  { value: 12, label: '12 hours' },
  { value: 48, label: '48 hours' },
  { value: 168, label: '7 days' },
  { value: 0, label: 'Never' },
]
const idlePeriods = idleHideOptions.map(option => option.value)
type Data = Record<string, unknown>
type Chat = { id: string; title: string }

function checked(data: Data) {
  if (!data || data.ok === false || data.available === false || data.error) throw new Error('Unavailable')
  return data
}

export default function Page({ gateway, open }: TabProps) {
  const api = gateway.settings
  const [prefs, setPrefs] = useState<Data>({})
  const [busy, setBusy] = useState('Loading settings…')
  const [error, setError] = useState('')
  const [expanded, setExpanded] = useState(false)
  const [rows, setRows] = useState<Chat[] | null>(null)
  const archiveId = useId()
  const generation = useRef(0)

  useEffect(() => {
    const current = ++generation.current
    setPrefs({})
    setRows(null)
    setExpanded(false)
    setError('')
    setBusy('Loading settings…')
    async function load() {
      try {
        if (!api) return
        const result = checked(await api.read('sessions'))
        if (generation.current === current) setPrefs(result)
      } catch {
        if (generation.current === current) setError('Could not load session settings.')
      } finally {
        if (generation.current === current) setBusy('')
      }
    }
    void load()
    return () => { generation.current++ }
  }, [api])

  async function run(label: string, task: () => Promise<() => void>) {
    if (!api || busy) return
    const current = generation.current
    setBusy(label)
    setError('')
    try {
      const apply = await task()
      if (generation.current === current) apply()
    } catch {
      if (generation.current === current) setError(`${label.replace('…', '')} unavailable or could not be confirmed.`)
    } finally {
      if (generation.current === current) setBusy('')
    }
  }

  function save(key: 'archive_days' | 'idle_hide_hours' | 'start_view', value: number | string) {
    if (!api) return
    void run('Saving preference…', async () => {
      checked(await api.save('sessions', { [key]: value }))
      const result = checked(await api.read('sessions'))
      if (result[key] !== value) throw new Error('Not confirmed')
      return () => {
        setPrefs(result)
        window.dispatchEvent(new Event('nexus-settings-updated'))
      }
    })
  }

  function toggleArchive() {
    setExpanded(!expanded)
    if (expanded || rows || !api) return
    void run('Loading archived chats…', async () => {
      const sessions = (await gateway.listSessions({archived:'only',limit:500}))
        .filter(s => s.archived && !s.isDispatch)
        .map(s => ({id: s.sessionId, title:s.title}))
      return () => setRows(sessions)
    })
  }

  function updateChat(chat: Chat, remove: boolean) {
    if (!api || (remove && !window.confirm(`Permanently delete “${chat.title || chat.id}”? This cannot be undone.`))) return
    void run(remove ? 'Deleting chat…' : 'Restoring chat…', async () => {
      // Recheck the archive before acting on a row from a stale tab.
      const current = await gateway.listSessions({archived:'only',limit:500})
      if (!current.some(s=>s.sessionId===chat.id && s.archived && !s.isDispatch)) throw new Error()
      if (remove) await gateway.deleteSession(chat.id)
      else if (!(await unarchiveSession(chat.id)).ok) throw new Error()
      if ((await gateway.listSessions({archived:'only',limit:500})).some(s=>s.sessionId===chat.id)) throw new Error()
      return () => setRows(previous => previous?.filter(row => row !== chat) ?? null)
    })
  }

  const disabled = !api || !!busy
  const days = typeof prefs.archive_days === 'number' && periods.includes(prefs.archive_days) ? prefs.archive_days : ''
  const idleHours = typeof prefs.idle_hide_hours === 'number' && idlePeriods.includes(prefs.idle_hide_hours)
    ? prefs.idle_hide_hours
    : Object.keys(prefs).length > 0 ? 24 : ''
  const start = prefs.start_view === 'new' || prefs.start_view === 'last' ? prefs.start_view : ''
  return <>
    <section>
      <h2>Archive</h2>
      <div className="ns-card">
        <div className="ns-line">
          <div><strong>Auto-archive chats</strong><p>Move inactive chats to the archive after the selected period.</p></div>
          <select aria-label="Auto-archive period" disabled={disabled} value={days} onChange={e => save('archive_days', Number(e.target.value))}>
            <option value="" disabled>Not available</option>
            {archiveOptions.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select>
        </div>
        <div className="ns-line">
          <div><strong>Hide idle chats after</strong><p>Collapse inactive chats in the sidebar after the selected period.</p></div>
          <select aria-label="Hide idle chats after" disabled={disabled} value={idleHours} onChange={e => save('idle_hide_hours', Number(e.target.value))}>
            <option value="" disabled>Not available</option>
            {idleHideOptions.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select>
        </div>
        <div className="ns-line">
          <div><strong>Archived chats</strong><p>Restore a chat or permanently delete it.</p></div>
          <button type="button" disabled={disabled && busy !== 'Loading archived chats…'} aria-expanded={expanded} aria-controls={archiveId} onClick={toggleArchive}>{expanded ? 'Hide' : 'View archive'}</button>
        </div>
      </div>
      <div id={archiveId} hidden={!expanded} className="ns-card">
        {rows?.length === 0 && <p>No archived chats.</p>}
        {rows?.map(chat => <div className="ns-line" key={chat.id}>
          <div><strong>{chat.title || chat.id}</strong></div>
          <button type="button" disabled={disabled} onClick={() => updateChat(chat, false)}>Restore</button>
          <button type="button" disabled={disabled} onClick={() => updateChat(chat, true)}>Delete permanently</button>
        </div>)}
      </div>
    </section>
    <section>
      <h2>New sessions</h2>
      <div className="ns-card">
        <div className="ns-line">
          <div><strong>Start view</strong><p>Choose what opens when you start Jaeger.</p></div>
          <select aria-label="Start view" disabled={disabled} value={start} onChange={e => save('start_view', e.target.value)}>
            <option value="" disabled>Not available</option>
            <option value="new">New session</option>
            <option value="last">Last session</option>
          </select>
        </div>
        <div className="ns-line">
          <div><strong>Project folder</strong><p>The Gateway supplies the default. Change an individual chat’s folder in the workspace bar.</p></div>
          <button type="button" onClick={()=>open('general')}>Workspace settings</button>
        </div>
      </div>
    </section>
    <p role="status">{!api ? 'Session settings are unavailable.' : error || busy}</p>
  </>
}
