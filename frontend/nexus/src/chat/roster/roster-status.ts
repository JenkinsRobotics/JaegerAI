// Pure status, date, and live-work merge helpers for Workstream D (chat roster).
// Relative time formatting adapted from jaeger-chat/packages/jaeger-chat-ui/src/chat/sessionsList.ts
// (Copyright Jenkins Robotics & Microsoft Corporation, MIT License).
import type { NavigationAgent, SubagentRun } from '../../gateway/types.ts';
import type {
  AssignmentSummary,
  RosterSection,
  RosterSessionSummary,
  RosterStatus,
} from '../../gateway/rosterTypes.ts';
import type { LiveWorkSnapshot, WorkRun } from '../../work/liveWorkContract.ts';

export const PRIMARY_AGENT_ID = 'jaeger';
/** Finished workers stay visible briefly until read, but never longer than this. */
export const WORKER_DONE_TTL_MS = 30 * 60_000;
const DAY_THRESHOLD = 24 * 60 * 60 * 1000;

export const ROSTER_STATUS_LABELS: Record<RosterStatus, string> = {
  working: 'Working',
  waiting_on_you: 'Waiting on you',
  stalled: 'Stalled',
  idle: 'Idle',
};

export const ROSTER_SECTION_LABELS: Record<RosterSection, string> = {
  lead: 'Lead',
  active: 'Active',
  groups: 'Group chats',
  team: 'Team',
  footer: 'Archived and hidden',
};

export type RosterLiveState = {
  status: RosterStatus;
  label: string;
  since: number | null;
  failed: boolean;
  failureReason: string | null;
};

export function normalizeAgentId(id: string | null | undefined): string {
  const key = (id ?? '').trim().toLowerCase();
  return !key || key === 'default' ? PRIMARY_AGENT_ID : key;
}

export function isInactiveLifecycle(
  s: Pick<RosterSessionSummary, 'lifecycle' | 'archived' | 'status'>,
): boolean {
  if (s.archived) return true;
  const lc = s.lifecycle;
  if (lc === 'ended' || lc === 'retired' || lc === 'archived') return true;
  const status = (s.status || '').toLowerCase();
  return status === 'retired' || status === 'ended' || status === 'archived';
}

export function activeSessions<
  T extends Pick<RosterSessionSummary, 'lifecycle' | 'archived' | 'status'>,
>(rows: readonly T[]): T[] {
  return rows.filter((s) => !isInactiveLifecycle(s));
}

export function isGroupSession(s: Pick<RosterSessionSummary, 'isGroup' | 'sessionId'>): boolean {
  return Boolean(s.isGroup) || s.sessionId.startsWith('group') || s.sessionId.startsWith('sess_group_');
}

export function prettyAgentName(id: string): string {
  return id.replace(/[_-]+/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()).trim() || id;
}

/**
 * Short relative time ("now", "5 min", "3 hr", "1 day", "2 days", "3 wk").
 * Adapted from jaeger-chat/packages/jaeger-chat-ui/src/chat/sessionsList.ts (MIT).
 */
export function sessionDateFromNow(t: number | null, now = Date.now()): string {
  if (!t || !Number.isFinite(t)) return '';
  const startOfToday = new Date(now).setHours(0, 0, 0, 0);
  if (t < startOfToday && t >= startOfToday - DAY_THRESHOLD) return '1 day';
  if (t < startOfToday - DAY_THRESHOLD && t >= startOfToday - 2 * DAY_THRESHOLD) return '2 days';
  const s = Math.max(0, Math.round((now - t) / 1000));
  if (s < 60) return 'now';
  if (s < 3600) return Math.floor(s / 60) + ' min';
  if (s < 86400) return Math.floor(s / 3600) + ' hr';
  if (s < 7 * 86400) return Math.floor(s / 86400) + ' days';
  if (s < 30 * 86400) return Math.floor(s / (7 * 86400)) + ' wk';
  return new Date(t).toLocaleDateString();
}

export function msTime(value: number | null | undefined): number | null {
  if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0) return null;
  return value < 1e12 ? value * 1000 : value;
}

