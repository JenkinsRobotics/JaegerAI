// Pure data model and helpers for the P2-6 Background Task Roster in Nexus chat.
// Aggregates open approval/clarification requests, active chat turns, background subagents,
// and top-level gateway runs into grouped task cards (Needs you / Active / Done).

import type { GatewayRunRecord, SubagentProgressEvent, SubagentRun } from '../gateway/index.ts';
import type { ChatState } from './state.ts';

export type TaskCardKind = 'approval' | 'turn' | 'subagent' | 'run';
export type TaskCardState =
  | 'waiting_approval'
  | 'waiting_input'
  | 'running'
  | 'queued'
  | 'done'
  | 'failed'
  | 'stopped';
export type TaskRosterBucket = 'needs_you' | 'active' | 'done';

export type TaskCard = {
  id: string;
  kind: TaskCardKind;
  title: string;
  subtitle?: string;
  state: TaskCardState;
  bucket: TaskRosterBucket;
  needsYou: boolean;
  sessionId?: string;
  agentId?: string;
  runId?: string;
  requestId?: string;
  directSession?: string;
  role?: string;
  model?: string;
  readOnly?: boolean;
  steps?: number;
  progressText?: string;
  worker?: SubagentRun;
  progressEvents?: SubagentProgressEvent[];
  startedAt: number | null;
  endedAt: number | null;
  canStop?: boolean;
  canResume?: boolean;
  canCancel?: boolean;
  canMessage?: boolean;
  unread: boolean;
  error?: string;
};

export type TaskRosterFilter = {
  bucket: 'all' | TaskRosterBucket;
  scope: 'session' | 'all';
  query: string;
};

export type TaskRosterCounts = {
  total: number;
  needsYou: number;
  active: number;
  done: number;
  unread: number;
};

export type TaskRosterGroups = {
  needsYou: TaskCard[];
  active: TaskCard[];
  done: TaskCard[];
};

export const TASK_ROSTER_READ_KEY = 'jaeger.nexus.taskRoster.readIds.v1';
const MAX_READ_IDS = 200;

export function normalizeSubagentState(status: string): TaskCardState {
  const s = (status || '').trim().toLowerCase();
  if (s === 'waiting_approval' || s === 'needs_approval' || s === 'approval') return 'waiting_approval';
  if (s === 'waiting_input' || s === 'needs_input' || s === 'clarify') return 'waiting_input';
  if (s === 'queued' || s === 'pending' || s === 'scheduled') return 'queued';
  if (s === 'running' || s === 'working' || s === 'in_progress' || s === 'active' || s === 'resuming') return 'running';
  if (s === 'failed' || s === 'error' || s === 'crashed' || s === 'timed_out' || s === 'timeout') return 'failed';
  if (s === 'stopped' || s === 'cancelled' || s === 'canceled' || s === 'interrupted') return 'stopped';
  if (s === 'completed' || s === 'complete' || s === 'done' || s === 'finished' || s === 'succeeded') return 'done';
  return 'running';
}

export function normalizeRunState(status: string): TaskCardState {
  const s = (status || '').trim().toLowerCase();
  if (s === 'waiting_approval' || s === 'needs_approval') return 'waiting_approval';
  if (s === 'waiting_input') return 'waiting_input';
  if (s === 'queued' || s === 'pending') return 'queued';
  if (s === 'running' || s === 'in_progress' || s === 'active' || s === 'recovering') return 'running';
  if (s === 'failed' || s === 'error') return 'failed';
  if (s === 'cancelled' || s === 'canceled' || s === 'stopped' || s === 'interrupted') return 'stopped';
  if (s === 'completed' || s === 'complete' || s === 'done' || s === 'succeeded') return 'done';
  return 'queued';
}

export function isTerminalTaskState(state: TaskCardState): boolean {
  return state === 'done' || state === 'failed' || state === 'stopped';
}

export function bucketForState(state: TaskCardState, needsYou: boolean): TaskRosterBucket {
  if (needsYou || state === 'waiting_approval' || state === 'waiting_input') return 'needs_you';
  if (state === 'running' || state === 'queued') return 'active';
  return 'done';
}

