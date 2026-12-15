import { useEffect, useRef, useState } from 'react'
import type { TabProps } from './shared'

const tab = 'notifications'
const kinds = [
  ['approval', 'Approval needed', 'A command is waiting for you to approve or reject it.'],
  ['input', 'Input needed', 'Jaeger needs your input to continue.'],
  ['turnDone', 'Response ready', 'A turn finished while Jaeger was in the background.'],
  ['turnError', 'Turn failed', 'A background turn failed.'],
  ['backgroundDone', 'Background task finished', 'A background terminal command completed.'],
  ['inbox', 'Scheduled job results', 'A scheduled job delivered its result to the Inbox.'],
  ['credits', 'Credit alerts', 'Credit access is paused or restored.'],
  ['plugin', 'Plugin notifications', 'A desktop plugin sent a notification while Jaeger was in the background.'],
] as const
const sounds = ['None', 'Two-note comfort', 'Glass ping', 'Soft marimba', 'Tri-tone message',
  'Airy whoosh', 'Discovery cluster', 'Systems online', 'IBM terminal', 'Modem chirp',
  'Wind chimes', 'Singing bowl', 'Harp lift', 'Sonar ping', 'Music box']

type Data = Record<string, unknown>
function preferences(result: Data) {
  if (result.ok === false || result.error) throw new Error()
  const data = result.values ?? result.preferences ?? result.settings ?? result
  if (!data || typeof data !== 'object') throw new Error()
  return data as Data
}

export default function Page({gateway, open: _open}: TabProps) {
  const client = (gateway as TabProps['gateway'] & { settings?: {
    read(tab: string): Promise<Data>
    save(tab: string, patch: Data): Promise<Data>
    action(tab: string, action: string, input?: Data): Promise<Data>
  } })?.settings
  const [prefs, setPrefs] = useState<Data>({})
  const [busy, setBusy] = useState(true)
  const [message, setMessage] = useState('')
  const [reload, setReload] = useState(0)
  const generation = useRef(0)

  useEffect(() => {
    const id = ++generation.current
    setBusy(true)
    setMessage('')
    setPrefs({})
    async function load() {
      try {
        if (!client) throw new Error()
        const data = preferences(await client.read(tab))
        if (id !== generation.current) return
        setPrefs(data)
        if (typeof data.desktop !== 'boolean' || typeof data.sound !== 'boolean') {
          setMessage('Some notification settings are unavailable.')
        }
      } catch {
        if (id === generation.current) setMessage('Notification settings are unavailable.')
      } finally {
        if (id === generation.current) setBusy(false)
      }
    }
    void load()
    return () => { generation.current++ }
  }, [client, reload])

  async function run(task: () => Promise<string>, failure: string) {
    if (busy || !client) return
    const id = generation.current
    setBusy(true)
    setMessage('')
    try {
      const status = await task()
      if (id === generation.current) setMessage(status)
    } catch {
      if (id === generation.current) setMessage(failure)
    } finally {
      if (id === generation.current) setBusy(false)
    }
  }

  function save(key: 'desktop' | 'sound', value: boolean) {
    if (!client) return
    const id = generation.current
    void run(async () => {
      const result = await client.save(tab, { [key]: value })
      if (result.ok === false || result.error) throw new Error()
      const data = preferences(await client.read(tab))
      if (id === generation.current && typeof data[key] === 'boolean') setPrefs(data)
      if (data[key] !== value) throw new Error()
      return ''
    }, 'Could not confirm the change. Reload to check the saved settings.')
  }

  function action(name: string, label: string, input?: Data) {
    if (!client) return
    const id = generation.current
    void run(async () => {
      const result = await client.action(tab, name, input)
      if (result.ok !== true || result.error || result.available === false) throw new Error()
      if (name === 'test' && result.sent === true) return 'Test sent. If nothing appears, check system notifications and Focus.'
      if (name === 'preview' && result.played === true) return ''
      if (name === 'test' || name === 'preview') throw new Error()
      const data = preferences(await client.read(tab))
      if (id === generation.current) setPrefs(data)
      if (name === 'setKind' && (data.kinds as Data | undefined)?.[String(input?.kind)] === input?.enabled) return ''
      if (name === 'setCompletionSound' && data.completionSound === input?.variantId) {
        const preview = await client.action(tab, 'preview', input)
        return preview.ok === true && preview.played === true ? '' : 'Preview is unavailable.'
      }
      throw new Error()
    }, `${label} is unavailable or could not be confirmed.`)
  }

  function toggle(label: string, description: string, value: unknown, change: (on: boolean) => void, disabled = false) {
    return <div className="ns-line" key={label}>
      <div><strong>{label}</strong><p>{description}</p></div>
      {typeof value === 'boolean' ? <input type="checkbox" role="switch" aria-label={label}
        checked={value} disabled={busy || !client || disabled} onChange={e => change(e.currentTarget.checked)} />
        : disabled || !client ? <span>{busy ? 'Loading…' : 'Unavailable'}</span>
        : <button type="button" disabled={busy} onClick={() => change(true)}>
          Enable
        </button>}
    </div>
  }
  function kindRow([kind, label, description]: typeof kinds[number]) {
    const value = (prefs.kinds as Data | undefined)?.[kind]
    return toggle(label, description, prefs.desktop === false ? false : value,
      enabled => action('setKind', label, {kind, enabled}), prefs.desktop !== true)
  }
  const variant = typeof prefs.completionSound === 'number' && sounds[prefs.completionSound] ? prefs.completionSound : ''
  return <>
    <section>
      <h2>Desktop alerts</h2>
      <div className="ns-card">
        {toggle('Enable notifications', 'Off silences every desktop notification below.', prefs.desktop,
          on => save('desktop', on), typeof prefs.desktop !== 'boolean')}
        {kinds.slice(0, 4).map(kindRow)}
      </div>
    </section>
    <section>
      <h2>Sounds</h2>
      <div className="ns-card">
        {toggle('Mute interface sounds', 'Silence automatic notification sounds.',
          typeof prefs.sound === 'boolean' ? !prefs.sound : undefined, muted => save('sound', !muted), typeof prefs.sound !== 'boolean')}
        <div className="ns-line">
          <div><strong>Completion sound</strong><p>Pick a sound to play when an agent turn finishes.</p></div>
          <select aria-label="Completion sound" disabled={busy || !client} value={variant}
            onChange={e => action('setCompletionSound', 'Sound selection', {variantId: Number(e.currentTarget.value)})}>
            <option disabled value="">Choose a sound</option>
            {sounds.map((name, id) => <option key={id} value={id}>{name}</option>)}
          </select>
          <button type="button" disabled={busy || !client} onClick={() => action('preview', 'Preview', variant === '' ? undefined : {variantId: variant})}>Preview</button>
        </div>
      </div>
    </section>
    <section>
      <details>
        <summary>Advanced</summary>
        <div className="ns-card">
          {kinds.slice(4).map(kindRow)}
          <div className="ns-line"><div><strong>This computer for phone notifications</strong>
            <p>Activity reporting for phone notifications is unavailable.</p></div></div>
          <div className="ns-line">
            <div><strong>Test desktop alerts</strong><p>Completion alerts are for turns that finish in the background.</p></div>
            <button type="button" disabled={busy || !client} onClick={() => action('test', 'Test notification')}>Send test notification</button>
          </div>
        </div>
      </details>
    </section>
    <div role="status">{busy ? 'Checking notification settings…' : message}</div>
    {message && client && !busy && <button type="button" onClick={() => setReload(n => n + 1)}>Reload settings</button>}
  </>
}
