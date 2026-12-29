// Typed gateway transport for GET /v1/work/live and the /v1/events/global SSE stream.
// Lives inside src/gateway/ to keep all backend HTTP/SSE calls behind the gateway boundary.
//
// The global stream is read with fetch() + ReadableStream instead of the WHATWG EventSource:
// /v1/events/global emits every GlobalEventBus event as a *named* SSE frame (event: subagent.spawned,
// event: board.updated, ...), and EventSource only delivers named frames to listeners registered for
// that exact name. A raw parser hands every frame, whatever its event name, to the caller so the
// shared monotonic seq can be tracked on all frames.

import type { LiveWorkSnapshot } from '../work/liveWorkContract.ts';

export interface FetchLiveWorkOptions {
  projectId?: string;
  receiptsLimit?: number;
}

export function buildLiveWorkSnapshotUrl(options?: FetchLiveWorkOptions): string {
  const params = new URLSearchParams();
  if (options?.projectId) params.set('project_id', options.projectId);
  if (typeof options?.receiptsLimit === 'number' && Number.isFinite(options.receiptsLimit)) {
    params.set('receipts_limit', String(Math.max(1, Math.min(50, Math.trunc(options.receiptsLimit)))));
  }
  const qs = params.toString();
  return qs ? `/v1/work/live?${qs}` : '/v1/work/live';
}

async function jsonReq<T>(path: string, init?: RequestInit, fetchImpl: typeof fetch = fetch): Promise<T> {
  const res = await fetchImpl(path, {
    ...init,
    cache: 'no-store',
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
  });
  const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  if (!res.ok || body.ok === false) {
    throw new Error(typeof body.error === 'string' ? body.error : `Live work request failed (${res.status})`);
  }
  return body as T;
}

export async function fetchLiveWorkSnapshot(
  options?: FetchLiveWorkOptions,
  fetchImpl?: typeof fetch,
): Promise<LiveWorkSnapshot> {
  const data = await jsonReq<{ ok?: boolean; snapshot?: LiveWorkSnapshot }>(
    buildLiveWorkSnapshotUrl(options),
    { method: 'GET' },
    fetchImpl,
  );
  if (!data || !data.snapshot || typeof data.snapshot !== 'object') {
    throw new Error('Live work snapshot missing from response');
  }
  return data.snapshot;
}

// ---------------------------------------------------------------------------
// SSE frame parser (WHATWG Server-Sent Events: event/id/data/retry, comments,
// multi-line data, CRLF / LF / CR line endings, chunks split anywhere).
// ---------------------------------------------------------------------------

export interface LiveWorkSseFrame {
  /** SSE event name; "message" when the frame has no event field. */
  event: string;
  /** SSE id field of this frame ("" when absent). */
  id: string;
  /** Joined data lines (separated by \n). */
  data: string;
}

export class SseFrameParser {
  private buffer = '';
  private eventType = '';
  private dataLines: string[] = [];
  private lastEventId = '';

  /** Last seen id field (persists across frames, per the SSE spec). */
  get lastId(): string {
    return this.lastEventId;
  }

  push(chunk: string): LiveWorkSseFrame[] {
    this.buffer += chunk;
    const frames: LiveWorkSseFrame[] = [];
    for (;;) {
      const line = this.takeLine();
      if (line === null) break;
      const frame = this.consumeLine(line);
      if (frame) frames.push(frame);
    }
    return frames;
  }

  /** Stream ended: an unterminated trailing line is processed; an undispatched event is discarded. */
  flush(): LiveWorkSseFrame[] {
    const frames: LiveWorkSseFrame[] = [];
    if (this.buffer.length > 0) {
      const line = this.buffer.endsWith('\r') ? this.buffer.slice(0, -1) : this.buffer;
      this.buffer = '';
      const frame = this.consumeLine(line);
      if (frame) frames.push(frame);
    }
    this.eventType = '';
    this.dataLines = [];
    return frames;
  }

  private takeLine(): string | null {
    const buf = this.buffer;
    for (let i = 0; i < buf.length; i += 1) {
      const ch = buf[i];
      if (ch === '\n') {
        this.buffer = buf.slice(i + 1);
        return buf.slice(0, i);
      }
      if (ch === '\r') {
        if (i === buf.length - 1) return null; // could be the first half of \r\n
        const next = buf[i + 1] === '\n' ? 2 : 1;
        this.buffer = buf.slice(i + next);
        return buf.slice(0, i);
      }
    }
    return null;
  }

