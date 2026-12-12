// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'

import type { GatewayApi } from './workbench-backend'
import { WorkbenchChat } from './workbench-chat'
import { WorkbenchHttp } from './workbench-http'

function setup() {
  let active = 'missing'
  let firstWake: number | null = null
  const models = [
    { id: active, available: false },
    { id: 'embed', chat_capable: false },
    { id: 'unconfigured', available: false, is_cloud: true },
    { id: 'qwen:9b', provider_label: 'Ollama', is_cloud: false },
    { id: 'openai:fixture', provider_label: 'OpenAI', is_cloud: true }
  ]
  const api = vi.fn(async (path: string, _method?: string, body?: { model?: string; candidate?: string }): Promise<unknown> => {
    if (path === '/v1/awake') {
      if (_method === 'POST') firstWake = 101
      return { first_wake: firstWake, revision: 2 }
    }
    if (path.startsWith('/v1/models?') || path === '/v1/models') return { active, models, candidate_check: true }
    if (path === '/v1/models/routing/check') {
      return { mode: 'live', reply: 'OK', routes: [{ verified: true, model_id: body?.candidate }] }
    }
    if (path === '/v1/models/select') {
      active = body!.model!
      return { active, routing: { primary: active } }
    }
    throw new Error(path)
  })
  const open = () => new WorkbenchHttp(api as GatewayApi, new WorkbenchChat(WebSocket, api as GatewayApi, vi.fn(), vi.fn()))
  return { api, open }
}

describe('first use', () => {
  it.each(['qwen:9b', 'openai:fixture'])('checks %s before saving and reads selection on reopen', async model => {
    const { api, open } = setup()
    const http = open()
    expect(await http.rpc('onboarding.state', {})).toMatchObject({ run: true, eligible: true, step: 'model' })
    expect(await http.rpc('setup.runtime_check', {})).toMatchObject({ ok: false })
    expect(await http.rpc('setup.models', {})).toMatchObject({
      models: [{ id: 'qwen:9b', is_cloud: false }, { id: 'openai:fixture', is_cloud: true }]
    })
    expect(api.mock.calls.every(([, method]) => !method || method === 'GET')).toBe(true)
    expect(await http.rpc('setup.verify_model', { model })).toEqual({ model, reply: 'OK' })
    expect(api.mock.calls.filter(([, method]) => method === 'POST')).toEqual([
      ['/v1/models/routing/check', 'POST', { live: true, candidate: model }],
      ['/v1/models/select', 'POST', { model }]
    ])
    expect(await open().rpc('onboarding.state', {})).toMatchObject({ run: true, completed: false })
    expect(await open().rpc('setup.models', {})).toMatchObject({ readyToWake: model })
    await expect(http.rpc('setup.wake', { model: 'wrong' })).rejects.toThrow(/changed/)
    for (const tab of [http, open()]) {
      expect(await tab.rpc('setup.wake', { model })).toMatchObject({ first_wake: 101 })
    }
    expect(api.mock.calls.filter(([path, method]) => path === '/v1/awake' && method === 'POST')).toEqual([
      ['/v1/awake', 'POST', { action: 'wake', revision: 2, operation_id: expect.any(String) }]
    ])
    expect(await open().rpc('onboarding.state', {})).toMatchObject({ run: false, completed: true })
  })

  it('does not treat a discovered fallback tag as a saved default', async () => {
    const { api, open } = setup()
    api.mockResolvedValueOnce({
      active: 'qwen:9b', models: [{ id: 'qwen:9b', is_cloud: false, provider_label: 'Ollama' }],
      candidate_check: true, default_configured: false
    })
    expect(await open().rpc('onboarding.state', {})).toMatchObject({ run: true, completed: false })
  })

  it('offers a safe retry for an oMLX memory refusal without saving or exposing provider details', async () => {
    const { api, open } = setup()
    const model = 'omlx:fixture'
    const http = open()
    api.mockResolvedValueOnce({ models: [{ id: model, is_cloud: false }], candidate_check: true })
      .mockResolvedValueOnce({ mode: 'live', routes: [{
        model_id: model, provider: 'omlx', verified: false, status: 'probe_failed',
        reason: 'insufficient_memory', detail: 'private server details and fixture-key'
      }] })
    await expect(http.rpc('setup.verify_model', { model })).rejects.toThrow(
      /^oMLX needs more free memory to load this model\. Close unused apps or choose a smaller model, then try again\.$/
    )
    expect(api.mock.calls.some(([path]) => path === '/v1/models/select')).toBe(false)
    expect(await http.rpc('onboarding.state', {})).toMatchObject({ run: true })
  })

  it('keeps setup open after a failed check without writing a model', async () => {
    const { api, open } = setup()
    const http = open()
    const original = api.getMockImplementation()!
    api.mockImplementation(async (...args) => args[0] === '/v1/models/routing/check'
      ? { mode: 'live', reply: '', routes: [{ model_id: 'qwen:9b', verified: false, status: 'empty_response' }] }
      : original(...args))
    await expect(http.rpc('setup.verify_model', { model: 'qwen:9b' })).rejects.toThrow(/empty reply/i)
    expect(api.mock.calls.some(([path]) => path === '/v1/models/select')).toBe(false)
    expect(await http.rpc('onboarding.state', {})).toMatchObject({ run: true })
  })
})
