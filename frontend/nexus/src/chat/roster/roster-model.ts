// Pure chat roster model for Workstream D: no React, no gateway calls, no storage.
// Starting point: backed-up roster-model.ts, updated to §1 vocabulary (Lead / Teammate / Worker),
// four assignment-derived statuses, auto Active section (needs-you > running > recent), Team-only layout.
import type { NavigationAgent, SubagentRun } from '../../gateway/types.ts';
import type {
  AgentLevel,
  AssignmentSummary,
  RosterSessionSummary,
  RosterStatus,
} from '../../gateway/rosterTypes.ts';
import type { LiveWorkSnapshot } from '../../work/liveWorkContract.ts';
import {
  classifySessionRunBucket,
  isCanonicalBotSessionId,
  isHistoricalGroup,
  isLegacyPhoneHomeSessionId,
} from '../rail-helpers.ts';
import {
  PRIMARY_AGENT_ID,
  WORKER_DONE_TTL_MS,
  ROSTER_STATUS_LABELS,
  ROSTER_SECTION_LABELS,
  activeSessions,
  applyLiveWorkToAssignments,
  assignmentBucket,
  formatLiveState,
  isFailedState,
  isGroupSession,
  isInactiveLifecycle,
  isWorkerVisible,
  msTime,
  normalizeAgentId,
  prettyAgentName,
  resolveSessionProject,
  sessionAgentId,
  sessionDateFromNow,
  statusFromAssignmentState,
  workerParent,
  type FinishedRunOverride,
  type RosterLiveState,
} from './roster-status.ts';

export {
  PRIMARY_AGENT_ID,
  WORKER_DONE_TTL_MS,
  ROSTER_STATUS_LABELS,
  ROSTER_SECTION_LABELS,
  activeSessions,
  applyLiveWorkToAssignments,
  assignmentBucket,
  formatLiveState,
  isFailedState,
  isGroupSession,
  isInactiveLifecycle,
  isWorkerVisible,
  normalizeAgentId,
  prettyAgentName,
  sessionAgentId,
  sessionDateFromNow,
  statusFromAssignmentState,
  workerParent,
  type FinishedRunOverride,
  type RosterLiveState,
};

export type RosterThread = {
  sessionId: string;
  title: string;
  updatedAt: number;
  agentId: string;
  status: RosterStatus;
  pinned: boolean;
  worktree: string | null;
  workspace: string | null;
  projectId: string | null;
  parentSessionId: string | null;
  parentTitle: string | null;
  lifecycle: 'active' | 'ended' | 'retired' | 'archived';
};

export type RosterWorker = {
  runId: string;
  assignmentId: string | null;
  parentAgentId: string;
  projectId: string | null;
  title: string;
  rolePreset: string;
  rawState: string;
  status: RosterStatus;
  failed: boolean;
  failureReason: string | null;
  startedAt: number | null;
  finishedAt: number | null;
  updatedAt: number;
  originSession: string | null;
  directSession: string | null;
  canStop: boolean;
  stepLabel: string;
};

export type RosterAssignment = AssignmentSummary & {
  status: RosterStatus;
  failed: boolean;
  bucket: 'needs_you' | 'running' | 'done' | 'idle';
};

export type RosterAgent = {
  id: string;
  level: Extract<AgentLevel, 'lead' | 'teammate'>;
  name: string;
  role: string | null;
  isLead: boolean;
  pinned: boolean;
  source: 'lead' | 'directory' | 'sessions';
  home: RosterThread | null;
  threads: RosterThread[];
  workers: RosterWorker[];
  assignments: RosterAssignment[];
  live: RosterLiveState;
  projectIds: string[];
  selected: boolean;
  expandable: boolean;
};

export type RosterGroup = {
  sessionId: string;
  groupId: string | null;
  title: string;
  updatedAt: number;
  memberCount: number;
  memberIds: string[];
  live: RosterLiveState;
  pinned: boolean;
};

export type ActivePriority = 'needs_you' | 'running' | 'recent';

