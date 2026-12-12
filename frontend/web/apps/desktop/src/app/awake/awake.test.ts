import { describe, expect, it } from 'vitest'

import { WorkbenchHttp } from '@/lib/workbench-http'
import type { WorkbenchChat } from '@/lib/workbench-chat'
import { modelOptions } from '@/lib/workbench-models'

import { sandHeight } from './sands'

describe('Awake and local workbench contracts', () => {
  it('accumulates lifetime by volume and never fills a pyramid', () => {
    const year = 365.25 * 86400
    expect(sandHeight(-1)).toBe(0)
    expect(sandHeight(0)).toBe(0)
    expect(1 - (1 - sandHeight(year)) ** 3).toBeCloseTo(0.5)
    expect(sandHeight(year * 100)).toBeGreaterThan(sandHeight(year))
    expect(sandHeight(year * 100)).toBeLessThan(1)
  })

  it('keeps the oMLX provider and Qwen checkpoint local', async () => {
    const id = 'omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp'
    const result = await modelOptions(async <T>() => ({ active: id, models: [{ id, provider: 'omlx_local' }] }) as T)
    expect(result.providers[0]).toMatchObject({ source: 'local', models: [id], is_current: true })
  })

  it('never returns the default project HEAD for another path', async () => {
    const routes: string[] = []
    const bridge = new WorkbenchHttp(async <T>(route: string) => {
      routes.push(route)
      const folder = new URL(route, 'http://localhost').searchParams.get('path')
      return { sha: folder === '/one' ? 'commit' : null } as T
    }, {} as WorkbenchChat)
    for (const path of ['/one', '/two']) {
      const url = new URL('http://localhost/api/git/review/rev-parse?ref=HEAD&path=' + path)
      const response = await bridge.handle(new Request(url), url)
      expect(await response.json()).toEqual({ sha: path === '/one' ? 'commit' : null })
    }
    expect(routes).toEqual([
      '/v1/workspace/git/review/rev-parse?path=%2Fone&ref=HEAD',
      '/v1/workspace/git/review/rev-parse?path=%2Ftwo&ref=HEAD'
    ])
  })
})
