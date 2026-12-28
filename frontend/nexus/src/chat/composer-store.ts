// Lifted per-thread composer store (Spec §D.3).
// Preserves draft text, caret selection, attachments, images, queued prompts, model and effort
// across fold/unfold, rotation, Split View, Slide Over, resize. Text, caret and overrides survive WebView reload in sessionStorage; queued prompts survive in localStorage (BUG-015).
import type { Attachment } from './bar.ts';
import type { Effort } from './composer-model.ts';
import { defaultQueueStorage, loadStoredQueue, saveStoredQueue } from './queuedMessagesStorage.ts';

export type QueuedMessage = { sid: string; prompt: string; images: string[]; inputId?: string };

export type ThreadDraft = {
  text: string;
  selectionStart: number;
  selectionEnd: number;
  images: string[];
  docs: Attachment[];
  queue: QueuedMessage[];
  /** Queue paused (failed delivery, stopped/failed reply, Stop). Persisted with the queue (N2). */
  queuePaused?: boolean;
  modelOverride?: string;
  effortOverride?: Effort;
};

type PersistedDraft = {
  text: string;
  selectionStart: number;
  selectionEnd: number;
  modelOverride?: string;
  effortOverride?: Effort;
};

const STORAGE_PREFIX = 'jaeger.nexus.composer.draft.v1:';
const DEFAULT_THREAD_KEY = '__default__';

export function emptyThreadDraft(): ThreadDraft {
  return {
    text: '',
    selectionStart: 0,
    selectionEnd: 0,
    images: [],
    docs: [],
    queue: [],
  };
}

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

function defaultStorage(): StorageLike | null {
  try {
    return typeof sessionStorage !== 'undefined' ? sessionStorage : null;
  } catch {
    return null;
  }
}

export class ComposerDraftStore {
  private readonly drafts = new Map<string, ThreadDraft>();
  private readonly listeners = new Set<() => void>();
  private readonly storage: StorageLike | null;

  private readonly queueStorage: StorageLike | null;
  /** Sessions whose persisted queue has been read once; later reads trust memory. */
  private readonly queueHydrated = new Set<string>();

  /**
   * `storage` backs draft text (sessionStorage by default). `queueStorage` backs unsubmitted
   * queued messages (localStorage by default, BUG-015). When a caller injects draft storage
   * (tests), the queue uses that same storage unless `queueStorage` is given explicitly, so
   * injected stores stay isolated from the real browser storage.
   */
  constructor(storage?: StorageLike | null, queueStorage?: StorageLike | null) {
    this.storage = storage === undefined ? defaultStorage() : storage;
    this.queueStorage = queueStorage !== undefined ? queueStorage : storage === undefined ? defaultQueueStorage() : storage;
  }

  private key(sessionId?: string | null): string {
    return sessionId && sessionId.trim() ? sessionId : DEFAULT_THREAD_KEY;
  }

  get(sessionId?: string | null): ThreadDraft {
    const k = this.key(sessionId);
    const existing = this.drafts.get(k);
    if (existing) return existing;
    const restored = this.loadFromStorage(k);
    const draft = restored ?? emptyThreadDraft();
    this.drafts.set(k, this.hydrateQueue(k, draft));
    return this.drafts.get(k)!;
  }

  /**
   * Restore a session's persisted queue if it has not been read yet (mount or session switch).
   * Once a session is hydrated, its in-memory queue is authoritative, so this never overwrites
   * live state and never writes another session's queue into storage.
   */
  restoreQueuedMessages(sessionId: string | null | undefined): ThreadDraft {
    return this.get(sessionId);
  }

  private hydrateQueue(k: string, draft: ThreadDraft): ThreadDraft {
    if (this.queueHydrated.has(k)) return draft;
    this.queueHydrated.add(k);
    if (draft.queue.length) return draft;
    const stored = loadStoredQueue(k, this.queueStorage);
    return stored.queue.length ? { ...draft, queue: stored.queue, queuePaused: stored.paused } : draft;
  }

  update(sessionId: string | null | undefined, updater: (prev: ThreadDraft) => ThreadDraft): ThreadDraft {
    const k = this.key(sessionId);
    const prev = this.get(k);
    const next = updater(prev);
    if (next === prev) return prev;
    this.drafts.set(k, next);
    this.queueHydrated.add(k);
    this.saveToStorage(k, next);
    if (next.queue !== prev.queue || Boolean(next.queuePaused) !== Boolean(prev.queuePaused)) {
      saveStoredQueue(k, next.queue, Boolean(next.queuePaused) && next.queue.length > 0, this.queueStorage);
    }
    this.emit();
    return next;
  }

  /** Pause or resume a session's queue; the flag is persisted alongside the queue. */
  setQueuePaused(sessionId: string | null | undefined, paused: boolean): ThreadDraft {
    return this.update(sessionId, (prev) => (Boolean(prev.queuePaused) === paused ? prev : { ...prev, queuePaused: paused }));
  }

  patch(sessionId: string | null | undefined, partial: Partial<ThreadDraft>): ThreadDraft {
    return this.update(sessionId, (prev) => ({ ...prev, ...partial }));
  }

  clearSent(sessionId: string | null | undefined, sent?: ThreadDraft): ThreadDraft {
    const current = this.get(sessionId);
    if (sent && (current.text !== sent.text || current.images !== sent.images || current.docs !== sent.docs)) return current;
    return this.update(sessionId, (prev) => ({
      ...prev,
      text: '',
      selectionStart: 0,
      selectionEnd: 0,
      images: [],
      docs: [],
    }));
  }

