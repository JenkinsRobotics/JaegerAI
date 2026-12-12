import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { modelOptionsQueryKey } from '@/lib/model-options'
import { queryClient } from '@/lib/query-client'
import { usesLocalWorkbench } from '@/lib/workbench-backend'
import { modelCatalog } from '@/lib/workbench-models'
import { activeGatewayConnectionId } from '@/store/gateway'
import { invalidateProfileListFetches, refreshProfiles } from '@/store/profile'

import { api } from './preferences'

type Specialist = {
  bot_id: string
  name: string
  model_override: string
  enabled?: boolean
  backend?: string
  is_chief?: boolean
}

const key = ['jaeger', 'specialist-models']

async function specialists(signal?: AbortSignal) {
  const data = await api<{ ok: boolean; bots: Specialist[] }>('/v1/bots?include_disabled=true', 'GET', undefined, signal)
  if (!data?.ok || !Array.isArray(data.bots)) throw new Error('Could not read the specialist roster.')
  return data.bots.filter(bot => bot.bot_id && !bot.is_chief && !['default', 'dispatcher', 'chief'].includes(bot.bot_id))
    // Keep direct-message previews and instructions out of the settings cache.
    .map(({ bot_id, name, model_override, backend, enabled }) => ({ bot_id, name, model_override, backend, enabled }))
}

async function saveModel({ bot_id, model_override }: Pick<Specialist, 'bot_id' | 'model_override'>) {
  // BotRoster stores at most 120 characters. Never replace an existing choice with a truncated ID.
  if (Array.from(model_override).length > 120) throw new Error('The Gateway supports model IDs up to 120 characters.')
  const response = await api<{ ok: boolean; bot: Specialist }>('/v1/bots', 'POST', { bot_id, model_override })
  if (!response?.ok || response.bot?.bot_id !== bot_id || response.bot.model_override !== model_override) {
    throw new Error('The Gateway did not confirm the new model. Reload before trying again.')
  }
  const bots = await specialists()
  if (bots.find(bot => bot.bot_id === bot_id)?.model_override !== model_override) {
    throw new Error('Could not confirm the saved model. Reload before trying again.')
  }
  return bots
}

function Editor() {
  const [selected, setSelected] = useState('')
  const [draft, setDraft] = useState<{ id: string; value: string } | null>(null)
  const [profilesStale, setProfilesStale] = useState(false)
  const roster = useQuery({
    queryKey: key, queryFn: ({ signal }) => specialists(signal), retry: false, gcTime: 0
  }, queryClient)
  const catalog = useQuery({
    queryKey: [...key, 'catalog'], queryFn: ({ signal }) => modelCatalog(api, signal), retry: false, gcTime: 0
  }, queryClient)
  const save = useMutation({
    mutationFn: saveModel,
    onSuccess: async (bots, { bot_id }) => {
      queryClient.setQueryData(key, bots)
      void queryClient.invalidateQueries({ queryKey: modelOptionsQueryKey(bot_id, null, 'local') })
      setDraft(null)
      setProfilesStale(false)
      if (usesLocalWorkbench(activeGatewayConnectionId()) && window.jaegerDesktop) {
        invalidateProfileListFetches()
        try {
          await refreshProfiles()
        } catch {
          setProfilesStale(true)
        }
      }
    }
  }, queryClient)
  if (roster.isError || catalog.isError) return <>
    <p role="alert">Could not load specialists or models. Check the Gateway connection.</p>
    <button type="button" onClick={() => void queryClient.invalidateQueries({ queryKey: key })}>Retry</button>
  </>
  if (!roster.data || !catalog.data) return <p>Loading specialists and models…</p>
  const bot = roster.data.find(item => item.bot_id === selected) ?? roster.data[0]
  if (!bot) return <p>No specialists configured.</p>
  const value = draft?.id === bot.bot_id ? draft.value : bot.model_override
  const savedMissing = bot.model_override && !catalog.data.entries.some(model => model.id === bot.model_override)
  const group = catalog.data.providers.find(item => item.models.some(model => model.id === value))
  const option = group?.models.find(model => model.id === value)
  const cloud = option?.is_cloud ?? group?.source === 'configured'
  const external = bot.backend && bot.backend !== 'jaeger_loop'
  const changed = value !== bot.model_override
  const unavailable = value && (!option || option.available === false || option.chat_capable === false)
  return <>
    <p>Applies to future assignments and specialist chats without a selected model. The lead keeps its model.</p>
    <label className="block">Specialist
      <select className="block w-full pointer-coarse:min-h-11" aria-label="Specialist" value={bot.bot_id}
        disabled={save.isPending} onChange={event => {
          setSelected(event.target.value)
          setDraft(null)
          save.reset()
        }}>
        {roster.data.map(item => <option key={item.bot_id} value={item.bot_id}>
          {item.name}{item.enabled === false ? ' (disabled)' : ''}
        </option>)}
      </select>
    </label>
    <label className="block">Worker model
      <select className="block w-full pointer-coarse:min-h-11" aria-label="Worker model" value={value}
        disabled={save.isPending || !!external} onChange={event => {
          setDraft({ id: bot.bot_id, value: event.target.value })
          save.reset()
        }}>
        <option value="">Use Jaeger’s default</option>
        {savedMissing && <option value={bot.model_override} disabled>{bot.model_override} (saved, unavailable)</option>}
        {catalog.data.providers.map(provider => <optgroup key={provider.slug} label={provider.name}>
          {provider.models.map(model => {
            const reason = model.available === false ? ' (unavailable)' : model.chat_capable === false ? ' (no chat)' : ''
            return <option key={model.id} value={model.id} disabled={!!reason}>{model.id}{reason}</option>
          })}
        </optgroup>)}
      </select>
    </label>
    {external ? <p>The external agent controls its own model.</p> : <>
      {cloud && <p role="note">This worker can send task context to the provider and use credits.</p>}
      <button className="ja-primary pointer-coarse:min-h-11" type="button"
        disabled={!changed || save.isPending || !!unavailable}
        onClick={() => save.mutate({ bot_id: bot.bot_id, model_override: value })}>
        {save.isPending ? 'Saving…' : 'Save specialist model'}
      </button>
      {save.isSuccess && <p role="status">Model saved for {bot.name}.</p>}
      {save.isSuccess && profilesStale && <p role="alert">Reload the chat list to see the new model.</p>}
      {save.isError && <p role="alert">{save.error.message}</p>}
    </>}
  </>
}

export function SpecialistModels() {
  const [open, setOpen] = useState(false)
  return <details className="ja-identity" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="pointer-coarse:min-h-11">Specialist models</summary>
    {open && <Editor />}
  </details>
}
