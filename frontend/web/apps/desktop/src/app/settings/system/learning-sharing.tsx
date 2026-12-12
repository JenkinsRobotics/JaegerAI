import { useEffect, useState } from 'react'

import { Button } from '@/components/ui/button'
import { localRead } from '@/lib/workbench-diagnostics'

type Entry = { entry_id: string; content: string; generalized: boolean; share_across_projects: boolean }
type Page = { entries: Entry[]; has_more: boolean }

/** Private text lives in the open review only, outside the shared query cache. */
export function LearningSharing() {
  const [review, setReview] = useState(false)
  return (
    <div className="grid gap-3">
      <Button className="justify-self-start" size="xs" variant="outline" onClick={() => setReview(!review)}>
        {review ? 'Close review' : 'Review learning entries'}
      </Button>
      {review && <Review />}
    </div>
  )
}

function Review() {
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<Page>()
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    let closed = false
    setPage(undefined)
    setError('')
    localRead<Page>('/v1/memory/learning?review=1&offset=' + offset)
      .then(result => {
        if (!Array.isArray(result?.entries) || typeof result.has_more !== 'boolean') throw new Error()
        if (!closed) setPage(result)
      })
      .catch(() => {
        if (!closed) setError('Review unavailable. Update the local Gateway and reopen this review.')
      })
    return () => { closed = true }
  }, [offset])

  async function toggle(row: Entry) {
    const enabled = !row.share_across_projects
    setSaving(true)
    setError('')
    try {
      const result = await localRead<Entry>('/v1/memory/learning/' + encodeURIComponent(row.entry_id), 'PATCH', {
        share_across_projects: enabled
      })
      if (result?.entry_id !== row.entry_id || result.share_across_projects !== enabled) throw new Error()
      setPage(current => current && ({
        ...current,
        entries: current.entries.map(item => item === row ? { ...item, share_across_projects: enabled } : item)
      }))
    } catch {
      setError('Could not confirm this change. Reopen the review to check its status.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="grid gap-3">
      <p>Shared entries can appear in future owner chats across projects and reach the selected model provider.
        Stopping sharing prevents future automatic recall. It cannot retract earlier messages or saved skills.</p>
      {error && <p role="alert">{error}</p>}
      {!page && !error && <p>Loading entries…</p>}
      {page && <>
        {!page.entries.length && <p>No learning entries on this page.</p>}
        <ul className="grid max-h-80 gap-3 overflow-y-auto">
          {page.entries.map(row => (
            <li key={row.entry_id} className="grid gap-2 border-t py-2">
              <p className="text-xs text-(--ui-text-secondary)">
                {row.generalized ? 'General lesson' : 'Saved entry'} · {row.share_across_projects ? 'Shared' : 'Private'}
              </p>
              <p className="whitespace-pre-wrap break-words">{row.content}</p>
              <Button className="justify-self-start" size="xs" variant="outline" disabled={saving || !!error}
                onClick={() => void toggle(row)}>
                {row.share_across_projects ? 'Stop sharing' : 'Share across projects'}
              </Button>
            </li>
          ))}
        </ul>
        {(offset > 0 || page.has_more) && <div className="flex gap-2">
          <Button size="xs" disabled={saving || !offset} onClick={() => setOffset(offset - 20)}>Previous</Button>
          <Button size="xs" disabled={saving || !page.has_more} onClick={() => setOffset(offset + 20)}>Next</Button>
        </div>}
      </>}
    </div>
  )
}
