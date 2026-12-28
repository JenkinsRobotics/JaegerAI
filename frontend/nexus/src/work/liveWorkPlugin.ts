import type { FC, ReactNode } from 'react';
import type { LiveWorkSnapshot } from './liveWorkContract.ts';

export interface LiveWorkViewProps {
  snapshot: LiveWorkSnapshot | null;
  connection: 'loading' | 'live' | 'resyncing' | 'error';
  error: string | null;
  selectedPlanId: string | null;
  onSelectPlan: (planId: string | null) => void;
  onOpenChat: (sessionId: string) => void;
}

export interface LiveWorkViewPlugin {
  id: string;
  label: string;
  icon: ReactNode;
  Component: FC<LiveWorkViewProps>;
}
