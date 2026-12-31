// Pure deduplicated model for RosterAttention (Workstream D).
// Covers every attention item and assignment from overview/Home.tsx, respecting projectFilter.
import type { AssignmentSummary, RosterSessionSummary, RosterStatus } from '../../gateway/rosterTypes.ts';
import type { LiveWorkSnapshot } from '../../work/liveWorkContract.ts';
import {
  applyLiveWorkToAssignments,
  isFailedState,
  msTime,
  normalizeAgentId,
  resolveRunProject,
  resolveSessionProject,
  ROSTER_STATUS_LABELS,
  statusFromAssignmentState,
  type FinishedRunOverride,
} from './roster-status.ts';

export type AttentionBucket = 'needs_you' | 'working' | 'stalled' | 'done';
export type AttentionFilter = 'all' | AttentionBucket;

export interface PendingApprovalInput {
  id?: string;
  toolName: string;
  sessionId?: string | null;
  projectId?: string | null;
}

export interface DecisionCardInput {
  id?: string;
  title: string;
  sessionId?: string | null;
  projectId?: string | null;
}

export interface AttentionEntry {
  id: string;
  dedupeKey: string;
  bucket: AttentionBucket;
  kind: 'approval' | 'decision' | 'assignment' | 'worker' | 'step' | 'objective';
  title: string;
  agentId: string | null;
  sessionId: string | null;
  assignmentId: string | null;
  runId: string | null;
  projectId: string | null;
  status: RosterStatus;
  statusLabel: string;
  failed: boolean;
  failureReason: string | null;
  updatedAt: number;
}

export interface RosterAttentionInput {
  assignments?: readonly AssignmentSummary[] | null;
  liveWork?: LiveWorkSnapshot | null;
  sessions?: readonly RosterSessionSummary[];
  finishedOverrides?: ReadonlyMap<string, FinishedRunOverride>;
  pendingApprovals?: readonly PendingApprovalInput[];
  decisionCards?: readonly DecisionCardInput[];
  projectFilter?: string | null;
}

export interface RosterAttentionModel {
  items: AttentionEntry[];
  counts: Record<AttentionFilter, number>;
  projects: string[];
  selectedProjectId: string | null;
}

function normalizeDedupeKey(raw: string): string {
  return raw.trim().toLowerCase().replace(/\s+/g, ' ');
}

function isDoneState(state: string): boolean {
  const s = state.trim().toLowerCase();
  return s === 'completed' || s === 'done' || s === 'verified' || s === 'passed';
}

function isBlockedOrReviewState(state: string): boolean {
  const s = state.trim().toLowerCase();
  return s === 'waiting' || s === 'blocked' || s === 'interrupted' || s === 'in_review' || s === 'review' || s === 'needs_input' || s === 'waiting_approval';
}

