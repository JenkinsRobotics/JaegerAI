import { describe, expect, it, vi } from 'vitest'

import type { ClientSessionState } from '../../../../types'
import { handleDesktopBridgeEvent } from './desktop-bridge'
import type { GatewayEventContext } from './types'

vi.mock('@/app/right-sidebar/terminal/agent-terminal-stream', () => ({}))
vi.mock('@/app/right-sidebar/terminal/terminals', () => ({}))
vi.mock('@/store/composer-status', () => ({}))
vi.mock('@/store/pane-focus', () => ({}))
vi.mock('@/store/reactions-local', () => ({}))
vi.mock('@/store/session', () => ({}))
vi.mock('@/store/tips', () => ({}))

function fixture() {
  const streaming = { id: 'reply', role: 'assistant', pending: true, parts: [{ type: 'text', text: 'Partial' }] }
  let state = { busy: true, streamId: 'reply', messages: [streaming] } as unknown as ClientSessionState
  const update = vi.fn((sid: string, fn: (state: ClientSessionState) => ClientSessionState) => {
    expect(sid).toBe('chat')
    state = fn(state)
    return state
  })
  const context = {
    deps: {
      updateSessionState: update, flushQueuedDeltas: vi.fn(), scheduleSessionsRefresh: vi.fn(),
      sessionStateByRuntimeIdRef: { current: new Map() }
    },
    event: { type: 'scheduled.result', payload: {
      session_id: 'chat', message_id: 42, content: 'Scheduled result', created_at: 10, job_id: 'job'
    } },
    explicitSid: 'chat', sessionId: 'chat', fromActiveSource: () => true, isActiveEvent: true
  } as unknown as GatewayEventContext
  return { context, state: () => state, streaming, update }
}

describe('routine receipts in the desktop transcript', () => {
  it('inserts once ahead of the foreground reply without changing stream state', () => {
    const { context, state, streaming } = fixture()
    expect(handleDesktopBridgeEvent(context)).toBe(true)
    const first = state()
    expect(first).toMatchObject({ busy: true, streamId: 'reply' })
    expect(first.messages).toHaveLength(2)
    expect(first.messages[0]).toMatchObject({
      role: 'assistant', durableComplete: true, rowId: 42, parts: [{ type: 'text', text: 'Scheduled result' }]
    })
    expect(first.messages[1]).toBe(streaming)
    handleDesktopBridgeEvent(context)
    expect(state()).toBe(first)
  })

  it('ignores an unrelated client or chat, an unscoped event and a closed conversation', () => {
    const { context, update } = fixture()
    handleDesktopBridgeEvent({ ...context, fromActiveSource: () => false })
    handleDesktopBridgeEvent({ ...context, sessionId: 'other', explicitSid: 'other' })
    handleDesktopBridgeEvent({ ...context, explicitSid: '' })
    handleDesktopBridgeEvent({ ...context, isActiveEvent: false })
    expect(update).not.toHaveBeenCalled()
  })
})
