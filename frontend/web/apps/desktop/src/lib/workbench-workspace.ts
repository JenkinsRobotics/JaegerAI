import { type GatewayApi, unsupported, WorkbenchRequestError } from './workbench-backend'

// Project grants live at the Gateway. A session id, renderer profile, scan root or
// saved connection in the browser must never expand their scope.
const reads = new Set([
  'fs/default-cwd', 'fs/list', 'fs/read-text', 'fs/read-data-url', 'fs/stat', 'fs/git-root',
  'git/status', 'git/branches', 'git/base-branches', 'git/worktrees', 'git/file-diff',
  'git/review/list', 'git/review/diff', 'git/review/rev-parse'
])

export function workspaceRequest(api: GatewayApi, path: string, query: URLSearchParams, method: string): Promise<unknown> {
  if (method !== 'GET') {
    throw new WorkbenchRequestError('The local workspace browser is read-only. No changes were made.')
  }
  if (path === '/api/chat/workspaces') return api('/v1/workspace/projects')
  if (path === '/api/git/github-pr' || path === '/api/git/review/ship-info') {
    return Promise.resolve({ ghReady: false, pr: null })
  }
  const route = path.slice('/api/'.length)
  if (!reads.has(route)) return unsupported('This workspace action')
  const params = new URLSearchParams()
  for (const key of ['path', 'file', 'scope', 'base', 'staged', 'ref']) {
    const value = query.get(key)
    if (value !== null) params.set(key, value)
  }
  return api(`/v1/workspace/${route}${params.size ? '?' + params.toString() : ''}`)
}
