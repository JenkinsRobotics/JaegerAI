// Pure model & browser-storage helpers for the P2-3 first-run setup checklist.
// Zero DOM imports so unit tests run in plain node.
import type { OnboardingStatus } from '../gateway/index.ts';
import type { ChatState } from './state.ts';

export const SETUP_CHECKLIST_DISMISSED_KEY = 'nexus.setup.checklist.dismissed';
export const SETUP_CHECKLIST_OBSERVED_KEY = 'nexus.setup.checklist.observed';
export const SETUP_CHECKLIST_RESET_EVENT = 'nexus:setup-checklist-reset';

export type SetupStepAction = 'open_settings' | 'send_prompt' | 'none';
export type SetupStepId =
  | 'pick_model'
  | 'name_yourself'
  | 'first_message'
  | 'review_tool'
  | 'connect_channel';

export interface SetupStep {
  id: SetupStepId;
  title: string;
  description: string;
  done: boolean;
  optional?: boolean;
  action: SetupStepAction;
  actionLabel?: string;
  settingsTab?: string;
  prompt?: string;
}

export interface ObservedSetupSignals {
  hasSentMessage: boolean;
  hasReviewedTool: boolean;
}

export interface SetupChecklistSignals {
  onboarding: OnboardingStatus | null;
  routingPrimary?: string | null;
  hasSentMessage?: boolean;
  hasReviewedTool?: boolean;
  connectorsCount?: number;
}

export type SetupStorage = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

export function setupStorage(): SetupStorage | null {
  try {
    const s = (globalThis as { localStorage?: unknown }).localStorage as Partial<SetupStorage> | undefined;
    if (s && typeof s.getItem === 'function' && typeof s.setItem === 'function' && typeof s.removeItem === 'function') {
      return s as SetupStorage;
    }
  } catch {
    // Storage unavailable (private mode or non-browser test).
  }
  return null;
}

export function isSetupChecklistDismissed(storage: SetupStorage | null = setupStorage()): boolean {
  if (!storage) return false;
  try {
    return storage.getItem(SETUP_CHECKLIST_DISMISSED_KEY) === '1';
  } catch {
    return false;
  }
}

export function dismissSetupChecklist(storage: SetupStorage | null = setupStorage()): void {
  if (!storage) return;
  try {
    storage.setItem(SETUP_CHECKLIST_DISMISSED_KEY, '1');
  } catch {
    // Ignore quota/privacy errors.
  }
}

export function resetSetupChecklistDismissal(storage: SetupStorage | null = setupStorage()): void {
  if (storage) {
    try {
      storage.removeItem(SETUP_CHECKLIST_DISMISSED_KEY);
    } catch {
      // Ignore storage errors.
    }
  }
  try {
    const win = (globalThis as { window?: { dispatchEvent?: (e: Event) => boolean } }).window;
    if (win && typeof win.dispatchEvent === 'function' && typeof Event === 'function') {
      win.dispatchEvent(new Event(SETUP_CHECKLIST_RESET_EVENT));
    }
  } catch {
    // Non-browser environment.
  }
}

export function readObservedSetupSignals(storage: SetupStorage | null = setupStorage()): ObservedSetupSignals {
  if (!storage) return { hasSentMessage: false, hasReviewedTool: false };
  try {
    const raw = storage.getItem(SETUP_CHECKLIST_OBSERVED_KEY);
    if (!raw) return { hasSentMessage: false, hasReviewedTool: false };
    const parsed = JSON.parse(raw) as Partial<ObservedSetupSignals>;
    return {
      hasSentMessage: Boolean(parsed?.hasSentMessage),
      hasReviewedTool: Boolean(parsed?.hasReviewedTool),
    };
  } catch {
    return { hasSentMessage: false, hasReviewedTool: false };
  }
}

export function recordObservedSetupSignals(
  patch: Partial<ObservedSetupSignals>,
  storage: SetupStorage | null = setupStorage(),
): ObservedSetupSignals {
  const prev = readObservedSetupSignals(storage);
  const next: ObservedSetupSignals = {
    hasSentMessage: prev.hasSentMessage || Boolean(patch.hasSentMessage),
    hasReviewedTool: prev.hasReviewedTool || Boolean(patch.hasReviewedTool),
  };
  if (storage && (next.hasSentMessage !== prev.hasSentMessage || next.hasReviewedTool !== prev.hasReviewedTool)) {
    try {
      storage.setItem(SETUP_CHECKLIST_OBSERVED_KEY, JSON.stringify(next));
    } catch {
      // Ignore storage errors.
    }
  }
  return next;
}

