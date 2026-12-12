import type { ProfileScope } from '@/api/client'
import { gatewayApi, type GatewayApi, usesLocalWorkbench, WorkbenchRequestError } from './workbench-backend'
import { defaultProfile } from './workbench-sessions'

type ToolCounts = { days: number; profile: string; tools: { tool: string; count: number }[] }
type EventSummary = { available: boolean; events?: { event: string; seq: number; timestamp: number }[] }

export const localRead = gatewayApi((input, init) => window.fetch(input, init))

/** Undefined selects the remote analytics adapter. A failed local read must stay failed. */
export function localToolCounts(days: number, scope: ProfileScope): Promise<Record<string, number>> | undefined {
  const connection = typeof scope === 'object' ? scope?.connectionId : undefined
  if (!usesLocalWorkbench(connection)) return
  const profile = (typeof scope === 'string' ? scope : scope?.profile)?.trim() || defaultProfile
  const params = new URLSearchParams({ days: String(days), profile })
  return localRead<ToolCounts>('/v1/tools/usage?' + params).then(result => {
    if (result?.days !== days || result.profile !== profile || !Array.isArray(result.tools) ||
        !result.tools.every(row => typeof row?.tool === 'string' && Number.isSafeInteger(row.count) && row.count >= 0)) {
      throw new Error('Tool usage unavailable')
    }
    return Object.fromEntries(result.tools.map(row => [row.tool, row.count]))
  })
}

export async function recentActivity(api: GatewayApi, query: URLSearchParams) {
  const file = query.get('file')
  if (file && !['gateway', 'gui', 'agent', 'mcp'].includes(file) || query.has('level') || query.has('component')) {
    throw new WorkbenchRequestError('File logs and severity filters are unavailable. Open System for Gateway events.', 501)
  }
  const result = await api<EventSummary>('/v1/events/recent?summary=1&limit=120')
  if (!result?.available || !Array.isArray(result.events)) {
    throw new WorkbenchRequestError('Recent Gateway events are unavailable.', 503)
  }
  const limit = Math.max(1, Math.min(120, Number(query.get('lines')) || 120))
  const search = query.get('search')?.toLowerCase()
  const lines = result.events.map(({ event, timestamp, seq }) =>
    new Date(timestamp * 1000).toISOString() + '  #' + seq + '  ' + event
  ).filter(line => (!search || line.toLowerCase().includes(search)) && (file !== 'mcp' || /mcp/i.test(line)))
  return { file: 'Gateway events', lines: lines.slice(-limit) }
}
