import { gatewayApi } from './workbench-backend'

export const WORKBENCH_TERMINAL = '/v1/workspace/terminal'
export const TERMINAL_EXIT = '\u0000JAEGER_TERMINAL_EXIT:'

/** Mint a one-use ticket bound to the selected owner session and its project. */
export async function workbenchTerminalUrl(sessionId: () => string | null, cwd = '') {
  const selected = sessionId()
  if (!selected) throw new Error('Select an owner session before opening a terminal')
  const api = gatewayApi(window.fetch.bind(window))
  const { ticket } = await api<{ ticket: string }>(WORKBENCH_TERMINAL + '/ticket', 'POST', {
    session_id: selected, cwd
  })
  if (!ticket || sessionId() !== selected) throw new Error('The session changed. Open the terminal again')
  const url = new URL(WORKBENCH_TERMINAL, window.location.origin)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  url.searchParams.set('ticket', ticket)
  return url.href
}

/** Explicit Stop waits for the server to finish cleaning up the process group. */
export function stopWorkbenchTerminal(socket: WebSocket): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = window.setTimeout(() => {
      socket.onclose = null
      socket.close()
      reject(new Error('The Gateway did not confirm terminal cleanup'))
    }, 6000)

    socket.onclose = event => {
      window.clearTimeout(timer)
      if ((event.code === 1000 && event.reason === 'Stopped') || event.code === 4410) resolve()
      else reject(new Error(event.reason || 'Terminal cleanup could not be confirmed'))
    }
    socket.send('\u0000JAEGER_TERMINAL_STOP')
  })
}
