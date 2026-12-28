// Shared reference-counted live work store: one snapshot + one SSE connection across all views.

import {
  fetchLiveWorkSnapshot,
  type EventSourceFactory,
  type FetchLiveWorkOptions,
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

export interface LiveWorkStoreDeps {
  origin?: string;
  fetchSnapshot?: (options?: FetchLiveWorkOptions) => Promise<LiveWorkSnapshot>;
  createEventSource?: EventSourceFactory;
}

export class LiveWorkStore {
  private readonly origin: string;
  private readonly fetchSnapshot: (options?: FetchLiveWorkOptions) => Promise<LiveWorkSnapshot>;
  private readonly createEventSource?: EventSourceFactory;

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
  private resyncInFlight = false;

  constructor(deps: LiveWorkStoreDeps = {}) {
    this.origin = deps.origin ?? '';
    this.fetchSnapshot = deps.fetchSnapshot ?? ((opts) => fetchLiveWorkSnapshot(opts));
    this.createEventSource = deps.createEventSource;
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

  async refresh(): Promise<void> {
    if (this.refCount === 0) return;
    await this.connect(this.state.snapshot ? 'resyncing' : 'loading');
  }

  private emit(next: LiveWorkFeedState): void {
    this.state = next;
    for (const listener of this.listeners) listener();
  }

  private teardown(): void {
    this.epoch += 1;
    this.resyncInFlight = false;
    this.eventsClient?.close();
    this.eventsClient = null;
  }

  private handleResync(_reason: LiveWorkResyncReason): void {
    if (this.refCount === 0 || this.resyncInFlight) return;
    this.resyncInFlight = true;
    void this.connect('resyncing').finally(() => {
      this.resyncInFlight = false;
    });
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
        this.createEventSource,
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
