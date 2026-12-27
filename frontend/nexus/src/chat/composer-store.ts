// Lifted per-thread composer store (Spec §D.3).
// Preserves draft text, caret selection, attachments, images, queued prompts, model and effort
// across fold/unfold, rotation, Split View, Slide Over, resize. Only text, caret and overrides survive WebView reload.
import type { Attachment } from './bar.ts';
import type { Effort } from './composer-model.ts';

export type QueuedMessage = { sid: string; prompt: string; images: string[]; inputId?: string };

export type ThreadDraft = {
  text: string;
  selectionStart: number;
  selectionEnd: number;
  images: string[];
  docs: Attachment[];
  queue: QueuedMessage[];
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

  constructor(storage?: StorageLike | null) {
    this.storage = storage === undefined ? defaultStorage() : storage;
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
    this.drafts.set(k, draft);
    return draft;
  }

  update(sessionId: string | null | undefined, updater: (prev: ThreadDraft) => ThreadDraft): ThreadDraft {
    const k = this.key(sessionId);
    const prev = this.get(k);
    const next = updater(prev);
    if (next === prev) return prev;
    this.drafts.set(k, next);
    this.saveToStorage(k, next);
    this.emit();
    return next;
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
    if (!earlyHas || targetHas) return target;
    const next: ThreadDraft = {
      ...target,
      text: early.text,
      selectionStart: early.selectionStart,
      selectionEnd: early.selectionEnd,
      images: early.images.slice(),
      docs: early.docs.slice(),
      queue: early.queue.map((item) => ({ ...item, sid: id })),
      ...(early.modelOverride ? { modelOverride: early.modelOverride } : {}),
      ...(early.effortOverride ? { effortOverride: early.effortOverride } : {}),
    };
    const cleared = emptyThreadDraft();
    this.drafts.set(this.key(null), cleared);
    this.drafts.set(this.key(id), next);
    this.saveToStorage(this.key(null), cleared);
    this.saveToStorage(this.key(id), next);
    this.emit();
    return next;
  }

  async deliverHead(item: QueuedMessage, send: () => Promise<boolean> | void): Promise<boolean> {
    if (this.get(item.sid).queue[0] !== item || await send() !== true) return false;
    this.update(item.sid, prev => prev.queue[0] === item ? { ...prev, queue: prev.queue.slice(1) } : prev);
    return true;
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
