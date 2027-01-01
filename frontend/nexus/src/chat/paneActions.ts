import type { ChatState } from './state.ts';

// A global native action can arrive after a tab switch. Only the exact pending
// request may be approved. Untargeted intents open Chats for manual review.
export function matchesApproval(state: Pick<ChatState, 'sessionId' | 'openRequest'>,
  intent?: { sessionId?: string; requestId?: string } | null) {
  return !!intent?.sessionId && !!intent.requestId && state.sessionId === intent.sessionId
    && state.openRequest?.kind === 'approval' && state.openRequest.requestId === intent.requestId;
}
