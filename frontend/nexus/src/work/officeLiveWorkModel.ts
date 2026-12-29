// Pure view-model mapping for Plugin 2: Real-Context Office Adapter.

import type {
  LiveWorkSnapshot,
  WorkModuleHealth,
  WorkReceipt,
  WorkRun,
  WorkStep,
  WorkToolCall,
} from './liveWorkContract.ts';
import { resolveSafeRunLabels, type SafeRunLabels } from './liveWorkSafeLabels.ts';

export interface OfficeAgentRow {
  run: WorkRun;
  currentTool: WorkToolCall | null;
  assignedStep: WorkStep | null;
  assignedPlanTitle: string;
  safeLabels: SafeRunLabels;
}

export interface OfficeHealthStrip {
  enabled: boolean;
  up: number;
  degraded: number;
  down: number;
  off: number;
  unknown: number;
  openDefectCount: number;
  defectiveModules: WorkModuleHealth[];
}

export interface OfficeOutcomeRow {
  receipt: WorkReceipt;
  checkCount: number;
}

export interface OfficeViewModel {
  agents: OfficeAgentRow[];
  health: OfficeHealthStrip | null;
  recentOutcomes: OfficeOutcomeRow[];
}

function norm(v: string): string {
  return v.trim().toLowerCase();
}

export function findAssignedStepForRun(
  run: WorkRun,
  snapshot: LiveWorkSnapshot,
): { step: WorkStep | null; planTitle: string } {
  if (run.step_id) {
    for (const plan of snapshot.plans) {
      const match = plan.steps.find((s) => s.step_id === run.step_id);
      if (match) return { step: match, planTitle: plan.title };
    }
  }

  const runAgentNorm = norm(run.agent);
  for (const plan of snapshot.plans) {
    const exactActive = plan.steps.find(
      (s) => s.active && (s.owner === run.agent || s.holder === run.agent),
    );
    if (exactActive) return { step: exactActive, planTitle: plan.title };
  }

  if (runAgentNorm) {
    for (const plan of snapshot.plans) {
      const normActive = plan.steps.find(
        (s) => s.active && (norm(s.owner) === runAgentNorm || norm(s.holder) === runAgentNorm),
      );
      if (normActive) return { step: normActive, planTitle: plan.title };
    }
  }

  return { step: null, planTitle: '' };
}

export function buildOfficeModel(snapshot: LiveWorkSnapshot | null): OfficeViewModel {
  if (!snapshot) {
    return {
      agents: [],
      health: null,
      recentOutcomes: [],
    };
  }

  const agents: OfficeAgentRow[] = snapshot.runs.map((run) => {
    const assigned = findAssignedStepForRun(run, snapshot);
    const baseLabels = resolveSafeRunLabels(run, snapshot.plans);
    const safeLabels: SafeRunLabels =
      assigned.step && !run.step_title && (!run.step_id || baseLabels.stepTitle === 'Active turn' || baseLabels.stepTitle === 'Subagent task')
        ? { ...baseLabels, stepTitle: assigned.step.title || baseLabels.stepTitle }
        : baseLabels;
    return {
      run,
      currentTool: run.current_tool,
      assignedStep: assigned.step,
      assignedPlanTitle: assigned.planTitle,
      safeLabels,
    };
  });

  const health: OfficeHealthStrip = {
    enabled: snapshot.health.enabled,
    up: snapshot.health.up,
    degraded: snapshot.health.degraded,
    down: snapshot.health.down,
    off: snapshot.health.off,
    unknown: snapshot.health.unknown,
    openDefectCount: snapshot.health.open_defect_count,
    defectiveModules: snapshot.health.modules.filter((m) => m.open_defects.length > 0),
  };

  const recentOutcomes: OfficeOutcomeRow[] = snapshot.receipts.map((receipt) => ({
    receipt,
    checkCount: Array.isArray(receipt.checks) ? receipt.checks.length : 0,
  }));

  return {
    agents,
    health,
    recentOutcomes,
  };
}