export function sessionAgentId(s: RosterSessionSummary): string {
  if (s.agentId && s.agentId.trim()) return normalizeAgentId(s.agentId);
  const m = /^sess_(?:phone_home|bot)_([a-z0-9_-]+?)(?:_\d+)?$/i.exec(s.sessionId);
  return m ? normalizeAgentId(m[1]) : PRIMARY_AGENT_ID;
}

const STATE_WAITING = new Set([
  'waiting', 'blocked', 'interrupted', 'needs_input', 'waiting_input', 'waiting_approval', 'paused',
]);
const STATE_STALLED = new Set([
  'failed', 'error', 'timeout', 'timed_out', 'stalled', 'cancelled', 'canceled', 'stopped',
]);
const STATE_WORKING = new Set([
  'planned', 'running', 'verifying', 'recovering', 'working', 'in_progress', 'thinking', 'executing', 'queued', 'starting',
]);

/** Derive canonical RosterStatus strictly from real assignment / run state. */
export function statusFromAssignmentState(state: string | null | undefined): RosterStatus {
  const s = (state ?? '').trim().toLowerCase();
  if (STATE_WAITING.has(s)) return 'waiting_on_you';
  if (STATE_STALLED.has(s)) return 'stalled';
  if (STATE_WORKING.has(s)) return 'working';
  return 'idle';
}

export function isFailedState(state: string | null | undefined): boolean {
  const s = (state ?? '').trim().toLowerCase();
  return s === 'failed' || s === 'error' || s === 'timeout' || s === 'timed_out' || s === 'stalled';
}

export function assignmentBucket(state: string): 'needs_you' | 'running' | 'done' | 'idle' {
  const status = statusFromAssignmentState(state);
  if (status === 'waiting_on_you' || isFailedState(state)) return 'needs_you';
  if (status === 'working') return 'running';
  const s = state.trim().toLowerCase();
  if (s === 'completed' || s === 'cancelled' || s === 'canceled') return 'done';
  return 'idle';
}

export function formatLiveState(parts: {
  status: RosterStatus;
  lastActive: number | null;
  failed?: boolean;
  failureReason?: string | null;
  now: number;
}): RosterLiveState {
  const failed = Boolean(parts.failed);
  const failureReason = parts.failureReason ?? null;
  if (parts.status === 'waiting_on_you') {
    return { status: 'waiting_on_you', label: ROSTER_STATUS_LABELS.waiting_on_you, since: parts.lastActive, failed, failureReason };
  }
  if (parts.status === 'stalled') {
    return { status: 'stalled', label: failed ? 'Failed' : ROSTER_STATUS_LABELS.stalled, since: parts.lastActive, failed, failureReason };
  }
  if (parts.status === 'working') {
    return { status: 'working', label: ROSTER_STATUS_LABELS.working, since: parts.lastActive, failed: false, failureReason: null };
  }
  const ago = sessionDateFromNow(parts.lastActive, parts.now);
  return { status: 'idle', label: ago ? ('Idle · ' + ago) : ROSTER_STATUS_LABELS.idle, since: parts.lastActive, failed: false, failureReason: null };
}

export function workerParent(
  run: SubagentRun,
  knownAgents: ReadonlySet<string>,
  sessionAgent: (sid: string) => string | null,
): string {
  const raw = run as SubagentRun & { ownerAgent?: string; owner_agent?: string; parentAgent?: string; parent_agent_id?: string };
  const owner = normalizeAgentId(raw.parent_agent_id ?? raw.parentAgent ?? raw.ownerAgent ?? raw.owner_agent ?? '');
  if (owner !== PRIMARY_AGENT_ID && knownAgents.has(owner)) return owner;
  const m = /^sub_([a-z0-9_-]+?)_[0-9a-f]{4,}$/i.exec(run.agentId || '');
  if (m) {
    const candidate = normalizeAgentId(m[1]);
    if (knownAgents.has(candidate)) return candidate;
  }
  const role = normalizeAgentId(run.role);
  if (role !== PRIMARY_AGENT_ID && knownAgents.has(role)) return role;
  const origin = run.originSession || run.directSession;
  const fromSession = origin ? sessionAgent(origin) : null;
  return fromSession && knownAgents.has(fromSession) ? fromSession : PRIMARY_AGENT_ID;
}