/** Extract setup completion signals from live ChatState rows, pending draft, and sessions. */
export function observeChatStateSignals(
  state: Pick<ChatState, 'rows' | 'pending' | 'openRequest' | 'sessions'>,
): ObservedSetupSignals {
  let hasSentMessage = false;
  let hasReviewedTool = false;

  for (const row of state.rows) {
    if (row.kind === 'message' && row.role === 'user' && row.content.trim().length > 0) {
      hasSentMessage = true;
    }
    if (row.kind === 'reply' && row.tools.length > 0) {
      hasReviewedTool = true;
    }
  }

  if (state.pending && state.pending.tools.length > 0) {
    hasReviewedTool = true;
  }

  return { hasSentMessage, hasReviewedTool };
}

/** Whether the first-run setup checklist should replace Welcome on an empty chat. */
export function shouldShowSetupChecklist(onboarding: OnboardingStatus | null, dismissed: boolean): boolean {
  if (!onboarding) return false;
  if (onboarding.completed) return false;
  if (dismissed) return false;
  return true;
}

export function buildSetupSteps(signals: SetupChecklistSignals): SetupStep[] {
  const onboarding = signals.onboarding;
  const primaryModel = String(onboarding?.model_routing?.primary ?? signals.routingPrimary ?? '').trim();
  const hasModel = primaryModel.length > 0 && primaryModel.toLowerCase() !== 'auto';
  const hasIdentity = Boolean(onboarding?.identity_customized);
  const hasMessage = Boolean(signals.hasSentMessage);
  const hasTool = Boolean(signals.hasReviewedTool);
  const hasChannel =
    (onboarding?.channels_configured?.length ?? 0) > 0 || (signals.connectorsCount ?? 0) > 0;

  return [
    {
      id: 'pick_model',
      title: 'Pick a primary model',
      description: hasModel ? 'Using ' + primaryModel + '.' : 'Choose your default model for replies.',
      done: hasModel,
      action: 'open_settings',
      actionLabel: 'Choose model',
      settingsTab: 'models',
    },
    {
      id: 'name_yourself',
      title: 'Introduce yourself',
      description: hasIdentity
        ? 'Your name and profile are saved.'
        : 'Tell Jaeger your name so it can personalize replies.',
      done: hasIdentity,
      action: 'send_prompt',
      actionLabel: 'Introduce',
      prompt: 'Hi Jaeger, please remember my name and how I like to work.',
    },
    {
      id: 'first_message',
      title: 'Send your first message',
      description: hasMessage
        ? 'First conversation started.'
        : 'Try asking a question or starting a quick task.',
      done: hasMessage,
      action: 'send_prompt',
      actionLabel: 'Try prompt',
      prompt: 'What can you help me with today?',
    },
    {
      id: 'review_tool',
      title: 'Approve or review a tool call',
      description: hasTool
        ? 'Tool execution observed.'
        : 'Watch Jaeger run a safe check and review its tool output.',
      done: hasTool,
      action: 'send_prompt',
      actionLabel: 'Run check',
      prompt: 'Check the current date, time, and system status for me.',
    },
    {
      id: 'connect_channel',
      title: 'Connect a connector or channel',
      description: hasChannel
        ? 'At least one connector or channel is configured.'
        : 'Optional: link MCP tools, Slack, Telegram, or Matrix.',
      done: hasChannel,
      optional: true,
      action: 'open_settings',
      actionLabel: 'Connectors',
      settingsTab: 'connectors',
    },
  ];
}

export function countCompletedSteps(steps: readonly SetupStep[]): {
  done: number;
  total: number;
  requiredDone: number;
  requiredTotal: number;
} {
  let done = 0;
  let requiredDone = 0;
  let requiredTotal = 0;
  for (const step of steps) {
    if (step.done) done++;
    if (!step.optional) {
      requiredTotal++;
      if (step.done) requiredDone++;
    }
  }
  return { done, total: steps.length, requiredDone, requiredTotal };
}

export function areRequiredStepsDone(steps: readonly SetupStep[]): boolean {
  const { requiredDone, requiredTotal } = countCompletedSteps(steps);
  return requiredTotal > 0 && requiredDone === requiredTotal;
}
