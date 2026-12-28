// Per-session persistence for unsubmitted queued chat messages (BUG-015).
// The composer draft store keeps queued prompts in memory only, so a browser or WebView
// reload used to drop them. This module mirrors each session's queue into localStorage
// (falling back to sessionStorage when localStorage is unavailable) under
// `jaeger.nexus.chat.queue.v1:<sessionId>`, and removes the key once the queue is empty.
import type { QueuedMessage, StorageLike } from './composer-store.ts';

export const QUEUE_STORAGE_PREFIX = 'jaeger.nexus.chat.queue.v1:';
export const DEFAULT_QUEUE_THREAD_KEY = '__default__';

/** Storage key for one session's queued messages. */
export function queueStorageKey(sessionId?: string | null): string {
  const id = sessionId && sessionId.trim() ? sessionId : DEFAULT_QUEUE_THREAD_KEY;
  return QUEUE_STORAGE_PREFIX + id;
}

function tryStorage(pick: () => Storage | undefined): StorageLike | null {
  try {
    return pick() ?? null;
  } catch {
    return null;
  }
}

let resolvedDefault: StorageLike | null | undefined;

/** localStorage when usable, otherwise sessionStorage, otherwise null. Resolved once. */
export function defaultQueueStorage(): StorageLike | null {
  if (resolvedDefault !== undefined) return resolvedDefault;
  const local = tryStorage(() => (typeof localStorage !== 'undefined' ? localStorage : undefined));
  let chosen: StorageLike | null = null;
  if (local) {
    try {
      // Private-mode Safari exposes localStorage but throws on write.
      const probe = QUEUE_STORAGE_PREFIX + '__probe__';
      local.setItem(probe, '1');
      local.removeItem(probe);
      chosen = local;
    } catch {
      chosen = null;
    }
  }
  if (!chosen) chosen = tryStorage(() => (typeof sessionStorage !== 'undefined' ? sessionStorage : undefined));
  resolvedDefault = chosen;
  return chosen;
}

/** Keep only well-formed entries; returns [] for anything else. */
export function sanitizeQueuedMessages(value: unknown, sessionId?: string | null): QueuedMessage[] {
  const list = Array.isArray(value)
    ? value
    : value && typeof value === 'object' && Array.isArray((value as { queue?: unknown }).queue)
      ? (value as { queue: unknown[] }).queue
      : null;
  if (!list) return [];
  const fallbackSid = sessionId && sessionId.trim() ? sessionId.trim() : '';
  const out: QueuedMessage[] = [];
  for (const entry of list) {
    if (!entry || typeof entry !== 'object') continue;
    const e = entry as Record<string, unknown>;
    if (typeof e.prompt !== 'string' || !e.prompt.trim()) continue;
    const images = Array.isArray(e.images) ? e.images.filter((x): x is string => typeof x === 'string') : [];
    // The drain loop only sends items whose sid matches the open session, so pin restored
    // items to the session they were stored under.
    const sid = fallbackSid || (typeof e.sid === 'string' ? e.sid : '');
    const item: QueuedMessage = { sid, prompt: e.prompt, images };
    if (typeof e.inputId === 'string' && e.inputId) item.inputId = e.inputId;
    out.push(item);
  }
  return out;
}

/** Read a session's persisted queue. Never throws; corrupt or missing data yields []. */
export function loadQueuedMessages(sessionId: string | null | undefined, storage?: StorageLike | null): QueuedMessage[] {
  const store = storage === undefined ? defaultQueueStorage() : storage;
  if (!store) return [];
  let raw: string | null = null;
  try {
    raw = store.getItem(queueStorageKey(sessionId));
  } catch {
    return [];
  }
  if (!raw) return [];
  try {
    return sanitizeQueuedMessages(JSON.parse(raw), sessionId);
  } catch {
    return [];
  }
}

/** Write a session's queue, or remove its key when the queue is empty. Never throws. */
export function saveQueuedMessages(
  sessionId: string | null | undefined,
  queue: readonly QueuedMessage[],
  storage?: StorageLike | null,
): void {
  const store = storage === undefined ? defaultQueueStorage() : storage;
  if (!store) return;
  const key = queueStorageKey(sessionId);
  try {
    if (!queue.length) {
      store.removeItem(key);
      return;
    }
    store.setItem(key, JSON.stringify(queue.map((q) => ({
      sid: q.sid,
      prompt: q.prompt,
      images: q.images,
      ...(q.inputId ? { inputId: q.inputId } : {}),
    }))));
  } catch {
    // Quota or private-mode error: keep the in-memory queue intact.
  }
}

/** Remove a session's persisted queue. Never throws. */
export function clearQueuedMessages(sessionId: string | null | undefined, storage?: StorageLike | null): void {
  saveQueuedMessages(sessionId, [], storage);
}
