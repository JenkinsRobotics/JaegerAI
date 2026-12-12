// @vitest-environment jsdom
import { QueryClient } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'

import type { GatewayApi } from './workbench-backend'
import { WorkbenchChat } from './workbench-chat'

function fixture() {
  const queries = new QueryClient()
  const scope = { queries, instance_id: 'test', authority_epoch: 4 }
  const api = vi.fn()
  const chat = new WorkbenchChat(WebSocket, api as GatewayApi, vi.fn(), vi.fn())
  for (const sid of ['A', 'B', 'C']) {
    chat.sessions.set(sid, {
      session_id: sid, instance_id: 'test', authority_epoch: 4, agent_id: sid === 'B' ? 'coder' : null,
      revision: 1, execution_generation: 0, execution_state: 'idle'
    })
  }
  const read = (profile?: string, params = {}) => chat.rpc('subagent.roster', params, profile, scope)
  const awake = (count: number, updatedAt = Date.now()) =>
    queries.setQueryData(['jaeger', 'awake'], { running: 10, running_workers: count }, { updatedAt })
  return { api, chat, read, awake }
}

function worker(origin: string, index: number) {
  return {
    agent_id: 'sub_private-role_' + String(index).padStart(8, '0'), origin_session: origin, direct_session: 'B',
    role: 'private-role', title: 'private assignment', project: 'private project', read_only: true,
    started_at: 100 + index, finished_at: null, status: 'running'
  }
}

describe('Installed workbench worker roster', () => {
  it('makes no network reads without a fresh positive worker count, even during foreground work', async () => {
    const { api, read, awake } = fixture()
    expect(await read()).toEqual({ sessions: [] })
    awake(0)
    expect(await read()).toEqual({ sessions: [] })
    awake(1, Date.now() - 60000)
    expect(await read()).toEqual({ sessions: [] })
    expect(api).not.toHaveBeenCalled()
  })

  it('shares one read across profiles but only projects active, current, owned origins', async () => {
    const { api, read, awake, chat } = fixture()
    awake(5)
    chat.sessions.get('C')!.authority_epoch = 3
    api.mockResolvedValue({ ok: true, subagents: [
      worker('A', 1), worker('A', 2), worker('B', 3), worker('C', 4), worker('unknown', 5),
      { ...worker('A', 6), status: 'cancelled' }, { ...worker('A', 7), finished_at: 400 }
    ] })
    const [lead, coder] = await Promise.all([read(), read('coder')])
    expect(api).toHaveBeenCalledTimes(1)
    expect(api.mock.calls[0][0]).toBe('/v1/autonomy/subagents?view=workbench')
    expect(lead).toEqual({ sessions: [{ session_id: 'A', subagents: 2, background: 0, tasks: [1, 2].map(i => ({
      subagent_id: '0000000' + i, goal: 'Read-only worker', started_at: 100 + i, status: 'running'
    })) }] })
    expect(coder).toMatchObject({ sessions: [{ session_id: 'B', subagents: 1 }] })
    expect(JSON.stringify(coder)).not.toContain('private')
    expect(await read('default', { profile: 'coder' })).toEqual({ sessions: [] })
    awake(0)
    expect(await read()).toEqual({ sessions: [] })
    expect(api).toHaveBeenCalledTimes(1)
  })

  it('drops deleted origins while a read is pending and propagates permission failures', async () => {
    const { api, read, awake, chat } = fixture()
    awake(1)
    api.mockResolvedValueOnce({ ok: true, subagents: [worker('A', 1)] })
    const pending = read()
    chat.sessions.delete('A')
    expect(await pending).toEqual({ sessions: [] })
    api.mockRejectedValueOnce(new Error('Access denied'))
    await expect(read()).rejects.toThrow('Access denied')
  })
})
