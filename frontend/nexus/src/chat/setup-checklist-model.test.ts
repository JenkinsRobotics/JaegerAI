import test from 'node:test';
import assert from 'node:assert/strict';
import type { OnboardingStatus } from '../gateway/index.ts';
import {
  SETUP_CHECKLIST_DISMISSED_KEY,
  areRequiredStepsDone,
  buildSetupSteps,
  countCompletedSteps,
  dismissSetupChecklist,
  isSetupChecklistDismissed,
  observeChatStateSignals,
  readObservedSetupSignals,
  recordObservedSetupSignals,
  resetSetupChecklistDismissal,
  shouldShowSetupChecklist,
  type SetupStorage,
} from './setup-checklist-model.ts';

function memoryStorage(initial: Record<string, string> = {}): SetupStorage & { data: Map<string, string> } {
  const data = new Map(Object.entries(initial));
  return {
    data,
    getItem: (key) => data.get(key) ?? null,
    setItem: (key, value) => void data.set(key, String(value)),
    removeItem: (key) => void data.delete(key),
  };
}

function freshOnboarding(overrides: Partial<OnboardingStatus> = {}): OnboardingStatus {
  return {
    completed: false,
    completed_at: null,
    identity: { owner_name: 'Owner' },
    identity_customized: false,
    model_routing: {},
    starter_skills_count: 3,
    channels_configured: [],
    active_goals_count: 0,
    droid_available: false,
    living_avatar_configured: false,
    autonomy_enabled: true,
    next_steps: ['Introduce yourself'],
    ...overrides,
  };
}

test('fresh profile shows the setup checklist instead of Welcome and starts with 0 completed steps', () => {
  const status = freshOnboarding();
  assert.equal(shouldShowSetupChecklist(status, false), true);
  assert.equal(shouldShowSetupChecklist(null, false), false);

  const steps = buildSetupSteps({ onboarding: status });
  assert.equal(steps.length, 5);
  assert.deepEqual(
    steps.map((s) => [s.id, s.done, Boolean(s.optional)]),
    [
      ['pick_model', false, false],
      ['name_yourself', false, false],
      ['first_message', false, false],
      ['review_tool', false, false],
      ['connect_channel', false, true],
    ],
  );
  assert.equal(areRequiredStepsDone(steps), false);
});

test('each step ticks automatically when its observed condition is met', () => {
  const steps = buildSetupSteps({
    onboarding: freshOnboarding({
      identity_customized: true,
      model_routing: { primary: 'claude-sonnet-4-6' },
      channels_configured: ['matrix'],
    }),
    hasSentMessage: true,
    hasReviewedTool: true,
  });
  for (const step of steps) {
    assert.equal(step.done, true, 'expected ' + step.id + ' to be done');
  }
  const counts = countCompletedSteps(steps);
  assert.deepEqual(counts, { done: 5, total: 5, requiredDone: 4, requiredTotal: 4 });
  assert.equal(areRequiredStepsDone(steps), true);
});

test('areRequiredStepsDone ignores the optional connector step', () => {
  const steps = buildSetupSteps({
    onboarding: freshOnboarding({ identity_customized: true }),
    routingPrimary: 'gpt-5',
    hasSentMessage: true,
    hasReviewedTool: true,
  });
  assert.equal(steps.find((s) => s.id === 'connect_channel')?.done, false);
  assert.equal(areRequiredStepsDone(steps), true);
});

test('dismiss persists in storage and resetSetupChecklistDismissal restores visibility', () => {
  const store = memoryStorage();
  const status = freshOnboarding();

  assert.equal(isSetupChecklistDismissed(store), false);
  assert.equal(shouldShowSetupChecklist(status, isSetupChecklistDismissed(store)), true);

  dismissSetupChecklist(store);
  assert.equal(store.data.get(SETUP_CHECKLIST_DISMISSED_KEY), '1');
  assert.equal(isSetupChecklistDismissed(store), true);
  assert.equal(shouldShowSetupChecklist(status, isSetupChecklistDismissed(store)), false);

  resetSetupChecklistDismissal(store);
  assert.equal(store.data.has(SETUP_CHECKLIST_DISMISSED_KEY), false);
  assert.equal(isSetupChecklistDismissed(store), false);
  assert.equal(shouldShowSetupChecklist(status, isSetupChecklistDismissed(store)), true);
});

test('once completed is true the checklist never shows again', () => {
  const completed = freshOnboarding({ completed: true, completed_at: 1766200000 });
  assert.equal(shouldShowSetupChecklist(completed, false), false);
  assert.equal(shouldShowSetupChecklist(completed, true), false);
});

test('observeChatStateSignals and storage recording track first message and tool review', () => {
  const store = memoryStorage();
  assert.deepEqual(readObservedSetupSignals(store), { hasSentMessage: false, hasReviewedTool: false });

  const s1 = observeChatStateSignals({
    rows: [{ kind: 'message', id: 'm1', role: 'user', content: 'Hello Jaeger', createdAt: 1 }],
    pending: null,
    openRequest: null,
    sessions: [],
  });
  assert.deepEqual(s1, { hasSentMessage: true, hasReviewedTool: false });
  const r1 = recordObservedSetupSignals(s1, store);
  assert.deepEqual(r1, { hasSentMessage: true, hasReviewedTool: false });

  const s2 = observeChatStateSignals({
    rows: [
      {
        kind: 'reply',
        id: 'r1',
        requestId: 'req1',
        answer: 'Done',
        reasoning: '',
        tools: [{ callId: 'c1', tool: 'clock', status: 'complete' }],
        status: 'complete',
      },
    ],
    pending: null,
    openRequest: null,
    sessions: [],
  });
  assert.deepEqual(s2, { hasSentMessage: false, hasReviewedTool: true });
  const r2 = recordObservedSetupSignals(s2, store);
  assert.deepEqual(r2, { hasSentMessage: true, hasReviewedTool: true });
  assert.deepEqual(readObservedSetupSignals(store), { hasSentMessage: true, hasReviewedTool: true });
});
