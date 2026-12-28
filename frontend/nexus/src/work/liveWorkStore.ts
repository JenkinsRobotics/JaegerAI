// Shared reference-counted live work store: one snapshot + one SSE connection across all views.
// Resyncs use exponential backoff and stop after MAX_CONSECUTIVE_RESYNCS consecutive resyncs
// with no valid delta applied, so a persistent mismatch cannot spin in an unbounded loop.

import {
  fetchLiveWorkSnapshot,
  type FetchLiveWorkOptions,
  type LiveWorkStreamFactory,
} from '../gateway/liveWork.ts';
import type { LiveWorkSnapshot } from './liveWorkContract.ts';
import { LiveWorkEventsClient, type LiveWorkResyncReason } from './liveWorkEvents.ts';
import { applyLiveWorkDelta, isValidLiveWorkSchema } from './liveWorkReducer.ts';

export type LiveWorkConnectionState = 'loading' | 'live' | 'resyncing' | 'error';

export interface LiveWorkFeedState {
  snapshot: LiveWorkSnapshot | null;
  connection: LiveWorkConnectionState;
  error: string | null;
}

export type LiveWorkScheduler = (fn: () => void, ms: number) => () => void;

export interface LiveWorkStoreDeps {
  origin?: string;
  fetchSnapshot?: (options?: FetchLiveWorkOptions) => Promise<LiveWorkSnapshot>;
  openStream?: LiveWorkStreamFactory;
  /** Injectable timer for resync backoff (tests). */
  schedule?: LiveWorkScheduler;
  resyncBaseMs?: number;
  resyncMaxMs?: number;
  maxConsecutiveResyncs?: number;
}

export const RESYNC_BASE_MS = 500;
export const RESYNC_MAX_MS = 15000;
export const MAX_CONSECUTIVE_RESYNCS = 4;

export const RESYNC_LIMIT_MESSAGE =
  'Live work feed stopped after 4 consecutive resyncs without a valid update. Use Refresh to retry.';

const defaultSchedule: LiveWorkScheduler = (fn, ms) => {
  const id = setTimeout(fn, ms);
  return () => clearTimeout(id);
};

export class LiveWorkStore {
  private readonly origin: string;
  private readonly fetchSnapshot: (options?: FetchLiveWorkOptions) => Promise<LiveWorkSnapshot>;
  private readonly openStream?: LiveWorkStreamFactory;
  private readonly schedule: LiveWorkScheduler;
  private readonly resyncBaseMs: number;
  private readonly resyncMaxMs: number;
  private readonly maxConsecutiveResyncs: number;

  private state: LiveWorkFeedState = {
    snapshot: null,
    connection: 'loading',
    error: null,
  };
  private readonly listeners = new Set<() => void>();
  private refCount = 0;
  private activeOptions: FetchLiveWorkOptions | undefined;
  private eventsClient: LiveWorkEventsClient | null = null;
  private epoch = 0;
  private resyncPending = false;
  private cancelResync: (() => void) | null = null;
  private consecutiveResyncs = 0;
  private nextBackoffMs: number;
  private halted = false;

  constructor(deps: LiveWorkStoreDeps = {}) {
    this.origin = deps.origin ?? '';
    this.fetchSnapshot = deps.fetchSnapshot ?? ((opts) => fetchLiveWorkSnapshot(opts));
    this.openStream = deps.openStream;
    this.schedule = deps.schedule ?? defaultSchedule;
    this.resyncBaseMs = deps.resyncBaseMs ?? RESYNC_BASE_MS;
    this.resyncMaxMs = deps.resyncMaxMs ?? RESYNC_MAX_MS;
    this.maxConsecutiveResyncs = deps.maxConsecutiveResyncs ?? MAX_CONSECUTIVE_RESYNCS;
    this.nextBackoffMs = this.resyncBaseMs;
  }

  getState(): LiveWorkFeedState {
    return this.state;
  }

  get subscriberCount(): number {
    return this.refCount;
  }

  get hasOpenStream(): boolean {
    return this.eventsClient?.isOpen ?? false;
  }

  get consecutiveResyncCount(): number {
    return this.consecutiveResyncs;
  }

  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  acquire(options?: FetchLiveWorkOptions): () => void {
    const projectChanged = options?.projectId !== this.activeOptions?.projectId;
    this.activeOptions = options;
    this.refCount += 1;
    if (this.refCount === 1) {
      this.resetResyncBudget();
      void this.connect('loading');
    } else if (projectChanged && this.refCount > 1) {
      void this.refresh();
    }

    let released = false;
    return () => {
      if (released) return;
      released = true;
      this.refCount = Math.max(0, this.refCount - 1);
      if (this.refCount === 0) {
        this.teardown();
      }
    };
  }

