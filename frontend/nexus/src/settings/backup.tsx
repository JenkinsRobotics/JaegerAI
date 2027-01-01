import { useRef, useState } from 'react'
import type { TabProps } from './shared'
import { validBackup } from '../gateway/settings.ts'

type Preferences = Record<string, Record<string, unknown>>
function isBackup(value: unknown): value is {preferences: Preferences} {
  return validBackup(value)
}

export default function Page({ gateway, open }: TabProps) {
  const client = gateway?.settings
  const picker = useRef<HTMLInputElement>(null)
  const [pending, setPending] = useState<Preferences | null>(null)
  const [busy, setBusy] = useState<'export' | 'read' | 'import' | null>(null)
  const [notice, setNotice] = useState('')
  const unavailable = !client?.action

  async function readFile(file: File) {
    setBusy('read')
    setNotice('')
    try {
      if (file.size > 65536) throw new Error()
      const data: unknown = JSON.parse(await file.text())
      if (!isBackup(data)) throw new Error()
      setPending(data.preferences)
    } catch {
      setNotice('Choose a Jaeger preferences JSON backup under 64 KB with only supported settings.')
    } finally {
      setBusy(null)
    }
  }

  async function transfer(preferences?: Preferences) {
    if (!client?.action || busy) return
    setBusy(preferences ? 'import' : 'export')
    setNotice('')
    try {
      if (preferences) {
        const result = await client.action('backup', 'import', { preferences })
        if (!result || result.error || result.ok === false || result.success === false) throw new Error()
      }
      const snapshot = await client.action('backup', 'export')
      if (!isBackup(snapshot)) throw new Error()
      const saved = snapshot.preferences
      if (preferences) {
        const matches = Object.entries(preferences).every(([tab, fields]) =>
          Object.entries(fields).every(([key, value]) => saved[tab]?.[key] === value))
        if (!matches) throw new Error()
        setPending(null)
        window.dispatchEvent(new Event('nexus-settings-updated'))
        setNotice('Preferences restored and verified.')
      } else {
        const blob = new Blob([JSON.stringify({ preferences: saved }, null, 2)], { type: 'application/json' })
        const url = URL.createObjectURL(blob)
        try {
          const link = document.createElement('a')
          link.href = url
          link.download = 'jaeger-preferences.json'
          link.click()
          setNotice('Download requested. Check your downloads for jaeger-preferences.json.')
        } finally {
          window.setTimeout(() => URL.revokeObjectURL(url), 30000)
        }
      }
    } catch {
      setNotice(preferences ? 'Could not verify the restore. Check your settings before retrying.' : 'Backup unavailable. Could not export preferences.')
    } finally {
      setBusy(null)
    }
  }

  return <>
    <section>
    <h2>Preferences</h2>
    <div className="ns-card">
      <div className="ns-line">
        <div><strong>Back up preferences</strong><p>Download appearance, session and notification settings as JSON. Chats and credentials are excluded.</p></div>
        <button type="button" disabled={unavailable || !!busy || !!pending} onClick={() => transfer()}>{busy === 'export' ? 'Exporting…' : 'Export JSON'}</button>
      </div>
      <div className="ns-line">
        <div><strong>Restore preferences</strong><p>Choose a Jaeger backup to review before importing.</p></div>
        <input hidden ref={picker} type="file" accept=".json,application/json" onChange={event => {
          const file = event.currentTarget.files?.[0]
          event.currentTarget.value = ''
          if (file) void readFile(file)
        }} />
        <button type="button" disabled={unavailable || !!busy || !!pending} onClick={() => picker.current?.click()}>{busy === 'read' ? 'Reading…' : 'Import JSON'}</button>
      </div>
      {pending && <div className="ns-line">
        <div><strong>Replace current preferences?</strong><p>This will overwrite the included settings for: {Object.keys(pending).join(', ')}.</p></div>
        <button type="button" disabled={!!busy} onClick={() => { setPending(null); setNotice('') }}>Cancel</button>
        <button type="button" disabled={unavailable || !!busy} onClick={() => transfer(pending)}>{busy === 'import' ? 'Restoring…' : 'Confirm import'}</button>
      </div>}
    </div>
    <p role="status">{unavailable ? 'Backup and restore are unavailable without a settings connection.' : notice}</p>
  </section>
    <button className="ns-row" onClick={() => open('sqlite-backups')}>Manage database snapshots</button>
  </>
}
