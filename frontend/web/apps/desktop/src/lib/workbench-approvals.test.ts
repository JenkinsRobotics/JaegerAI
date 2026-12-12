// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

import { CanonicalDesktopProtocol } from '@/api/canonical-protocol'
import { $localApprovals, setApprovalModeForProfile, syncApprovalModeForProfile } from '@/store/approval-mode'
import { $confirmRequest, settleConfirm } from '@/store/confirm'
import type { GatewayApi } from './workbench-backend'
import { WorkbenchChat } from './workbench-chat'
import { WorkbenchHttp } from './workbench-http'

function workbench(initial = 'ask_on_write') {
  let mode = initial
  const api = vi.fn(async (_path: string, method = 'GET', body?: { autonomy_mode: string }) => {
    if (method === 'PUT' && body) mode = body.autonomy_mode
    return { ok: true, autonomy_mode: mode, modes: [] }
  })
  const chat = new WorkbenchChat(WebSocket, api as GatewayApi, vi.fn(), vi.fn())
  const http = new WorkbenchHttp(api as GatewayApi, chat)
  const protocol = new CanonicalDesktopProtocol()
  const request = async (method: string, params: Record<string, unknown> = {}) => {
    const frame = protocol.prepare(method, params)
    return (await chat.rpc(method, frame)) ?? http.rpc(method, frame)
  }
  return { api, request }
}

afterEach(() => {
  vi.unstubAllGlobals()
  settleConfirm(false)
  $localApprovals.set({ disabled: [] })
})

describe('local Gateway permissions', () => {
  it.each([
    ['ask_on_write', 'manual'], ['auto_accept_edits', 'edits'],
    ['workspace_sandbox', 'smart'], ['full_access', 'off']
  ])('reads %s and writes only an explicitly confirmed Gateway change', async (id, value) => {
    const { api, request } = workbench(id)
    const params = { key: 'approvals.mode', scope: 'gateway' }
    expect(await request('config.get', params)).toMatchObject({ value, scope: 'gateway' })
    await expect(request('config.set', { ...params, value })).rejects.toThrow('Confirm')
    await expect(request('config.set', { ...params, value, confirmed: true, profile: 'other' })).rejects.toThrow('Confirm')
    await expect(request('config.set', { ...params, value: 'invalid', confirmed: true })).rejects.toThrow('Confirm')
    expect(api).toHaveBeenCalledTimes(1)
    expect(await request('config.set', { ...params, value, confirmed: true })).toMatchObject({ value, scope: 'gateway' })
    expect(api).toHaveBeenLastCalledWith('/v1/execution-mode', 'PUT', { autonomy_mode: id })
  })

  it('does not claim a mode if the Gateway rejects a change or responds with a different value', async () => {
    vi.stubGlobal('__JAEGER_WORKBENCH__', true)
    const { api, request } = workbench()
    await syncApprovalModeForProfile(request, 'default')
    api.mockResolvedValueOnce({ ok: true, autonomy_mode: 'ask_on_write', modes: [] })
    const attempt = setApprovalModeForProfile(request, 'default', 'off')
    await vi.waitFor(() => expect($confirmRequest.get()).toBeTruthy())
    expect($localApprovals.get().mode).toBe('manual')
    settleConfirm(true)
    await expect(attempt).rejects.toThrow('did not confirm')
    expect($localApprovals.get().mode).toBe('manual')
    expect(api).toHaveBeenLastCalledWith('/v1/execution-mode')
  })

  it('keeps unknown, unavailable and disabled modes from being selected', async () => {
    vi.stubGlobal('__JAEGER_WORKBENCH__', true)
    const { request } = workbench('unrecognized')
    await expect(syncApprovalModeForProfile(request, 'default')).rejects.toThrow('did not confirm')
    expect($localApprovals.get().mode).toBeUndefined()
    $localApprovals.set({ mode: 'smart', disabled: ['off'] })
    await expect(setApprovalModeForProfile(request, 'default', 'off')).rejects.toThrow('unavailable')
    expect($confirmRequest.get()).toBeNull()
  })
})
