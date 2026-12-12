// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'

import { pickWorkbenchDirectories } from './mac-project'
import type { GatewayApi } from './workbench-backend'

const root = '/work/Space ü'
const project = root + '/一 #&'
const read = vi.fn(async (path: string) => {
  if (path === '/v1/workspace/fs/default-cwd') return { cwd: root }
  if (path === '/v1/workspace/fs/list?path=' + encodeURIComponent(project)) return { entries: [] }
  throw new Error('Project unavailable')
})
const api = read as GatewayApi
const fallback = vi.fn(async () => [project])

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

it('returns only approved folders and passes no renderer path to the Mac picker', async () => {
  const postMessage = vi.fn(async () => [project, project])
  vi.stubGlobal('webkit', { messageHandlers: { jaegerProject: { postMessage } } })
  expect(await pickWorkbenchDirectories(api, true, fallback)).toEqual([project])
  expect(postMessage).toHaveBeenCalledWith({ multiple: true })
  expect(fallback).not.toHaveBeenCalled()
  expect(read).toHaveBeenCalledWith('/v1/workspace/fs/list?path=' + encodeURIComponent(project))
})

it('keeps cancellation inert and checks browser fallback selections', async () => {
  expect(await pickWorkbenchDirectories(api, false, async () => [])).toEqual([])
  expect(read).not.toHaveBeenCalled()
  expect(await pickWorkbenchDirectories(api, false, fallback)).toEqual([project])
})

it.each(['/work/Space ü-other', '/work/read-only', root + '/../elsewhere', root + '/missing'])(
  'rejects an outside, unavailable or invalid project %s before binding', async path => {
    await expect(pickWorkbenchDirectories(api, false, async () => [path])).rejects.toThrow()
  }
)
