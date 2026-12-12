import { useEffect, useRef, useState } from 'react'

import { downloadTextFile } from '@/lib/download-text'

import { ChatLink } from './chat-link'
import { api, endpoint } from './preferences'
import { Soul } from './soul'

const url = endpoint + '/journal'
const outcomes = {
  verified: 'Verified at the time', reported: 'Agent reported completion',
  failed: 'Failed attempt', incomplete: 'Incomplete work', stopped: 'Stopped'
}

type Link = {
  request_id: string
  session_id: string
  recorded_at: number
  updated_at: number
  assessment: string | null
  pinned?: boolean
}
type Entry = Link & {
  link: Link
  outcome: keyof typeof outcomes
  observation: string
  reflection: string
  proposal: string
}
type Page = { entries: Entry[]; has_more: boolean }
type Filter = { q: string; offset: number; since?: number; until?: number }

function localDay(day: string) {
  if (!day) return {}
  const start = new Date(day + 'T00:00:00')
  const end = new Date(start)
  end.setDate(start.getDate() + 1)
  return { since: +start / 1000, until: +end / 1000 }
}

/** Keep filters, pending imports and results in this open dialog only. */
export function Journal({ enabled, soulEnabled = false }: { enabled: boolean; soulEnabled?: boolean }) {
  const [revision, setRevision] = useState(0)
  const [undo, setUndo] = useState<{ link: Link; previous: string | null }>()
  const search = useRef<HTMLInputElement>(null)
  const [q, setQuery] = useState('')
  const [day, setDay] = useState('')
  const [filters, setFilters] = useState<Filter>({ q: '', offset: 0 })
  const [page, setPage] = useState<Page>()
  const [loadingError, setLoadingError] = useState(false)
  const [notice, setNotice] = useState('')
  const [saving, setSaving] = useState(false)
  const [removing, setRemoving] = useState('')
  const [backup, setBackup] = useState<Link>()

  useEffect(() => {
    let active = true
    let pending = false
    setPage(undefined)
    setLoadingError(false)
    setRemoving('')
    const refresh = async () => {
      if (pending) return
      pending = true
      try {
        const next = filters.q || filters.since !== undefined || filters.offset
          ? await api<Page>(url, 'POST', { action: 'search', ...filters })
          : await api<Page>(url)
        if (!Array.isArray(next?.entries) || next.entries.some(row => !row.link || !outcomes[row.outcome])) {
          throw new Error('Unsupported journal')
        }
        if (active) {
          setPage(next)
          setLoadingError(false)
        }
      } catch {
        if (active) {
          setPage(undefined)
          setLoadingError(true)
        }
      } finally {
        pending = false
      }
    }
    void refresh()
    const timer = window.setInterval(() => { if (!document.hidden) void refresh() }, 15000)
    window.addEventListener('focus', refresh)
    return () => {
      active = false
      window.clearInterval(timer)
      window.removeEventListener('focus', refresh)
    }
  }, [filters, enabled])

  async function change(action: 'assess' | 'remove' | 'restore' | 'pin' | 'unpin', link: Link,
    assessment?: string | null, reverting = false) {
    setUndo(undefined)
    setSaving(true)
    setNotice('')
    try {
      const result = await api<{ ok: boolean }>(url, 'POST', { action, link, assessment })
      if (!result?.ok) throw new Error('Update declined')
      if (action === 'assess' && !reverting) {
        setUndo({ link: { ...link, assessment: assessment ?? null }, previous: link.assessment })
      }
      setNotice({
        remove: 'Journal link removed. The source chat is unchanged.', restore: 'Journal link restored.',
        assess: reverting ? 'Previous assessment restored.' : 'Your assessment was saved.',
        pin: 'Evidence pinned. Corrections still apply.', unpin: 'Evidence unpinned.'
      }[action])
    } catch {
      setNotice('Change unconfirmed. Check that the source still exists, consent allows restoration and the link is current.')
    } finally {
      setBackup(undefined)
      setRevision(value => value + 1)
      setFilters(current => ({ ...current }))
      setSaving(false)
    }
  }

  async function chooseBackup(file?: File) {
    setBackup(undefined)
    setNotice('')
    if (!file) return
    try {
      if (file.size > 8192) throw new Error('Oversized link')
      const link: Link = JSON.parse(await file.text())
      if (typeof link?.request_id !== 'string' || typeof link.session_id !== 'string' ||
        !Number.isFinite(link.recorded_at) || !Number.isFinite(link.updated_at) ||
        ![null, 'confirmed', 'needs review', 'incorrect'].includes(link.assessment)) throw new Error('Invalid link')
      const { request_id, session_id, recorded_at, updated_at, assessment } = link
      setBackup({ request_id, session_id, recorded_at, updated_at, assessment, ...(link.pinned === true ? { pinned: true } : {}) })
    } catch {
      setNotice('Choose a journal link exported from this Gateway.')
    }
  }

  return (
    <section className="ja-journal" aria-label="Journal">
      <Soul enabled={soulEnabled} revision={revision} review={id => {
        search.current?.focus()
        setQuery(id)
        setDay('')
        setFilters({ q: id, offset: 0 })
      }} />
      <h3>Journal</h3>
      <p>{enabled ? 'Links are saved only for work that finishes while Awake.' : 'Linking is off. Earlier links stay available.'}
        {' '}Checks reflect the recorded run. Suggestions here do not change memory.</p>
      <form onSubmit={event => {
        event.preventDefault()
        setNotice('')
        setFilters({ q: q.trim(), offset: 0, ...localDay(day) })
      }}>
        <input ref={search} aria-label="Search journal" type="search" placeholder="Outcome, suggestion or run ID" maxLength={120}
          value={q} onChange={event => setQuery(event.target.value)} />
        <input aria-label="Journal date" type="date" value={day} onChange={event => setDay(event.target.value)} />
        <button type="submit" disabled={saving}>Search journal</button>
      </form>
      {loadingError && <p role="alert">Journal unavailable. Search again to retry.</p>}
      {notice && <p role="status">{notice}</p>}
      {undo && <button type="button" disabled={saving}
        onClick={() => void change('assess', undo.link, undo.previous, true)}>Undo assessment</button>}
      {page?.entries.length === 0 && <p>No linked runs found.</p>}
      {page?.entries.map(row => {
        const recorded = new Date(1000 * row.recorded_at)
        return (
          <article key={row.request_id}>
            <div className="ja-awake-row">
              <strong>{outcomes[row.outcome]}</strong>
              <time dateTime={recorded.toISOString()}>{recorded.toLocaleString()}</time>
            </div>
            <p>Observed · {row.observation}</p>
            {row.reflection && <p>Reflection · {row.reflection}</p>}
            {row.proposal && <p>Proposed lesson · {row.proposal}</p>}
            <ChatLink session={row.session_id}>Open source chat · {row.request_id}</ChatLink>
            <div className="ja-journal-actions">
              <label>Your assessment{' '}
                <select value={row.assessment ?? ''} disabled={saving}
                  onChange={event => void change('assess', row.link, event.target.value || null)}>
                  <option value="">Unrated</option>
                  <option value="confirmed">Confirmed</option>
                  <option value="needs review">Needs review</option>
                  <option value="incorrect">Incorrect</option>
                </select>
              </label>
              {(row.pinned || (soulEnabled && row.outcome === 'verified')) &&
                <button type="button" disabled={saving} onClick={() => void change(row.pinned ? 'unpin' : 'pin', row.link)}>
                  {row.pinned ? 'Unpin evidence' : 'Pin evidence'}
                </button>}
              <button type="button" onClick={() => downloadTextFile('journal-link.json', JSON.stringify(row.link), 'application/json')}>Export link</button>
              <button type="button" disabled={saving} onClick={() => setRemoving(row.request_id)}>Remove link</button>
            </div>
            {removing === row.request_id && <>
              <p>Remove the link and your assessment? The chat stays. Restore requires an exported link and unchanged source.</p>
              <button type="button" disabled={saving} onClick={() => void change('remove', row.link)}>Confirm removal</button>
              <button type="button" onClick={() => setRemoving('')}>Cancel</button>
            </>}
          </article>
        )
      })}
      {filters.offset > 0 && <button type="button" disabled={saving} onClick={() =>
        setFilters({ ...filters, offset: Math.max(0, filters.offset - 30) })}>Newer runs</button>}
      {page?.has_more && <button type="button" disabled={saving} onClick={() =>
        setFilters({ ...filters, offset: filters.offset + page.entries.length })}>Older runs</button>}
      {enabled && <details>
        <summary>Restore an exported link</summary>
        <p>Links contain local chat and run IDs, timestamps, pin and your assessment. They require the original chat.</p>
        <input type="file" accept=".json" aria-label="Restore journal link" disabled={saving} onChange={event => {
          void chooseBackup(event.target.files?.[0])
          event.target.value = ''
        }} />
        {backup && <button type="button" disabled={saving}
          onClick={() => void change('restore', backup)}>Restore run {backup.request_id}</button>}
      </details>}
    </section>
  )
}