export function taskStateLabel(state: TaskCardState): string {
  switch (state) {
    case 'waiting_approval': return 'Needs approval';
    case 'waiting_input': return 'Needs input';
    case 'running': return 'Running';
    case 'queued': return 'Queued';
    case 'done': return 'Completed';
    case 'failed': return 'Failed';
    case 'stopped': return 'Stopped';
  }
}

export function taskKindLabel(kind: TaskCardKind): string {
  switch (kind) {
    case 'approval': return 'Approval';
    case 'turn': return 'Chat turn';
    case 'subagent': return 'Subagent';
    case 'run': return 'Run';
  }
}

function summarizeSubagentProgress(events: SubagentProgressEvent[] | undefined): string | undefined {
  if (!events || events.length === 0) return undefined;
  const last = events[events.length - 1];
  const tool = last.tool ? ' · ' + last.tool : '';
  const status = last.ok === false ? ' (failed)' : last.ok === true ? ' (ok)' : '';
  return last.event + tool + status;
}

function normalizeEpochMs(ts: number | null | undefined): number | null {
  if (typeof ts !== 'number' || !Number.isFinite(ts) || ts <= 0) return null;
  return ts < 1e12 ? Math.round(ts * 1000) : Math.round(ts);
}

export function formatTaskDuration(startedAt: number | null, endedAt: number | null, nowMs = Date.now()): string {
  const start = normalizeEpochMs(startedAt);
  if (start === null) return '';
  const end = normalizeEpochMs(endedAt) ?? nowMs;
  const elapsedSec = Math.max(0, Math.floor((end - start) / 1000));
  if (elapsedSec < 60) return elapsedSec + 's';
  const mins = Math.floor(elapsedSec / 60);
  const secs = elapsedSec % 60;
  if (mins < 60) return secs > 0 ? mins + 'm ' + secs + 's' : mins + 'm';
  const hrs = Math.floor(mins / 60);
  const remMins = mins % 60;
  return remMins > 0 ? hrs + 'h ' + remMins + 'm' : hrs + 'h';
}

export type BuildTaskRosterInput = {
  state: ChatState;
  subagents?: readonly SubagentRun[];
  runs?: readonly GatewayRunRecord[];
  readIds?: ReadonlySet<string>;
};

const BUCKET_RANK: Record<TaskRosterBucket, number> = { needs_you: 0, active: 1, done: 2 };
const STATE_RANK: Record<TaskCardState, number> = {
  waiting_approval: 0, waiting_input: 1, running: 2, queued: 3, failed: 4, stopped: 5, done: 6,
};