export type RosterActiveItem = {
  key: string;
  priority: ActivePriority;
  level: AgentLevel;
  agentId: string;
  agentName: string;
  title: string;
  sessionId: string | null;
  assignmentId: string | null;
  runId: string | null;
  projectId: string | null;
  status: RosterStatus;
  failed: boolean;
  failureReason: string | null;
  updatedAt: number;
  pinned: boolean;
};

export type RosterFooter = {
  olderThreads: RosterThread[];
  historicalGroups: RosterGroup[];
  ended: RosterThread[];
  archived: RosterThread[];
};

export type ChatRosterModel = {
  lead: RosterAgent;
  active: RosterActiveItem[];
  groups: RosterGroup[];
  team: RosterAgent[];
  footer: RosterFooter;
  projects: string[];
  selectedProjectId: string | null;
  selectedAgentId: string | null;
  selectedGroupId: string | null;
};

export type GroupInput = {
  sessionId: string;
  groupId?: string;
  title: string;
  updatedAt: number;
  memberCount?: number;
  memberIds?: string[];
};

export type RosterInput = {
  sessions: readonly RosterSessionSummary[];
  agents: readonly NavigationAgent[];
  groups?: readonly GroupInput[];
  workers?: readonly SubagentRun[];
  assignments?: readonly AssignmentSummary[] | null;
  liveWork?: LiveWorkSnapshot | null;
  finishedOverrides?: ReadonlyMap<string, FinishedRunOverride>;
  runningIds?: ReadonlySet<string>;
  needsInputIds?: ReadonlySet<string>;
  readWorkerIds?: ReadonlySet<string>;
  pinnedAgentIds?: ReadonlySet<string>;
  pinnedGroupIds?: ReadonlySet<string>;
  primaryName?: string;
  selectedId?: string | null;
  projectFilter?: string | null;
  connected?: boolean;
  idleHideHours?: number;
  now?: number;
};

function isLeadHome(s: RosterSessionSummary): boolean {
  return Boolean(
    s.isDispatcher ||
      s.isDispatch ||
      s.sessionId === 'sess_jaeger_chat' ||
      (s.isHome && normalizeAgentId(s.agentId) === PRIMARY_AGENT_ID),
  );
}

function isTeammateHome(s: RosterSessionSummary, agentId: string): boolean {
  return (
    isCanonicalBotSessionId(s.sessionId, agentId) ||
    isLegacyPhoneHomeSessionId(s.sessionId, agentId) ||
    Boolean(s.isHome)
  );
}

function workerStepLabel(run: SubagentRun): string {
  const last = run.progress?.length ? run.progress[run.progress.length - 1] : null;
  if (last?.event) return (last.tool ? (last.event + ': ' + last.tool) : last.event).slice(0, 80);
  return run.steps ? (run.steps + ' steps') : '';
}

const PRIORITY_RANK: Record<ActivePriority, number> = { needs_you: 0, running: 1, recent: 2 };

