import { emptyState, reduce, type ChatAction, type ChatState } from './state.ts';
import type { GatewayEvent } from '../gateway/index.ts';

export type TabPreview = Pick<ChatState, 'rows' | 'pending' | 'turnState' | 'todoSteps' | 'todoRequestId'> & { unread: boolean };

/** Only presentation state can be cached. Approval requests and browser grants remain session-owned. */
export function updatePreview(sid: string, view: TabPreview, event: GatewayEvent): TabPreview {
  const next = reduce({ ...emptyState(), ...view, sessionId: sid }, { ...event, sessionId: sid } as ChatAction);
  const { pending, turnState, todoSteps, todoRequestId } = next;
  return {
    rows: next.rows.slice(-100), pending, turnState, todoSteps, todoRequestId,
    unread: event.type !== 'history' && (view.unread || event.type === 'message.complete' || event.type === 'error'),
  };
}
