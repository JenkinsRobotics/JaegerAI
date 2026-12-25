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

type Extra = [string, string, string, string[]?]
const themeRows: Extra[] = [
  ['accent', 'Accent', 'Set the color for highlights and selected controls.'],
  ['sidebar_view', 'Sidebar view', 'Choose how many chats fit on screen.', ['Default', 'Compact', 'Extra compact']],
]
const toggle = ['On', 'Off']
const displayRows: Extra[] = [
  ['interface_mode', 'Interface mode', 'Choose how many controls to show.', ['Simple', 'Advanced']],
  ['redesigned_interface', 'Redesigned interface', 'Use the updated workspace design.', toggle],
]
const readingRows: Extra[] = [
  ['language', 'Language', 'Change the interface language without changing your chats.'],
  ['tips_and_tours', 'Tips & guided tours', 'Show occasional hints as you learn the app.', toggle],
  ['artwork', 'Background artwork', 'Show artwork behind the app.', toggle],
]
const advanced: Record<string, Extra[]> = {
  Text: [
    ['interface_scale', 'Interface scale', 'Resize menus and controls.'],
    ['chat_font', 'Chat font', 'Choose a typeface for conversations.'],
    ['text_direction', 'Text direction', 'Set paragraph direction for chat messages.', ['Auto', 'Left to right', 'Right to left']],
  ],
  Chat: [
    ['tool_calls', 'Tool calls', 'Choose how much tool input and output to show.', ['Simple', 'Technical']],
    ['hide_code_diffs', 'Hide code diffs', 'Summarize edits as added and removed lines.', toggle],
    ['collapse_thinking', 'Collapse thinking', 'Keep reasoning folded until opened.', toggle],
    ['link_previews', 'Link previews', 'Show rich previews for links.', toggle],
    ['reactions', 'Message reactions', 'Allow emoji reactions on messages.', toggle],
    ['bubble_transparency', 'Bubble transparency', 'Adjust chat bubble backgrounds.'],
  ],
  Layout: [
    ['spacing', 'Spacing', 'Adjust row spacing in lists and the sidebar.'],
    ['reading_width', 'Reading width', 'Limit chat and composer width on wide screens.'],
    ['thread_timeline', 'Thread timeline', 'Show conversation navigation along the right edge.', toggle],
    ['model_pricing', 'Model pricing', 'Show prices in the model picker.', toggle],
    ['welcome_screen', 'Welcome screen', 'Show a greeting in empty chats.', toggle],
  ],
  'This device': [
    ['theme_gallery', 'Theme gallery', 'Browse additional themes.'],
    ['terminal_font', 'Terminal font', 'Choose a typeface for the terminal.'],
    ['window', 'Window', 'Configure window behavior.'],
    ['backdrop', 'Backdrop', 'Adjust the window background.'],
    ['file_browser', 'File browser', 'Configure how files are displayed.'],
    ['composer_popout', 'Composer pop-out', 'Open the composer in a separate window.'],
    ['resume_last_session', 'Resume last session', 'Return to the previous chat on launch.', toggle],
    ['pet', 'Desktop pet', 'Customize your desktop companion.'],
  ],
}

export default function Page({ gateway, open: _open }: TabProps) {
  const client = gateway?.settings
  const [values, setValues] = useState<Partial<Preferences>>({})
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [query, setQuery] = useState('')
  const [expanded, setExpanded] = useState(false)
  const [machineName, setMachineName] = useState('Local machine')

  useEffect(() => {
    let active = true
    async function loadMachine() {
      try {
        const info = await gateway?.health?.()
        const name = typeof info?.machineName === 'string' ? info.machineName.trim() : ''
        if (active && name) setMachineName(name)
      } catch {
        // Keep 'Local machine' fallback when offline or unavailable.
      }
    }
    void loadMachine()
    return () => { active = false }
  }, [gateway])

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

  async function request(id: string, title: string, choice?: string) {
    setBusy(true)
    setError('')
    try {
      if (!client) throw new Error()
      const result = await client.action('appearance', id, choice ? { value: choice } : undefined)
      if (result.ok !== true || result.available === false || result.error) throw new Error()
      setRetry(count => count + 1)
    } catch {
      setError(`${title} is unavailable.`)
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
  function extra([id, title, description, choices]: Extra) {
    return row(title, description, choices ? (
      <select aria-label={title} disabled={busy || !client} value=""
        onChange={event => void request(id, title, event.target.value)}>
        <option disabled value="">Choose…</option>
        {choices.map(choice => <option key={choice}>{choice}</option>)}
      </select>
    ) : <button type="button" disabled={busy || !client} aria-label={`Open ${title}`}
      onClick={() => void request(id, title)}>Open</button>, choices?.join(' '))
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
    ...themeRows.map(extra),
  ])
  const reading = group('Reading & display', [
    ...displayRows.map(extra),
    row('Text size', 'Adjust the font size in pixels.',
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
    ...readingRows.map(extra),
  ])
  const more = Object.entries(advanced).map(([title, rows]) =>
    group(title === 'This device' ? machineName : title, rows.map(extra)),
  )
  return <>
    <input type="search" aria-label="Search appearance" placeholder="Search appearance" value={query}
      onChange={event => setQuery(event.target.value)} />
    {busy && <p role="status">Updating appearance settings…</p>}
    {error && <p role="alert">{error} <button type="button" disabled={busy} onClick={() => setRetry(count => count + 1)}>Reload</button></p>}
    {theme}{reading}
    {filter ? more : <details open={expanded} onToggle={event => setExpanded(event.currentTarget.open)}>
      <summary>Advanced</summary>{more}
    </details>}
    {!theme && !reading && !more.some(Boolean) && <p>No matching appearance settings.</p>}
  </>
}
