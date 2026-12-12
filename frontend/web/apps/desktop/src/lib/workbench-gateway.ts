import { gatewayApi, type Fields, jsonResponse, WorkbenchRequestError } from './workbench-backend'
import { WorkbenchChat } from './workbench-chat'
import { WorkbenchHttp } from './workbench-http'
import type { RosterScope } from './workbench-roster'

/** Adapt the workbench's existing browser transport to the one Gateway authority. */
export function installWorkbenchGateway(queries?: RosterScope['queries']) {
  const fetcher = window.fetch.bind(window)
  const NativeWebSocket = window.WebSocket
  const api = gatewayApi(fetcher)
  const sockets = new Set<WorkbenchSocket>()
  const sendEvent = (frame: Fields) => {
    for (const socket of sockets) socket.message(frame)
  }
  const chat = new WorkbenchChat(NativeWebSocket, api, sendEvent, () => {
    for (const socket of sockets) socket.close(1012, 'The Jaeger Gateway disconnected')
  })
  const http = new WorkbenchHttp(api, chat)

  class WorkbenchSocket extends EventTarget {
    private rosterScope?: RosterScope
    readonly CONNECTING = 0
    readonly OPEN = 1
    readonly CLOSING = 2
    readonly CLOSED = 3
    readonly bufferedAmount = 0
    readonly extensions = ''
    readonly protocol = ''
    binaryType: BinaryType = 'blob'
    readyState = this.CONNECTING
    onopen: ((event: Event) => unknown) | null = null
    onerror: ((event: Event) => unknown) | null = null
    onmessage: ((event: MessageEvent) => unknown) | null = null
    onclose: ((event: CloseEvent) => unknown) | null = null

    constructor(readonly url: string, private readonly profile: string | null) {
      super()
      void chat.gateway.request('runtime.describe', {}).then(runtime => {
        if (this.readyState !== this.CONNECTING) return
        if (queries) this.rosterScope = { queries, instance_id: runtime.instance_id, authority_epoch: runtime.authority_epoch }
        this.readyState = this.OPEN
        sockets.add(this)
        const open = new Event('open')
        this.onopen?.(open)
        this.dispatchEvent(open)
        this.message({ jsonrpc: '2.0', method: 'event', params: { type: 'gateway.ready', payload: {
          replay_epoch: String(runtime.authority_epoch), resumed_handshake: true, session_authority: true,
          heartbeat: true, change_events: true, gateway_version: runtime.gateway_version,
          skin: { name: 'default', branding: { agent_name: 'Jaeger', title: 'Jaeger' } }
        } } })
      }, () => {
        if (this.readyState !== this.CONNECTING) return
        const error = new Event('error')
        this.onerror?.(error)
        this.dispatchEvent(error)
        this.close(1012, 'Could not reach the Jaeger Gateway')
      })
    }

    message(frame: Fields) {
      if (this.readyState !== this.OPEN) return
      const event = new MessageEvent('message', { data: JSON.stringify(frame) })
      this.onmessage?.(event)
      this.dispatchEvent(event)
    }

    send(raw: string) {
      if (this.readyState !== this.OPEN) throw new Error('The Jaeger Gateway is disconnected.')
      const frame = JSON.parse(raw) as { id?: string | number; method?: string; params?: Fields; result?: Fields; error?: Fields }
      if (!frame.method) {
        if (typeof frame.id === 'string' && frame.id.startsWith('workbench:') && frame.result) {
          void chat.respond(frame.id.slice('workbench:'.length), frame.result).catch(() => {
            this.close(1012, 'The Gateway did not confirm the response. Reconnecting to refresh the request.')
          })
        }
        return
      }
      const method = frame.method
      const params = frame.params ?? {}
      void chat.rpc(method, params, this.profile, this.rosterScope).then(result => result === undefined ? http.rpc(method, params) : result).then(
        result => {
          if (frame.id !== undefined) this.message({ jsonrpc: '2.0', id: frame.id, result })
        }, error => {
          if (frame.id !== undefined) this.message({ jsonrpc: '2.0', id: frame.id, error: {
            code: error instanceof WorkbenchRequestError && error.status === 501 ? -32601 : -32000,
            message: error instanceof Error ? error.message : 'The Jaeger Gateway did not complete the request.'
          } })
        }
      )
    }

    close(code = 1000, reason = '') {
      if (this.readyState === this.CLOSED) return
      this.readyState = this.CLOSED
      sockets.delete(this)
      const close = new CloseEvent('close', { code, reason, wasClean: code === 1000 })
      this.onclose?.(close)
      this.dispatchEvent(close)
    }
  }

  const globals = window as Window & {
    __JAEGER_WORKBENCH__?: boolean
    __JAEGER_AUTH_REQUIRED__?: boolean
    __JAEGER_UI_SURFACE__?: string
    __JAEGER_DASHBOARD_PROFILE__?: string
    __JAEGER_BASE_PATH__?: string
    __JAEGER_ACCOUNT_AVAILABLE__?: boolean
  }
  globals.__JAEGER_WORKBENCH__ = true
  globals.__JAEGER_AUTH_REQUIRED__ = true
  globals.__JAEGER_UI_SURFACE__ = 'webapp'
  globals.__JAEGER_DASHBOARD_PROFILE__ = 'default'
  globals.__JAEGER_BASE_PATH__ = ''
  globals.__JAEGER_ACCOUNT_AVAILABLE__ = false

  // Preserve the existing portal design and local preferences on first launch.
  try {
    const defaults = {
      'hermes.desktop.guidance.v1': JSON.stringify({ renameSplash: 'not_applicable', firstTimeSplash: 'seen',
        usageStatsOffer: 'cleared', developerViewOffer: 'accepted' }),
      'hermes.desktop.portalStatusBar.v1': 'true'
    }
    for (const [key, value] of Object.entries(defaults)) {
      if (window.localStorage.getItem(key) === null) window.localStorage.setItem(key, value)
    }
  } catch {
    // A private window may disallow local storage. Gateway sessions remain usable.
  }

  window.fetch = async (input, init) => {
    const raw = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    const url = new URL(raw, window.location.href)
    if (url.origin !== window.location.origin || !url.pathname.startsWith('/api/')) return fetcher(input, init)
    try {
      return await http.handle(new Request(input instanceof Request ? input : url, init), url)
    } catch (error) {
      return jsonResponse({ error: error instanceof Error ? error.message : 'The Jaeger Gateway is unavailable.' },
        error instanceof WorkbenchRequestError ? error.status : 502)
    }
  }
  const Adapter = function (url: string | URL, protocols?: string | string[]) {
    const socketUrl = new URL(url, window.location.href)
    const localProtocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    if (socketUrl.protocol === localProtocol && socketUrl.host === location.host && socketUrl.pathname === '/api/ws') {
      return new WorkbenchSocket(socketUrl.href, socketUrl.searchParams.get('profile'))
    }
    return protocols === undefined ? new NativeWebSocket(url) : new NativeWebSocket(url, protocols)
  }
  Object.setPrototypeOf(Adapter, NativeWebSocket)
  Adapter.prototype = NativeWebSocket.prototype
  window.WebSocket = Adapter as unknown as typeof WebSocket
}
