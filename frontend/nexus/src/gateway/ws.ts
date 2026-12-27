import { FRAME_LIMIT } from './photo-budget.ts';
// JSON-RPC 2.0 over the gateway's canonical WebSocket (`/v1/rpc/ws`, protocol `jaeger-gateway-v1`).
//
// Wire rules read from `packages/jaeger-gateway/src/jaeger_gateway/routes_canonical_ws.py`:
//  - every client call is `{jsonrpc, id, method, params}`; every reply is `{jsonrpc, id, result}` or
//    `{jsonrpc, id, error: {code, message, field_path?}}` (`routes_canonical_ws.py:766-789`).
//  - every push is `{jsonrpc: "2.0", method: "event", params: {event, seq, session_id, authority_epoch,
//    execution_generation, timestamp_ms, payload}}` (`canonical_ws_events.py:31-39,79`).
//  - on connect the server first pushes `gateway.ready` (`routes_canonical_ws.py:721-743`).
//  - the socket subscribes to a session inside `session.resume` / `prompt.submit`; there is no unsubscribe,
//    so events for a previously opened session keep arriving and must be filtered by the caller.
//
// Reconnect: after a drop the socket waits a growing delay, opens again, runs `client.hello`, then calls
// `onResumed` so the owner can re-open its session (the gateway replays the active run from its first
// event on `session.resume` with `after_seq: 0`, `stream.py:241-249`).

import { asWireEvent, GatewayRpcError, type WireEvent } from './types.ts';

export type ConnectionState = 'connecting' | 'open' | 'closed';

export interface RpcSocketOptions {
  /** Full `ws://` or `wss://` URL of `/v1/rpc/ws`. */
  url: string;
  /** Stable client id sent in `client.hello`. */
  clientId: string;
  /** Called for every pushed event (`method: "event"`), including `gateway.ready`. */
  onEvent: (event: WireEvent) => void;
  /** Called on every connection state change. */
  onState: (state: ConnectionState) => void;
  /** Called after a drop was repaired and `client.hello` succeeded again. */
  onResumed?: () => void;
  reconnect?: boolean;
  reconnectDelaysMs?: number[];
  requestTimeoutMs?: number;
  connectTimeoutMs?: number;
  /** Builds the WebSocket; defaults to the global one (browsers and Node 22+). */
  createSocket?: (url: string) => WebSocketLike;
}

/** Any event-handler shape, so both the DOM WebSocket and a test double fit. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Handler = ((...args: any[]) => unknown) | null;

/** The subset of the browser WebSocket this layer uses, so tests may inject one. */
export interface WebSocketLike {
  readonly readyState: number;
  onopen: Handler;
  onmessage: Handler;
  onclose: Handler;
  onerror: Handler;
  close(code?: number, reason?: string): void;
  send(data: string): void;
}

const nativeSocket = (url: string): WebSocketLike => new WebSocket(url) as unknown as WebSocketLike;

const OPEN = 1;
const DEFAULT_DELAYS = [250, 500, 1000, 2000, 4000, 8000];

type Pending = { method: string; resolve: (value: unknown) => void; reject: (error: Error) => void; timer: ReturnType<typeof setTimeout> };

