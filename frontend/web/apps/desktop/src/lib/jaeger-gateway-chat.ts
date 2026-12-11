import {
  JAEGER_GATEWAY_WS_PATH,
  type GatewayEventMap,
  type JsonRpcEventFrame,
  type JsonRpcResponseFrame,
  type RpcMethods
} from './jaeger-gateway-contract.generated'

export type ChatGatewayEvent = {
  [Name in keyof GatewayEventMap]: JsonRpcEventFrame<Name>['params']
}[keyof GatewayEventMap]

type Pending = {
  resolve: (result: unknown) => void
  reject: (error: Error) => void
  timer: number
}

// One canonical connection per workbench. Requests are never retried after send:
// the Gateway may already have admitted a turn even if the reply was lost.
export class JaegerGatewayChat {
  private socket: WebSocket | undefined
  private ready: Promise<WebSocket> | undefined
  private readonly pending = new Map<string, Pending>()
  private readonly clientId = crypto.randomUUID()

  constructor(
    private readonly WebSocketType: typeof WebSocket,
    private readonly onEvent: (event: ChatGatewayEvent) => void,
    private readonly onDisconnect?: () => void
  ) {}

  async request<Method extends keyof RpcMethods>(
    method: Method,
    params: RpcMethods[Method]['params']
  ): Promise<RpcMethods[Method]['result']> {
    const socket = await (this.ready ??= this.connect())
    return this.send(socket, method, params)
  }

  private connect(): Promise<WebSocket> {
    const url = new URL(JAEGER_GATEWAY_WS_PATH, window.location.origin)
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
    const socket = new this.WebSocketType(url)
    this.socket = socket

    return new Promise((resolve, reject) => {
      const deadline = window.setTimeout(() => socket.close(), 10_000)
      let connected = false

      socket.addEventListener('message', ({ data }) => {
        let frame: JsonRpcResponseFrame | { method: 'event'; params: ChatGatewayEvent }
        try {
          frame = JSON.parse(String(data))
        } catch {
          socket.close(1002, 'Invalid Gateway response')
          return
        }
        if ('method' in frame) {
          if (frame.method === 'event') this.onEvent(frame.params)
          return
        }
        const pending = this.pending.get(frame.id)
        if (!pending) return
        this.pending.delete(frame.id)
        window.clearTimeout(pending.timer)
        if (frame.error) pending.reject(new Error(frame.error.message))
        else pending.resolve(frame.result)
      })

      socket.addEventListener('close', () => {
        window.clearTimeout(deadline)
        const error = new Error('The Jaeger Gateway connection closed.')
        if (this.socket === socket) {
          this.ready = undefined
          this.socket = undefined
          for (const pending of this.pending.values()) {
            window.clearTimeout(pending.timer)
            pending.reject(error)
          }
          this.pending.clear()
          if (connected) this.onDisconnect?.()
        }
        reject(error)
      }, { once: true })

      socket.addEventListener('open', () => {
        window.clearTimeout(deadline)
        void this.send(socket, 'client.hello', {
          client_id: this.clientId,
          source: 'web',
          supports_server_requests: false
        }).then(() => {
          connected = true
          resolve(socket)
        }, error => {
          socket.close()
          reject(error)
        })
      }, { once: true })
    })
  }

  private send<Method extends keyof RpcMethods>(
    socket: WebSocket,
    method: Method,
    params: RpcMethods[Method]['params']
  ): Promise<RpcMethods[Method]['result']> {
    if (socket.readyState !== this.WebSocketType.OPEN) {
      return Promise.reject(new Error('The Jaeger Gateway is disconnected.'))
    }
    const id = crypto.randomUUID()
    return new Promise((resolve, reject) => {
      const timer = window.setTimeout(() => {
        this.pending.delete(id)
        reject(new Error('The Jaeger Gateway did not respond. Reopen the chat to check its state.'))
      }, 15_000)
      this.pending.set(id, {
        resolve: result => resolve(result as RpcMethods[Method]['result']),
        reject,
        timer
      })
      try {
        socket.send(JSON.stringify({ jsonrpc: '2.0', id, method, params }))
      } catch (error) {
        window.clearTimeout(timer)
        this.pending.delete(id)
        reject(error)
      }
    })
  }
}
