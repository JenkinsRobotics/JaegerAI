// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest'

import { buildToolView } from '@/components/assistant-ui/tool/fallback-model'
import { toChatMessages } from './chat-messages/hydration'
import { upsertToolPart } from './chat-messages/tool-parts'
import type { ChatMessagePart } from './chat-messages/types'
import type { GatewayApi } from './workbench-backend'
import { WorkbenchChat } from './workbench-chat'
import { WorkbenchHttp } from './workbench-http'
import { messageRows } from './workbench-sessions'

function workbench() {
  const api = vi.fn(async (path: string) => {
    if (path === '/health') return { ok: true, workspace: '/projects/current' }
    if (path === '/v1/bots') return { bots: [{ bot_id: 'coder', enabled: true }, { bot_id: 'offline', enabled: false }] }
    throw new Error(path)
  })
  const emit = vi.fn()
  const chat = new WorkbenchChat(WebSocket, api as GatewayApi, emit, vi.fn())
  const http = new WorkbenchHttp(api as GatewayApi, chat)
  const snapshot = {
    handle: {
      session_id: 'chat', agent_id: 'coder', model: 'local-model', workspace: '/projects/current',
      authority_epoch: 1, revision: 2, execution_generation: 0, execution_state: 'idle'
    },
    messages: [], latest_seq: 1
  }
  const request = vi.spyOn(chat.gateway, 'request').mockResolvedValue(snapshot as never)
  return { api, chat, emit, http, request }
}

describe('Jaeger workbench routing', () => {
  it('advertises the enabled specialists and identifies the primary profile', async () => {
    const { http } = workbench()
    const read = async (path: string) => {
      const url = new URL(path, location.origin)
      return (await http.handle(new Request(url), url)).json()
    }
    expect(await read('/api/status')).toMatchObject({ gateway_shared_with: ['coder'] })
    expect(await read('/api/profiles/active')).toMatchObject({ current: 'default' })
  })

  it('binds a fresh specialist to the current project and keeps its owner on resume', async () => {
    const { chat, request, emit } = workbench()
    await chat.rpc('session.create', { profile: 'coder', model: 'local-model' })
    expect(request).toHaveBeenCalledWith('session.create', expect.objectContaining({
      agent_id: 'coder', workspace: '/projects/current', model: 'local-model'
    }))
    expect(emit).toHaveBeenCalledWith(expect.objectContaining({ params: expect.objectContaining({ profile: 'coder' }) }))
    expect(await chat.rpc('session.resume', { session_id: 'chat' })).toMatchObject({
      profile: 'coder', info: { profile_name: 'coder', model: 'local-model', cwd: '/projects/current' }
    })
  })

  it('keeps an explicit project and does not reinterpret default as a named bot', async () => {
    const { chat, api, request } = workbench()
    await chat.rpc('session.create', { profile: 'default', cwd: '/projects/selected' })
    expect(api).not.toHaveBeenCalled()
    expect(request.mock.calls[0][1]).toMatchObject({ workspace: '/projects/selected' })
    expect(request.mock.calls[0][1]).not.toHaveProperty('agent_id')
  })
})