type RpcFrame = {
  jsonrpc?: string;
  id?: string | number | null;
  method?: string;
  params?: unknown;
  result?: unknown;
  error?: { code?: number | string; message?: string; field_path?: string } | null;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

export function toWebSocketUrl(origin: string): string {
  const base = origin.replace(/\/+$/, '');
  if (/^wss?:\/\//i.test(base)) return base;
  return base.replace(/^http/i, 'ws') + '/v1/rpc/ws';
}

export class RpcTimeoutError extends Error {}

export class RpcSocket {
  private readonly opts: RpcSocketOptions;
  private socket: WebSocketLike | null = null;
  private closedByUser = false;
  private nextId = 1;
  private readonly pending = new Map<string, Pending>();
  private attempt = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private connecting: Promise<void> | null = null;
  private handshakeDone = false;
  private abortConnect: ((error: Error) => void) | null = null;
  private droppedOnce = false;
  private readonly delays: number[];

  // No parameter properties: node runs `.ts` with type stripping, which rejects them.
  constructor(opts: RpcSocketOptions) {
    this.opts = opts;
    this.delays = opts.reconnectDelaysMs && opts.reconnectDelaysMs.length ? opts.reconnectDelaysMs : DEFAULT_DELAYS;
  }

  /** True while a socket is open and the handshake finished. */
  get isOpen(): boolean {
    return this.handshakeDone && this.socket !== null && this.socket.readyState === OPEN;
  }

  get reconnecting(): boolean {
    return this.reconnectTimer !== null;
  }

  /** Opens the socket (and runs `client.hello`) unless it is already open. Rejects if the gateway is unreachable. */
  connect(): Promise<void> {
    if (this.isOpen) return Promise.resolve();
    if (this.connecting) return this.connecting;
    this.connecting = this.openOnce()
      .finally(() => {
        this.connecting = null;
      });
    return this.connecting;
  }

  /** Closes the socket and stops reconnecting. Pending calls are rejected. */
  close(): void {
    this.closedByUser = true;
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    const socket = this.socket;
    this.socket = null;
    this.handshakeDone = false;
    const abort = this.abortConnect;
    this.abortConnect = null;
    if (socket) {
      detach(socket);
      try {
        socket.close(1000, 'client closed');
      } catch {
        // already closed
      }
    }
    this.failPending(new Error('Gateway connection closed'));
    abort?.(new Error('Gateway connection closed'));
    this.opts.onState('closed');
  }

  /** Sends a JSON-RPC call and resolves with its `result`. */
  request<T = unknown>(method: string, params: Record<string, unknown> = {}): Promise<T> {
    const socket = this.socket;
    if (!socket || socket.readyState !== OPEN) {
      return Promise.reject(new Error('Gateway WebSocket is not open'));
    }
    const id = String(this.nextId++);
    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new RpcTimeoutError(`Gateway did not answer ${method} within ${this.opts.requestTimeoutMs ?? 15000}ms`));
      }, this.opts.requestTimeoutMs ?? 15000);
      this.pending.set(id, { method, resolve: (value) => resolve(value as T), reject, timer });
      try {
        const frame = JSON.stringify({ jsonrpc: '2.0', id, method, params });
        if (method === 'prompt.submit' && new TextEncoder().encode(frame).length >= FRAME_LIMIT) {
          throw Error('Message exceeds the gateway limit. Shorten the text or remove attachments.');
        }
        socket.send(frame);
      } catch (error) {
        clearTimeout(timer);
        this.pending.delete(id);
        reject(error instanceof Error ? error : new Error(String(error)));
      }
    });
  }

  private openOnce(): Promise<void> {
    return new Promise<void>((resolve, reject) => {
      let settled = false;
      let opened = false; // the handshake finished on this socket
      const settle = (error?: Error) => {
        if (settled) return;
        settled = true;
        if (this.abortConnect === abortFn) this.abortConnect = null;
        clearTimeout(connectTimer);
        if (error) reject(error);
        else resolve();
      };
      const abortFn = (err: Error) => settle(err);
      this.abortConnect = abortFn;
      this.handshakeDone = false;
      const socket = this.opts.createSocket ? this.opts.createSocket(this.opts.url) : nativeSocket(this.opts.url);
      this.socket = socket;
      this.opts.onState('connecting');
      const connectTimer = setTimeout(() => {
        settle(new Error('Gateway WebSocket connect timed out'));
        try {
          socket.close();
        } catch {
          // ignore
        }
      }, this.opts.connectTimeoutMs ?? 10000);
      socket.onerror = () => {
        // Some runtimes (node's undici) report a failed connect as `error` and only fire `close` a second
        // later. Before the handshake, treat the error as the drop right away so the retry is not delayed.
        if (opened || this.socket !== socket) return;
        this.socket = null;
        this.handshakeDone = false;
        this.failPending(new Error('Gateway WebSocket failed to connect'));
        this.opts.onState('closed');
        settle(new Error('Gateway WebSocket failed to connect'));
        try {
          socket.close();
        } catch {
          // ignore
        }
        if (!this.closedByUser && this.opts.reconnect !== false) this.scheduleReconnect();
      };
      socket.onmessage = (message: { data: unknown }) => {
        if (typeof message.data === 'string') this.onFrame(message.data);
      };
      socket.onclose = (event: { code?: number; reason?: string }) => {
        if (this.socket !== socket) return;
        this.socket = null;
        this.handshakeDone = false;
        this.failPending(new Error('Gateway WebSocket closed'));
        this.opts.onState('closed');
        settle(new Error(`Gateway WebSocket closed before opening (${event?.code ?? 'no code'})`));
        if (!this.closedByUser && this.opts.reconnect !== false) this.scheduleReconnect();
      };
      socket.onopen = () => {
        this.handshake(socket)
          .then(() => {
            if (this.socket !== socket) return settle(new Error('Gateway WebSocket was replaced'));
            opened = true;
            this.handshakeDone = true;
            this.attempt = 0;
            const resumed = this.droppedOnce;
            this.droppedOnce = false;
            this.opts.onState('open');
            settle();
            if (resumed) this.opts.onResumed?.();
          })
          .catch((error: unknown) => {
            try {
              socket.close();
            } catch {
              // ignore
            }
            settle(error instanceof Error ? error : new Error(String(error)));
          });
      };
    });
  }

  private async handshake(socket: WebSocketLike): Promise<void> {
    // `client.hello` (`routes_canonical_ws.py:258-285`): no watermarks, so nothing is subscribed here;
    // the open session is re-subscribed by the owner's `session.resume` to get the full active-run replay.
    try {
      await this.request('client.hello', {
        client_id: this.opts.clientId,
        source: 'web',
        supports_server_requests: true,
        watermarks: {},
      });
    } catch (error) {
      // The handshake is informational; a gateway that refuses it still speaks the rest of the protocol.
      // A dropped socket, however, fails the connect like any other drop.
      if (this.socket !== socket || socket.readyState !== OPEN) throw error;
    }
  }

  private scheduleReconnect(): void {
    if (this.reconnectTimer || this.closedByUser) return;
    this.droppedOnce = true;
    const delay = this.delays[Math.min(this.attempt, this.delays.length - 1)];
    this.attempt += 1;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      // A direct `connect()` in the meantime already opened (or is opening) the socket.
      if (this.closedByUser || this.isOpen || this.connecting) return;
      this.openOnce().catch(() => {
        // A refused connect fires `onclose`, which already scheduled the next attempt; make sure one is queued.
        this.scheduleReconnect();
      });
    }, delay);
  }

  private failPending(error: Error): void {
    for (const entry of this.pending.values()) {
      clearTimeout(entry.timer);
      entry.reject(new Error(`${error.message} (${entry.method} unanswered)`));
    }
    this.pending.clear();
  }

  private onFrame(data: string): void {
    let frame: RpcFrame;
    try {
      frame = JSON.parse(data) as RpcFrame;
    } catch {
      return;
    }
    if (!isRecord(frame)) return;
    if (typeof frame.method === 'string') {
      if (frame.method === 'event') {
        const event = asWireEvent(frame.params);
        if (event) this.opts.onEvent(event);
        return;
      }
      if (frame.id !== undefined && frame.id !== null) {
        // A server->client request (approval.request / clarify.request). This gateway delivers those as
        // `request.open` events instead; answer with a JSON-RPC error so the server is not left waiting.
        const socket = this.socket;
        if (socket && socket.readyState === OPEN) {
          socket.send(JSON.stringify({ jsonrpc: '2.0', id: frame.id, error: { code: -32601, message: `Unsupported server request: ${frame.method}` } }));
        }
        return;
      }
      return;
    }
    if (frame.id === undefined || frame.id === null) return;
    const entry = this.pending.get(String(frame.id));
    if (!entry) return;
    this.pending.delete(String(frame.id));
    clearTimeout(entry.timer);
    if (frame.error) {
      entry.reject(new GatewayRpcError(frame.error.message ?? 'Gateway error', frame.error.code, frame.error.field_path));
      return;
    }
    entry.resolve(frame.result);
  }
}

function detach(socket: WebSocketLike): void {
  socket.onopen = null;
  socket.onmessage = null;
  socket.onclose = null;
  socket.onerror = null;
}
