import { useQuery } from '@tanstack/react-query'

import { gatewayApi } from '@/lib/workbench-backend'

import { ChatLink } from './chat-link'
import { Workers } from './workers'

const api = gatewayApi((input, init) => window.fetch(input, init))
type Activity = {
  engine_running?: boolean
  recent_checks?: { started: number; activity: string; decision: string }[]
  state: string
  running: number
  queued: number
  approvals: number
  pause_reason: string | null
  assignments: { session_id: string; state: string; served_model?: string }[]
}

export function focus(activity: Activity) {
  if (activity.pause_reason === 'emergency_stop') return 'Emergency stop is active. Personal activity is paused.'
  if (activity.approvals) return 'A request needs your decision. Open the conversation to review it.'
  if (activity.running) return 'Your assignments take priority. Personal activity can wait.'
  if (activity.queued) return 'Your queued work is next.'
  if (activity.state === 'awake') {
    if (activity.pause_reason === 'manual') return 'Personal activity paused in Settings.'
    if (activity.pause_reason === 'disabled') return 'Hourly checks are off.'
    if (activity.pause_reason === 'resources') return 'Waiting for spare capacity.'
    if (activity.engine_running === false) return 'The clock is running. The background worker is off.'
  }
  return activity.state === 'awake' ? 'Available. No background work proposed.' : 'Asleep. Your work can still run.'
}

const decisions: Record<string, string> = {
  admitted: 'Check started. No result recorded.',
  review_available: 'An active goal is available to review.',
  nothing_to_review: 'No eligible goal to review.',
  permission_required: 'Goal work needs autonomy permission.',
  local_pattern: 'Found a pattern in the local graph.',
  no_pattern: 'No pattern found in the local graph.',
  no_action: 'No initiative started.',
  dispatched: 'An initiative ran. Check its outcome separately.',
  preempted: 'Paused before starting.',
  error: 'Check failed.'
}

export function ActivityDashboard() {
  const { data, isError } = useQuery({
    queryKey: ['jaeger', 'awake', 'dashboard'],
    queryFn: () => api<Activity>('/v1/desktop/menu'),
    retry: false,
    refetchInterval: 5000
  })

  if (isError) return <p role="alert">Activity unavailable. Check the Gateway connection.</p>
  if (!data) return <p>Checking activity…</p>
  return (
    <section aria-label="Activity dashboard">
      <h3>Current focus</h3>
      <p>{focus(data)}</p>
      {data.assignments.slice(0, 5).map(row => (
        <ChatLink className="ja-awake-row" session={row.session_id} key={row.session_id}>
          <span>Chat #{row.session_id.slice(-8)}</span>
          <span>{row.state}{row.served_model ? ' · ' + row.served_model : ''}</span>
        </ChatLink>
      ))}
      <Workers />
      {Boolean(data.recent_checks?.length) && <>
        <h3>Personal checks · past hour</h3>
        {data.recent_checks?.map(check => (
          <p key={check.started}><time>{new Date(check.started * 1000).toLocaleTimeString()}</time>
            {' · '}{check.activity}{' · '}{decisions[check.decision] ?? 'Status unavailable.'}</p>
        ))}
      </>}
    </section>
  )
}
