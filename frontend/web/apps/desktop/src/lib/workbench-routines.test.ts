import { describe, expect, it, vi } from 'vitest'
import { type GatewayApi } from './workbench-backend'
import type { WorkbenchChat } from './workbench-chat'
import { WorkbenchHttp } from './workbench-http'

const path = '/v1/sessions/sess_jaeger_chat/jobs'
const job = {
  job_id: 'job_1234', session_id: 'sess_jaeger_chat', status: 'pending', prompt: 'Summarize work',
  name: 'Digest', due_at: 1900000000, timezone: 'America/Los_Angeles', workspace: '/projects/demo',
  cron_expr: '0 9 * * *', interval_s: null, profile: 'default'
}

function setup() {
  const api = vi.fn(async (url: string, method = 'GET', body?: Record<string, unknown>) => {
    if (method === 'GET') return { jobs: [job], timezone: job.timezone, workspace: job.workspace }
    if (body?.action === 'delete') return { ok: true, deleted: true, job_id: job.job_id }
    return { job: { ...job, status: body?.action === 'pause' ? 'paused' : 'pending' } }
  })
  const http = new WorkbenchHttp(api as GatewayApi, {} as WorkbenchChat)
  const request = async (suffix = '', method = 'GET', body?: unknown) => {
    const url = new URL('/api/cron/jobs' + suffix, 'http://localhost')
    return (await http.handle(new Request(url, { method, body: body ? JSON.stringify(body) : undefined }), url)).json()
  }
  return { api, request, http }
}

describe('Jaeger routines', () => {
  it('preserves owner, saved name, timezone, workspace and schedule through CRUD', async () => {
    const { api, request } = setup()
    const form = { prompt: job.prompt, name: job.name, schedule: job.cron_expr, deliver: 'local' }
    const created = await request('', 'POST', form)
    expect(created).toMatchObject({ id: job.job_id, name: 'Digest', state: 'scheduled', profile: 'default',
      schedule: { expr: job.cron_expr }, timezone: job.timezone, workspace: job.workspace })
    expect(api).toHaveBeenCalledWith(path + '?view=routines', 'POST', form)
    expect(await request('?profile=all')).toEqual([created])
    const id = '/' + job.job_id
    await request(id, 'PUT', { updates: { ...form, model: null, provider: null } })
    expect(api).toHaveBeenCalledWith(path + id + '/manage', 'POST', { action: 'edit', ...form })
    expect(await request(id + '/pause', 'POST')).toMatchObject({ state: 'paused', enabled: false })
    expect(await request(id + '/resume', 'POST')).toMatchObject({ state: 'scheduled', enabled: true })
    await request(id + '/cancel-schedule', 'POST')
    expect(api).toHaveBeenCalledWith(path + id + '/manage', 'POST', { action: 'cancel' })
    expect(await request(id, 'DELETE')).toMatchObject({ ok: true, deleted: true })
  })

  it('uses one Gateway owner for bot and workbench controls', async () => {
    const { http, api, request } = setup()
    await http.rpc('cron.manage', { action: 'create', message: 'Read a note', due_at: job.due_at })
    expect(api).toHaveBeenCalledWith(path + '?view=routines', 'POST',
      { prompt: 'Read a note', schedule: new Date(job.due_at * 1000).toISOString() })
    await http.rpc('cron.manage', { action: 'add', name: 'Digest', prompt: 'Summarize work', schedule: 'every 1h' })
    expect(api).toHaveBeenCalledWith(path + '?view=routines', 'POST', { name: 'Digest', prompt: 'Summarize work', schedule: 'every 1h' })
    expect(await http.rpc('cron.manage', { action: 'list' })).toMatchObject({ jobs: [{ id: job.job_id }], scoped: 'default' })
    await http.rpc('cron.manage', { action: 'pause', name: job.job_id })
    expect(api).toHaveBeenCalledWith(path + '/' + job.job_id + '/manage', 'POST', { action: 'pause' })
    api.mockClear()
    await expect(request('?profile=coder', 'POST', { prompt: 'test' })).rejects.toMatchObject({ status: 409 })
    await expect(request('', 'POST', { deliver: 'email' })).rejects.toMatchObject({ status: 409 })
    await expect(request('/job_1234/cancel', 'POST')).rejects.toMatchObject({ status: 409 })
    await expect(request('/job_1234/trigger', 'POST')).rejects.toMatchObject({ status: 409 })
    expect(await request('?profile=coder')).toEqual([])
    expect(api).not.toHaveBeenCalled()
  })
})