  /** Manual refresh: resets the consecutive-resync counter and backoff, then reconnects now. */
  async refresh(): Promise<void> {
    if (this.refCount === 0) return;
    this.clearPendingResync();
    this.resetResyncBudget();
    await this.connect(this.state.snapshot ? 'resyncing' : 'loading');
  }

  private resetResyncBudget(): void {
    this.consecutiveResyncs = 0;
    this.nextBackoffMs = this.resyncBaseMs;
    this.halted = false;
  }

  private clearPendingResync(): void {
    this.cancelResync?.();
    this.cancelResync = null;
    this.resyncPending = false;
  }

  private emit(next: LiveWorkFeedState): void {
    this.state = next;
    for (const listener of this.listeners) listener();
  }

  private teardown(): void {
    this.epoch += 1;
    this.clearPendingResync();
    this.eventsClient?.close();
    this.eventsClient = null;
  }

  private handleResync(_reason: LiveWorkResyncReason): void {
    if (this.refCount === 0 || this.halted || this.resyncPending) return;

    if (this.consecutiveResyncs >= this.maxConsecutiveResyncs) {
      this.halted = true;
      this.epoch += 1;
      this.eventsClient?.close();
      this.eventsClient = null;
      this.emit({
        ...this.state,
        connection: 'error',
        error: RESYNC_LIMIT_MESSAGE,
      });
      return;
    }

    const wait = this.nextBackoffMs;
    this.nextBackoffMs = Math.min(this.resyncMaxMs, this.nextBackoffMs * 2);
    this.consecutiveResyncs += 1;
    this.resyncPending = true;

    // Stop the current stream so it cannot keep requesting resyncs during the backoff.
    this.epoch += 1;
    const scheduledEpoch = this.epoch;
    this.eventsClient?.close();
    this.eventsClient = null;
    this.emit({ ...this.state, connection: 'resyncing', error: null });

    this.cancelResync = this.schedule(() => {
      this.cancelResync = null;
      if (scheduledEpoch !== this.epoch || this.refCount === 0) {
        this.resyncPending = false;
        return;
      }
      this.resyncPending = false;
      void this.connect('resyncing');
    }, wait);
  }

  private async connect(mode: 'loading' | 'resyncing'): Promise<void> {
    const myEpoch = ++this.epoch;
    this.eventsClient?.close();
    this.eventsClient = null;

    this.emit({
      ...this.state,
      connection: mode,
      error: null,
    });

    try {
      const snapshot = await this.fetchSnapshot(this.activeOptions);
      if (myEpoch !== this.epoch || this.refCount === 0) return;

      if (!isValidLiveWorkSchema(snapshot.schema)) {
        this.emit({
          snapshot: this.state.snapshot,
          connection: 'error',
          error: `Unexpected live work schema: ${String(snapshot.schema)}`,
        });
        return;
      }

      this.emit({
        snapshot,
        connection: 'live',
        error: null,
      });

      const client = new LiveWorkEventsClient(
        this.origin,
        snapshot.cursor,
        {
          onDelta: (delta, seq) => {
            if (myEpoch !== this.epoch || !this.state.snapshot) return;
            const res = applyLiveWorkDelta(this.state.snapshot, delta);
            if (res.needsResync) {
              this.handleResync('resync_required');
              return;
            }
            this.resetResyncBudget();
            this.emit({
              snapshot: { ...res.snapshot, cursor: Math.max(res.snapshot.cursor, seq) },
              connection: 'live',
              error: null,
            });
          },
          onResync: (reason) => {
            if (myEpoch !== this.epoch) return;
            this.handleResync(reason);
          },
          onCursorAdvance: (seq) => {
            if (myEpoch !== this.epoch || !this.state.snapshot) return;
            if (seq > this.state.snapshot.cursor) {
              this.state = {
                ...this.state,
                snapshot: { ...this.state.snapshot, cursor: seq },
              };
            }
          },
        },
        this.openStream,
        { schedule: this.schedule },
      );
      this.eventsClient = client;
      client.start();
    } catch (err: unknown) {
      if (myEpoch !== this.epoch || this.refCount === 0) return;
      this.emit({
        ...this.state,
        connection: 'error',
        error: err instanceof Error ? err.message : 'Unable to load live work feed',
      });
    }
  }
}

export function createLiveWorkStore(deps?: LiveWorkStoreDeps): LiveWorkStore {
  return new LiveWorkStore(deps);
}

export const liveWorkStore = createLiveWorkStore();
