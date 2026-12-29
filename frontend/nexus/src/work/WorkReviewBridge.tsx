// Carries the active chat session through the legacy Work board to WorkReview.
import { createContext, type ReactNode } from 'react';

export interface WorkReviewBridgeValue {
  sessionId?: string;
  openChat: () => void;
}

export const WorkReviewBridgeContext = createContext<WorkReviewBridgeValue | null>(null);

export function WorkReviewBridge({ sessionId, openChat, children }: WorkReviewBridgeValue & { children: ReactNode }) {
  return (
    <WorkReviewBridgeContext.Provider value={{ sessionId, openChat }}>
      {children}
    </WorkReviewBridgeContext.Provider>
  );
}