export function isWorkerVisible(
  run: Pick<SubagentRun, 'agentId' | 'status' | 'startedAt' | 'finishedAt'>,
  read: ReadonlySet<string> | undefined,
  now: number,
): boolean {
  const status = statusFromAssignmentState(run.status);
  if (status === 'working' || status === 'waiting_on_you' || status === 'stalled') return true;
  if (read?.has(run.agentId)) return false;
  const finished = msTime(run.finishedAt) ?? msTime(run.startedAt);
  return finished !== null && now - finished <= WORKER_DONE_TTL_MS;
}

export function resolveRunProject(run: WorkRun, liveWork: LiveWorkSnapshot): string | null {
  if (run.plan_id) {
    const plan = liveWork.plans.find((p) => p.plan_id === run.plan_id);
    if (plan?.project_id) return plan.project_id;
  }
  if (run.step_id) {
    for (const p of liveWork.plans) {
      const step = p.steps.find((st) => st.step_id === run.step_id);
      if (step?.project_id) return step.project_id;
    }
  }
  return null;
}

export function resolveSessionProject(
  s: RosterSessionSummary,
  liveWork: LiveWorkSnapshot | null | undefined,
): string | null {
  if (s.projectId && s.projectId.trim()) return s.projectId.trim();
  if (liveWork) {
    const run = liveWork.runs.find((r) => r.session_id === s.sessionId);
    if (run) {
      const p = resolveRunProject(run, liveWork);
      if (p) return p;
    }
  }
  return s.workspace && s.workspace.trim() ? s.workspace.trim() : null;
}

export interface FinishedRunOverride {
  state: string;
  failureReason: string | null;
  updatedAt: number;
}

/**
 * Merge live-work SSE snapshot deltas onto initial assignments without polling.
 * When a running work run finishes with failed/error/cancelled, status updates immediately.
 */
export function applyLiveWorkToAssignments(
  assignments: readonly AssignmentSummary[],
  liveWork: LiveWorkSnapshot | null | undefined,
  finishedOverrides?: ReadonlyMap<string, FinishedRunOverride>,
): AssignmentSummary[] {
  const byId = new Map<string, AssignmentSummary>();
  for (const a of assignments) byId.set(a.assignmentId, { ...a });
  if (finishedOverrides) {
    for (const [id, ov] of finishedOverrides.entries()) {
      const existing = byId.get(id);
      if (existing) {
        byId.set(id, {
          ...existing,
          state: ov.state,
          failureReason: ov.failureReason ?? existing.failureReason,
          updatedAt: Math.max(existing.updatedAt, ov.updatedAt),
        });
      }
    }
  }
  if (liveWork) {
    for (const run of liveWork.runs) {
      const existing = byId.get(run.run_id);
      const projectId = resolveRunProject(run, liveWork);
      const started = msTime(run.started_at) ?? Date.now();
      if (existing) {
        if (!finishedOverrides?.has(run.run_id)) {
          byId.set(run.run_id, {
            ...existing,
            state: run.status === 'waiting_approval' ? 'waiting' : run.status,
            projectId: existing.projectId ?? projectId,
            title: existing.title || run.step_title || run.task || run.run_id,
            updatedAt: Math.max(existing.updatedAt, started),
          });
        }
      } else {
        byId.set(run.run_id, {
          assignmentId: run.run_id,
          agentId: normalizeAgentId(run.agent),
          sessionId: run.session_id,
          parentAgentId: run.kind === 'subagent' ? PRIMARY_AGENT_ID : null,
          projectId,
          title: run.step_title || run.task || run.run_id,
          state: run.status === 'waiting_approval' ? 'waiting' : run.status,
          rolePreset: null,
          batchId: null,
          updatedAt: started,
          evidenceSummary: '',
          failureReason: null,
        });
      }
    }
  }
  return Array.from(byId.values());
}

export type _UnusedNavAgent = NavigationAgent;