describe('Gateway tool receipts', () => {
  function status(part: ChatMessagePart) {
    if (part.type !== 'tool-call') throw new Error('Missing tool receipt')
    return buildToolView(part, '').status
  }

  it('matches concurrent reads by call ID and distinguishes redacted, failed, empty and absent outputs', async () => {
    const { chat, emit } = workbench()
    await chat.rpc('session.resume', { session_id: 'chat' })
    const frame = { session_id: 'chat', execution_generation: 1, authority_epoch: 1, seq: 1, timestamp_ms: 1 }
    const payload = (call_id: string) => ({
      session_id: 'chat', execution_generation: 1, request_id: 'turn', call_id, tool_name: 'read_file'
    })
    const completions = [
      { ...payload('read'), ok: true, output_preview: '1: [redacted]' },
      { ...payload('error'), ok: false, error: 'Read denied', output_preview: 'other' },
      { ...payload('empty'), ok: true, output_preview: '' },
      { ...payload('missing'), ok: true },
      { ...payload('unknown'), output_preview: 'Unconfirmed' }
    ]
    for (const { call_id } of completions) {
      chat.gateway['onEvent']({ ...frame, event: 'tool.start', payload: {
        ...payload(call_id), arguments: { path: call_id + '.txt' }
      } })
    }
    for (const receipt of completions.reverse()) {
      chat.gateway['onEvent']({ ...frame, event: 'tool.complete', payload: receipt })
    }
    let parts: ChatMessagePart[] = []
    for (const [{ params }] of emit.mock.calls) {
      parts = upsertToolPart(parts, params.payload, params.type === 'tool.complete' ? 'complete' : 'running')
    }
    expect(parts.map(status)).toEqual(['success', 'error', 'success', 'warning', 'warning'])
    expect(parts[0]).toMatchObject({
      toolName: 'read_file', toolCallId: 'read', result: '1: [redacted]', args: { path: 'read.txt' }
    })
    expect(parts[1]).toMatchObject({ toolCallId: 'error', result: { error: 'Read denied' }, isError: true })
  })

  it('restores only Gateway tool cards on the original assistant row with a single durable answer', () => {
    const base = { type: 'tool', toolName: 'read_file', status: 'completed', callId: 'tx-1' }
    const rows = messageRows([{
      role: 'assistant', created_at: 4, id: 99, content: 'Final answer',
      metadata: { presentation: [
        { type: 'thinking', text: 'private' }, { type: 'text', text: 'candidate' },
        { ...base, output: 'X'.repeat(1000) + 'truncated', fileChange: { diff: 'private' } },
        { ...base, output: 'duplicate' },
        { ...base, callId: 'tx-2', status: 'failed', error: 'Read denied' },
        { ...base, callId: 'tx-3' }, { ...base, callId: 'tx-4', status: 'running', output: 'partial' },
        null, { type: 'tool' }
      ] }
    }])
    const messages = toChatMessages(JSON.parse(JSON.stringify(rows)))
    expect(messages).toHaveLength(1)
    const [{ parts, durableComplete }] = messages
    expect(durableComplete).toBe(true)
    expect(parts.slice(0, -1).map(status)).toEqual(['success', 'error', 'warning', 'warning'])
    expect(parts[0]).toMatchObject({ toolCallId: 'tx-1', toolName: 'read_file', result: 'X'.repeat(1000) })
    expect(parts.at(-1)).toMatchObject({ type: 'text', text: 'Final answer', sourceRowId: 99 })
    expect(JSON.stringify(parts)).not.toMatch(/private|partial|candidate|truncated|duplicate/)
  })
})

it('binds a folder switch to the selected session through session.mutate', async () => {
  const { chat, request } = workbench()
  await chat.rpc('session.resume', { session_id: 'chat' })
  const cwd = '/projects/current/Space ü'
  request.mockResolvedValueOnce({ session_id: 'chat', workspace: cwd, revision: 3 } as never)
  expect(await chat.rpc('session.cwd.set', { cwd, session_id: 'chat' })).toMatchObject({ cwd })
  expect(request).toHaveBeenLastCalledWith('session.mutate', expect.objectContaining({
    session_id: 'chat', workspace: cwd, expected_revision: 2
  }))
})

describe('authoritative Gateway turn outcomes', () => {
  it('makes a disabled specialist refusal actionable without retrying as the default agent', async () => {
    const { chat, request } = workbench()
    await chat.rpc('session.resume', { session_id: 'chat' })
    request.mockResolvedValueOnce({ admitted: false, refusal_reason: 'agent_unavailable' } as never)
    await expect(chat.rpc('prompt.submit', { session_id: 'chat', text: 'Hello' })).rejects.toThrow(
      'This specialist is unavailable.'
    )
    expect(request.mock.calls.filter(([method]) => method === 'prompt.submit')).toHaveLength(1)
  })

  it.each(['incomplete', 'failed', 'error', 'loop_halted', 'budget_exhausted', 'interrupted', 'cancelled', 'complete'])(
    'keeps %s honest in the stream and persisted-turn receipt without an error string',
    async verdict => {
      const { chat, emit } = workbench()
      await chat.rpc('session.resume', { session_id: 'chat' })
      chat.gateway['onEvent']({
        event: 'message.complete', session_id: 'chat', execution_generation: 1,
        authority_epoch: 1, seq: 4, timestamp_ms: 1,
        payload: { session_id: 'chat', execution_generation: 1, request_id: 'turn', message_id: 45,
          content: 'Partial result', error: '', verdict }
      })
      const complete = verdict === 'complete'
      const message = emit.mock.calls.map(([frame]) => frame.params).find(params => params.type === 'message.complete')
      expect(message.payload).toMatchObject({
        status: complete ? 'complete' : 'interrupted',
        persisted_turn: { complete, row_ids: [45] }
      })
    }
  )
})

it('updates peer session metadata once and ignores older revisions', async () => {
  const { chat, emit } = workbench()
  await chat.rpc('session.resume', { session_id: 'chat' })
  for (const revision of [3, 3, 2]) {
    chat.gateway['onEvent']({
      event: 'session.updated', session_id: 'chat', execution_generation: 0,
      authority_epoch: 1, seq: 10, timestamp_ms: 1,
      payload: { session_id: 'chat', revision, workspace: '/changed', title: 'New title',
        pinned: revision === 3, unread: true, model: null }
    })
  }
  expect(chat.sessions.get('chat')).toMatchObject({
    revision: 3, model: null, title: 'New title', workspace: '/changed', pinned: true, unread: true
  })
  expect(emit.mock.calls.filter(([frame]) => frame.params.type === 'session.updated')).toHaveLength(1)
})