export function buildRosterAttention(input: RosterAttentionInput): RosterAttentionModel {
  const projectFilter = input.projectFilter && input.projectFilter.trim() ? input.projectFilter.trim() : null;
  const sessionById = new Map((input.sessions ?? []).map((s) => [s.sessionId, s] as const));
  const projectSet = new Set<string>();
  const byKey = new Map<string, AttentionEntry>();

  const sessionProject = (sid: string | null | undefined): string | null => {
    if (!sid) return null;
    const s = sessionById.get(sid);
    return s ? resolveSessionProject(s, input.liveWork) : null;
  };

  const add = (entry: AttentionEntry) => {
    if (entry.projectId) projectSet.add(entry.projectId);
    if (projectFilter && entry.projectId !== projectFilter) return;
    const existing = byKey.get(entry.dedupeKey);
    if (!existing || entry.updatedAt > existing.updatedAt) {
      byKey.set(entry.dedupeKey, entry);
    }
  };

  for (const [idx, ap] of (input.pendingApprovals ?? []).entries()) {
    const projectId = ap.projectId ?? sessionProject(ap.sessionId);
    add({
      id: ap.id || ('approval:' + idx + ':' + ap.toolName),
      dedupeKey: 'approval:' + normalizeDedupeKey(ap.id || ap.toolName),
      bucket: 'needs_you',
      kind: 'approval',
      title: 'Approval · ' + ap.toolName,
      agentId: null,
      sessionId: ap.sessionId ?? null,
      assignmentId: null,
      runId: null,
      projectId,
      status: 'waiting_on_you',
      statusLabel: ROSTER_STATUS_LABELS.waiting_on_you,
      failed: false,
      failureReason: null,
      updatedAt: Date.now(),
    });
  }

  for (const [idx, card] of (input.decisionCards ?? []).entries()) {
    const projectId = card.projectId ?? sessionProject(card.sessionId);
    add({
      id: card.id || ('decision:' + idx),
      dedupeKey: 'decision:' + normalizeDedupeKey(card.id || card.title),
      bucket: 'needs_you',
      kind: 'decision',
      title: card.title,
      agentId: null,
      sessionId: card.sessionId ?? null,
      assignmentId: null,
      runId: null,
      projectId,
      status: 'waiting_on_you',
      statusLabel: ROSTER_STATUS_LABELS.waiting_on_you,
      failed: false,
      failureReason: null,
      updatedAt: Date.now(),
    });
  }

  const merged = applyLiveWorkToAssignments(input.assignments ?? [], input.liveWork, input.finishedOverrides);
  const seenAssignmentIds = new Set<string>();
  const seenTitles = new Set<string>();

  for (const a of merged) {
    const projectId = a.projectId ?? sessionProject(a.sessionId);
    const status = statusFromAssignmentState(a.state);
    const failed = isFailedState(a.state);
    const bucket: AttentionBucket =
      failed || status === 'stalled' ? 'stalled' : status === 'waiting_on_you' ? 'needs_you' : status === 'working' ? 'working' : 'done';
    seenAssignmentIds.add(a.assignmentId);
    seenTitles.add(normalizeDedupeKey(a.title));
    add({
      id: a.assignmentId,
      dedupeKey: 'work:' + a.assignmentId,
      bucket,
      kind: a.parentAgentId ? 'worker' : 'assignment',
      title: a.title,
      agentId: a.agentId ? normalizeAgentId(a.agentId) : null,
      sessionId: a.sessionId || null,
      assignmentId: a.assignmentId,
      runId: a.assignmentId,
      projectId,
      status,
      statusLabel: failed ? 'Failed' : ROSTER_STATUS_LABELS[status],
      failed,
      failureReason: a.failureReason,
      updatedAt: a.updatedAt,
    });
  }

  if (input.liveWork) {
    for (const plan of input.liveWork.plans) {
      const planProj = plan.project_id || null;
      if (planProj) projectSet.add(planProj);
      const planState = (plan.state || '').toLowerCase();
      if (planState === 'active' || planState === 'running' || planState === 'in_progress') {
        if (!seenTitles.has(normalizeDedupeKey(plan.title))) {
          add({
            id: plan.plan_id,
            dedupeKey: 'plan:' + plan.plan_id,
            bucket: 'working',
            kind: 'objective',
            title: plan.title,
            agentId: null,
            sessionId: null,
            assignmentId: null,
            runId: null,
            projectId: planProj,
            status: 'working',
            statusLabel: plan.done + '/' + plan.total + ' done',
            failed: false,
            failureReason: null,
            updatedAt: msTime(input.liveWork.generated_at) ?? 0,
          });
        }
      }
      for (const step of plan.steps) {
        const stepProj = step.project_id || planProj;
        if (seenAssignmentIds.has(step.step_id) || seenTitles.has(normalizeDedupeKey(step.title))) continue;
        const failed = isFailedState(step.state) || step.verification === 'failed';
        const bucket: AttentionBucket | null = failed
          ? 'stalled'
          : isBlockedOrReviewState(step.state)
            ? 'needs_you'
            : step.active
              ? 'working'
              : isDoneState(step.state)
                ? 'done'
                : null;
        if (!bucket) continue;
        const status: RosterStatus = bucket === 'stalled' ? 'stalled' : bucket === 'needs_you' ? 'waiting_on_you' : bucket === 'working' ? 'working' : 'idle';
        add({
          id: step.step_id,
          dedupeKey: 'step:' + step.step_id,
          bucket,
          kind: 'step',
          title: step.title,
          agentId: step.holder || step.owner ? normalizeAgentId(step.holder || step.owner) : null,
          sessionId: null,
          assignmentId: null,
          runId: null,
          projectId: stepProj,
          status,
          statusLabel: failed ? 'Failed' : ROSTER_STATUS_LABELS[status],
          failed,
          failureReason: failed && step.result ? step.result : null,
          updatedAt: msTime(step.updated_at) ?? 0,
        });
      }
    }
    for (const run of input.liveWork.runs) {
      const p = resolveRunProject(run, input.liveWork);
      if (p) projectSet.add(p);
    }
  }

  const order: Record<AttentionBucket, number> = { needs_you: 0, stalled: 1, working: 2, done: 3 };
  const items = Array.from(byKey.values()).sort(
    (a, b) => order[a.bucket] - order[b.bucket] || b.updatedAt - a.updatedAt,
  );

  const counts: Record<AttentionFilter, number> = {
    all: items.length,
    needs_you: items.filter((i) => i.bucket === 'needs_you').length,
    working: items.filter((i) => i.bucket === 'working').length,
    stalled: items.filter((i) => i.bucket === 'stalled').length,
    done: items.filter((i) => i.bucket === 'done').length,
  };

  return {
    items,
    counts,
    projects: Array.from(projectSet).sort((a, b) => a.localeCompare(b)),
    selectedProjectId: projectFilter,
  };
}

export function filterAttentionItems(
  model: RosterAttentionModel,
  filter: AttentionFilter,
): AttentionEntry[] {
  return filter === 'all' ? model.items : model.items.filter((i) => i.bucket === filter);
}