export function buildChatRoster(input: RosterInput): ChatRosterModel {
  const now = input.now ?? Date.now();
  const selectedId = input.selectedId ?? null;
  const projectFilter = input.projectFilter && input.projectFilter.trim() ? input.projectFilter.trim() : null;
  const idleHideMs = (input.idleHideHours ?? 24) > 0 ? (input.idleHideHours ?? 24) * 3600_000 : Infinity;
  const activity = { runningIds: input.runningIds, needsInputIds: input.needsInputIds };
  const allSessions = input.sessions;
  const titleById = new Map(allSessions.map((s) => [s.sessionId, s.title] as const));
  const sessionById = new Map(allSessions.map((s) => [s.sessionId, s] as const));

  const order: string[] = [PRIMARY_AGENT_ID];
  const meta = new Map<string, { name: string; role: string | null; source: RosterAgent['source'] }>();
  meta.set(PRIMARY_AGENT_ID, { name: input.primaryName?.trim() || 'Ares', role: 'Lead', source: 'lead' });
  const leadName = meta.get(PRIMARY_AGENT_ID)!.name.toLowerCase();

  for (const a of input.agents) {
    if (a.kind === 'runner') continue;
    const id = normalizeAgentId(a.id);
    const name = (a.callsign && a.callsign.trim()) || a.name;
    if (id === PRIMARY_AGENT_ID || name.toLowerCase() === leadName || meta.has(id)) continue;
    const rawRole = a.role?.trim() ?? '';
    const normRole = rawRole.toLowerCase();
    const cleanRole =
      !rawRole || normRole === name.toLowerCase()
        ? null
        : normRole === 'specialist' || normRole === 'bot'
          ? 'Teammate'
          : normRole === 'subagent' || normRole === 'sub-agent'
            ? 'Worker'
            : rawRole;
    const role = cleanRole;
    meta.set(id, { name, role, source: 'directory' });
    order.push(id);
  }
  const direct = allSessions.filter((s) => !isGroupSession(s));
  for (const s of direct) {
    if (isInactiveLifecycle(s)) continue;
    const id = sessionAgentId(s);
    if (meta.has(id)) continue;
    meta.set(id, { name: prettyAgentName(id), role: null, source: 'sessions' });
    order.push(id);
  }
  const known = new Set(order);

  const toThread = (s: RosterSessionSummary, agentId: string): RosterThread => {
    const bucket = classifySessionRunBucket(s, activity);
    const status: RosterStatus = bucket === 'needs_input' ? 'waiting_on_you' : bucket === 'running' ? 'working' : 'idle';
    const lc = s.archived ? 'archived' : (s.lifecycle ?? 'active');
    return {
      sessionId: s.sessionId,
      title: /^in_[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i.test(s.title?.trim() ?? '')
        ? 'Attachment chat' : s.title || 'Untitled',
      updatedAt: s.updatedAt,
      agentId,
      status,
      pinned: Boolean(s.pinned),
      worktree: s.worktree ?? null,
      workspace: s.workspace ?? null,
      projectId: resolveSessionProject(s, input.liveWork),
      parentSessionId: s.parentSessionId ?? null,
      parentTitle: s.parentSessionId ? (titleById.get(s.parentSessionId) ?? null) : null,
      lifecycle: lc,
    };
  };

  const homes = new Map<string, RosterThread>();
  const threads = new Map<string, RosterThread[]>();
  const olderThreads: RosterThread[] = [];
  const ended: RosterThread[] = [];
  const archived: RosterThread[] = [];

  function pushThread(t: RosterThread) {
    const stale = t.status === 'idle' && !t.pinned && t.sessionId !== selectedId && now - t.updatedAt > idleHideMs;
    if (stale) { olderThreads.push(t); return; }
    const list = threads.get(t.agentId);
    if (list) list.push(t); else threads.set(t.agentId, [t]);
  }

  for (const s of allSessions) {
    const agentId = sessionAgentId(s);
    if (isInactiveLifecycle(s)) {
      const t = toThread(s, agentId);
      if (t.lifecycle === 'archived') archived.push(t); else ended.push(t);
      continue;
    }
    if (isGroupSession(s)) continue;
    const thread = toThread(s, agentId);
    const home = agentId === PRIMARY_AGENT_ID ? isLeadHome(s) : isTeammateHome(s, agentId);
    const current = homes.get(agentId);
    if (home) {
      const better = !current || (agentId === PRIMARY_AGENT_ID ? Boolean(s.isDispatch || s.isDispatcher) : isCanonicalBotSessionId(s.sessionId, agentId));
      if (better) {
        if (current) pushThread(current);
        homes.set(agentId, thread);
        continue;
      }
    }
    pushThread(thread);
  }

  const sessionAgent = (sid: string) => {
    const s = sessionById.get(sid);
    return s ? sessionAgentId(s) : null;
  };

  const mergedAssignments = applyLiveWorkToAssignments(input.assignments ?? [], input.liveWork, input.finishedOverrides);
  const assignsByAgent = new Map<string, RosterAssignment[]>();
  const assignmentById = new Map<string, RosterAssignment>();
  const projectSet = new Set<string>();
  for (const s of direct) {
    if (isInactiveLifecycle(s)) continue;
    const p = resolveSessionProject(s, input.liveWork);
    if (p) projectSet.add(p);
  }

  for (const a of mergedAssignments) {
    const rawAgent = a.agentId ? normalizeAgentId(a.agentId) : ((a.sessionId ? sessionAgent(a.sessionId) : null) ?? PRIMARY_AGENT_ID);
    const parent = a.parentAgentId && known.has(normalizeAgentId(a.parentAgentId))
      ? normalizeAgentId(a.parentAgentId)
      : (known.has(rawAgent) ? rawAgent : PRIMARY_AGENT_ID);
    const sess = a.sessionId ? sessionById.get(a.sessionId) : undefined;
    const projectId = a.projectId ?? (sess ? resolveSessionProject(sess, input.liveWork) : null);
    if (projectId) projectSet.add(projectId);
    const row: RosterAssignment = {
      ...a,
      projectId,
      status: statusFromAssignmentState(a.state),
      failed: isFailedState(a.state),
      bucket: assignmentBucket(a.state),
    };
    if (row.bucket === 'done' && !row.failed && now - a.updatedAt > WORKER_DONE_TTL_MS) continue;
    assignmentById.set(row.assignmentId, row);
    const list = assignsByAgent.get(parent);
    if (list) list.push(row); else assignsByAgent.set(parent, [row]);
  }

  const workersByAgent = new Map<string, RosterWorker[]>();
  const seenWorkerIds = new Set<string>();
  for (const run of input.workers ?? []) {
    if (!isWorkerVisible(run, input.readWorkerIds, now)) continue;
    const parent = workerParent(run, known, sessionAgent);
    const linked = assignmentById.get(run.agentId) ?? null;
    const rawState = linked ? linked.state : run.status;
    const status = statusFromAssignmentState(rawState);
    const failed = isFailedState(rawState);
    const originSess = run.originSession ? sessionById.get(run.originSession) : undefined;
    const projectId = linked?.projectId ?? (originSess ? resolveSessionProject(originSess, input.liveWork) : null);
    if (projectId) projectSet.add(projectId);
    const item: RosterWorker = {
      runId: run.agentId,
      assignmentId: linked?.assignmentId ?? null,
      parentAgentId: parent,
      projectId,
      title: run.title || run.agentId,
      rolePreset: run.role || linked?.rolePreset || 'worker',
      rawState,
      status,
      failed,
      failureReason: linked?.failureReason ?? null,
      startedAt: msTime(run.startedAt),
      finishedAt: msTime(run.finishedAt),
      updatedAt: linked?.updatedAt || msTime(run.finishedAt) || msTime(run.startedAt) || now,
      originSession: run.originSession ?? null,
      directSession: run.directSession ?? null,
      canStop: run.canStop !== false && status === 'working',
      stepLabel: workerStepLabel(run),
    };
    seenWorkerIds.add(item.runId);
    const list = workersByAgent.get(parent);
    if (list) list.push(item); else workersByAgent.set(parent, [item]);
  }

  for (const asg of assignmentById.values()) {
    if (!asg.parentAgentId || seenWorkerIds.has(asg.assignmentId)) continue;
    const parent = known.has(normalizeAgentId(asg.parentAgentId)) ? normalizeAgentId(asg.parentAgentId) : PRIMARY_AGENT_ID;
    const item: RosterWorker = {
      runId: asg.assignmentId,
      assignmentId: asg.assignmentId,
      parentAgentId: parent,
      projectId: asg.projectId,
      title: asg.title,
      rolePreset: asg.rolePreset || 'worker',
      rawState: asg.state,
      status: asg.status,
      failed: asg.failed,
      failureReason: asg.failureReason,
      startedAt: asg.updatedAt,
      finishedAt: asg.bucket === 'done' ? asg.updatedAt : null,
      updatedAt: asg.updatedAt,
      originSession: asg.sessionId || null,
      directSession: asg.sessionId || null,
      canStop: asg.status === 'working',
      stepLabel: asg.evidenceSummary || '',
    };
    const list = workersByAgent.get(parent);
    if (list) list.push(item); else workersByAgent.set(parent, [item]);
  }

  let selectedAgentId: string | null = null;
  const allAgents: RosterAgent[] = order.map((id) => {
    const m = meta.get(id)!;
    const home = homes.get(id) ?? null;
    const own = (threads.get(id) ?? []).sort((a, b) => Number(b.pinned) - Number(a.pinned) || b.updatedAt - a.updatedAt);
    const workers = (workersByAgent.get(id) ?? []).sort((a, b) => b.updatedAt - a.updatedAt);
    const assignments = (assignsByAgent.get(id) ?? []).sort((a, b) => b.updatedAt - a.updatedAt);
    const rows = [home, ...own].filter((t): t is RosterThread => t !== null);

    const hasWaiting = assignments.some((a) => a.status === 'waiting_on_you') || workers.some((w) => w.status === 'waiting_on_you') || rows.some((t) => t.status === 'waiting_on_you');
    const failedAsg = assignments.find((a) => a.failed) ?? workers.find((w) => w.failed) ?? null;
    const hasStalled = Boolean(failedAsg) || assignments.some((a) => a.status === 'stalled') || workers.some((w) => w.status === 'stalled');
    const hasWorking = assignments.some((a) => a.status === 'working') || workers.some((w) => w.status === 'working') || rows.some((t) => t.status === 'working');
    const status: RosterStatus = hasWaiting ? 'waiting_on_you' : hasWorking ? 'working' : hasStalled ? 'stalled' : 'idle';
    const lastActive = Math.max(0, ...rows.map((t) => t.updatedAt), ...workers.map((w) => w.updatedAt), ...assignments.map((a) => a.updatedAt)) || null;
    const selected = Boolean(selectedId) && (rows.some((t) => t.sessionId === selectedId) || workers.some((w) => w.directSession === selectedId));
    if (selected && !selectedAgentId) selectedAgentId = id;
    const agentProjects = Array.from(new Set([...rows.map((t) => t.projectId), ...workers.map((w) => w.projectId), ...assignments.map((a) => a.projectId)].filter((p): p is string => Boolean(p))));

    return {
      id,
      level: id === PRIMARY_AGENT_ID ? 'lead' : 'teammate',
      name: m.name,
      role: m.role,
      isLead: id === PRIMARY_AGENT_ID,
      pinned: Boolean(input.pinnedAgentIds?.has(id) || home?.pinned),
      source: m.source,
      home,
      threads: own,
      workers,
      assignments,
      live: formatLiveState({ status, lastActive, failed: Boolean(failedAsg), failureReason: failedAsg?.failureReason ?? null, now }),
      projectIds: agentProjects,
      selected,
      expandable: own.length > 0 || workers.length > 0,
    };
  });

  const lead = allAgents[0];
  const team = allAgents.slice(1).sort((a, b) => Number(b.pinned) - Number(a.pinned) || a.name.localeCompare(b.name));

  const groupMap = new Map<string, GroupInput>();
  for (const s of allSessions) {
    if (!isGroupSession(s) || isInactiveLifecycle(s)) continue;
    groupMap.set(s.sessionId, { sessionId: s.sessionId, groupId: s.groupId, title: s.title, updatedAt: s.updatedAt, memberIds: s.agentIds, memberCount: s.agentIds?.length });
  }
  for (const g of input.groups ?? []) {
    const session = sessionById.get(g.sessionId);
    if (session && isInactiveLifecycle(session)) continue;
    const prev = groupMap.get(g.sessionId);
    groupMap.set(g.sessionId, { ...prev, ...g, title: g.title || prev?.title || 'Group chat', memberIds: g.memberIds ?? prev?.memberIds });
  }
  const groups: RosterGroup[] = [];
  const historicalGroups: RosterGroup[] = [];
  for (const g of groupMap.values()) {
    const pinned = Boolean(input.pinnedGroupIds?.has(g.sessionId) || sessionById.get(g.sessionId)?.pinned);
    const memberCount = g.memberCount ?? g.memberIds?.length ?? 0;
    const bucket = classifySessionRunBucket({ sessionId: g.sessionId }, activity);
    const status: RosterStatus = bucket === 'needs_input' ? 'waiting_on_you' : bucket === 'running' ? 'working' : 'idle';
    const row: RosterGroup = {
      sessionId: g.sessionId,
      groupId: g.groupId ?? null,
      title: g.title,
      updatedAt: g.updatedAt,
      memberCount,
      memberIds: g.memberIds ?? [],
      live: formatLiveState({ status, lastActive: g.updatedAt, now }),
      pinned,
    };
    if (isHistoricalGroup({ title: g.title, memberCount }, pinned) && g.sessionId !== selectedId) historicalGroups.push(row);
    else groups.push(row);
  }
  groups.sort((a, b) => Number(b.pinned) - Number(a.pinned) || b.updatedAt - a.updatedAt);
  historicalGroups.sort((a, b) => b.updatedAt - a.updatedAt);
  const selectedGroupId = groups.find((g) => g.sessionId === selectedId)?.sessionId ?? historicalGroups.find((g) => g.sessionId === selectedId)?.sessionId ?? null;

  const activeMap = new Map<string, RosterActiveItem>();
  const addActive = (item: RosterActiveItem) => {
    if (projectFilter && item.projectId !== projectFilter) return;
    const prev = activeMap.get(item.key);
    if (!prev || PRIORITY_RANK[item.priority] < PRIORITY_RANK[prev.priority] || item.updatedAt > prev.updatedAt) {
      activeMap.set(item.key, item);
    }
  };

  for (const a of allAgents) {
    for (const w of a.workers) {
      const priority: ActivePriority = w.status === 'waiting_on_you' || w.failed || w.status === 'stalled' ? 'needs_you' : w.status === 'working' ? 'running' : 'recent';
      addActive({
        key: 'worker:' + w.runId,
        priority,
        level: 'worker',
        agentId: a.id,
        agentName: a.name,
        title: w.title,
        sessionId: w.directSession ?? w.originSession ?? a.home?.sessionId ?? null,
        assignmentId: w.assignmentId,
        runId: w.runId,
        projectId: w.projectId,
        status: w.status,
        failed: w.failed,
        failureReason: w.failureReason,
        updatedAt: w.updatedAt,
        pinned: false,
      });
    }
    for (const asg of a.assignments) {
      if (a.workers.some((w) => w.assignmentId === asg.assignmentId || w.runId === asg.assignmentId)) continue;
      if (asg.bucket === 'idle') continue;
      const priority: ActivePriority = asg.bucket === 'needs_you' ? 'needs_you' : asg.bucket === 'running' ? 'running' : 'recent';
      addActive({
        key: 'assignment:' + asg.assignmentId,
        priority,
        level: a.level,
        agentId: a.id,
        agentName: a.name,
        title: asg.title,
        sessionId: asg.sessionId || a.home?.sessionId || null,
        assignmentId: asg.assignmentId,
        runId: null,
        projectId: asg.projectId,
        status: asg.status,
        failed: asg.failed,
        failureReason: asg.failureReason,
        updatedAt: asg.updatedAt,
        pinned: a.pinned,
      });
    }
    for (const t of [a.home, ...a.threads]) {
      if (!t) continue;
      const isRecent = now - t.updatedAt <= idleHideMs;
      if (t.status === 'idle' && ((!isRecent && !t.pinned) || t.sessionId === lead.home?.sessionId)) continue;
      const priority: ActivePriority = t.status === 'waiting_on_you' ? 'needs_you' : t.status === 'working' ? 'running' : 'recent';
      addActive({
        key: 'session:' + t.sessionId,
        priority,
        level: a.level,
        agentId: a.id,
        agentName: a.name,
        title: t.title,
        sessionId: t.sessionId,
        assignmentId: null,
        runId: null,
        projectId: t.projectId,
        status: t.status,
        failed: false,
        failureReason: null,
        updatedAt: t.updatedAt,
        pinned: t.pinned,
      });
    }
  }

  const active = Array.from(activeMap.values()).sort(
    (a, b) => PRIORITY_RANK[a.priority] - PRIORITY_RANK[b.priority] || Number(b.pinned) - Number(a.pinned) || b.updatedAt - a.updatedAt,
  );
  olderThreads.sort((a, b) => b.updatedAt - a.updatedAt);
  ended.sort((a, b) => b.updatedAt - a.updatedAt);
  archived.sort((a, b) => b.updatedAt - a.updatedAt);

  return {
    lead,
    active,
    groups,
    team,
    footer: { olderThreads, historicalGroups, ended, archived },
    projects: Array.from(projectSet).sort((a, b) => a.localeCompare(b)),
    selectedProjectId: projectFilter,
    selectedAgentId,
    selectedGroupId,
  };
}

export function footerCount(footer: RosterFooter): number {
  return footer.olderThreads.length + footer.historicalGroups.length + footer.ended.length + footer.archived.length;
}

export function defaultThreadAgent(roster: Pick<ChatRosterModel, 'selectedAgentId' | 'selectedGroupId'>): string | null {
  return roster.selectedGroupId ? null : roster.selectedAgentId;
}

export function pickStartupSession(
  sessions: readonly RosterSessionSummary[],
  opts: { requestedId?: string | null; lastExplicitId?: string | null } = {},
): string | null {
  const active = sessions.filter((s) => !isInactiveLifecycle(s));
  const has = (id: string | null | undefined) => (id ? (active.find((s) => s.sessionId === id) ?? null) : null);
  const requested = has(opts.requestedId);
  if (requested) return requested.sessionId;
  const last = has(opts.lastExplicitId);
  if (last) return last.sessionId;
  const advertised = active.find((s) => s.startupDefault);
  if (advertised) return advertised.sessionId;
  const home = active.find((s) => !isGroupSession(s) && (s.isDispatch || s.isDispatcher)) ?? active.find((s) => !isGroupSession(s) && isLeadHome(s));
  if (home) return home.sessionId;
  const leadThread = active.filter((s) => !isGroupSession(s) && sessionAgentId(s) === PRIMARY_AGENT_ID).sort((a, b) => b.updatedAt - a.updatedAt)[0];
  return leadThread?.sessionId ?? null;
}

export function resolveSuccessor(sessions: readonly RosterSessionSummary[], id: string | null | undefined): string | null {
  if (!id) return null;
  const byId = new Map(sessions.map((s) => [s.sessionId, s] as const));
  let cur = byId.get(id);
  const seen = new Set<string>();
  while (cur?.successorSessionId && !seen.has(cur.sessionId)) {
    seen.add(cur.sessionId);
    const next = byId.get(cur.successorSessionId);
    if (!next) return cur.successorSessionId;
    cur = next;
  }
  return cur?.sessionId ?? id;
}

// Only the conversation represented by a home row is folded into that row.
export function inboxRows(model: ChatRosterModel) {
  const agents = [model.lead, ...model.team];
  const homes = new Set(agents.map(a => a.home?.sessionId));
  const rows = [
    ...agents.map(a => ({ kind: 'agent' as const, row: a, time: a.home?.updatedAt ?? 0 })),
    ...model.groups.map(g => ({ kind: 'group' as const, row: g, time: g.updatedAt })),
    ...model.active.filter(t => !t.sessionId || !homes.has(t.sessionId))
      .map(t => ({ kind: 'chat' as const, row: t, time: t.updatedAt })),
  ];
  return rows.sort((a, b) => Number(b.row.pinned) - Number(a.row.pinned) || b.time - a.time);
}
