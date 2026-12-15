// A tiny RFC 6455 WebSocket server on node's `http` module, used by the gateway tests to stand in for
// the gateway's `/v1/rpc/ws` endpoint. No packages: the handshake (SHA-1 of the key) and the frame
// codec (text, close, ping/pong, masking) are done here.
//
// Run: npm test (node --test).

import { createHash } from 'node:crypto';
import { createServer, type IncomingMessage, type Server } from 'node:http';
import type { Duplex } from 'node:stream';

const GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11';

export type FakeFrame = Record<string, unknown> & { id?: string | number | null; method?: string; params?: unknown };

/** One connected client socket, seen from the fake server. */
export class FakeClient {
  private readonly socket: Duplex;
  private readonly onFrame: (frame: FakeFrame, client: FakeClient) => void;
  private buffer: Buffer;
  private closed = false;

  constructor(socket: Duplex, initial: Buffer, onFrame: (frame: FakeFrame, client: FakeClient) => void) {
    this.socket = socket;
    this.onFrame = onFrame;
    this.buffer = initial;
    socket.on('data', (chunk: Buffer) => {
      this.buffer = Buffer.concat([this.buffer, chunk]);
      this.parse();
    });
    this.parse();
  }

  /** Sends a JSON frame to the client (text frame, unmasked, as a server must). */
  send(frame: unknown): void {
    if (this.closed) return;
    this.socket.write(encodeFrame(Buffer.from(JSON.stringify(frame), 'utf8')));
  }

  /** Answers a JSON-RPC call. */
  reply(id: string | number | null | undefined, result: unknown): void {
    this.send({ jsonrpc: '2.0', id, result });
  }

  /** Answers a JSON-RPC call with an error object, like `routes_canonical_ws.py:777-781`. */
  replyError(id: string | number | null | undefined, code: number, message: string, field_path?: string): void {
    this.send({ jsonrpc: '2.0', id, error: field_path ? { code, message, field_path } : { code, message } });
  }

  /** Pushes a canonical event (`canonical_ws_events.SocketSubscriptions._pump`). */
  pushEvent(event: string, sessionId: string | undefined, payload: unknown, seq = 1, generation = 0): void {
    const params: Record<string, unknown> = { event, seq, payload, authority_epoch: 1, timestamp_ms: Date.now(), execution_generation: generation };
    if (sessionId !== undefined) params.session_id = sessionId;
    this.send({ jsonrpc: '2.0', method: 'event', params });
  }

  /** Drops the TCP connection without a close frame, as a network drop does. */
  drop(): void {
    this.closed = true;
    this.socket.destroy();
  }

  /** Closes the WebSocket properly (close frame, then TCP). */
  close(code = 1001): void {
    if (this.closed) return;
    this.socket.write(encodeFrame(Buffer.alloc(0), 0x8, code));
    this.closed = true;
    setImmediate(() => this.socket.end());
  }

  private parse(): void {
    for (;;) {
      if (this.buffer.length < 2) return;
      const opcode = this.buffer[0] & 0x0f;
      const masked = (this.buffer[1] & 0x80) !== 0;
      let length = this.buffer[1] & 0x7f;
      let offset = 2;
      if (length === 126) {
        if (this.buffer.length < 4) return;
        length = this.buffer.readUInt16BE(2);
        offset = 4;
      } else if (length === 127) {
        if (this.buffer.length < 10) return;
        length = Number(this.buffer.readBigUInt64BE(2));
        offset = 10;
      }
      let mask: Buffer | undefined;
      if (masked) {
        if (this.buffer.length < offset + 4) return;
        mask = this.buffer.subarray(offset, offset + 4);
        offset += 4;
      }
      if (this.buffer.length < offset + length) return;
      const payload = Buffer.from(this.buffer.subarray(offset, offset + length));
      this.buffer = this.buffer.subarray(offset + length);
      if (mask) for (let i = 0; i < payload.length; i += 1) payload[i] ^= mask[i % 4];
      if (opcode === 0x8) {
        // close: echo the code and finish
        const code = payload.length >= 2 ? payload.readUInt16BE(0) : 1000;
        if (!this.closed) {
          this.socket.write(encodeFrame(Buffer.alloc(0), 0x8, code));
          this.closed = true;
          this.socket.end();
        }
        return;
      }
      if (opcode === 0x9) {
        this.socket.write(encodeFrame(payload, 0xa)); // ping -> pong
        continue;
      }
      if (opcode !== 0x1) continue;
      let frame: unknown;
      try {
        frame = JSON.parse(payload.toString('utf8'));
      } catch {
        this.replyError(null, -32700, 'Invalid JSON: bad grammar');
        continue;
      }
      if (!frame || typeof frame !== 'object' || Array.isArray(frame)) {
        this.replyError(null, -32600, 'JSON-RPC frame must be an object');
        continue;
      }
      this.onFrame(frame as FakeFrame, this);
    }
  }
}

