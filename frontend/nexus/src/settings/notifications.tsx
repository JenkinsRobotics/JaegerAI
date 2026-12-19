import { useCallback, useEffect, useRef, useState } from 'react'
import type { TabProps } from './shared'
import type {
  InboundWakeRecord,
  WebPushDelivery,
  WebPushStatusSnapshot,
  WebPushSubscription,
} from '../gateway/types'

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
    <WebPushAndWakesSection gateway={gateway} />
    <div role="status">{busy ? 'Checking notification settings…' : message}</div>
    {message && client && !busy && <button type="button" onClick={() => setReload(n => n + 1)}>Reload settings</button>}
  </>
}


function base64UrlToUint8Array(base64Url: string): Uint8Array<ArrayBuffer> {
  const padded = base64Url.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - (base64Url.length % 4)) % 4)
  const raw = atob(padded)
  const buf = new ArrayBuffer(raw.length)
  const out = new Uint8Array(buf)
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i)
  return out
}

function arrayBufferToBase64Url(buf: ArrayBuffer | null): string {
  if (!buf) return ''
  const bytes = new Uint8Array(buf)
  let bin = ''
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i])
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

function formatTs(ts: number): string {
  if (!ts) return '—'
  try {
    return new Date(ts * 1000).toLocaleString()
  } catch {
    return String(ts)
  }
}

