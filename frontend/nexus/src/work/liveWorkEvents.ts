// SSE delta client for /v1/events/global work.* events.
// Follows the GlobalEventsClient pattern without modifying gateway/global-events.ts.
// Delegates EventSource creation to src/gateway/liveWork.ts to respect check-boundary.mjs.

import {
  getDefaultEventSourceFactory,
  type EventSourceFactory,
  type EventSourceLike,
} from '../gateway/liveWork.ts';
import {
  LIVE_WORK_SCHEMA,
  type LiveWorkDelta,
  type WorkModuleHealth,
  type WorkReceipt,
  type WorkRun,
  type WorkStep,
  type WorkToolCall,
} from './liveWorkContract.ts';
import { evaluateSeqAdvance, isValidLiveWorkSchema } from './liveWorkReducer.ts';

export type LiveWorkResyncReason =
  | 'seq_gap'
  | 'schema_mismatch'
  | 'resync_required'
  | 'lossy_reconnect';

export const MAX_REPLAY_WINDOW = 40;

const WORK_EVENT_NAMES = [
  'work.health.changed',
  'work.run.started',
  'work.run.updated',
  'work.run.finished',
  'work.tool.started',
  'work.tool.progress',
  'work.tool.finished',
  'work.step.changed',
  'work.plan.changed',
  'work.receipt.recorded',
] as const;

type WorkEventName = (typeof WORK_EVENT_NAMES)[number];

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

function asStr(v: unknown): string {
  return typeof v === 'string' ? v : '';
}

function asNum(v: unknown): number {
  return typeof v === 'number' && Number.isFinite(v) ? v : 0;
}

export function parseLiveWorkDelta(
  eventName: string,
  raw: unknown,
): { delta: LiveWorkDelta | null; schemaMismatch: boolean } {
  if (!isRecord(raw)) return { delta: null, schemaMismatch: false };
  const payload = isRecord(raw.payload) ? raw.payload : raw;
  const schema = payload.schema ?? raw.schema;
  if (!isValidLiveWorkSchema(schema)) {
    return { delta: null, schemaMismatch: true };
  }

  switch (eventName as WorkEventName) {
    case 'work.health.changed':
      if (!isRecord(payload.module)) return { delta: null, schemaMismatch: false };
      return {
        delta: { event: 'work.health.changed', module: payload.module as unknown as WorkModuleHealth },
        schemaMismatch: false,
      };
    case 'work.run.started':
    case 'work.run.updated':
      if (!isRecord(payload.run)) return { delta: null, schemaMismatch: false };
      return {
        delta: { event: eventName as 'work.run.started' | 'work.run.updated', run: payload.run as unknown as WorkRun },
        schemaMismatch: false,
      };
    case 'work.run.finished':
      return {
        delta: {
          event: 'work.run.finished',
          run_id: asStr(payload.run_id),
          session_id: asStr(payload.session_id),
          status: asStr(payload.status),
        },
        schemaMismatch: false,
      };
    case 'work.tool.started':
      if (!isRecord(payload.tool)) return { delta: null, schemaMismatch: false };
      return {
        delta: {
          event: 'work.tool.started',
          run_id: asStr(payload.run_id),
          session_id: asStr(payload.session_id),
          tool: payload.tool as unknown as WorkToolCall,
        },
        schemaMismatch: false,
      };
    case 'work.tool.progress':
      return {
        delta: {
          event: 'work.tool.progress',
          run_id: asStr(payload.run_id),
          call_id: asStr(payload.call_id),
          progress: asStr(payload.progress),
          fraction: typeof payload.fraction === 'number' ? payload.fraction : null,
        },
        schemaMismatch: false,
      };
    case 'work.tool.finished':
      return {
        delta: {
          event: 'work.tool.finished',
          run_id: asStr(payload.run_id),
          call_id: asStr(payload.call_id),
          ok: Boolean(payload.ok),
          output_preview: asStr(payload.output_preview),
          file: asStr(payload.file),
        },
        schemaMismatch: false,
      };
    case 'work.step.changed':
      if (!isRecord(payload.step)) return { delta: null, schemaMismatch: false };
      return {
        delta: { event: 'work.step.changed', step: payload.step as unknown as WorkStep },
        schemaMismatch: false,
      };
    case 'work.plan.changed':
      return {
        delta: {
          event: 'work.plan.changed',
          plan_id: asStr(payload.plan_id),
          state: asStr(payload.state),
          done: asNum(payload.done),
          verified: asNum(payload.verified),
          total: asNum(payload.total),
        },
        schemaMismatch: false,
      };
    case 'work.receipt.recorded':
      if (!isRecord(payload.receipt)) return { delta: null, schemaMismatch: false };
      return {
        delta: { event: 'work.receipt.recorded', receipt: payload.receipt as unknown as WorkReceipt },
        schemaMismatch: false,
      };
    default:
      return { delta: null, schemaMismatch: false };
  }
}

export interface LiveWorkEventsCallbacks {
  onDelta: (delta: LiveWorkDelta, seq: number) => void;
  onResync: (reason: LiveWorkResyncReason) => void;
  onCursorAdvance?: (seq: number) => void;
}

