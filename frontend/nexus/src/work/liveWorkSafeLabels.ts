// Safe-label resolver for Live Work runs across Checklist and Office views.
// Reads fields published by Lane A (step_title, tool_name, file_path, agent, status)
// with clean fallbacks to WorkPlan/WorkStep and current_tool when optional fields are absent.

import type { WorkPlan, WorkRun, WorkStep } from './liveWorkContract.ts';

export type SafeRunStatusTone = 'active' | 'waiting' | 'queued' | 'idle';

export interface SafeRunLabels {
  stepTitle: string;
  toolName: string;
  filePath: string;
  agent: string;
  status: string;
  statusLabel: string;
  statusTone: SafeRunStatusTone;
}

function cleanStr(v: unknown): string {
  return typeof v === 'string' ? v.trim() : '';
}

export function formatRunStatusLabel(status: string): { label: string; tone: SafeRunStatusTone } {
  const norm = cleanStr(status).toLowerCase();
  if (norm === 'waiting_approval') return { label: 'Waiting approval', tone: 'waiting' };
  if (norm === 'queued') return { label: 'Queued', tone: 'queued' };
  if (norm === 'running' || norm === 'active') return { label: 'Running', tone: 'active' };
  if (!norm) return { label: 'Idle', tone: 'idle' };
  return {
    label: norm.replaceAll('_', ' ').replace(/^w/, (c) => c.toUpperCase()),
    tone: 'idle',
  };
}

function findStepForRun(run: WorkRun, plans: readonly WorkPlan[]): WorkStep | null {
  if (!run.step_id) return null;
  for (const plan of plans) {
    if (run.plan_id && plan.plan_id !== run.plan_id) continue;
    const hit = plan.steps.find((s) => s.step_id === run.step_id);
    if (hit) return hit;
  }
  return null;
}

export function resolveSafeRunLabels(run: WorkRun, plans: readonly WorkPlan[] = []): SafeRunLabels {
  const step = findStepForRun(run, plans);
  const stepTitle =
    cleanStr(run.step_title) ||
    cleanStr(step?.title) ||
    cleanStr(run.task) ||
    (run.kind === 'subagent' ? 'Subagent task' : 'Active turn');

  const toolName = cleanStr(run.tool_name) || cleanStr(run.current_tool?.tool) || '—';
  const filePath = cleanStr(run.file_path) || cleanStr(run.current_tool?.file) || '';
  const agent = cleanStr(run.agent) || cleanStr(step?.holder) || cleanStr(step?.owner) || 'Agent';
  const status = cleanStr(run.status) || 'running';
  const { label: statusLabel, tone: statusTone } = formatRunStatusLabel(status);

  return {
    stepTitle,
    toolName,
    filePath,
    agent,
    status,
    statusLabel,
    statusTone,
  };
}
