import { afterEach, expect, it, vi } from 'vitest'

import type { WorkbenchChat } from './workbench-chat'
import { WorkbenchHttp } from './workbench-http'
import { localToolCounts } from './workbench-diagnostics'

afterEach(() => vi.unstubAllGlobals())

it('returns recent event headings only, limited and searchable without private payloads', async () => {
  const api = vi.fn(async () => ({
    available: true,
    events: ['system.start', 'mcp.ready', 'mcp.failed'].map((event, seq) => ({ event, seq, timestamp: 1700000000, payload: 'private' }))
  }))
  const url = new URL('https://test/api/logs?lines=1&search=mcp')
  const result = await new WorkbenchHttp(api as never, {} as WorkbenchChat).handle(new Request(url), url)
  const data = await result.json()
  expect(data.lines).toHaveLength(1)
  expect(data.lines[0]).toContain('mcp.failed')
  expect(data.lines[0]).not.toContain('private')
  expect(api.mock.calls[0][0]).toContain('summary=1')
})

it('keeps unavailable event feeds distinct from empty feeds', async () => {
  const url = new URL('https://test/api/logs')
  const read = (available: boolean) => new WorkbenchHttp((async () => ({ available, events: [] })) as never, {} as WorkbenchChat)
    .handle(new Request(url), url)
  await expect(read(false)).rejects.toThrow(/unavailable/i)
  expect(await (await read(true)).json()).toMatchObject({ lines: [] })
})

it('scopes tool usage, rejects missing totals, and accepts a genuine empty result', async () => {
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json({ days: 30, profile: 'bot A', tools: [{ tool: 'mcp__local__read', count: 3 }] }))
    .mockResolvedValueOnce(Response.json({ days: 30, profile: 'bot A', tools: [] }))
    .mockResolvedValueOnce(Response.json({ days: 30, profile: 'default', tools: [] }))
    .mockResolvedValueOnce(Response.json({ days: 30, profile: 'bot A' }))
  vi.stubGlobal('window', { fetch: fetcher, __JAEGER_WORKBENCH__: true })
  const read = () => localToolCounts(30, { connectionId: 'local', profile: 'bot A' })
  expect(await read()).toEqual({ mcp__local__read: 3 })
  expect(fetcher.mock.calls[0][0]).toBe('/v1/tools/usage?days=30&profile=bot+A')
  expect(await read()).toEqual({})
  await expect(read()).rejects.toThrow(/unavailable/i)
  await expect(read()).rejects.toThrow(/unavailable/i)
  expect(localToolCounts(30, { connectionId: 'remote' })).toBeUndefined()
})
