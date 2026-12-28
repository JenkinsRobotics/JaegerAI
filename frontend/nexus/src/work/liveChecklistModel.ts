// Pure view-model mapping for Plugin 1: Antigravity-style Live Step & Plan Checklist View.

import type {
  LiveWorkSnapshot,
  WorkModuleHealth,
  WorkPlan,
  WorkReceipt,
  WorkRun,
  WorkStep,
  WorkToolCall,
} from './liveWorkContract.ts';

export interface ChecklistHealthBarModel {
  enabled: boolean;
  up: number;
  degraded: number;
  down: number;
  off: number;
  unknown: number;
  openDefectCount: number;
  defectiveModules: WorkModuleHealth[];
  allModules: WorkModuleHealth[];
}

export interface ChecklistPlanSummary {
  planId: string;
  projectId: string;
  title: string;
  state: string;
  done: number;
  verified: number;
  total: number;
  percent: number;
  hasActiveStep: boolean;
}

export interface ChecklistStepRow {
  step: WorkStep;
  ownerLabel: string;
  isActive: boolean;
  liveRun: WorkRun | null;
  activeTool: WorkToolCall | null;
  receipts: WorkReceipt[];
}

export interface ChecklistViewModel {
  health: ChecklistHealthBarModel | null;
  plans: ChecklistPlanSummary[];
  selectedPlan: WorkPlan | null;
  steps: ChecklistStepRow[];
  activeRunCount: number;
  /** Active runs shown inline when the snapshot has no project plans. */
  unlinkedRuns: WorkRun[];
}

function norm(v: string): string {
  return v.trim().toLowerCase();
}

export function findRunForStep(step: WorkStep, runs: readonly WorkRun[]): WorkRun | null {
  const byStepId = runs.find((r) => r.step_id && r.step_id === step.step_id);
  if (byStepId) return byStepId;

  const owner = step.owner || step.holder;
  if (!owner) return null;

  const exactOwner = runs.find((r) => r.agent === owner);
  if (exactOwner) return exactOwner;

  const normOwner = norm(owner);
  return runs.find((r) => norm(r.agent) === normOwner) ?? null;
}

export function findReceiptsForStep(step: WorkStep, receipts: readonly WorkReceipt[]): WorkReceipt[] {
  return receipts.filter((rc) => {
    if (!rc.subject) return false;
    if (rc.subject === step.step_id) return true;
    if (step.key && rc.subject === step.key) return true;
    if (step.step_id && rc.subject.includes(step.step_id)) return true;
    return false;
  });
}

export function buildChecklistModel(
  snapshot: LiveWorkSnapshot | null,
  selectedPlanId: string | null,
): ChecklistViewModel {
  if (!snapshot) {
    return {
      health: null,
      plans: [],
      selectedPlan: null,
      steps: [],
      activeRunCount: 0,
      unlinkedRuns: [],
    };
  }

  const health: ChecklistHealthBarModel = {
    enabled: snapshot.health.enabled,
    up: snapshot.health.up,
    degraded: snapshot.health.degraded,
    down: snapshot.health.down,
    off: snapshot.health.off,
    unknown: snapshot.health.unknown,
    openDefectCount: snapshot.health.open_defect_count,
    defectiveModules: snapshot.health.modules.filter((m) => m.open_defects.length > 0),
    allModules: snapshot.health.modules,
  };

  const plans: ChecklistPlanSummary[] = snapshot.plans.map((p) => {
    const total = p.total > 0 ? p.total : p.steps.length;
    const percent = total > 0 ? Math.min(100, Math.round((p.done / total) * 100)) : 0;
    return {
      planId: p.plan_id,
      projectId: p.project_id,
      title: p.title,
      state: p.state,
      done: p.done,
      verified: p.verified,
      total,
      percent,
      hasActiveStep: p.steps.some((s) => s.active),
    };
  });

  let selectedPlan: WorkPlan | null = null;
  if (selectedPlanId) {
    selectedPlan = snapshot.plans.find((p) => p.plan_id === selectedPlanId) ?? null;
  }
  if (!selectedPlan && snapshot.plans.length > 0) {
    selectedPlan =
      snapshot.plans.find((p) => p.steps.some((s) => s.active)) ??
      snapshot.plans[0] ??
      null;
  }

  const steps: ChecklistStepRow[] = selectedPlan
    ? selectedPlan.steps.map((step) => {
        const ownerLabel = step.owner || step.holder || '';
        const liveRun = findRunForStep(step, snapshot.runs);
        return {
          step,
          ownerLabel,
          isActive: step.active,
          liveRun,
          activeTool: liveRun?.current_tool ?? null,
          receipts: findReceiptsForStep(step, snapshot.receipts),
        };
      })
    : [];

  return {
    health,
    plans,
    selectedPlan,
    steps,
    activeRunCount: snapshot.runs.length,
    unlinkedRuns: snapshot.plans.length === 0 ? [...snapshot.runs] : [],
  };
}
