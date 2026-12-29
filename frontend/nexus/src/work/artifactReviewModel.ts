// Antigravity-style Artifact Review model for the Live Work tab.
// Derives typed Plan, Task List, and Walkthrough + Verification Evidence artifacts from LiveWorkSnapshot.

import type { ArtifactFileSummary } from '../gateway/liveWorkActions.ts';
import type { LiveWorkSnapshot, WorkPlan, WorkReceipt, WorkStep } from './liveWorkContract.ts';

export type ArtifactTabId = 'plan' | 'tasks' | 'walkthrough';

export interface WalkthroughEvidenceEntry {
  stepId: string;
  stepTitle: string;
  state: string;
  verification: WorkStep['verification'];
  deliverables: string[];
  result: string;
  receipts: WorkReceipt[];
}

export interface LiveArtifactBundle {
  plan: WorkPlan | null;
  canApprove: boolean;
  approveLabel: string;
  taskCounts: {
    total: number;
    done: number;
    verified: number;
    failed: number;
    active: number;
  };
  walkthrough: WalkthroughEvidenceEntry[];
  receiptSummary: {
    total: number;
    passed: number;
    failed: number;
  };
  linkedSessionId: string;
  linkedAgentId: string;
  files: ArtifactFileSummary[];
}

export function canApprovePlanState(state: string): boolean {
  const norm = (state || '').trim().toLowerCase();
  return norm === 'suggested' || norm === 'draft' || norm === 'proposed' || norm === 'ready' || norm === 'paused' || norm === 'pending_approval';
}

export function buildLiveArtifactBundle(
  snapshot: LiveWorkSnapshot | null,
  selectedPlanId: string | null,
  files: readonly ArtifactFileSummary[] = [],
): LiveArtifactBundle {
  const plans = snapshot?.plans ?? [];
  const runs = snapshot?.runs ?? [];
  const receipts = snapshot?.receipts ?? [];

  const plan =
    (selectedPlanId ? plans.find((p) => p.plan_id === selectedPlanId) : null) ??
    plans[0] ??
    null;

  const steps = plan?.steps ?? [];
  const done = steps.filter((s) => s.state === 'done' || s.state === 'completed').length;
  const verified = steps.filter((s) => s.verification === 'verified').length;
  const failed = steps.filter((s) => s.verification === 'failed').length;
  const active = steps.filter((s) => s.active).length;

  const walkthrough: WalkthroughEvidenceEntry[] = steps
    .map((step) => {
      const stepReceipts = receipts.filter(
        (r) => r.subject === step.step_id || r.subject === step.key || (step.plan_id && r.subject === step.plan_id),
      );
      return {
        stepId: step.step_id,
        stepTitle: step.title || step.key || step.step_id,
        state: step.state,
        verification: step.verification,
        deliverables: step.deliverables,
        result: step.result,
        receipts: stepReceipts,
      };
    })
    .filter((entry) => entry.result.trim().length > 0 || entry.receipts.length > 0 || entry.deliverables.length > 0);

  const planReceipts = plan
    ? receipts.filter(
        (r) =>
          r.subject === plan.plan_id ||
          steps.some((s) => r.subject === s.step_id || r.subject === s.key),
      )
    : receipts;

  const passedCount = planReceipts.filter((r) => r.outcome === 'pass').length;
  const failedCount = planReceipts.filter((r) => r.outcome === 'fail').length;

  const matchingRun =
    (plan ? runs.find((r) => r.plan_id === plan.plan_id) : null) ??
    runs[0] ??
    null;

  const canApprove = plan ? canApprovePlanState(plan.state) : false;
  const approveLabel = plan?.state?.toLowerCase() === 'paused' ? 'Resume plan' : 'Approve plan';

  return {
    plan,
    canApprove,
    approveLabel,
    taskCounts: {
      total: steps.length,
      done,
      verified,
      failed,
      active,
    },
    walkthrough,
    receiptSummary: {
      total: planReceipts.length,
      passed: passedCount,
      failed: failedCount,
    },
    linkedSessionId: matchingRun?.session_id || '',
    linkedAgentId: matchingRun?.kind === 'subagent' ? matchingRun.run_id : '',
    files: [...files],
  };
}
