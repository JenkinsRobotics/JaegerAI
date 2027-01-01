import { useEffect, useRef } from 'react';
import type { ChatController } from './controller.ts';
import type { ChatState } from './state.ts';
import { syncIOSHandoff, syncIOSLiveActivity } from '../shell/iosBridge.ts';
import type { LivePlanSummary } from './live-plan.ts';

export function useChatActivity(controller: ChatController, state: ChatState, activeSessionTitle: string,
  livePlan: LivePlanSummary | null, isSplitChild: boolean) {
  useEffect(() => {
    if (state.sessionId && !isSplitChild) {
      syncIOSHandoff(state.sessionId, activeSessionTitle);
    }
  }, [state.sessionId, activeSessionTitle, isSplitChild]);

  // Sync running agent progress & approval requests to iOS Dynamic Island / Lock Screen Live Activity & Widgets
  const liveActivityActiveRef = useRef<string | null>(null);
  useEffect(() => {
    const sid = state.sessionId || 'default';
    if (liveActivityActiveRef.current && liveActivityActiveRef.current !== sid) {
      syncIOSLiveActivity({action: 'end', sessionId: liveActivityActiveRef.current, title: '', step: 'Closed'});
      liveActivityActiveRef.current = null;
    }
    const needsApproval = Boolean(state.openRequest);
    const isRunning = Boolean(state.pending) || Boolean(livePlan && livePlan.steps.some((s) => s.state === 'active'));
    if (needsApproval || isRunning) {
      const doneCount = livePlan ? livePlan.steps.filter((s) => s.state === 'done').length : 0;
      const totalCount = livePlan ? livePlan.steps.length : 0;
      const progress = totalCount > 0 ? doneCount / totalCount : undefined;
      const activeStep = livePlan?.steps.find((s) => s.state === 'active')?.title;
      const stepLabel = needsApproval
        ? `Approval needed: ${state.openRequest?.toolName || 'Action'}`
        : activeStep || (state.pending ? 'Responding…' : 'Working…');
      syncIOSLiveActivity({
        action: liveActivityActiveRef.current ? 'update' : 'start',
        sessionId: sid,
        title: activeSessionTitle,
        step: stepLabel,
        progress,
        needsApproval,
      });
      liveActivityActiveRef.current = sid;
    } else if (liveActivityActiveRef.current) {
      liveActivityActiveRef.current = null;
      syncIOSLiveActivity({
        action: 'end',
        sessionId: sid,
        title: activeSessionTitle,
        step: 'Done',
        progress: 1,
        needsApproval: false,
      });
    }
  }, [state.sessionId, state.openRequest, state.pending, livePlan, activeSessionTitle]);

  useEffect(() => () => {
    const sid = liveActivityActiveRef.current;
    if (sid) syncIOSLiveActivity({action: 'end', sessionId: sid, title: '', step: 'Closed'});
    liveActivityActiveRef.current = null;
  }, []);

  useEffect(() => {
    const onNetworkOnline = () => {
      if (state.connection !== 'open') {
        void controller.reconnect();
      }
    };
    window.addEventListener('jaeger:ios-network-online', onNetworkOnline);
    return () => {
      window.removeEventListener('jaeger:ios-network-online', onNetworkOnline);
    };
  }, [controller, state.openRequest, state.connection]);

}