it('deduplicates routine receipts across snapshot and live replay without advancing the foreground turn', async () => {
  const { chat, request, emit } = workbench()
  const { handle } = await chat.snapshot('chat')
  handle.execution_generation = 4
  handle.execution_state = 'running'
  const send = (message_id: number, session = 'chat', authority_epoch = 1) => chat.gateway['onEvent']({
    event: 'scheduled.result', session_id: 'chat', execution_generation: 2, authority_epoch, seq: 4, timestamp_ms: 1,
    payload: { session_id: session, message_id, content: 'Receipt', created_at: 3, job_id: 'job' }
  })
  send(7, 'other')
  send(7, 'chat', 2)
  send(7)
  send(7)
  expect(emit).toHaveBeenCalledTimes(1)
  expect(emit.mock.calls[0][0].params).toMatchObject({
    type: 'scheduled.result', session_id: 'chat', execution_generation: 4, payload: { message_id: 7 }
  })
  expect(handle).toMatchObject({ execution_generation: 4, execution_state: 'running' })
  request.mockResolvedValueOnce({
    handle, messages: [{ id: 8, role: 'assistant', content: 'Receipt', created_at: 4,
      metadata: { job_id: 'job', background_session_id: 'sess_job_1' } }]
  } as never)
  await chat.snapshot('chat')
  send(8)
  expect(emit).toHaveBeenCalledTimes(1)
})

it('rejects unsupported transcript operations before any owner mutation and keeps queued edits available', async () => {
  const { chat, api, emit, request } = workbench()
  for (const [method, params] of [
    ['session.rewind', { target_message_id: 7 }],
    ['session.branch', { through_message_id: 7 }],
    ['session.create', { parent_session_id: 'chat' }],
    ['session.create', { messages: [{ role: 'user', content: 'do the task' }] }],
    ['session.mutate', { operation: 'branch', payload: { title: 'fake child' } }],
    ['session.mutate', { operation: 'rewind', payload: { target_message_id: 7 } }],
    ['prompt.submit', { text: 'repeat', truncate_before_user_ordinal: 0 }],
    ['prompt.submit', { text: 'repeat', truncate_before_row_id: 7 }]
  ] as const) {
    await expect(chat.rpc(method, { session_id: 'chat', ...params })).rejects.toThrow('Local chats keep')
  }
  expect(request).not.toHaveBeenCalled()
  expect(api).not.toHaveBeenCalled()
  expect(emit).not.toHaveBeenCalled()

  await chat.rpc('prompt.queue_replace', { session_id: 'chat', input_id: 'queued', text: 'revised' })
  expect(request).toHaveBeenCalledWith('prompt.queue_replace', { session_id: 'chat', input_id: 'queued', text: 'revised' })
})

it('forwards allow_session/allow_always approval choices and relays request.cancel to dismiss cards', async () => {
  const { chat, emit, request } = workbench()
  await chat.rpc('session.resume', { session_id: 'chat' })
  emit.mockClear()

  const prompt = {
    prompt_id: 'apr-1', kind: 'approval' as const, session_id: 'chat', execution_generation: 2,
    approval: { tool_name: 'write_file', summary: 'Write a.txt', arguments: { path: 'a.txt' }, risk_tier: 'write_local' }
  }
  chat.gateway['onEvent']({
    event: 'request.open', session_id: 'chat', execution_generation: 2, authority_epoch: 1, seq: 2, timestamp_ms: 1,
    payload: { prompt }
  })
  request.mockResolvedValueOnce({ ok: true } as never)
  await chat.respond('apr-1', { choice: 'session' })
  expect(request).toHaveBeenLastCalledWith('request.respond', expect.objectContaining({
    prompt_id: 'apr-1', payload: expect.objectContaining({ decision: 'allow_session' })
  }))

  chat.gateway['onEvent']({
    event: 'request.open', session_id: 'chat', execution_generation: 2, authority_epoch: 1, seq: 3, timestamp_ms: 2,
    payload: { prompt: { ...prompt, prompt_id: 'apr-2' } }
  })
  emit.mockClear()
  chat.gateway['onEvent']({
    event: 'request.cancel', session_id: 'chat', execution_generation: 2, authority_epoch: 1, seq: 4, timestamp_ms: 3,
    payload: { prompt_id: 'apr-2', reason: 'timeout' }
  })
  expect(emit).toHaveBeenCalledWith(expect.objectContaining({
    params: expect.objectContaining({
      type: 'request.cancel',
      session_id: 'chat',
      payload: { id: 'workbench:apr-2', method: 'approval', reason: 'timeout' }
    })
  }))
})
