// Typed SSE adapter for GET /v1/events/global (dispatcher coordination stream).
// Lives inside src/gateway/ to keep all backend transport behind the gateway boundary.

import type { CoordinationStreamMetadata, GatewayEvent } from './types.ts';

export interface EventSourceLike {
  addEventListener(type: string, listener: (ev: { data?: string; lastEventId?: string }) => void): void;
  removeEventListener?(type: string, listener: (ev: { data?: string; lastEventId?: string }) => void): void;
  onerror: ((err: unknown) => void) | null;
  close(): void;
}

export type EventSourceFactory = (url: string) => EventSourceLike;

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

function asStr(v: unknown): string {
  return typeof v === 'string' ? v.trim() : '';
}

/** Message ids are strings in history rows but JSON integers (SQLite rowid) on live coordination.stream events. */
function asId(v: unknown): string {
  if (typeof v === 'number' && Number.isFinite(v)) return String(v);
  return asStr(v);
}

export function parseCoordinationStreamPayload(raw: unknown): Extract<GatewayEvent, { type: 'coordination.stream' }> | null {
  if (!isRecord(raw)) return null;
  const payload = isRecord(raw.payload) ? raw.payload : raw;
  const sessionId = asStr(payload.session_id) || asStr(raw.session_id);
  const messageId = asId(payload.message_id) || asId(raw.message_id) || asId(payload.id);
  const metaRaw = isRecord(payload.metadata) ? payload.metadata : isRecord(raw.metadata) ? raw.metadata : null;
  if (!sessionId || !messageId || !metaRaw) return null;
  const source = asStr(metaRaw.source);
  if (source !== 'coordination_stream') return null;

  const createdRaw = typeof payload.created_at === 'number'
    ? payload.created_at
    : typeof raw.created_at === 'number'
      ? raw.created_at
      : Date.now() / 1000;
  const createdAt = createdRaw > 1e12 ? Math.round(createdRaw) : Math.round(createdRaw * 1000);
  const content = typeof payload.content === 'string'
    ? payload.content
    : typeof metaRaw.preview === 'string'
      ? metaRaw.preview
      : '';

  return {
    type: 'coordination.stream',
    sessionId,
    messageId,
    content,
    createdAt,
    metadata: metaRaw as CoordinationStreamMetadata,
  };
}

export class GlobalEventsClient {
  private readonly origin: string;
  private readonly createSource: EventSourceFactory | null;
  private readonly listeners = new Set<(event: Extract<GatewayEvent, { type: 'coordination.stream' }>) => void>();
  private source: EventSourceLike | null = null;
  private lastSeq = 0;
  private closed = false;

  constructor(origin: string, createSource?: EventSourceFactory) {
    this.origin = origin.replace(/\/+$/, '');
    if (createSource) {
      this.createSource = createSource;
    } else if (typeof (globalThis as { EventSource?: unknown }).EventSource === 'function') {
      const ES = (globalThis as unknown as { EventSource: new (url: string) => EventSourceLike }).EventSource;
      this.createSource = (url) => new ES(url);
    } else {
      this.createSource = null;
    }
  }

  get cursor(): number {
    return this.lastSeq;
  }

  subscribe(listener: (event: Extract<GatewayEvent, { type: 'coordination.stream' }>) => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  buildUrl(): string {
    const base = `${this.origin}/v1/events/global`;
    return this.lastSeq > 0 ? `${base}?after_seq=${encodeURIComponent(String(this.lastSeq))}` : base;
  }

  start(): void {
    this.closed = false;
    if (this.source || !this.createSource) return;
    const es = this.createSource(this.buildUrl());
    this.source = es;

    const handleFrame = (ev: { data?: string; lastEventId?: string }) => {
      if (ev.lastEventId) {
        const parsedSeq = Number.parseInt(ev.lastEventId, 10);
        if (Number.isFinite(parsedSeq) && parsedSeq > this.lastSeq) this.lastSeq = parsedSeq;
      }
      if (!ev.data) return;
      try {
        const parsed = JSON.parse(ev.data) as unknown;
        if (isRecord(parsed) && typeof parsed.seq === 'number' && parsed.seq > this.lastSeq) {
          this.lastSeq = parsed.seq;
        }
        const event = parseCoordinationStreamPayload(parsed);
        if (!event) return;
        for (const fn of this.listeners) fn(event);
      } catch {
        // Ignore malformed SSE frames
      }
    };

    es.addEventListener('studio.changed', () => {
      if (typeof window !== 'undefined') window.dispatchEvent(new Event('jaeger:studio-change'));
    });
    es.addEventListener('coordination.stream', handleFrame);
    es.addEventListener('message', handleFrame);
    es.onerror = () => {
      // Browser EventSource reconnects automatically with Last-Event-ID.
    };
  }

  close(): void {
    this.closed = true;
    this.source?.close();
    this.source = null;
  }
}
