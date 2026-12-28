// SSE delta client for /v1/events/global work.* events.
// Consumes every SSE frame (named or not) from the fetch-stream parser in src/gateway/liveWork.ts,
// so the shared monotonic global seq advances on non-work.* frames too. Network I/O stays in src/gateway/.

import {
  createFetchLiveWorkStreamFactory,
  type LiveWorkSseFrame,
  type LiveWorkStreamFactory,
  type LiveWorkStreamHandle,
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

export interface LiveWorkEventsClientOptions {
  /** Injectable scheduler for reconnect backoff (tests). Returns a cancel function. */
  schedule?: (fn: () => void, ms: number) => () => void;
  reconnectBaseMs?: number;
  reconnectMaxMs?: number;
}

const defaultSchedule = (fn: () => void, ms: number): (() => void) => {
  const id = setTimeout(fn, ms);
  return () => clearTimeout(id);
};

export class LiveWorkEventsClient {
  private readonly origin: string;
  private readonly openStream: LiveWorkStreamFactory;
  private readonly callbacks: LiveWorkEventsCallbacks;
  private readonly schedule: (fn: () => void, ms: number) => () => void;
  private readonly reconnectBaseMs: number;
  private readonly reconnectMaxMs: number;
  private handle: LiveWorkStreamHandle | null = null;
  private cancelReconnect: (() => void) | null = null;
  private reconnectDelayMs: number;
  private started = false;
  private closed = false;
  private lastSeq: number;
  private reconnecting = false;
  private reconnectBaseCursor = 0;
  private replayedCount = 0;
  private sawFirstReplay = false;

  constructor(
    origin: string,
    initialCursor: number,
    callbacks: LiveWorkEventsCallbacks,
    openStream?: LiveWorkStreamFactory,
    options: LiveWorkEventsClientOptions = {},
  ) {
    this.origin = origin.replace(/\/+$/, '');
    this.lastSeq = Math.max(0, Math.trunc(initialCursor));
    this.callbacks = callbacks;
    this.openStream = openStream ?? createFetchLiveWorkStreamFactory();
    this.schedule = options.schedule ?? defaultSchedule;
    this.reconnectBaseMs = options.reconnectBaseMs ?? 500;
    this.reconnectMaxMs = options.reconnectMaxMs ?? 15000;
    this.reconnectDelayMs = this.reconnectBaseMs;
  }

  get cursor(): number {
    return this.lastSeq;
  }

  get isOpen(): boolean {
    return this.started && !this.closed;
  }

  buildUrl(): string {
    const base = `${this.origin}/v1/events/global`;
    return this.lastSeq > 0 ? `${base}?after_seq=${encodeURIComponent(String(this.lastSeq))}` : base;
  }

  private extractSeq(id: string, parsed: unknown): number {
    if (id) {
      const n = Number.parseInt(id, 10);
      if (Number.isFinite(n) && n > 0) return n;
    }
    if (isRecord(parsed)) {
      if (typeof parsed.seq === 'number' && Number.isFinite(parsed.seq)) return parsed.seq;
      if (typeof parsed.seq === 'string') {
        const n = Number.parseInt(parsed.seq, 10);
        if (Number.isFinite(n) && n > 0) return n;
      }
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

  /** Every SSE frame, whatever its event name, passes through here. */
  private handleFrame(frame: LiveWorkSseFrame): void {
    if (this.closed) return;
    this.reconnectDelayMs = this.reconnectBaseMs;

    let parsed: unknown = null;
    if (frame.data) {
      try {
        parsed = JSON.parse(frame.data) as unknown;
      } catch {
        parsed = null;
      }
    }
    let name = frame.event || 'message';
    if (name === 'message' && isRecord(parsed)) {
      name = asStr(parsed.event) || asStr(parsed.type) || name;
    }
    const seq = this.extractSeq(frame.id, parsed);

    if (name === 'global.resync_required') {
      this.reconnecting = false;
      if (seq > this.lastSeq) {
        this.lastSeq = seq;
        this.callbacks.onCursorAdvance?.(seq);
      }
      this.callbacks.onResync('resync_required');
      return;
    }

    if (name === 'global.connected') {
      if (this.reconnecting) {
        this.reconnecting = false;
        this.callbacks.onResync('lossy_reconnect');
        return;
      }
      if (seq > 0) this.trackSeq(seq);
      return;
    }

    // Non-work.* frames (subagent.*, board.*, bot.dm, ...) still advance the cursor.
    const shouldApply = this.trackSeq(seq);
    if (!shouldApply || !name.startsWith('work.') || parsed === null) return;

    const { delta, schemaMismatch } = parseLiveWorkDelta(name, parsed);
    if (schemaMismatch) {
      this.callbacks.onResync('schema_mismatch');
      return;
    }
    if (delta) this.callbacks.onDelta(delta, this.lastSeq);
  }

  private connect(): void {
    if (this.closed) return;
    const handle = this.openStream(
      { url: this.buildUrl(), lastEventId: this.lastSeq > 0 ? String(this.lastSeq) : '' },
      {
        onFrame: (frame) => {
          if (this.handle !== handle) return;
          this.handleFrame(frame);
        },
        onDisconnect: () => {
          if (this.handle !== handle || this.closed) return;
          this.handle = null;
          this.scheduleReconnect();
        },
      },
    );
    this.handle = handle;
  }

  private scheduleReconnect(): void {
    if (this.closed || this.cancelReconnect) return;
    if (!this.reconnecting) {
      this.reconnecting = true;
      this.reconnectBaseCursor = this.lastSeq;
      this.replayedCount = 0;
      this.sawFirstReplay = false;
    }
    const delay = this.reconnectDelayMs;
    this.reconnectDelayMs = Math.min(this.reconnectMaxMs, this.reconnectDelayMs * 2);
    this.cancelReconnect = this.schedule(() => {
      this.cancelReconnect = null;
      this.connect();
    }, delay);
  }

  start(): void {
    if (this.started || this.closed) return;
    this.started = true;
    this.connect();
  }

  close(): void {
    this.closed = true;
    this.reconnecting = false;
    this.cancelReconnect?.();
    this.cancelReconnect = null;
    this.handle?.close();
    this.handle = null;
  }
}

export { LIVE_WORK_SCHEMA };