export function buildTaskRoster({ state, subagents = [], runs = [], readIds = new Set<string>() }: BuildTaskRosterInput): TaskCard[] {
  const cards: TaskCard[] = [];
  const activeRequestId = state.pending?.requestId || '';

  if (state.openRequest) {
    const req = state.openRequest;
    const isClarify = req.kind === 'clarify';
    const cardState: TaskCardState = isClarify ? 'waiting_input' : 'waiting_approval';
    const title = isClarify ? (req.prompt || 'Clarification requested') : (req.toolName ? 'Approve ' + req.toolName : 'Approval requested');
    const subtitle = req.command || (req.toolName ? req.prompt : undefined);
    cards.push({
      id: 'approval:' + req.requestId,
      kind: 'approval',
      title,
      subtitle,
      state: cardState,
      bucket: 'needs_you',
      needsYou: true,
      sessionId: state.sessionId ?? undefined,
      requestId: req.requestId,
      startedAt: null,
      endedAt: null,
      unread: false,
    });
  }

  if (state.pending) {
    const tools = state.pending.tools;
    const runningTools = tools.filter((t) => t.status === 'running').length;
    const doneTools = tools.filter((t) => t.status !== 'running').length;
    const progressParts: string[] = [];
    if (state.turnState && state.turnState !== 'idle') progressParts.push(state.turnState);
    if (tools.length > 0) progressParts.push('tools: ' + runningTools + ' running, ' + doneTools + ' done');
    const turnCardState: TaskCardState = state.turnState === 'waiting_approval' ? 'waiting_approval' : 'running';
    const needsYou = turnCardState === 'waiting_approval';
    cards.push({
      id: 'turn:' + (state.pending.requestId || 'active'),
      kind: 'turn',
      title: state.pending.prompt?.trim() || 'Active reply',
      subtitle: progressParts.join(' · ') || 'Streaming response',
      state: turnCardState,
      bucket: bucketForState(turnCardState, needsYou),
      needsYou,
      sessionId: state.sessionId ?? undefined,
      requestId: state.pending.requestId || undefined,
      canStop: true,
      startedAt: null,
      endedAt: null,
      unread: false,
    });
  } else if (state.turnState && state.turnState !== 'idle' && state.turnState !== 'ready') {
    const turnCardState = normalizeRunState(state.turnState);
    const needsYou = turnCardState === 'waiting_approval' || turnCardState === 'waiting_input';
    cards.push({
      id: 'turn:state:' + (state.sessionId ?? 'current'),
      kind: 'turn',
      title: 'Current chat turn',
      subtitle: 'State: ' + state.turnState,
      state: turnCardState,
      bucket: bucketForState(turnCardState, needsYou),
      needsYou,
      sessionId: state.sessionId ?? undefined,
      canStop: turnCardState === 'running' || turnCardState === 'queued',
      startedAt: null,
      endedAt: null,
      unread: false,
    });
  }

  for (const sub of subagents) {
    const reviewing = sub.review === 'running' || sub.review === 'queued';
    const cardState = normalizeSubagentState(reviewing ? sub.review! : sub.activity === 'queued' ? 'queued' : sub.status);
    const terminal = isTerminalTaskState(cardState);
    const needsYou = cardState === 'waiting_approval' || cardState === 'waiting_input' || Boolean(sub.deliveryIncomplete || sub.reviewReason || sub.review === 'failed');
    const bucket = bucketForState(cardState, needsYou);
    const id = 'subagent:' + sub.agentId;
    const progressText = summarizeSubagentProgress(sub.progress);
    const subtitleParts: string[] = [];
    if (sub.role) subtitleParts.push(sub.role);
    if (sub.deliveryIncomplete) subtitleParts.push('delivery incomplete');
    if (sub.project) subtitleParts.push(sub.project);
    if (sub.servedModel) subtitleParts.push('Served by '+sub.servedModel);
    if (sub.tokens) subtitleParts.push(sub.tokens.toLocaleString()+' tokens');
    if (sub.contract) subtitleParts.push('Output '+sub.contract);
    if (sub.verification) subtitleParts.push('Evidence '+sub.verification.replaceAll('_',' '));
    if (sub.reviewReason) subtitleParts.push(sub.reviewReason);
    cards.push({
      id,
      kind: 'subagent',
      title: sub.title?.trim() || 'Subagent ' + sub.agentId,
      subtitle: subtitleParts.join(' · ') || undefined,
      state: cardState,
      bucket,
      needsYou,
      sessionId: sub.originSession || undefined,
      worker: sub,
      directSession: sub.directSession || undefined,
      agentId: sub.agentId,
      role: sub.role || undefined,
      model: sub.selectedModel || undefined,
      readOnly: sub.readOnly,
      steps: typeof sub.steps === 'number' ? sub.steps : undefined,
      progressText,
      progressEvents: sub.progress,
      startedAt: normalizeEpochMs(sub.startedAt),
      endedAt: normalizeEpochMs(sub.finishedAt),
      canStop: !reviewing && (sub.canStop ?? !terminal),
      canResume: !reviewing && (sub.canResume ?? terminal),
      canMessage: !reviewing && !terminal,
      unread: (terminal || Boolean(sub.deliveryIncomplete)) && !readIds.has(id),
    });
  }

  for (const run of runs) {
    if (activeRequestId && (run.request_id === activeRequestId || run.run_id === activeRequestId)) continue;
    const cardState = normalizeRunState(run.status);
    const terminal = isTerminalTaskState(cardState);
    const needsYou = cardState === 'waiting_approval' || cardState === 'waiting_input';
    const bucket = bucketForState(cardState, needsYou);
    const id = 'run:' + run.run_id;
    cards.push({
      id,
      kind: 'run',
      title: run.prompt?.trim() || 'Run ' + run.run_id,
      subtitle: run.session_id ? 'Session ' + run.session_id : undefined,
      state: cardState,
      bucket,
      needsYou,
      sessionId: run.session_id || undefined,
      runId: run.run_id,
      requestId: run.request_id || undefined,
      startedAt: normalizeEpochMs(run.started_at ?? run.created_at),
      endedAt: normalizeEpochMs(run.completed_at),
      canCancel: cardState === 'running' || cardState === 'queued',
      unread: terminal && !readIds.has(id),
      error: run.error?.trim() || undefined,
    });
  }

  cards.sort((a, b) => {
    const bDiff = BUCKET_RANK[a.bucket] - BUCKET_RANK[b.bucket];
    if (bDiff !== 0) return bDiff;
    const sDiff = STATE_RANK[a.state] - STATE_RANK[b.state];
    if (sDiff !== 0) return sDiff;
    const timeA = a.endedAt ?? a.startedAt ?? 0;
    const timeB = b.endedAt ?? b.startedAt ?? 0;
    if (timeB !== timeA) return timeB - timeA;
    return a.id.localeCompare(b.id);
  });

  return cards;
}

