import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { hermesApi } from '@/api/client'
import { Button } from '@/components/ui/button'
import { ConfirmDialog } from '@/components/ui/confirm-dialog'
import { type CronJob, deleteCronJob } from '@/hermes'
import { useI18n } from '@/i18n'

import type { RoutineSource } from './routine-source'
import { openRoutineSheet, refOf } from './routines-store'
import type { RoutineActions } from './use-routine-actions'

export function LocalRoutineContext() {
  const { data, isError } = useQuery({
    queryKey: ['jaeger-local-routine-context'],
    queryFn: () => hermesApi<{ workspace: string; timezone: string }>({
      connectionId: 'local', path: '/api/cron/context'
    })
  })

  return (
    <p className="routines-field-note" role="status">
      {data ? `Default agent · Local delivery · ${data.timezone} · ${data.workspace}`
        : isError ? 'The Gateway did not provide its workspace and time zone.' : 'Reading the Gateway clock…'}
    </p>
  )
}

export function LocalRoutineActions({ actions, job, source }: {
  actions: RoutineActions; job: CronJob; source: RoutineSource
}) {
  const [confirming, setConfirming] = useState(false)
  const { t } = useI18n()
  const status = job.local_routine?.status
  const pending = status === 'pending' || status === 'paused'
  const busy = actions.isBusy(job)
  const label = pending ? 'Cancel schedule' : t.common.delete
  const confirm = async () => {
    await source.mutate(() => pending
      ? hermesApi<{ ok: boolean }>({
          connectionId: 'local', method: 'POST', path: `/api/cron/jobs/${encodeURIComponent(job.id)}/cancel-schedule`
        })
      : deleteCronJob(job.id, source.scopeFor(job)))
  }
  if (status === 'claimed') return <span role="status">Running</span>

  return (
    <>
      {pending && (
        <>
          <Button disabled={busy} onClick={() => void actions.pauseResume(job)} variant="secondary">
            {status === 'paused' ? t.cron.resume : t.cron.pause}
          </Button>
          <Button disabled={busy} onClick={() => openRoutineSheet({ mode: 'edit', ref: refOf(job) })}>
            {t.cron.edit}
          </Button>
        </>
      )}
      <Button disabled={busy} onClick={() => setConfirming(true)} variant="secondary">{label}</Button>
      <ConfirmDialog
        busyLabel={pending ? 'Cancelling…' : t.cron.deleting}
        confirmLabel={label}
        description={pending
          ? 'Future runs will stop. The routine and its completed runs stay in your history.'
          : 'Remove this routine from the list. Its completed runs stay in your history.'}
        destructive
        onClose={() => setConfirming(false)}
        onConfirm={confirm}
        open={confirming}
        title={label}
      />
    </>
  )
}
