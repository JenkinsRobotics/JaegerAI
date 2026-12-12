import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { queryClient } from '@/lib/query-client'
import { gatewayApi } from '@/lib/workbench-backend'

import { BackgroundControls, type BackgroundSettings, backgroundSummary, type ReviewTiming } from './background'
import { IdentityStart } from './identity-start'
import { type DisplayChoices, SceneControls, type SceneSettings } from './scene-settings'
import './awake.css'

const labels = {
  motion: 'Animate falling grains',
  low_power: 'Limit animation to 4 frames per second',
  journal_work: 'Link finished runs to the journal',
  soul_learning: 'Show patterns from journal evidence in Soul',
  chat_recall: 'Recall saved facts and shared lessons in chat',
  turn_reflection: 'Reflect after owner chat turns'
}
type Settings = SceneSettings & BackgroundSettings & Record<keyof typeof labels, boolean>
type AwakeState = {
  state: 'awake' | 'asleep'
  observed: 'awake' | 'asleep' | 'paused'
  pause_reason: string | null
  revision: number
  first_wake: number | null
  lifetime_s: number
  running: number
  queued: number
  approvals: number
  model: string | null
  settings: Settings
  display_choices?: DisplayChoices
  engine_running?: boolean
  review_timing?: ReviewTiming | null
  custom: boolean
  saved_custom?: Settings | null
  recommendation?: Settings
}
export const endpoint = '/v1/awake'
export const api = gatewayApi((input, init) => window.fetch(input, init))
export function useAwake() {
  return useQuery({
    queryKey: ['jaeger', 'awake'],
    queryFn: () => api<AwakeState>(endpoint),
    retry: false,
    refetchInterval: 15000,
    staleTime: 3000,
    refetchOnWindowFocus: 'always'
  }, queryClient)
}

type Action = 'wake' | 'sleep' | 'configure' | 'defaults' | 'custom' | 'reset_custom'

export function useAwakeChange() {
  const change = useMutation({
    mutationFn: (body: object) => api(endpoint, 'POST', body),
    onSettled: async () => {
      await queryClient.invalidateQueries({ queryKey: ['jaeger', 'awake'] })
    }
  }, queryClient)
  function send(revision: number, action: Action, settings?: Partial<Settings>) {
    change.mutate({ action, settings, operation_id: crypto.randomUUID(), revision })
  }
  return { isPending: change.isPending, error: change.error, send }
}

function summary(value: Settings) {
  return [
    'Menu ' + (value.menu ? 'on' : 'off'),
    'desktop ' + (value.desktop ? 'on' : 'off'),
    'workspace ' + (value.workspace ? 'on' : 'off'),
    'motion ' + (!value.motion ? 'off' : value.low_power ? 'limited' : 'on'),
    'journal ' + (value.journal_work ? 'on' : 'off'),
    'Soul patterns ' + (value.soul_learning ? 'on' : 'off'),
    'recall ' + (value.chat_recall ? 'on' : 'off'),
    'reflection ' + (value.turn_reflection ? 'on' : 'off')
  ].join(' · ') + backgroundSummary(value)
}

export function AwakePreferences({ data, change }: { data: AwakeState; change: ReturnType<typeof useAwakeChange> }) {
  const [confirm, setConfirm] = useState<{ action: 'custom' | 'reset_custom'; revision: number }>()
  const { revision, settings, custom, saved_custom: saved, display_choices: choices } = data
  const differs = data.recommendation && Object.entries(data.recommendation)
    .filter(([name, value]) => settings[name as keyof Settings] !== value)
    .map(([name]) => name.replaceAll('_', ' '))

  return (
    <>
      <fieldset disabled={change.isPending}>
        <legend>Awake preferences</legend>
        <p>Opening chat leaves Awake unchanged. Choose Wake Up to start the lifetime clock and selected scenes.
          Settings and first wake time stay on this device. Scenes use no model. Journaling saves links only when enabled.</p>
        <div className="ja-awake-tabs">
          <button aria-pressed={!custom} onClick={() => {
            setConfirm(undefined)
            if (custom || differs?.length) change.send(revision, 'defaults')
          }} type="button">Default · Recommended</button>
          <button aria-pressed={custom} onClick={() => {
            if (saved) setConfirm({ action: 'custom', revision })
            else if (!custom) change.send(revision, 'custom')
          }} type="button">Custom</button>
        </div>
        {data.engine_running === false && <p>Background worker is off. You can still use chat, the clock and scenes.</p>}
        {!custom && <p>{summary(settings)}</p>}
        {Boolean(differs?.length) && <p>Changed from Default · {differs?.join(', ')}</p>}
        {saved && <p>Saved Custom · {summary(saved)}</p>}
        {custom && <>
          {choices && <p>Size {choices.size[0]}–{choices.size.at(-1)}% · Opacity {choices.opacity[0]}–{choices.opacity.at(-1)}%</p>}
          <SceneControls choices={choices} save={patch => change.send(revision, 'configure', patch)} settings={settings} />
          {Object.entries(labels).map(([name, label]) => (
            <label className="ja-awake-row" key={name}>{label}
              <input checked={Boolean(settings[name as keyof typeof labels])}
                onChange={e => change.send(revision, 'configure', { [name]: e.target.checked })} type="checkbox" />
            </label>
          ))}
          <p>Recall and reflection apply to new chats and turns even during sleep. Recall controls saved facts,
            memory tools and shared lessons. Profile preferences and the current conversation stay available.
            Default and reset keep your recall and reflection choices.</p>
          {settings.intelligence && <BackgroundControls settings={settings} timing={data.review_timing}
            save={patch => change.send(revision, 'configure', patch)} />}
          <p>Default keeps your Custom preferences for later.</p>
        </>}
        {(custom || saved) && !confirm &&
          <button type="button" onClick={() => setConfirm({ action: 'reset_custom', revision })}>Reset Custom…</button>}
        {confirm && <div>
          <p>{confirm.action === 'custom' ? 'Restore all saved choices, including background work, journal, Soul and desktop visibility?' :
            'Erase saved background, display and journal preferences? Existing journal entries and identity stay intact.'}</p>
          <button type="button" onClick={() => {
            change.send(confirm.revision, confirm.action)
            setConfirm(undefined)
          }}>{confirm.action === 'custom' ? 'Restore Custom' : 'Erase and use Default'}</button>
          <button type="button" onClick={() => setConfirm(undefined)}>Cancel</button>
        </div>}
      </fieldset>
      <IdentityStart />
    </>
  )
}

export function SetupPreferences() {
  const { data, isError } = useAwake()
  const change = useAwakeChange()
  return (
    <section className="ja-awake ja-awake-setup" aria-label="Optional companion setup">
      {isError ? <p>Awake settings unavailable. You can continue and configure them later in Settings.</p>
        : data ? <AwakePreferences data={data} change={change} /> : <p>Checking Awake settings…</p>}
      {change.error && <p role="alert">{change.error.message}</p>}
    </section>
  )
}
