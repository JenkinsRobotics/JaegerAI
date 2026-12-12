import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { queryClient } from '@/lib/query-client'
import { gatewayApi } from '@/lib/workbench-backend'
import { WorkbenchChat } from '@/lib/workbench-chat'
import { WorkbenchHttp } from '@/lib/workbench-http'

import { Workers } from './workers'

afterEach(() => {
  cleanup()
  queryClient.clear()
  vi.unstubAllGlobals()
})

const local = 'qwen3.5:9b'
const cloud = 'openrouter:vendor/model'
const roster = '/v1/bots?include_disabled=true'

function gateway() {
  const posts: unknown[] = []
  const bots = [
    { bot_id: 'lead', name: 'Dispatcher', is_chief: true, model_override: local },
    { bot_id: 'coder', name: 'Coder', model_override: 'saved-id', backend: 'jaeger_loop' },
    { bot_id: 'review', name: 'Reviewer', model_override: '', enabled: false },
    { bot_id: 'outside', name: 'External', model_override: local, backend: 'acp' }
  ]
  const fetcher = vi.fn(async (url: string, init: RequestInit) => {
    if (init.method === 'POST') {
      const body = JSON.parse(String(init.body))
      posts.push([url, body])
      const bot = bots.find(b => b.bot_id === body.bot_id)
      if (url !== '/v1/bots' || !bot) throw new Error(url)
      bot.model_override = body.model_override
      return Response.json({ ok: true, bot })
    }
    if (url === '/v1/autonomy/subagents?view=workbench') return Response.json({ subagents: [] })
    if (url === '/v1/bots' || url === roster) return Response.json({ ok: true, bots })
    if (url === '/health') return Response.json({ ok: true, model: local })
    if (url === '/v1/identity') return Response.json({ identity: {} })
    if (url === '/v1/models') return Response.json({ active: local, models: [
      { id: local, provider: 'ollama_local', is_cloud: false },
      { id: cloud, provider: 'openrouter', available: true, is_cloud: true },
      { id: 'offline', available: false },
      { id: 'embedding', chat_capable: false }
    ] })
    throw new Error(url)
  })
  vi.stubGlobal('fetch', fetcher)
  return { posts, bots, fetcher }
}

async function openModels() {
  render(<Workers />)
  await screen.findByText(/No recent assignments/)
  fireEvent.click(screen.getByText('Specialist models'))
  return screen.findByRole<HTMLSelectElement>('combobox', { name: 'Worker model' })
}

function save() {
  fireEvent.click(screen.getByRole('button', { name: 'Save specialist model' }))
}

it('keeps the lead unchanged, saves just one specialist and restores inheritance across mounts', async () => {
  const { posts, bots, fetcher } = gateway()
  let control = await openModels()
  expect(control.value).toBe('saved-id')
  expect(control.selectedOptions[0].text).toMatch(/saved-id.*unavailable/i)
  expect(screen.queryByRole('option', { name: 'Dispatcher' })).toBeNull()
  expect(Array.from(control.options).filter(o => !o.disabled).map(o => o.value)).toEqual(['', local, cloud])
  fireEvent.change(control, { target: { value: cloud } })
  expect(screen.getByText(/task context.*provider.*credits/i)).toBeTruthy()
  expect(posts).toEqual([])
  save()
  await screen.findByText(/Model saved for Coder/)
  expect(posts).toEqual([['/v1/bots', { bot_id: 'coder', model_override: cloud }]])
  expect(fetcher.mock.calls.filter(([path]) => path === roster)).toHaveLength(2)
  expect(bots[0].model_override).toBe(local)
  cleanup()
  queryClient.clear()
  control = await openModels()
  expect(control.value).toBe(cloud)
  fireEvent.change(control, { target: { value: '' } })
  save()
  await screen.findByText(/Model saved for Coder/)
  expect(posts[1]).toEqual(['/v1/bots', { bot_id: 'coder', model_override: '' }])
  expect(bots[0].model_override).toBe(local)
})

it('keeps disabled and externally managed specialists visible without changing their settings', async () => {
  const { posts } = gateway()
  await openModels()
  const picker = screen.getByRole('combobox', { name: 'Specialist' })
  expect(screen.getByRole('option', { name: /Reviewer.*disabled/i })).toBeTruthy()
  fireEvent.change(picker, { target: { value: 'outside' } })
  expect(screen.getByText(/external agent/i)).toBeTruthy()
  expect(screen.getByRole<HTMLSelectElement>('combobox', { name: 'Worker model' }).value).toBe(local)
  expect(screen.getByRole<HTMLSelectElement>('combobox', { name: 'Worker model' }).disabled).toBe(true)
  expect(posts).toEqual([])
})

it('retains the draft on owner denial and rejects an unconfirmed write', async () => {
  const { fetcher } = gateway()
  const control = await openModels()
  fireEvent.change(control, { target: { value: local } })
  fetcher.mockResolvedValueOnce(Response.json({ error: 'Owner access required.' }, { status: 403 }))
  save()
  expect((await screen.findByRole('alert')).textContent).toContain('Owner access required')
  expect(control.value).toBe(local)
  fetcher.mockResolvedValueOnce(Response.json({ ok: true, bot: { bot_id: 'coder', model_override: local } }))
  save()
  await waitFor(() => expect(screen.getByRole('alert').textContent).toMatch(/confirm/i))
  expect(screen.queryByText(/Model saved/)).toBeNull()
})

