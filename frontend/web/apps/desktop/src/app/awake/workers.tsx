import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { queryClient } from '@/lib/query-client'

import { ChatLink } from './chat-link'
import { api } from './preferences'
import { SpecialistModels } from './specialist-models'

const endpoint = '/v1/autonomy/subagents'
const queryKey = ['jaeger', 'awake', 'workers']
const phases: Record<string, string> = {
  'step.model_start': 'Consulting model', 'turn.recovery_wait': 'Waiting to retry',
  'turn.cancelled': 'Cancelled', 'turn.aborted': 'Stopped', 'turn.complete': 'Turn finished'
}

type Worker = {
  agent_id: string
  role: string
  title: string
  status: string
  started_at: number
  finished_at?: number
  control_revision: number
  control_state?: 'pending' | 'applied' | 'stop_requested'
  direct_session?: string
  origin_session?: string
  delivery_incomplete?: boolean
  selected_model?: string
  project?: string
  read_only?: boolean
  progress: { event: string; tool?: string; ok?: boolean }[]
}

function Assignment({ worker }: { worker: Worker }) {
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const running = worker.status === 'running'
  const pending = worker.control_state === 'pending'
  const stopping = worker.status === 'cancelled' && !worker.finished_at

  async function send(kind: 'steer' | 'abort') {
    if (busy || !running) return
    setBusy(true)
    setError('')
    try {
      const result = await api<{ok: boolean}>(endpoint + '/' + encodeURIComponent(worker.agent_id) + '/message', 'POST', {
        started_at: worker.started_at, control_revision: worker.control_revision,
        message: kind === 'steer' ? draft.trim() : '', kind
      })
      if (!result.ok) throw new Error('The worker declined the command.')
      setDraft('')
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Check the worker before trying again.')
    } finally {
      await queryClient.invalidateQueries({ queryKey: ['jaeger', 'awake'] })
      setBusy(false)
    }
  }

  return (
    <article aria-label={worker.role}>
      <div className="ja-awake-row">
        <strong>@{worker.role}</strong>
        <span>{stopping ? 'Stopping' : worker.status === 'completed' ? 'Finished' : worker.status}</span>
      </div>
      <div>{worker.title}</div>
      {worker.delivery_incomplete && <p role="alert">Result delivery was interrupted. Inspect the project before retrying.</p>}
      {worker.project && <p>{worker.project} · {worker.read_only ? 'Read only' : 'Edits permitted'}</p>}
      {worker.selected_model && <p>Selected model · {worker.selected_model}</p>}
      {worker.progress.length > 0 && <p>{worker.progress.map(step => step.tool ?
        step.tool + (step.ok ? '' : ' failed') : phases[step.event]).join(' → ')}</p>}
      <div className="ja-journal-actions">
        {worker.direct_session && <ChatLink session={worker.direct_session}>Direct chat</ChatLink>}
        {worker.origin_session && <ChatLink session={worker.origin_session}>Original chat</ChatLink>}
      </div>
      {pending && <p role="status">{running ? 'Waiting for the worker to pick up your message.' : 'No acknowledgement received.'}</p>}
      {worker.control_state === 'applied' && <p role="status">Worker picked up your message.</p>}
      {error && <p role="alert">{error}</p>}
      {running && <form onSubmit={event => {
        event.preventDefault()
        if (!pending && draft.trim()) void send('steer')
      }}>
        <input type="text" aria-label={'Message to ' + worker.role} placeholder="Clarify this assignment"
          maxLength={4000} value={draft} disabled={busy || pending} onChange={event => setDraft(event.target.value)} />
        <button className="ja-primary" type="submit" disabled={busy || pending || !draft.trim()}>Steer</button>
        <button type="button" disabled={busy} onClick={() => void send('abort')}>Stop</button>
      </form>}
    </article>
  )
}

export function Workers() {
  const { data, isError } = useQuery({
    queryKey,
    queryFn: async ({ signal }) => {
      const data = await api<{subagents: Worker[]}>(endpoint + '?view=workbench', 'GET', undefined, signal)
      if (!Array.isArray(data?.subagents)) throw new Error('Invalid worker activity')
      return data
    },
    refetchInterval: query => query.state.data?.subagents.some(worker => !worker.finished_at) ? 1500 : 5000,
    retry: false,
    gcTime: 0
  }, queryClient)
  return <section aria-label="Workers" className="ja-journal ja-workers">
    <h3>Workers</h3>
    <SpecialistModels />
    {isError ? <p role="alert">Worker activity unavailable. Check the Gateway connection.</p>
      : !data ? <p>Checking workers…</p>
      : !data.subagents.length ? <p>No recent assignments to workers.</p>
      : data.subagents.map(worker => <Assignment key={worker.agent_id + '/' + worker.started_at} worker={worker} />)}
  </section>
}
