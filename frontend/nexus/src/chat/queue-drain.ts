// Drain decision for the composer's client-side follow-up queue (BUG-015 / D1).
// Pure and React-free so the reload cases can be unit tested.
//
// Before a reload the drain waits for the reply that was running when the item was queued
// (`awaiting`). After a reload those refs are gone and the transcript comes back from history
// as `kind: 'message'` rows, so a restored queue could never drain. When nothing is awaited,
// an idle, ready session drains the head instead, unless the queue is paused or the last
// turn was stopped or failed.

export type DrainRowLike = {
  kind: string;
  id?: string;
  role?: string;
  status?: string;
  requestId?: string;
  error?: string;
};

export type DrainInput = {
  head: { sid: string } | undefined;
  /** Composer session id, normalized to '' when no session is open. */
  sid: string;
  queueLength: number;
  paused: boolean;
  streaming: boolean;
  /** D2: turn is waiting for an approval/clarification (turnState 'waiting_approval' or openRequest). */
  awaitingApproval?: boolean;
  /** reading, sending, or gateway offline */
  lock: boolean;
  holdSend: boolean;
  draining: boolean;
  /** a head delivery is already in flight (guards re-renders and StrictMode double effects) */
  inFlight: boolean;
  last: DrainRowLike | undefined;
  awaiting: string | null;
  queuedAfterRowId: string | null;
};

export type DrainDecision =
  | { drain: false; pause: boolean }
  | { drain: true; pause: false; nextAwaiting: string | null; nextQueuedAfterRowId: string | null };

const NO: DrainDecision = { drain: false, pause: false };

/** True when the last transcript row shows the previous turn stopped or failed. */
export function lastTurnStoppedOrFailed(last: DrainRowLike | undefined): boolean {
  if (!last) return false;
  if (last.kind === 'reply') return last.status !== 'complete';
  if (last.kind === 'failed') return true;
  if (last.kind === 'message' && last.role === 'assistant' && typeof last.error === 'string' && last.error) return true;
  return false;
}

export function decideQueueDrain(input: DrainInput): DrainDecision {
  const { head, last } = input;
  if (!head || input.paused || input.streaming || input.awaitingApproval || input.lock || input.holdSend || input.draining || input.inFlight) return NO;
  if (head.sid !== input.sid) return NO;

  const hasMore = input.queueLength > 1;
  const after: DrainDecision = {
    drain: true,
    pause: false,
    nextAwaiting: hasMore ? '__pending__' : null,
    nextQueuedAfterRowId: hasMore ? last?.id ?? null : null,
  };

  if (input.awaiting === null) {
    // Restored (or otherwise unanchored) queue: send once the session is idle and ready.
    if (lastTurnStoppedOrFailed(last)) return { drain: false, pause: true };
    // No rows yet: the session was just selected and its history has not arrived, so it is not
    // known whether a turn is still running. Wait for history.
    if (!last) return NO;
    return after;
  }

  // Anchored queue: only after the awaited reply finished successfully (original behavior).
  if (!last || last.kind !== 'reply' || last.status !== 'complete') return NO;
  const matched = input.awaiting === last.requestId
    || (input.awaiting === '__pending__' && (last.id ?? null) !== input.queuedAfterRowId);
  return matched ? after : NO;
}