export class LiveWorkEventsClient {
  private readonly origin: string;
  private readonly createSource: EventSourceFactory | null;
  private readonly callbacks: LiveWorkEventsCallbacks;
  private source: EventSourceLike | null = null;
  private lastSeq: number;
  private reconnecting = false;
  private reconnectBaseCursor = 0;
  private replayedCount = 0;
  private sawFirstReplay = false;

  constructor(
    origin: string,
    initialCursor: number,
    callbacks: LiveWorkEventsCallbacks,
    createSource?: EventSourceFactory,
  ) {
    this.origin = origin.replace(/\/+$/, '');
    this.lastSeq = Math.max(0, Math.trunc(initialCursor));
    this.callbacks = callbacks;
    this.createSource = createSource ?? getDefaultEventSourceFactory();
  }

  get cursor(): number {
    return this.lastSeq;
  }

  get isOpen(): boolean {
    return this.source !== null;
  }

  buildUrl(): string {
    const base = `${this.origin}/v1/events/global`;
    return this.lastSeq > 0 ? `${base}?after_seq=${encodeURIComponent(String(this.lastSeq))}` : base;
  }

  private extractSeq(ev: { lastEventId?: string }, parsed: unknown): number {
    if (ev.lastEventId) {
      const n = Number.parseInt(ev.lastEventId, 10);
      if (Number.isFinite(n) && n > 0) return n;
    }
    if (isRecord(parsed) && typeof parsed.seq === 'number' && Number.isFinite(parsed.seq)) {
      return parsed.seq;
    }
    return 0;
  }

  private trackSeq(seq: number): boolean {
    if (seq <= 0) return true;

    if (this.reconnecting) {
      if (!this.sawFirstReplay) {
        this.sawFirstReplay = true;
        this.replayedCount = 1;
        if (seq !== this.reconnectBaseCursor + 1) {
          this.reconnecting = false;
          this.callbacks.onResync('lossy_reconnect');
          return false;
        }
      } else {
        this.replayedCount += 1;
        if (this.replayedCount >= MAX_REPLAY_WINDOW) {
          this.reconnecting = false;
          this.callbacks.onResync('lossy_reconnect');
          return false;
        }
      }
    }

    const advance = evaluateSeqAdvance(this.lastSeq, seq);
    this.lastSeq = advance.nextCursor;
    this.callbacks.onCursorAdvance?.(this.lastSeq);
    if (advance.gap) {
      this.callbacks.onResync('seq_gap');
      return false;
    }
    return !advance.duplicate;
  }

  start(): void {
    if (this.source || !this.createSource) return;
    const es = this.createSource(this.buildUrl());
    this.source = es;

    const handleWorkEvent = (eventName: string) => (ev: { data?: string; lastEventId?: string }) => {
      let parsed: unknown = null;
      if (ev.data) {
        try {
          parsed = JSON.parse(ev.data) as unknown;
        } catch {
          return;
        }
      }
      const seq = this.extractSeq(ev, parsed);
      const shouldApply = this.trackSeq(seq);
      if (!shouldApply || !parsed) return;

      const { delta, schemaMismatch } = parseLiveWorkDelta(eventName, parsed);
      if (schemaMismatch) {
        this.callbacks.onResync('schema_mismatch');
        return;
      }
      if (delta) {
        this.callbacks.onDelta(delta, this.lastSeq);
      }
    };

    for (const name of WORK_EVENT_NAMES) {
      es.addEventListener(name, handleWorkEvent(name));
    }

    es.addEventListener('global.resync_required', () => {
      this.reconnecting = false;
      this.callbacks.onResync('resync_required');
    });

    es.addEventListener('global.connected', (ev) => {
      let parsed: unknown = null;
      if (ev.data) {
        try {
          parsed = JSON.parse(ev.data) as unknown;
        } catch {
          // ignore
        }
      }
      if (this.reconnecting) {
        this.reconnecting = false;
        this.callbacks.onResync('lossy_reconnect');
        return;
      }
      const seq = this.extractSeq(ev, parsed);
      if (seq > 0) this.trackSeq(seq);
    });

    es.addEventListener('message', (ev) => {
      let parsed: unknown = null;
      if (ev.data) {
        try {
          parsed = JSON.parse(ev.data) as unknown;
        } catch {
          return;
        }
      }
      const seq = this.extractSeq(ev, parsed);
      const shouldApply = this.trackSeq(seq);
      if (!shouldApply || !isRecord(parsed)) return;
      const evtType = asStr(parsed.event) || asStr(parsed.type);
      if (evtType === 'global.resync_required') {
        this.callbacks.onResync('resync_required');
        return;
      }
      if (evtType.startsWith('work.')) {
        const { delta, schemaMismatch } = parseLiveWorkDelta(evtType, parsed);
        if (schemaMismatch) {
          this.callbacks.onResync('schema_mismatch');
          return;
        }
        if (delta) this.callbacks.onDelta(delta, this.lastSeq);
      }
    });

    es.onerror = () => {
      if (!this.source) return;
      this.reconnecting = true;
      this.reconnectBaseCursor = this.lastSeq;
      this.replayedCount = 0;
      this.sawFirstReplay = false;
    };
  }

  close(): void {
    this.reconnecting = false;
    this.source?.close();
    this.source = null;
  }
}

export { LIVE_WORK_SCHEMA };
