import { useEffect, useState, type ReactNode } from 'react'
import type { TabProps } from './shared'

const modes = ['system', 'light', 'dark'] as const
const sizes = Array.from({ length: 9 }, (_, i) => 12 + i)
type Preferences = { theme: typeof modes[number]; font_size: number; reduced_motion: boolean }

function preferences(result: Record<string, unknown>): Partial<Preferences> {
  if (result.ok === false || result.error || result.available === false) throw new Error()
  const { theme, font_size, reduced_motion } = result
  return {
    theme: modes.find(mode => mode === theme),
    font_size: sizes.find(size => size === font_size),
    reduced_motion: typeof reduced_motion === 'boolean' ? reduced_motion : undefined,
  }
}

export default function Page({ gateway, open: _open }: TabProps) {
  const client = gateway?.settings
  const [values, setValues] = useState<Partial<Preferences>>({})
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [query, setQuery] = useState('')
  useEffect(() => {
    let active = true
    setBusy(true)
    setError('')
    setValues({})
    async function load() {
      try {
        if (!client) throw new Error()
        const current = preferences(await client.read('appearance'))
        if (active) {
          setValues(current)
          if (Object.values(current).some(value => value === undefined)) setError('Some appearance settings are unavailable.')
        }
      } catch {
        if (active) setError('Appearance settings are unavailable.')
      } finally {
        if (active) setBusy(false)
      }
    }
    void load()
    return () => { active = false }
  }, [client, retry])

  async function save<K extends keyof Preferences>(key: K, value: Preferences[K]) {
    if (busy || !client || values[key] === value) return
    setBusy(true)
    setError('')
    try {
      const response = await client.save('appearance', { [key]: value })
      if (response.ok === false || response.error || response.available === false) throw new Error()
      const confirmed = preferences(await client.read('appearance'))
      if (confirmed[key] !== value) throw new Error()
      setValues(confirmed)
      window.dispatchEvent(new Event('nexus-settings-updated'))
    } catch {
      setError('Could not confirm the change. Reload to check the saved settings.')
    } finally {
      setBusy(false)
    }
  }

  const filter = query.trim().toLowerCase()
  function row(title: string, description: string, control: ReactNode, keywords = '') {
    if (!`${title} ${description} ${keywords}`.toLowerCase().includes(filter)) return null
    return <div className="ns-line" key={title}>
      <div><strong>{title}</strong><p>{description}</p></div>{control}
    </div>
  }
  function group(title: string, rows: ReactNode[]) {
    return rows.some(Boolean) ? <section key={title}><h2>{title}</h2><div className="ns-card">{rows}</div></section> : null
  }
  const theme = group('Theme', [
    row('Color mode', 'Use light or dark colors, or follow your system setting.',
      <div role="radiogroup" aria-label="Color mode">
        {modes.map(mode => <label key={mode}>
          <input type="radio" name="appearance-theme" disabled={busy || !client}
            checked={values.theme === mode} onChange={() => void save('theme', mode)} />
          {mode[0].toUpperCase() + mode.slice(1)}
        </label>)}
      </div>, 'theme'),
  ])
  const reading = group('Reading & display', [
    row('Text size', 'Adjust the text size in Settings, in pixels.',
      <select aria-label="Text size" value={values.font_size ?? ''} disabled={busy || !client}
        onChange={event => {
          const size = Number(event.target.value)
          if (sizes.includes(size)) void save('font_size', size)
        }}>
        <option disabled value="">Choose…</option>
        {sizes.map(size => <option key={size} value={size}>{size} px</option>)}
      </select>),
    row('Reduced motion', 'Limit animations and transitions.',
      values.reduced_motion === undefined ? <select aria-label="Reduced motion" disabled={busy || !client} value=""
        onChange={event => void save('reduced_motion', event.target.value === 'on')}>
        <option disabled value="">Choose…</option><option value="on">On</option><option value="off">Off</option>
      </select> : <input type="checkbox" aria-label="Reduced motion" disabled={busy || !client}
        checked={values.reduced_motion} onChange={event => void save('reduced_motion', event.target.checked)} />),
  ])
  return <>
    <input type="search" aria-label="Search appearance" placeholder="Search appearance" value={query}
      onChange={event => setQuery(event.target.value)} />
    {busy && <p role="status">Updating appearance settings…</p>}
    {error && <p role="alert">{error} <button type="button" disabled={busy} onClick={() => setRetry(count => count + 1)}>Reload</button></p>}
    {theme}{reading}
    {!theme && !reading && <p>No matching appearance settings.</p>}
  </>
}
