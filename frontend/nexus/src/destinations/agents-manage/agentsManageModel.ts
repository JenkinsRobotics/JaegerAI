import type { AssignmentSummary, TeammateRecord } from '../../gateway/agentsManageClient.ts';
import type { BotProfileRecord } from '../../gateway/types.ts';
import type { LiveWorkSnapshot } from '../../work/liveWorkContract.ts';

export type WorkerStateBucket = 'running' | 'completed' | 'failed' | 'other';
export type WorkerStateFilter = 'all' | 'running' | 'completed' | 'failed';
export type TeammateStatus = 'waiting_on_you' | 'working' | 'stalled' | 'idle';
export type TeammateFilter = 'all' | 'working' | 'waiting_on_you' | 'idle';

export interface FinishedWorkerOverride {
  status: string;
  failureReason?: string | null;
}

export function normalizeWorkerState(rawState?: string, rawStatus?: string): WorkerStateBucket {
  const s = (rawState || rawStatus || '').trim().toLowerCase();
  if (s === 'running' || s === 'verifying' || s === 'recovering' || s === 'planned' || s === 'queued') {
    return 'running';
  }
  if (s === 'completed' || s === 'done' || s === 'succeeded') {
    return 'completed';
  }
  if (s === 'failed' || s === 'error' || s === 'cancelled' || s === 'canceled' || s === 'interrupted') {
    return 'failed';
  }
  return 'other';
}

export function mergeWorkersWithLiveWork(
  assignments: readonly AssignmentSummary[],
  liveWork: LiveWorkSnapshot | null,
  finishedOverrides?: ReadonlyMap<string, FinishedWorkerOverride>,
): AssignmentSummary[] {
  const runs = liveWork?.runs ?? [];
  const runById = new Map(runs.map((r) => [r.run_id, r]));
  const byId = new Set(assignments.map((a) => a.assignment_id));

  const merged: AssignmentSummary[] = assignments.map((a) => {
    const fin = finishedOverrides?.get(a.assignment_id);
    if (fin) {
      const mapped = normalizeWorkerState(fin.status) === 'failed' ? 'failed' : 'completed';
      return {
        ...a,
        state: mapped,
        status: fin.status,
        failure_reason:
          mapped === 'failed'
            ? fin.failureReason || a.failure_reason || 'Worker failed'
            : a.failure_reason,
      };
    }
    const liveRun = runById.get(a.assignment_id);
    if (liveRun) {
      return {
        ...a,
        state: liveRun.status === 'waiting_approval' ? 'waiting' : 'running',
        status: liveRun.status,
      };
    }
    // If an assignment was initially running but is no longer in liveWork.runs after a snapshot,
    // keep its existing state unless explicitly finished via work.run.finished.
    return a;
  });

  for (const r of runs) {
    if (!byId.has(r.run_id) && r.kind === 'subagent') {
      merged.unshift({
        assignment_id: r.run_id,
        agent_id: r.agent || r.run_id,
        session_id: r.session_id || '',
        parent_agent_id: '',
        project_id: '',
        title: r.task || r.run_id,
        state: r.status === 'waiting_approval' ? 'waiting' : 'running',
        status: r.status,
        role_preset: r.agent || 'worker',
        batch_id: '',
        updated_at: r.started_at || Date.now() / 1000,
        evidence_summary: '',
        failure_reason: null,
      });
    }
  }

  return merged;
}

export function computeWorkerCounts(assignments: readonly AssignmentSummary[]): Record<WorkerStateFilter, number> {
  let running = 0;
  let completed = 0;
  let failed = 0;
  for (const a of assignments) {
    const bucket = normalizeWorkerState(a.state, a.status);
    if (bucket === 'running') running += 1;
    else if (bucket === 'completed') completed += 1;
    else if (bucket === 'failed') failed += 1;
  }
  return { all: assignments.length, running, completed, failed };
}

export function filterWorkers(
  assignments: readonly AssignmentSummary[],
  stateFilter: WorkerStateFilter,
  projectFilter = 'all',
): AssignmentSummary[] {
  const byProject =
    projectFilter === 'all' ? assignments : assignments.filter((a) => a.project_id === projectFilter);
  if (stateFilter === 'all') return [...byProject];
  return byProject.filter((a) => normalizeWorkerState(a.state, a.status) === stateFilter);
}

export function deriveTeammateStatus(
  tm: TeammateRecord,
  botStatusMap: ReadonlyMap<string, BotProfileRecord>,
  liveWork: LiveWorkSnapshot | null,
): { status: TeammateStatus; waitingText: string; lastMessage: string } {
  const key = tm.teammate_id.toLowerCase();
  const bot = botStatusMap.get(key);
  const runs = (liveWork?.runs ?? []).filter((r) => (r.agent || '').trim().toLowerCase() === key);
  const waitingRun = runs.find((r) => r.status === 'waiting_approval');
  const runningRun = runs.find((r) => r.status === 'running');
  const lastMessage = bot?.last_message || '';

  if (waitingRun || (bot?.waiting_count ?? 0) > 0 || bot?.presence === 'waiting') {
    const q = bot?.pending_questions?.[0]?.question || waitingRun?.task || 'Needs your input';
    return { status: 'waiting_on_you', waitingText: `Waiting on you: ${q}`, lastMessage };
  }
  if (runningRun || bot?.presence === 'working') {
    return { status: 'working', waitingText: '', lastMessage };
  }
  return { status: 'idle', waitingText: '', lastMessage };
}
