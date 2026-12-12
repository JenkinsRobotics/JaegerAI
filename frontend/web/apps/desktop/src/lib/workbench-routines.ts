import { type Fields, type GatewayApi, stringField, unsupported, WorkbenchRequestError } from './workbench-backend'
import type { WorkbenchChat } from './workbench-chat'
import { defaultProfile, sessionRow } from './workbench-sessions'

const jobsPath = '/v1/sessions/sess_jaeger_chat/jobs'
const endpoint = jobsPath + '?view=routines'

type Routine = {
  job_id: string
  session_id: string
  name: string
  prompt: string
  status: string
  due_at: number
  timezone: string
  workspace: string
  cron_expr?: string | null
  interval_s?: number | null
  execution_session?: string | null
  wall_time?: string
  run_id?: string | null
  claimed_at?: number | null
  completed_at?: number | null
}

type Routines = { jobs: Routine[]; timezone: string; workspace: string }

function row(job: Routine) {
  const once = job.wall_time || new Date(job.due_at * 1000).toISOString()
  const kind = job.cron_expr ? 'cron' : job.interval_s ? 'interval' : 'once'
  const expr = job.cron_expr || (job.interval_s ? `every ${job.interval_s / 60}m` : once)
  const states: Record<string, string> = { pending: 'scheduled', claimed: 'running', done: 'completed', failed: 'completed', cancelled: 'completed' }
  return {
    ...job, id: job.job_id, profile: defaultProfile, deliver: 'local', name: job.name || job.prompt.slice(0, 80),
    local_routine: { status: job.status, workspace: job.workspace, timezone: job.timezone },
    last_run_at: job.claimed_at ? new Date(job.claimed_at * 1000).toISOString() : null,
    last_status: job.status === 'failed' ? 'error' : job.status === 'done' ? 'success' : null,
    latest_execution: job.run_id ? { id: job.run_id, status: job.status } : null,
    next_run_at: job.status === 'pending' ? once : null, enabled: job.status === 'pending' || job.status === 'claimed',
    state: states[job.status] || job.status, schedule_display: `${expr} · ${job.timezone}`,
    schedule: { expr, kind, run_at: kind === 'once' ? once : undefined, minutes: job.interval_s ? job.interval_s / 60 : undefined }
  }
}

function fields(input: Fields) {
  const { deliver, model, provider, schedule, name, prompt, message, ...extra } = input
  if ((deliver && deliver !== 'local') || model || provider || Object.values(extra).some(value => value != null)) {
    throw new WorkbenchRequestError('Use local delivery, the default model and the Gateway schedule settings.', 409)
  }
  const payload: Fields = { deliver, schedule, name, prompt: prompt ?? message }
  return Object.fromEntries(Object.entries(payload).filter(([, value]) => value !== undefined))
}

function requireOwner(profile?: string) {
  if (profile && profile !== defaultProfile) {
    throw new WorkbenchRequestError('Only the default agent can own scheduled routines on this Gateway.', 409)
  }
}

async function create(api: GatewayApi, input: Fields) {
  const { due_at, next_run_at, run_at, ...values } = input
  const due = due_at ?? next_run_at ?? run_at
  if (due !== undefined) {
    if (values.schedule != null) throw new WorkbenchRequestError('Choose only one schedule.', 400)
    const time = typeof due === 'number' ? new Date(due * 1000) : null
    values.schedule = time && Number.isFinite(time.valueOf()) ? time.toISOString() : stringField(due)
  }
  const response = await api<{ job: Routine }>(endpoint, 'POST', fields(values))
  return row(response.job)
}

async function change(api: GatewayApi, id: string, action: string, input: Fields = {}) {
  if (!/^job_[A-Za-z0-9_-]+$/.test(id)) throw new WorkbenchRequestError('Choose an existing scheduled job.', 400)
  const response = await api<{ job?: Routine; ok: boolean; deleted?: boolean; job_id?: string }>(
    `${jobsPath}/${encodeURIComponent(id)}/manage`, 'POST', { action, ...fields(input) }
  )
  if (action === 'delete' && response.deleted && response.job_id === id) return response
  if (response.job?.job_id !== id) throw new WorkbenchRequestError('The Gateway did not confirm the routine change.', 502)
  return row(response.job)
}

export async function routineRpc(api: GatewayApi, params: Fields) {
  const { action, profile, job_id, ...payload } = params
  const owner = stringField(profile) || defaultProfile
  if (action === 'list') {
    if (owner !== defaultProfile && owner !== 'all') return { jobs: [], scoped: owner, local_creation: false }
    return { jobs: (await api<Routines>(endpoint)).jobs.map(row), scoped: defaultProfile, local_creation: true }
  }
  requireOwner(owner)
  if (action === 'create' || action === 'add') return create(api, payload)
  if (typeof action === 'string' && ['pause', 'resume', 'delete', 'cancel', 'remove', 'edit'].includes(action)) {
    const id = stringField(job_id ?? payload.name) || ''
    return change(api, id, action === 'remove' ? 'delete' : action, action === 'edit' ? (payload.updates as Fields) : {})
  }
  return unsupported('This routine action')
}

export async function routineRequest(
  api: GatewayApi, chat: WorkbenchChat, path: string, query: URLSearchParams, method: string, body: Fields
) {
  const owner = query.get('profile') || stringField(body.profile) || defaultProfile
  if (method === 'GET' && path === '/api/cron/context') {
    const { workspace, timezone } = await api<Routines>(endpoint)
    if (!workspace || !timezone) throw new WorkbenchRequestError('Update the Gateway to configure routines.', 409)
    return { workspace, timezone }
  }
  if (method === 'GET' && path === '/api/cron/delivery-targets') {
    return { targets: [{ id: 'local', name: 'Local', home_env_var: null, home_target_set: true }] }
  }
  if (method === 'GET' && path === '/api/cron/blueprints') return { blueprints: [] }
  if (method === 'GET' && path === '/api/cron/jobs') {
    if (owner !== defaultProfile && owner !== 'all') return []
    return (await api<Routines>(endpoint)).jobs.map(row)
  }
  requireOwner(owner)
  if (path === '/api/cron/jobs' && method === 'POST') {
    const { profile, ...input } = body
    requireOwner(stringField(profile))
    return create(api, input)
  }
  const match = path.match(/^\/api\/cron\/jobs\/([\w-]+)(?:\/([\w-]+))?$/)
  if (!match) return unsupported('This routine action')
  const [, id, action] = match
  if (method === 'GET' && (!action || action === 'runs')) {
    const job = (await api<Routines>(endpoint)).jobs.find(item => item.job_id === id)
    if (!job) throw new WorkbenchRequestError('The scheduled occurrence changed. Refresh the list.', 404)
    if (!action) return row(job)
    if (!job.execution_session) return { runs: [] }
    const snapshot = await chat.snapshot(job.execution_session)
    return { runs: [{ ...sessionRow(snapshot.handle, snapshot), source: 'cron', scheduler_owned: job.status === 'claimed' }] }
  }
  if (method === 'PUT' && !action && body.updates) return change(api, id, 'edit', body.updates as Fields)
  if (method === 'DELETE' && !action) return change(api, id, 'delete')
  if (method === 'POST' && ['pause', 'resume', 'cancel-schedule'].includes(action)) {
    return change(api, id, action === 'cancel-schedule' ? 'cancel' : action)
  }
  throw new WorkbenchRequestError('Only future scheduled runs can be changed here. No run was started or stopped.', 409)
}