  /** Move text and images typed before any chat was open onto that chat, once. */
  adopt(sessionId: string): ThreadDraft {
    const id = sessionId.trim();
    if (!id) return this.get(null);
    const early = this.get(null);
    const target = this.get(id);
    const earlyHas = Boolean(early.text || early.images.length || early.docs.length || early.queue.length);
    const targetHas = Boolean(target.text || target.images.length || target.docs.length || target.queue.length);
    if (!earlyHas) return target;
    if (targetHas) {
      // N1: the target keeps its own draft, but a pre-session queue must not stay orphaned under
      // the default key (it would resurface in a later blank chat). Append it after the target's
      // own queued items, pinned to the target session, and clear it from the default draft.
      if (!early.queue.length) return target;
      const merged: ThreadDraft = {
        ...target,
        queue: [...target.queue, ...early.queue.map((item) => ({ ...item, sid: id }))],
        // N4: keep the queue paused if either side was paused.
        ...(target.queuePaused || early.queuePaused ? { queuePaused: true } : {}),
      };
      const earlyCleared: ThreadDraft = { ...early, queue: [], queuePaused: false };
      this.drafts.set(this.key(null), earlyCleared);
      this.drafts.set(this.key(id), merged);
      this.queueHydrated.add(this.key(null));
      this.queueHydrated.add(this.key(id));
      saveStoredQueue(this.key(null), [], false, this.queueStorage);
      saveStoredQueue(this.key(id), merged.queue, Boolean(merged.queuePaused), this.queueStorage);
      this.emit();
      return merged;
    }
    const next: ThreadDraft = {
      ...target,
      text: early.text,
      selectionStart: early.selectionStart,
      selectionEnd: early.selectionEnd,
      images: early.images.slice(),
      docs: early.docs.slice(),
      queue: early.queue.map((item) => ({ ...item, sid: id })),
      ...(early.queuePaused ? { queuePaused: true } : {}),
      ...(early.modelOverride ? { modelOverride: early.modelOverride } : {}),
      ...(early.effortOverride ? { effortOverride: early.effortOverride } : {}),
    };
    const cleared = emptyThreadDraft();
    this.drafts.set(this.key(null), cleared);
    this.drafts.set(this.key(id), next);
    this.queueHydrated.add(this.key(null));
    this.queueHydrated.add(this.key(id));
    this.saveToStorage(this.key(null), cleared);
    this.saveToStorage(this.key(id), next);
    saveStoredQueue(this.key(null), cleared.queue, false, this.queueStorage);
    saveStoredQueue(this.key(id), next.queue, Boolean(next.queuePaused), this.queueStorage);
    this.emit();
    return next;
  }

  async deliverHead(item: QueuedMessage, send: () => Promise<boolean> | void): Promise<boolean> {
    if (this.get(item.sid).queue[0] !== item) return false;
    let accepted = false;
    try {
      accepted = (await send()) === true;
    } catch (e) {
      this.pauseAfterFailedDelivery(item);
      throw e;
    }
    if (!accepted) {
      this.pauseAfterFailedDelivery(item);
      return false;
    }
    this.update(item.sid, prev => prev.queue[0] === item ? { ...prev, queue: prev.queue.slice(1) } : prev);
    return true;
  }

  /** N2: a failed delivery pauses the queue and persists that, so a reload does not auto-send it. */
  private pauseAfterFailedDelivery(item: QueuedMessage) {
    if (this.get(item.sid).queue[0] === item) this.setQueuePaused(item.sid, true);
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  private emit() {
    for (const listener of this.listeners) listener();
  }

  private loadFromStorage(k: string): ThreadDraft | null {
    if (!this.storage) return null;
    try {
      const raw = this.storage.getItem(STORAGE_PREFIX + k);
      if (!raw) return null;
      const parsed = JSON.parse(raw) as Partial<PersistedDraft>;
      if (!parsed || typeof parsed !== 'object') return null;
      const text = typeof parsed.text === 'string' ? parsed.text : '';
      const selectionStart = typeof parsed.selectionStart === 'number' ? parsed.selectionStart : text.length;
      const selectionEnd = typeof parsed.selectionEnd === 'number' ? parsed.selectionEnd : selectionStart;
      return {
        ...emptyThreadDraft(),
        text,
        selectionStart,
        selectionEnd,
        ...(typeof parsed.modelOverride === 'string' ? { modelOverride: parsed.modelOverride } : {}),
        ...(typeof parsed.effortOverride === 'string' ? { effortOverride: parsed.effortOverride as Effort } : {}),
      };
    } catch {
      return null;
    }
  }

  private saveToStorage(k: string, draft: ThreadDraft) {
    if (!this.storage) return;
    try {
      const empty = !draft.text && !draft.modelOverride && !draft.effortOverride;
      if (empty) {
        this.storage.removeItem(STORAGE_PREFIX + k);
        return;
      }
      const payload: PersistedDraft = {
        text: draft.text,
        selectionStart: draft.selectionStart,
        selectionEnd: draft.selectionEnd,
        ...(draft.modelOverride ? { modelOverride: draft.modelOverride } : {}),
        ...(draft.effortOverride ? { effortOverride: draft.effortOverride } : {}),
      };
      this.storage.setItem(STORAGE_PREFIX + k, JSON.stringify(payload));
    } catch {
      // sessionStorage quota or private-mode error: keep in-memory draft intact
    }
  }
}

export const composerDraftStore = new ComposerDraftStore();