it('reports the correct provider for a saved specialist override without changing the lead', async () => {
  const { bots } = gateway()
  bots[1].model_override = cloud
  const api = gatewayApi(window.fetch)
  const http = new WorkbenchHttp(api, new WorkbenchChat(WebSocket, api, vi.fn(), vi.fn()))
  const url = new URL('/api/profiles', location.origin)
  const { profiles } = await (await http.handle(new Request(url), url)).json()
  expect(profiles[0]).toMatchObject({ name: 'default', model: local, provider: 'ollama' })
  expect(profiles.find((profile: {name: string}) => profile.name === 'coder')).toMatchObject({
    model: cloud, provider: 'openrouter'
  })
})

it('never redirects specialist writes to the shared chat model', async () => {
  const { posts } = gateway()
  const api = gatewayApi(window.fetch)
  const chat = new WorkbenchChat(WebSocket, api, vi.fn(), vi.fn())
  const http = new WorkbenchHttp(api, chat)
  const url = new URL('/api/model/set?profile=coder', location.origin)
  const body = JSON.stringify({ model: cloud, scope: 'main' })
  await expect(http.handle(new Request(url, { method: 'POST', body }), url)).rejects.toThrow(/Specialist models/)
  await expect(chat.rpc('config.set', { profile: 'coder', key: 'model', value: cloud })).rejects.toThrow(/Specialist models/)
  expect(posts).toEqual([])
})

it('scopes HTTP and RPC model lookups without overriding an explicit session choice', async () => {
  const { bots, posts } = gateway()
  bots[1].model_override = cloud
  const api = gatewayApi(window.fetch)
  const chat = new WorkbenchChat(WebSocket, api, vi.fn(), vi.fn())
  const http = new WorkbenchHttp(api, chat)
  const url = new URL('/api/model/info?profile=coder', location.origin)
  expect(await (await http.handle(new Request(url), url)).json()).toMatchObject({ model: cloud })
  expect(await chat.rpc('model.options', { profile: 'coder' })).toMatchObject({ model: cloud, provider: 'openrouter' })
  expect(await chat.rpc('model.options', { profile: 'default' })).toMatchObject({ model: local })
  const handle = { session_id: 'live', agent_id: 'coder', model: local, revision: 2, execution_generation: 0 }
  vi.spyOn(chat.gateway, 'request').mockResolvedValue({ handle, messages: [] } as never)
  await chat.rpc('session.resume', { session_id: 'live' })
  expect(await chat.rpc('model.options', { session_id: 'live', profile: 'coder' })).toMatchObject({ model: local })
  expect(posts).toEqual([])
})

it('honors worker ownership carried by the local socket URL even when a profile is omitted', async () => {
  const { posts } = gateway()
  const { JaegerGatewayChat } = await import('@/lib/jaeger-gateway-chat')
  const { installWorkbenchGateway } = await import('@/lib/workbench-gateway')
  const request = vi.spyOn(JaegerGatewayChat.prototype, 'request').mockResolvedValue({ authority_epoch: 1 } as never)
  const original = Object.getOwnPropertyDescriptors(window)
  vi.stubGlobal('WebSocket', WebSocket)
  vi.stubGlobal('localStorage', { getItem: () => 'existing' })
  try {
    installWorkbenchGateway()
    const socket = new WebSocket('ws://' + location.host + '/api/ws?profile=coder')
    await new Promise(resolve => socket.addEventListener('open', resolve))
    const response = new Promise<{ error?: {message: string} }>(resolve => {
      socket.addEventListener('message', event => resolve(JSON.parse(event.data)))
    })
    socket.send(JSON.stringify({ id: 1, method: 'config.set', params: { key: 'model', value: cloud } }))
    expect((await response).error?.message).toMatch(/Specialist models/)
    expect(posts).toEqual([])
    socket.close()
  } finally {
    request.mockRestore()
    for (const key of Object.keys(window).filter(name => name.startsWith('__JAEGER_'))) {
      if (key in original) Object.defineProperty(window, key, original[key])
      else Reflect.deleteProperty(window, key)
    }
  }
})

it('keeps model discovery lazy and still allows deliberate lead and session model changes', async () => {
  const { fetcher } = gateway()
  render(<Workers />)
  await screen.findByText(/No recent assignments/)
  expect(fetcher.mock.calls.map(([path]) => path)).toEqual(['/v1/autonomy/subagents?view=workbench'])
  const api = gatewayApi(window.fetch)
  const chat = new WorkbenchChat(WebSocket, api, vi.fn(), vi.fn())
  const http = new WorkbenchHttp(api, chat)
  const url = new URL('/api/model/set?profile=default', location.origin)
  const body = JSON.stringify({ model: local, scope: 'main' })
  fetcher.mockResolvedValueOnce(Response.json({ ok: true }))
  expect((await http.handle(new Request(url, { method: 'POST', body }), url)).ok).toBe(true)
  expect(fetcher.mock.calls.at(-1)?.[0]).toBe('/v1/models/select')
  const calls = fetcher.mock.calls.length
  const mutate = vi.spyOn(chat.gateway, 'request').mockResolvedValue({
    session_id: 'live', agent_id: 'coder', model: local, revision: 4
  } as never)
  await chat.rpc('config.set', { key: 'model', session_id: 'live', value: local }, 'coder')
  expect(mutate).toHaveBeenCalledWith('session.mutate', { session_id: 'live', model: local })
  expect(fetcher).toHaveBeenCalledTimes(calls)
})
