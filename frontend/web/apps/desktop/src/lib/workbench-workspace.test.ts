import { describe, expect, it, vi } from 'vitest'
import { type GatewayApi, WorkbenchRequestError } from './workbench-backend'
import { WorkbenchChat } from './workbench-chat'
import { WorkbenchHttp } from './workbench-http'

const workbench = () => {
  const api = vi.fn(async (route: string) => ({ route }))
  const http = new WorkbenchHttp(api as GatewayApi, new WorkbenchChat(WebSocket, api as GatewayApi, vi.fn(), vi.fn()))
  return {
    api,
    request: async (path: string, method = 'GET') => {
      const url = new URL(path, 'http://localhost')
      return (await http.handle(new Request(url, { method }), url)).json()
    }
  }
}

describe('Gateway project reads', () => {
  it('routes discovery and review through the owner Gateway using a literal path', async () => {
    const { request } = workbench()
    expect(await request('/api/chat/workspaces?scan=1')).toEqual({ route: '/v1/workspace/projects' })
    expect(await request('/api/fs/default-cwd')).toEqual({ route: '/v1/workspace/fs/default-cwd' })
    const params = new URLSearchParams({ path: '/dev/A + B/樹', session_id: 'untrusted', token: 'never-forward' })
    for (const route of ['fs/list', 'fs/read-text', 'fs/read-data-url', 'fs/stat', 'fs/git-root',
      'git/status', 'git/branches', 'git/base-branches', 'git/worktrees', 'git/review/list']) {
      expect(await request('/api/' + route + '?' + params)).toEqual({
        route: '/v1/workspace/' + route + '?path=' + encodeURIComponent('/dev/A + B/樹').replaceAll('%20', '+')
      })
    }
    const query = 'path=%2Fdev&file=a%2Bb&scope=lastTurn&base=aaa&staged=false'
    expect(await request('/api/git/review/diff?' + query)).toEqual({ route: '/v1/workspace/git/review/diff?' + query })
    expect(await request('/api/git/review/rev-parse?path=%2Fdev&ref=HEAD')).toEqual({
      route: '/v1/workspace/git/review/rev-parse?path=%2Fdev&ref=HEAD'
    })
  })

  it('forwards no workspace writes, unknown endpoints or remote commands', async () => {
    const { api, request } = workbench()
    for (const path of ['/api/git/review/revert', '/api/git/review/push', '/api/fs/write-text']) {
      await expect(request(path, 'POST')).rejects.toBeInstanceOf(WorkbenchRequestError)
    }
    await expect(request('/api/git/config')).rejects.toMatchObject({ status: 501 })
    expect(api).not.toHaveBeenCalled()
  })
})
