import { useQuery } from '@tanstack/react-query'
import { useContext, useState } from 'react'

import { Button } from '@/components/ui/button'
import { queryClient } from '@/lib/query-client'
import { localRead, recentActivity } from '@/lib/workbench-diagnostics'

import { LearningSharing } from './learning-sharing'
import { SystemStatusItemsContext } from './status-items-context'

type Diagnostics = { ok: boolean; pid: number; uptime_s: number; sessions_count: number; pending_approvals: number; model?: string }
type Memory = { facts: number | null; learning: number | null }

function Row({ label, value }: { label: string; value?: string | number | null }) {
  return <div className="flex justify-between gap-3 py-1">
    <dt className="text-(--ui-text-secondary)">{label}</dt>
    <dd className="break-all text-right tabular-nums">{value ?? 'Unavailable'}</dd>
  </div>
}

export function LocalMemory() {
  const memory = useQuery({
    queryKey: ['jaeger', 'memory-summary'],
    queryFn: () => localRead<Memory>('/v1/memory/summary'),
    retry: false
  }, queryClient)
  return <section className="grid gap-2">
    <div className="flex items-center justify-between gap-3">
      <h3 className="font-semibold">Gateway memory</h3>
      <Button size="xs" variant="outline" disabled={memory.isFetching} onClick={() => void memory.refetch()}>Refresh memory</Button>
    </div>
    {memory.isError ? <p>Memory unavailable. Check the local Gateway and retry.</p> :
      memory.isPending ? <p>Checking memory…</p> : <dl>
        <Row label="Saved facts" value={memory.data?.facts} />
        <Row label="Learning entries" value={memory.data?.learning} />
      </dl>}
    <p className="text-(--ui-text-secondary)">Counts cover all agents. A store marked unavailable is disconnected or missing from this Gateway.</p>
    {memory.data && !memory.isError && memory.data.learning !== null && <LearningSharing />}
  </section>
}

export function LocalDiagnostics() {
  const statusItems = useContext(SystemStatusItemsContext)
  const diagnostics = useQuery({
    queryKey: ['jaeger', 'diagnostics'],
    queryFn: async () => {
      const result = await localRead<Diagnostics>('/v1/diagnostics')
      if (!result?.ok) throw new Error('Gateway unavailable')
      return result
    },
    retry: false
  }, queryClient)
  const d = diagnostics.data
  return <div className="grid gap-5 text-sm">
    <section>
      <div className="flex items-center justify-between gap-3">
        <h3 className="font-semibold">Gateway diagnostics</h3>
        <Button size="xs" variant="outline" disabled={diagnostics.isFetching} onClick={() => void diagnostics.refetch()}>Run diagnostics</Button>
      </div>
      {diagnostics.isError ? <p>Diagnostics unavailable. Check the local Gateway and retry.</p> : !d ? <p>Checking Gateway…</p> :
        <dl>
          <Row label="Process ID" value={d.pid} />
          <Row label="Uptime" value={Number.isFinite(d.uptime_s) ? Math.floor(d.uptime_s) + ' s' : null} />
          <Row label="Sessions" value={d.sessions_count === 500 ? '500+' : d.sessions_count} />
          <Row label="Pending approvals" value={d.pending_approvals} />
          <Row label="Gateway model (unverified)" value={d.model || null} />
        </dl>}
    </section>
    {statusItems}
    <LocalMemory />
    <section>
      <h3 className="font-semibold">Skill curator</h3>
      <p className="text-(--ui-text-secondary)">Automatic skill curation is unavailable on this Gateway. It has no curator service to enable or pause.</p>
    </section>
  </div>
}

export function LocalLogs() {
  const [search, setSearch] = useState('')
  const logs = useQuery({
    queryKey: ['jaeger', 'recent-events'],
    queryFn: () => recentActivity(localRead, new URLSearchParams()),
    retry: false
  }, queryClient)
  const lines = logs.data?.lines.filter(line => line.toLowerCase().includes(search.toLowerCase()))
  return <section className="grid gap-3 text-sm">
    <p>Last 120 Gateway events since startup. File logs and private event details are unavailable here.</p>
    <div className="flex flex-wrap items-center justify-between gap-3">
      <input type="search" className="min-w-0 rounded border px-2 py-1" placeholder="Search events" aria-label="Search events"
        value={search} onChange={e => setSearch(e.target.value)} />
      <Button size="xs" variant="outline" disabled={logs.isFetching} onClick={() => void logs.refetch()}>Refresh events</Button>
    </div>
    {logs.isError ? <p>Events unavailable. Check the local Gateway and retry.</p> :
      logs.isPending ? <p>Loading events…</p> : lines?.length ?
        <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-all text-xs">{lines.join('\n')}</pre> :
        <p>{logs.data?.lines.length ? 'No events match your search.' : 'No Gateway events recorded since startup.'}</p>}
  </section>
}