function WebPushAndWakesSection({ gateway }: { gateway: TabProps['gateway'] }) {
  const hasPushApi = Boolean(gateway.getWebPushStatus && gateway.listWebPushSubscriptions)
  const hasWakesApi = Boolean(gateway.listInboundWakes && gateway.createInboundWake)

  const [status, setStatus] = useState<WebPushStatusSnapshot | null>(null)
  const [subscriptions, setSubscriptions] = useState<WebPushSubscription[]>([])
  const [deliveries, setDeliveries] = useState<WebPushDelivery[]>([])
  const [wakes, setWakes] = useState<InboundWakeRecord[]>([])
  const [loading, setLoading] = useState(false)
  const [pushMsg, setPushMsg] = useState('')
  const [wakeMsg, setWakeMsg] = useState('')

  // Browser PushManager subscription state
  const [deviceLabel, setDeviceLabel] = useState('This browser')

  // Test push form
  const [testTitle, setTestTitle] = useState('Jaeger test push')
  const [testBody, setTestBody] = useState('Web Push pipeline check')
  const [testCategory, setTestCategory] = useState('system')
  const [testDryRun, setTestDryRun] = useState(true)

  // Inbound wake form & filter
  const [wakeSource, setWakeSource] = useState('manual')
  const [wakeTitle, setWakeTitle] = useState('')
  const [wakeBody, setWakeBody] = useState('')
  const [wakePriority, setWakePriority] = useState<'low' | 'normal' | 'high' | 'urgent'>('normal')
  const [wakeTriggerRun, setWakeTriggerRun] = useState(false)
  const [wakeNotifyPush, setWakeNotifyPush] = useState(true)
  const [wakeDryRun, setWakeDryRun] = useState(true)
  const [wakeFilterSource, setWakeFilterSource] = useState('')
  const [wakeFilterStatus, setWakeFilterStatus] = useState('')

  const refresh = useCallback(async () => {
    if (!hasPushApi && !hasWakesApi) return
    setLoading(true)
    try {
      const [st, subs, dels, wks] = await Promise.all([
        gateway.getWebPushStatus ? gateway.getWebPushStatus() : Promise.resolve(null),
        gateway.listWebPushSubscriptions ? gateway.listWebPushSubscriptions() : Promise.resolve([]),
        gateway.listWebPushDeliveries ? gateway.listWebPushDeliveries({ limit: 20 }) : Promise.resolve([]),
        gateway.listInboundWakes
          ? gateway.listInboundWakes({
              source: wakeFilterSource.trim() || undefined,
              status: wakeFilterStatus.trim() || undefined,
              limit: 25,
            })
          : Promise.resolve([]),
      ])
      if (st) setStatus(st)
      setSubscriptions(subs)
      setDeliveries(dels)
      setWakes(wks)
    } catch (err) {
      setPushMsg(err instanceof Error ? err.message : 'Could not load Web Push & wakes status.')
    } finally {
      setLoading(false)
    }
  }, [gateway, hasPushApi, hasWakesApi, wakeFilterSource, wakeFilterStatus])

  useEffect(() => {
    void refresh()
  }, [refresh])

  if (!hasPushApi && !hasWakesApi) return null

  const browserPushSupported =
    typeof window !== 'undefined' &&
    'serviceWorker' in navigator &&
    'PushManager' in window &&
    'Notification' in window

  async function subscribeThisBrowser() {
    if (!gateway.upsertWebPushSubscription || !gateway.getWebPushVapidKey) return
    if (!browserPushSupported) {
      setPushMsg('This browser does not support Web Push / Service Workers.')
      return
    }
    setPushMsg('Requesting notification permission…')
    try {
      const perm = await Notification.requestPermission()
      if (perm !== 'granted') {
        setPushMsg('Browser notification permission was not granted (' + perm + ').')
        return
      }
      const vapid = await gateway.getWebPushVapidKey()
      if (!vapid.public_key) {
        setPushMsg('Gateway returned an empty VAPID public key.')
        return
      }
      const reg = await navigator.serviceWorker.register('/jaeger-push-sw.js')
      const existing = await reg.pushManager.getSubscription()
      const sub =
        existing ||
        (await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: base64UrlToUint8Array(vapid.public_key),
        }))
      const p256dh = arrayBufferToBase64Url(sub.getKey('p256dh'))
      const auth = arrayBufferToBase64Url(sub.getKey('auth'))
      const saved = await gateway.upsertWebPushSubscription({
        endpoint: sub.endpoint,
        keys: { p256dh, auth },
        device_label: deviceLabel.trim() || 'This browser',
        user_agent: navigator.userAgent,
        categories: status?.supported_categories?.length ? status.supported_categories : undefined,
        enabled: true,
      })
      setPushMsg('Subscribed ' + (saved.device_label || saved.subscription_id) + '.')
      await refresh()
    } catch (err) {
      setPushMsg(err instanceof Error ? err.message : 'Could not subscribe this browser.')
    }
  }

  async function rotateVapid() {
    if (!gateway.rotateWebPushVapidKeys) return
    setPushMsg('Rotating VAPID keypair…')
    try {
      const next = await gateway.rotateWebPushVapidKeys()
      setPushMsg('Rotated VAPID keypair (public key starts with ' + next.public_key.slice(0, 12) + '…).')
      await refresh()
    } catch (err) {
      setPushMsg(err instanceof Error ? err.message : 'Could not rotate VAPID keys.')
    }
  }

  async function toggleSubscription(sub: WebPushSubscription) {
    if (!gateway.updateWebPushSubscription) return
    try {
      await gateway.updateWebPushSubscription(sub.subscription_id, { enabled: !sub.enabled })
      setPushMsg((sub.device_label || sub.subscription_id) + (sub.enabled ? ' paused.' : ' enabled.'))
      await refresh()
    } catch (err) {
      setPushMsg(err instanceof Error ? err.message : 'Could not update subscription.')
    }
  }

  async function removeSubscription(sub: WebPushSubscription) {
    if (!gateway.deleteWebPushSubscription) return
    try {
      await gateway.deleteWebPushSubscription(sub.subscription_id)
      setPushMsg('Removed subscription ' + (sub.device_label || sub.subscription_id) + '.')
      await refresh()
    } catch (err) {
      setPushMsg(err instanceof Error ? err.message : 'Could not delete subscription.')
    }
  }

  async function sendTestPush() {
    if (!gateway.sendWebPushNotification) return
    setPushMsg('Sending Web Push…')
    try {
      const res = await gateway.sendWebPushNotification({
        title: testTitle.trim() || 'Jaeger test push',
        body: testBody.trim(),
        category: testCategory,
        dry_run: testDryRun,
      })
      setPushMsg(
        (res.dry_run ? 'Dry-run: ' : '') +
          'targeted ' + res.targeted + ', sent ' + res.sent + ', failed ' + res.failed + ', expired ' + res.expired + '.',
      )
      await refresh()
    } catch (err) {
      setPushMsg(err instanceof Error ? err.message : 'Could not send test push.')
    }
  }

  async function submitWake() {
    if (!gateway.createInboundWake) return
    const title = wakeTitle.trim()
    if (!title) {
      setWakeMsg('Enter a wake title first.')
      return
    }
    setWakeMsg('Submitting inbound wake…')
    try {
      const res = await gateway.createInboundWake({
        source: wakeSource.trim() || 'manual',
        title,
        body: wakeBody.trim(),
        priority: wakePriority,
        trigger_run: wakeTriggerRun,
        notify_push: wakeNotifyPush,
        dry_run: wakeDryRun,
      })
      setWakeTitle('')
      setWakeBody('')
      setWakeMsg(
        'Recorded wake ' + res.wake.wake_id + ' (' + res.wake.status + ')' +
          (res.wake.run_id ? ', run ' + res.wake.run_id : '') +
          (res.push ? ', push sent ' + res.push.sent : '') + '.',
      )
      await refresh()
    } catch (err) {
      setWakeMsg(err instanceof Error ? err.message : 'Could not submit inbound wake.')
    }
  }

  async function removeWake(wakeId: string) {
    if (!gateway.deleteInboundWake) return
    try {
      await gateway.deleteInboundWake(wakeId)
      setWakeMsg('Deleted wake ' + wakeId + '.')
      await refresh()
    } catch (err) {
      setWakeMsg(err instanceof Error ? err.message : 'Could not delete wake.')
    }
  }

  const categories = status?.supported_categories?.length
    ? status.supported_categories
    : ['approvals', 'routines', 'system', 'turns', 'wakes']

  return <>
    {hasPushApi && (
      <section>
        <h2>Web Push &amp; phone notifications</h2>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>VAPID public key</strong>
              <p>
                {status?.vapid_public_key
                  ? status.vapid_public_key.slice(0, 24) + '… (' + status.enabled_count + '/' + status.subscription_count + ' active)'
                  : loading ? 'Loading…' : 'Unavailable'}
              </p>
            </div>
            <div style={{ display: 'flex', gap: 8 }}>
              <button type="button" disabled={loading} onClick={() => void refresh()}>Refresh</button>
              <button
                type="button"
                disabled={loading || !gateway.rotateWebPushVapidKeys}
                onClick={() => void rotateVapid()}
              >
                Rotate keys
              </button>
            </div>
          </div>

          <div className="ns-line">
            <div>
              <strong>Subscribe this browser</strong>
              <p>
                {browserPushSupported
                  ? 'Register this browser via /jaeger-push-sw.js for background Web Push alerts.'
                  : 'Web Push / Service Worker API is unavailable in this browser context.'}
              </p>
            </div>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <input
                type="text"
                aria-label="Device label"
                value={deviceLabel}
                onChange={e => setDeviceLabel(e.currentTarget.value)}
                placeholder="Device label"
                style={{ width: 150 }}
              />
              <button
                type="button"
                disabled={loading || !browserPushSupported || !gateway.upsertWebPushSubscription}
                onClick={() => void subscribeThisBrowser()}
              >
                Subscribe
              </button>
            </div>
          </div>

          {subscriptions.length > 0 ? (
            subscriptions.map(sub => (
              <div className="ns-line" key={sub.subscription_id}>
                <div>
                  <strong>{sub.device_label || sub.subscription_id}</strong>
                  <p>
                    {sub.endpoint_origin} · {sub.categories.join(', ') || 'all'}
                    {sub.failure_count > 0 ? ' · failures: ' + sub.failure_count : ''}
                    {sub.last_error ? ' (' + sub.last_error + ')' : ''}
                  </p>
                </div>
                <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                  <input
                    type="checkbox"
                    role="switch"
                    aria-label={'Enable ' + (sub.device_label || sub.subscription_id)}
                    checked={sub.enabled}
                    onChange={() => void toggleSubscription(sub)}
                  />
                  <button type="button" onClick={() => void removeSubscription(sub)}>Remove</button>
                </div>
              </div>
            ))
          ) : (
            <div className="ns-line">
              <div><strong>Subscribed devices</strong><p>No Web Push subscriptions registered yet.</p></div>
            </div>
          )}

          <div className="ns-line" style={{ flexWrap: 'wrap', gap: 8 }}>
            <div style={{ flex: '1 1 200px' }}>
              <strong>Send test push</strong>
              <p>Test encrypted VAPID delivery (use dry-run to verify routing without contacting push servers).</p>
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
              <input
                type="text"
                aria-label="Test push title"
                value={testTitle}
                onChange={e => setTestTitle(e.currentTarget.value)}
                placeholder="Title"
                style={{ width: 150 }}
              />
              <input
                type="text"
                aria-label="Test push body"
                value={testBody}
                onChange={e => setTestBody(e.currentTarget.value)}
                placeholder="Body"
                style={{ width: 180 }}
              />
              <select
                aria-label="Test push category"
                value={testCategory}
                onChange={e => setTestCategory(e.currentTarget.value)}
              >
                {categories.map(c => <option key={c} value={c}>{c}</option>)}
              </select>
              <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <input
                  type="checkbox"
                  checked={testDryRun}
                  onChange={e => setTestDryRun(e.currentTarget.checked)}
                />
                Dry-run
              </label>
              <button type="button" disabled={loading} onClick={() => void sendTestPush()}>Send</button>
            </div>
          </div>

          {deliveries.length > 0 && (
            <details style={{ padding: '8px 12px' }}>
              <summary>Recent push deliveries ({deliveries.length})</summary>
              <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 6 }}>
                {deliveries.slice(0, 10).map(d => (
                  <div key={d.delivery_id} style={{ fontSize: '0.85em', opacity: 0.9 }}>
                    <strong>[{d.status}{d.http_status ? ' ' + d.http_status : ''}]</strong> {d.category}: {d.title}
                    {d.error ? ' — ' + d.error : ''} · {formatTs(d.created_at)}
                  </div>
                ))}
              </div>
            </details>
          )}
          {pushMsg && <div role="status" style={{ padding: '6px 12px', fontSize: '0.9em' }}>{pushMsg}</div>}
        </div>
      </section>
    )}

    {hasWakesApi && (
      <section>
        <h2>Inbound wakes</h2>
        <div className="ns-card">
          <div className="ns-line" style={{ flexWrap: 'wrap', gap: 8 }}>
            <div style={{ flex: '1 1 200px' }}>
              <strong>Send inbound wake</strong>
              <p>Record an external wake event on /v1/wakes/inbound, optionally triggering a run or Web Push.</p>
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
              <input
                type="text"
                aria-label="Wake source"
                value={wakeSource}
                onChange={e => setWakeSource(e.currentTarget.value)}
                placeholder="Source"
                style={{ width: 100 }}
              />
              <input
                type="text"
                aria-label="Wake title"
                value={wakeTitle}
                onChange={e => setWakeTitle(e.currentTarget.value)}
                placeholder="Title"
                style={{ width: 160 }}
              />
              <input
                type="text"
                aria-label="Wake body"
                value={wakeBody}
                onChange={e => setWakeBody(e.currentTarget.value)}
                placeholder="Details (optional)"
                style={{ width: 180 }}
              />
              <select
                aria-label="Wake priority"
                value={wakePriority}
                onChange={e => setWakePriority(e.currentTarget.value as 'low' | 'normal' | 'high' | 'urgent')}
              >
                <option value="low">low</option>
                <option value="normal">normal</option>
                <option value="high">high</option>
                <option value="urgent">urgent</option>
              </select>
              <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <input
                  type="checkbox"
                  checked={wakeTriggerRun}
                  onChange={e => setWakeTriggerRun(e.currentTarget.checked)}
                />
                Trigger run
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <input
                  type="checkbox"
                  checked={wakeNotifyPush}
                  onChange={e => setWakeNotifyPush(e.currentTarget.checked)}
                />
                Push
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <input
                  type="checkbox"
                  checked={wakeDryRun}
                  onChange={e => setWakeDryRun(e.currentTarget.checked)}
                />
                Dry-run
              </label>
              <button type="button" disabled={loading} onClick={() => void submitWake()}>Send wake</button>
            </div>
          </div>

          <div className="ns-line" style={{ flexWrap: 'wrap', gap: 8 }}>
            <div><strong>Recent wakes ({wakes.length})</strong><p>Filter by source or status.</p></div>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <input
                type="text"
                aria-label="Filter wakes by source"
                value={wakeFilterSource}
                onChange={e => setWakeFilterSource(e.currentTarget.value)}
                placeholder="Filter source"
                style={{ width: 120 }}
              />
              <select
                aria-label="Filter wakes by status"
                value={wakeFilterStatus}
                onChange={e => setWakeFilterStatus(e.currentTarget.value)}
              >
                <option value="">All statuses</option>
                <option value="received">received</option>
                <option value="dispatched">dispatched</option>
                <option value="error">error</option>
              </select>
              <button type="button" disabled={loading} onClick={() => void refresh()}>Apply</button>
            </div>
          </div>

          {wakes.length > 0 ? (
            wakes.map(w => (
              <div className="ns-line" key={w.wake_id}>
                <div>
                  <strong>[{w.priority}] {w.title}</strong>
                  <p>
                    {w.source} · {w.status}
                    {w.run_id ? ' · run ' + w.run_id : ''}
                    {w.push_sent_count > 0 ? ' · push ' + w.push_sent_count : ''}
                    {' · ' + formatTs(w.created_at)}
                    {w.body ? ' — ' + w.body : ''}
                  </p>
                </div>
                <button type="button" onClick={() => void removeWake(w.wake_id)}>Delete</button>
              </div>
            ))
          ) : (
            <div className="ns-line">
              <div><strong>No wakes</strong><p>No inbound wakes recorded for the current filter.</p></div>
            </div>
          )}
          {wakeMsg && <div role="status" style={{ padding: '6px 12px', fontSize: '0.9em' }}>{wakeMsg}</div>}
        </div>
      </section>
    )}
  </>
}