function encodeFrame(payload: Buffer, opcode = 0x1, closeCode?: number): Buffer {
  let data = payload;
  if (opcode === 0x8 && closeCode !== undefined) {
    data = Buffer.alloc(2 + payload.length);
    data.writeUInt16BE(closeCode, 0);
    payload.copy(data, 2);
  }
  const length = data.length;
  let header: Buffer;
  if (length < 126) {
    header = Buffer.from([0x80 | opcode, length]);
  } else if (length < 65536) {
    header = Buffer.alloc(4);
    header[0] = 0x80 | opcode;
    header[1] = 126;
    header.writeUInt16BE(length, 2);
  } else {
    header = Buffer.alloc(10);
    header[0] = 0x80 | opcode;
    header[1] = 127;
    header.writeBigUInt64BE(BigInt(length), 2);
  }
  return Buffer.concat([header, data]);
}

export type FakeWsServer = {
  /** `ws://127.0.0.1:<port>/v1/rpc/ws` */
  url: string;
  /** `http://127.0.0.1:<port>` (the HTTP routes are not served by this fake). */
  origin: string;
  /** Every call frame received so far, across reconnects. */
  readonly frames: FakeFrame[];
  /** While true, the upgrade is cut without a handshake, as a listener that is not there. */
  refuseUpgrades: boolean;
  clients(): FakeClient[];
  close(): Promise<void>;
};

/** Starts the fake WebSocket endpoint; `handler` is called for every JSON frame a client sends. */
export async function startFakeWsServer(handler: (frame: FakeFrame, client: FakeClient) => void): Promise<FakeWsServer> {
  const clients = new Set<FakeClient>();
  const frames: FakeFrame[] = [];
  const fake: FakeWsServer = {
    url: '',
    origin: '',
    frames,
    refuseUpgrades: false,
    clients: () => [...clients],
    close: () =>
      new Promise<void>((resolve) => {
        for (const client of clients) client.drop();
        server.close(() => resolve());
      }),
  };
  const server: Server = createServer((_req: IncomingMessage, res) => {
    res.writeHead(404).end();
  });
  server.on('upgrade', (req: IncomingMessage, socket: Duplex, head: Buffer) => {
    if (fake.refuseUpgrades) {
      socket.destroy();
      return;
    }
    const key = String(req.headers['sec-websocket-key'] ?? '');
    const accept = createHash('sha1').update(key + GUID).digest('base64');
    socket.write(
      'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n' +
        `Sec-WebSocket-Accept: ${accept}\r\n\r\n`,
    );
    const client = new FakeClient(socket, head, (frame, FakeSender) => {
      frames.push(frame);
      handler(frame, FakeSender);
    });
    clients.add(client);
    socket.on('close', () => clients.delete(client));
  });
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const address = server.address();
  const port = typeof address === 'object' && address ? address.port : 0;
  const origin = `http://127.0.0.1:${port}`;
  fake.origin = origin;
  fake.url = `${origin}/v1/rpc/ws`;
  return fake;
}
