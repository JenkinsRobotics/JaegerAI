import { useEffect, useMemo, useRef, useState } from 'react';
import {
  SETUP_CHECKLIST_DISMISSED_KEY,
  SETUP_CHECKLIST_RESET_EVENT,
  areRequiredStepsDone,
  buildSetupSteps,
  dismissSetupChecklist,
  isSetupChecklistDismissed,
  observeChatStateSignals,
  readObservedSetupSignals,
  recordObservedSetupSignals,
  shouldShowSetupChecklist,
  type ObservedSetupSignals,
} from './setup-checklist-model.ts';
import type { OnboardingStatus, Gateway } from '../gateway/index.ts';
import type { ChatState } from './state.ts';

export function useChatSetup(gateway: Gateway, state: ChatState, setDrawer: (value: 'setup') => void) {
  const [onboarding, setOnboarding] = useState<OnboardingStatus | null>(null);
  const [setupDismissed, setSetupDismissed] = useState<boolean>(() => isSetupChecklistDismissed());
  const [observedSetup, setObservedSetup] = useState<ObservedSetupSignals>(() => readObservedSetupSignals());
  const autoCompletedRef = useRef(false);
  // P2-3: load onboarding status and re-check when connection opens or routing/sessions update.
  useEffect(() => {
    if (!gateway.getOnboardingStatus) return;
    if (onboarding?.completed) return;
    let alive = true;
    void gateway.getOnboardingStatus().then((status) => {
      if (alive) setOnboarding(status);
    }).catch(() => { /* gateway unavailable; fall back to Welcome */ });
    return () => { alive = false; };
  }, [gateway, state.connection, state.routing?.primary, state.rows.length, onboarding?.completed]);

  // P2-3: observe real chat actions (first message, first tool call) and persist per browser.
  useEffect(() => {
    const live = observeChatStateSignals(state);
    if (
      (live.hasSentMessage && !observedSetup.hasSentMessage) ||
      (live.hasReviewedTool && !observedSetup.hasReviewedTool)
    ) {
      setObservedSetup(recordObservedSetupSignals(live));
    }
  }, [state.rows, state.pending, state.sessions, observedSetup.hasSentMessage, observedSetup.hasReviewedTool]);

  // P2-3: listen for Settings -> Advanced "Run setup again" reset events or storage changes.
  useEffect(() => {
    const onReset = () => {
      setSetupDismissed(false);
      setDrawer('setup');
      autoCompletedRef.current = false;
      if (gateway.getOnboardingStatus) {
        void gateway.getOnboardingStatus().then((status) => setOnboarding(status)).catch(() => {});
      }
    };
    const onStorage = (e: StorageEvent) => {
      if (e.key === SETUP_CHECKLIST_DISMISSED_KEY) {
        setSetupDismissed(isSetupChecklistDismissed());
      }
    };
    window.addEventListener(SETUP_CHECKLIST_RESET_EVENT, onReset);
    window.addEventListener('storage', onStorage);
    return () => {
      window.removeEventListener(SETUP_CHECKLIST_RESET_EVENT, onReset);
      window.removeEventListener('storage', onStorage);
    };
  }, [gateway]);

  const setupSteps = useMemo(
    () =>
      buildSetupSteps({
        onboarding,
        routingPrimary: state.routing?.primary ?? null,
        hasSentMessage: observedSetup.hasSentMessage,
        hasReviewedTool: observedSetup.hasReviewedTool,
      }),
    [onboarding, state.routing?.primary, observedSetup.hasSentMessage, observedSetup.hasReviewedTool],
  );
  const showSetup = shouldShowSetupChecklist(onboarding, setupDismissed);

  // P2-3: auto-complete onboarding once every required step is observed complete.
  useEffect(() => {
    if (!onboarding || onboarding.completed || autoCompletedRef.current) return;
    if (!gateway.completeOnboarding || !areRequiredStepsDone(setupSteps)) return;
    autoCompletedRef.current = true;
    void gateway.completeOnboarding({}).then((next) => setOnboarding(next)).catch(() => {
      autoCompletedRef.current = false;
    });
  }, [gateway, onboarding, setupSteps]);

  const handleCompleteSetup = async () => {
    if (!gateway.completeOnboarding) {
      dismissSetupChecklist();
      setSetupDismissed(true);
      return;
    }
    const next = await gateway.completeOnboarding({});
    setOnboarding(next);
  };

  const handleDismissSetup = () => {
    dismissSetupChecklist();
    setSetupDismissed(true);
  };

  return { setupSteps, showSetup, handleCompleteSetup, handleDismissSetup };
}
