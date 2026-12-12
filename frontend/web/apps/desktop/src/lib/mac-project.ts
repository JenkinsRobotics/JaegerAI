import { type GatewayApi, WorkbenchRequestError } from './workbench-backend'

interface FolderBridge {
  webkit?: { messageHandlers?: { jaegerProject?: { postMessage: (options: { multiple: boolean }) => Promise<unknown> } } }
}

// The picker supplies a candidate only. Read grants can be browsed in the file
// tree, but they cannot be promoted to tool workspaces by a folder selection.
export async function pickWorkbenchDirectories(
  api: GatewayApi, multiple: boolean, fallback: () => Promise<string[]>
): Promise<string[]> {
  const picker = (window as Window & FolderBridge).webkit?.messageHandlers?.jaegerProject
  const paths: unknown = picker ? await picker.postMessage({ multiple }) : await fallback()
  if (!Array.isArray(paths) || (!multiple && paths.length > 1)) {
    throw new WorkbenchRequestError('The folder picker did not return a valid selection.')
  }
  if (paths.length === 0) return []
  const { cwd } = await api<{ cwd: string }>('/v1/workspace/fs/default-cwd')
  const selected = new Set<string>()
  for (const path of paths) {
    if (typeof path !== 'string' || !cwd || (path !== cwd && !path.startsWith(cwd + '/')) ||
      path.split('/').some(part => part === '..' || part === '.') || path !== path.trim()) {
      throw new WorkbenchRequestError('Choose a folder inside the configured workspace. Read-only projects are for browsing.', 403)
    }
    if (!selected.has(path)) {
      await api('/v1/workspace/fs/list?path=' + encodeURIComponent(path))
      selected.add(path)
    }
  }
  return [...selected]
}