  private consumeLine(line: string): LiveWorkSseFrame | null {
    if (line === '') {
      const hadData = this.dataLines.length > 0;
      const frame: LiveWorkSseFrame | null = hadData
        ? { event: this.eventType || 'message', id: this.lastEventId, data: this.dataLines.join('\n') }
        : null;
      this.eventType = '';
      this.dataLines = [];
      return frame;
    }
    if (line.startsWith(':')) return null; // comment / keepalive
    const colon = line.indexOf(':');
    const field = colon < 0 ? line : line.slice(0, colon);
    let value = colon < 0 ? '' : line.slice(colon + 1);
    if (value.startsWith(' ')) value = value.slice(1);
    if (field === 'event') this.eventType = value;
    else if (field === 'data') this.dataLines.push(value);
    else if (field === 'id' && !value.includes('\0')) this.lastEventId = value;
    return null;
  }
}

// ---------------------------------------------------------------------------
// fetch() ReadableStream SSE connection
// ---------------------------------------------------------------------------

export interface LiveWorkStreamHandlers {
  onFrame: (frame: LiveWorkSseFrame) => void;
  /** Called once when the stream ends or fails (never after close()). */
  onDisconnect: (error?: unknown) => void;
}

export interface LiveWorkStreamHandle {
  close(): void;
}

export interface LiveWorkStreamRequest {
  url: string;
  /** Sent as the Last-Event-ID header when non-empty. */
  lastEventId: string;
}

export type LiveWorkStreamFactory = (
  request: LiveWorkStreamRequest,
  handlers: LiveWorkStreamHandlers,
) => LiveWorkStreamHandle;

export interface OpenLiveWorkStreamOptions {
  fetchImpl?: typeof fetch;
  /** Extra headers (e.g. Authorization) merged into the request. */
  headers?: Record<string, string>;
}

export function openLiveWorkEventStream(
  request: LiveWorkStreamRequest,
  handlers: LiveWorkStreamHandlers,
  options: OpenLiveWorkStreamOptions = {},
): LiveWorkStreamHandle {
  const controller = new AbortController();
  const fetchImpl = options.fetchImpl ?? fetch;
  let closed = false;

  const disconnect = (err?: unknown) => {
    if (closed) return;
    closed = true;
    handlers.onDisconnect(err);
  };

  void (async () => {
    try {
      const headers: Record<string, string> = {
        Accept: 'text/event-stream',
        ...(options.headers ?? {}),
      };
      if (request.lastEventId) headers['Last-Event-ID'] = request.lastEventId;
      // Same-origin credentials, matching the other Nexus gateway adapters (cookie/owner session).
      const res = await fetchImpl(request.url, {
        method: 'GET',
        headers,
        credentials: 'same-origin',
        cache: 'no-store',
        signal: controller.signal,
      });
      if (!res.ok || !res.body) {
        disconnect(new Error(`Live work event stream failed (${res.status})`));
        return;
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      const parser = new SseFrameParser();
      for (;;) {
        const { done, value } = await reader.read();
        if (closed) return;
        if (done) break;
        const text = decoder.decode(value, { stream: true });
        for (const frame of parser.push(text)) {
          if (closed) return;
          handlers.onFrame(frame);
        }
      }
      const tail = decoder.decode();
      if (tail) {
        for (const frame of parser.push(tail)) {
          if (closed) return;
          handlers.onFrame(frame);
        }
      }
      for (const frame of parser.flush()) {
        if (closed) return;
        handlers.onFrame(frame);
      }
      disconnect();
    } catch (err: unknown) {
      disconnect(err);
    }
  })();

  return {
    close(): void {
      if (closed) return;
      closed = true;
      controller.abort();
    },
  };
}

export function createFetchLiveWorkStreamFactory(options?: OpenLiveWorkStreamOptions): LiveWorkStreamFactory {
  return (request, handlers) => openLiveWorkEventStream(request, handlers, options);
}

// Don't normalize missing or malformed permission data to Agent mode.
export async function readToolScope(sid:string, signal:AbortSignal) {
  const data=await jsonReq<{session_id?:string;mode?:string;ok?:boolean}>(
    `/v1/sessions/${encodeURIComponent(sid)}/mode`, {signal});
  if(data.ok!==true || data.session_id!==sid) return 'Unknown';
  switch(data.mode) {
    case 'plan': return 'Read only';
    case 'chat': return 'No tools';
    case 'agent': return 'Policy-limited tools';
    default: return 'Unknown';
  }
}
