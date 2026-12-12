import type { QueryClient } from '@tanstack/react-query'

import type { SessionHandle } from './jaeger-gateway-contract.generated'
import type { Fields, GatewayApi } from './workbench-backend'
import { defaultProfile } from './workbench-sessions'

export type RosterScope = Pick<SessionHandle, 'instance_id' | 'authority_epoch'> & { queries: QueryClient }
type Task = { subagent_id: string; goal: string; started_at: number; status: 'running' }

// The existing Awake cache counts delegated workers separately from foreground turns.
// Never create another timer or turn the roster's idle ticks into Gateway requests.
function active(queries: QueryClient) {
  const awake = queries.getQueryState<{ running_workers?: number }>(['jaeger', 'awake'])
  const count = awake?.data?.running_workers
  return awake?.status === 'success' && !awake.isInvalidated && Date.now() - awake.dataUpdatedAt < 30000 &&
    typeof count === 'number' && Number.isSafeInteger(count) && count > 0
}

export async function workerRoster(
  api: GatewayApi, handles: ReadonlyMap<string, SessionHandle>, profile: string, scope: RosterScope
) {
  const { queries } = scope
  if (!active(queries)) return { sessions: [] }
  // Coalesce concurrent profile reads with Activity, with no extra retained copy.
  const data = await queries.fetchQuery({
    queryKey: ['jaeger', 'awake', 'workers'],
    queryFn: ({ signal }) => api<{ ok: boolean; subagents: Fields[] }>('/v1/autonomy/subagents?view=workbench', 'GET', undefined, signal),
    retry: false, staleTime: 0, gcTime: 0
  })
  if (!data?.ok || !Array.isArray(data.subagents)) throw new Error('Invalid worker activity')
  if (!active(queries)) return { sessions: [] }
  const groups = new Map<string, Task[]>()
  for (const row of data.subagents) {
    const sid = row?.origin_session
    if (typeof sid !== 'string' || !sid || row.status !== 'running' || row.finished_at !== null) continue
    const owner = handles.get(sid)
    if (!owner || owner.session_id !== sid || owner.archived || (owner.agent_id ?? defaultProfile) !== profile ||
      owner.instance_id !== scope.instance_id || owner.authority_epoch !== scope.authority_epoch) continue
    // Project only the random run suffix. Roles, assignment titles and project names may contain private text.
    const id = typeof row.agent_id === 'string' && /^sub_.+_([a-f0-9]{8})$/.exec(row.agent_id)?.[1]
    const start = row.started_at
    if (!id || typeof start !== 'number' || !Number.isFinite(start) || start <= 0) continue
    const tasks = groups.get(sid) ?? []
    tasks.push({ subagent_id: id, goal: row.read_only === true ? 'Read-only worker' : 'Worker', started_at: start, status: 'running' })
    groups.set(sid, tasks)
  }
  return { sessions: Array.from(groups, ([session_id, tasks]) => ({ session_id, subagents: tasks.length, background: 0, tasks })) }
}
