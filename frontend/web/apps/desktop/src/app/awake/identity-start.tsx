import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { queryClient } from '@/lib/query-client'
import { gatewayApi, WorkbenchRequestError } from '@/lib/workbench-backend'

const endpoint = '/v1/identity/start'
const key = ['jaeger', 'identity-start']
const api = gatewayApi((input, init) => window.fetch(input, init))
const modes = {
  instincts: ['Basic instincts', 'Use your existing profile or the standard calm, honest style.'],
  blank: ['Blank start', 'Skip personality instructions. Keep names, goals, memory and safety settings.'],
  guided: ['Guided first conversation', 'Say hello in chat. Jaeger will ask one question at a time about how to help.'],
  custom: ['Custom traits', 'Choose the traits that fit how you want to work together.']
} as const
type Mode = keyof typeof modes
type Identity = { mode: Mode; traits: string[]; choices: string[]; updated_at: number; character_active: boolean }

function Editor({ profile }: { profile: Identity }) {
  const [mode, setMode] = useState(profile.mode)
  const [traits, setTraits] = useState(profile.traits)
  const [revision, setRevision] = useState(profile.updated_at)
  const save = useMutation({
    mutationFn: () => api<Identity>(endpoint, 'PUT', {
      mode, updated_at: revision, ...(mode === 'custom' ? { traits } : {})
    }),
    onSuccess: saved => {
      setRevision(saved.updated_at)
      setTraits(saved.traits)
      queryClient.setQueryData(key, saved)
    }
  }, queryClient)
  const conflict = save.error instanceof WorkbenchRequestError && save.error.status === 409
  const modified = mode !== profile.mode || (mode === 'custom' && traits.join() !== profile.traits.join())
  async function reload() {
    const latest = await queryClient.fetchQuery({
      queryKey: key, queryFn: () => api<Identity>(endpoint), staleTime: 0, retry: false
    })
    setMode(latest.mode)
    setTraits(latest.traits)
    setRevision(latest.updated_at)
    save.reset()
  }

  return (
    <fieldset disabled={save.isPending}>
      <legend>Conversation style</legend>
      <p>Saved on this device and included in future model requests. Your original profile stays intact.</p>
      {profile.character_active && <p>A character is active. Return to the base companion to use this style.</p>}
      <select aria-label="Conversation style" value={mode} onChange={e => setMode(e.target.value as Mode)}>
        {Object.entries(modes).map(([id, [name]]) => <option key={id} value={id}>{name}</option>)}
      </select>
      <p>{modes[mode][1]}</p>
      {mode === 'custom' && <div className="ja-traits">
        {profile.choices.map(trait => (
          <label key={trait}>
            <input type="checkbox" checked={traits.includes(trait)} onChange={event =>
              setTraits(event.target.checked ? [...traits, trait] : traits.filter(value => value !== trait))} />
            {trait}
          </label>
        ))}
      </div>}
      {save.error && <p role="alert">{save.error.message}</p>}
      {conflict && <button type="button" onClick={() => void reload().catch(() => {})}>Reload saved style</button>}
      <button className="ja-primary" type="button" onClick={() => save.mutate()}
        disabled={!modified || conflict || (mode === 'custom' && traits.length === 0)}>
        {save.isPending ? 'Saving…' : 'Save style'}
      </button>
      {save.isSuccess && !modified && <span role="status"> Saved</span>}
    </fieldset>
  )
}

export function IdentityStart() {
  const [open, setOpen] = useState(false)
  const { data, isError, refetch } = useQuery({
    queryKey: key, queryFn: () => api<Identity>(endpoint), enabled: open, staleTime: 0, retry: false
  }, queryClient)

  return (
    <details className="ja-identity" onToggle={e => setOpen(e.currentTarget.open)}>
      <summary>Choose a starting style</summary>
      {open && (isError ? <p role="alert">Identity unavailable. <button type="button" onClick={() => void refetch()}>Retry</button></p>
        : data ? <Editor profile={data} /> : <p>Reading your profile…</p>)}
    </details>
  )
}

export function StartingStyle() {
  const { data, isError } = useQuery({
    queryKey: key, queryFn: () => api<Identity>(endpoint), staleTime: 0, retry: false
  }, queryClient)
  if (isError) return <p>Starting style unavailable.</p>
  if (!data) return <p>Reading your profile…</p>
  return <p>Starting style · {data.mode === 'custom' ? data.traits.join(', ') : modes[data.mode]?.[0]}</p>
}