export function filterTaskRoster(cards: readonly TaskCard[], filter: TaskRosterFilter, currentSessionId: string | null): TaskCard[] {
  const q = filter.query.trim().toLowerCase();
  return cards.filter((card) => {
    if (filter.bucket !== 'all' && card.bucket !== filter.bucket) return false;
    if (filter.scope === 'session' && (!currentSessionId || card.sessionId !== currentSessionId)) return false;
    if (q) {
      const hay = [
        card.title, card.subtitle ?? '', card.progressText ?? '', card.role ?? '',
        card.model ?? '', card.error ?? '', taskStateLabel(card.state), taskKindLabel(card.kind),
      ].join(' ').toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

export function groupTaskRoster(cards: readonly TaskCard[]): TaskRosterGroups {
  const groups: TaskRosterGroups = { needsYou: [], active: [], done: [] };
  for (const card of cards) {
    if (card.bucket === 'needs_you') groups.needsYou.push(card);
    else if (card.bucket === 'active') groups.active.push(card);
    else groups.done.push(card);
  }
  return groups;
}

export function countTaskRoster(cards: readonly TaskCard[]): TaskRosterCounts {
  let needsYou = 0, active = 0, done = 0, unread = 0;
  for (const c of cards) {
    if (c.bucket === 'needs_you') needsYou++;
    else if (c.bucket === 'active') active++;
    else done++;
    if (c.unread) unread++;
  }
  return { total: cards.length, needsYou, active, done, unread };
}

export function readReadTaskIds(): Set<string> {
  try {
    if (typeof localStorage === 'undefined') return new Set();
    const raw = localStorage.getItem(TASK_ROSTER_READ_KEY);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return new Set();
    return new Set(parsed.filter((x): x is string => typeof x === 'string'));
  } catch { return new Set(); }
}

export function saveReadTaskIds(ids: ReadonlySet<string>): Set<string> {
  const list = Array.from(ids).slice(-MAX_READ_IDS);
  const next = new Set(list);
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(TASK_ROSTER_READ_KEY, JSON.stringify(list));
  } catch { /* ignore */ }
  return next;
}

export function workerStage(run: SubagentRun) {
  if (run.status === 'cancelled') return run.finishedAt ? 'Stopped' : 'Stopping';
  if (run.reviewReason || run.activity === 'blocked') return 'Blocked';
  if (run.review === 'failed') return 'Review failed';
  if (run.review === 'running') return 'Reviewing';
  if (run.review === 'queued') return 'Awaiting review';
  if (run.status === 'failed') return 'Failed';
  if (run.status === 'completed') {
    if (run.verification === 'verified') return 'Verified';
    return run.contract === 'verified' ? 'Output verified' : 'Completed';
  }
  if (run.activity === 'queued' || run.status === 'queued') return 'Queued';
  if (run.activity === 'paused') return 'Paused';
  return run.activity === 'thinking' ? 'Thinking' : 'Running';
}
