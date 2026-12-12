import { useEffect, useRef, useState } from 'react'

import { Codicon } from '@/components/ui/codicon'
import { queryClient } from '@/lib/query-client'
import { usesLocalWorkbench } from '@/lib/workbench-backend'

import { ActivityDashboard } from './activity'
import { Journal } from './journal'
import { AwakePreferences, useAwake, useAwakeChange } from './preferences'
import { Sands } from './sands'
import './awake.css'

const eventName = 'jaeger:awake'
const activityEvent = 'jaeger:activity'

export function openAwake() {
  window.dispatchEvent(new Event(eventName))
}

function Background() {
  const { data, isError } = useAwake()
  if (!data || isError || data.first_wake === null || !data.settings.workspace) return null
  const size = (data.settings.workspace_size ?? 100) / 100
  const opacity = (data.settings.workspace_opacity ?? 20) / 100

  return (
    <div aria-hidden className="ja-workspace-sands" style={{ opacity, width: `${34 * size}%`, maxWidth: 300 * size }}>
      <Sands busy={data.running > 0} lifetime={data.lifetime_s} lowPower={data.settings.low_power}
        motion={data.settings.motion && data.state === 'awake' && data.pause_reason !== 'emergency_stop'} />
    </div>
  )
}

export function WorkspaceSands({ connectionId }: { connectionId?: string | null }) {
  return usesLocalWorkbench(connectionId) ? <Background /> : null
}

export function AwakeRail() {
  const { data, isError } = useAwake()
  const state = isError ? undefined : data
  const title = !state ? 'Awake controls' : state.state === 'asleep' ? 'Wake Up' : state.running ? 'Working' : 'Awake'
  return (
    <div className="ja-awake-rail">
      <button className="portal-nav-row" onClick={openAwake} aria-label={title} type="button">
        <span aria-hidden className="portal-nav-row-icon"><Codicon name="pulse" /></span>
        <span className="portal-nav-row-label">{title}</span>
      </button>
    </div>
  )
}

function Controls({ activity, setActivity }: { activity: boolean; setActivity: (value: boolean) => void }) {
  const { data, isError, refetch } = useAwake()
  const change = useAwakeChange()
  if (isError) return <p role="alert">Gateway unavailable. <button onClick={() => void refetch()} type="button">Retry</button></p>
  if (!data) return <p>Checking Gateway…</p>
  if (data.first_wake == null) return <p>Finish setup to wake Jaeger and start his lifetime.</p>
  const active = data.state === 'awake'
  const seconds = Math.floor(data.lifetime_s)
  const elapsed = seconds < 60 ? 'First minute' : seconds < 3600 ? Math.floor(seconds / 60) + ' min' :
    Math.floor(seconds / 3600) + ' h ' + Math.floor((seconds % 3600) / 60) + ' min'
  const reason = { work: 'Working on your tasks', approval: 'Waiting for approval', emergency_stop: 'Emergency stop',
    manual: 'Personal activity paused', disabled: 'Personal checks disabled', resources: 'Waiting for spare capacity' }
  return (
    <>
      <div className="ja-sands ja-awake-hero">
        <div>
          <strong>{active ? 'Awake' : 'Asleep'}</strong>
          <p>{elapsed + ' since first wake'}</p>
          <p>{data.pause_reason ? reason[data.pause_reason as keyof typeof reason] : data.model || 'No model selected'}</p>
        </div>
      </div>
      <div className="ja-awake-row">
        <span>{data.running} running · {data.queued} queued · {data.approvals} awaiting approval</span>
        <button className="ja-primary" disabled={change.isPending} onClick={() => change.send(data.revision, active ? 'sleep' : 'wake')} type="button">
          {active ? 'Sleep' : 'Wake Up'}
        </button>
      </div>
      <p>Sleep pauses the companion. Your tasks continue and the lifetime clock keeps counting.</p>
      {change.error && <p role="alert">{change.error.message}</p>}
      <div className="ja-awake-tabs">
        <button aria-pressed={!activity} onClick={() => setActivity(false)} type="button">Settings</button>
        <button aria-pressed={activity} onClick={() => setActivity(true)} type="button">Activity</button>
      </div>
      {activity ? <ActivityDashboard /> : <AwakePreferences change={change} data={data} />}
      <Journal enabled={data.settings.journal_work} soulEnabled={data.settings.soul_learning} />
    </>
  )
}

export function AwakeDialog() {
  const dialog = useRef<HTMLDialogElement>(null)
  const [open, setOpen] = useState(false)
  const [activity, setActivity] = useState(false)
  useEffect(() => {
    function show(event: Event) {
      event.preventDefault()
      if (document.querySelector('[data-workbench-setup]')) return
      void queryClient.invalidateQueries({ queryKey: ['jaeger', 'awake'] })
      setActivity(event.type === activityEvent)
      setOpen(true)
      if (!dialog.current?.open) dialog.current?.showModal()
    }
    window.addEventListener(eventName, show)
    window.addEventListener(activityEvent, show)
    return () => {
      window.removeEventListener(eventName, show)
      window.removeEventListener(activityEvent, show)
    }
  }, [])
  return (
    <dialog aria-labelledby="ja-awake-title" className="ja-awake" ref={dialog}
      onClose={event => {
        // A queued close can arrive after the menu has already reopened this dialog.
        if (!event.currentTarget.open) setOpen(false)
      }}>
      <div className="ja-awake-row">
        <h2 id="ja-awake-title">Sands of Time</h2>
        <button aria-label="Close Awake" onClick={() => dialog.current?.close()} type="button">✕</button>
      </div>
      {open && <Controls activity={activity} setActivity={setActivity} />}
    </dialog>
  )
}
