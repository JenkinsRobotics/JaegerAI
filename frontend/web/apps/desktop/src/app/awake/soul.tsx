import { useEffect, useState } from 'react'

import { StartingStyle } from './identity-start'
import { api, endpoint } from './preferences'

const patterns = {
  checks_results: 'Checks results before reporting completion',
  recovers_after_failure: 'Rechecks work after a failed check'
}
const states = { tentative: 'Tentative', learned: 'Learned', disputed: 'Disputed' }
type Source = { request_id: string; recorded_at: number; reviewed_at?: number; assessment: string | null; pinned: boolean }
type Trait = {
  key: keyof typeof patterns
  state: keyof typeof states
  confirmed_chats: number
  observations: number
  challenges: number
  latest_evidence: number
  sources: Source[]
}
type Projection = { enabled: boolean; window_days: number; traits: Trait[] }

function Evidence({ revision, review }: { revision: number; review: (id: string) => void }) {
  const [projection, setProjection] = useState<Projection>()
  const [error, setError] = useState(false)

  useEffect(() => {
    let active = true
    let pending = false
    setProjection(undefined)
    setError(false)
    async function refresh() {
      if (pending || document.hidden) return
      pending = true
      try {
        const result = await api<Projection>(endpoint + '/soul')
        if (!result?.enabled || !Array.isArray(result.traits) || result.traits.some(item =>
          !Object.hasOwn(patterns, item.key) || !Object.hasOwn(states, item.state) || !Array.isArray(item.sources))) {
          throw new Error('Review unavailable')
        }
        if (active) {
          setError(false)
          setProjection(result)
        }
      } catch {
        if (active) {
          setError(true)
          setProjection(undefined)
        }
      } finally {
        pending = false
      }
    }
    void refresh()
    const timer = window.setInterval(refresh, 15000)
    window.addEventListener('focus', refresh)
    return () => {
      active = false
      window.clearInterval(timer)
      window.removeEventListener('focus', refresh)
    }
  }, [revision])

  if (error) return <p role="alert">Evidence unavailable. Check your Soul setting and reopen this section.</p>
  if (!projection) return <p>Checking linked runs…</p>
  return <>
    <p>One verified run suggests a pattern. Confirm it in two different chats to mark it learned.
      A disputed result takes precedence. Evidence ages out after {projection.window_days} days unless pinned.</p>
    {projection.traits.length === 0 && <p>No supported patterns yet. Link runs with recorded checks in the journal.</p>}
    {projection.traits.map(trait => (
      <article key={trait.key}>
        <div className="ja-awake-row">
          <strong>{patterns[trait.key]}</strong>
          <span>{states[trait.state]}</span>
        </div>
        <p>{trait.state === 'learned' ? 'You confirmed checks in at least two separate chats.'
          : trait.state === 'disputed' ? 'You marked at least one result incorrect or in need of review.'
            : 'This pattern still needs confirmation in two separate chats.'}</p>
        <p>Verified runs {trait.observations} · Confirmed chats {trait.confirmed_chats} · Challenged runs {trait.challenges}</p>
        <p>Latest evidence or review · {new Date(trait.latest_evidence * 1000).toLocaleString()}</p>
        <div className="ja-journal-actions">
          {trait.sources.map(source => (
            <button key={source.request_id} type="button" onClick={() => review(source.request_id)}>
              Review run {source.request_id} · {new Date(source.recorded_at * 1000).toLocaleDateString()}
              {source.reviewed_at ? ' · Reviewed ' + new Date(source.reviewed_at * 1000).toLocaleDateString() : ''}
              {' · '}{source.assessment || 'Unrated'}{source.pinned ? ' · Pinned' : ''}
            </button>
          ))}
        </div>
      </article>
    ))}
  </>
}

export function Soul({ enabled, revision, review }: {
  enabled: boolean; revision: number; review: (id: string) => void
}) {
  const [open, setOpen] = useState(false)
  return <details className="ja-identity" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>Soul</summary>
    {open && <>
      <StartingStyle />
      <p>These observations describe the base companion. They never change the starting style, prompts or permissions.</p>
      {enabled ? <Evidence revision={revision} review={review} /> :
        <p>Patterns are off. Choose Custom in Awake preferences to review evidence from your journal.</p>}
    </>}
  </details>
}
