// Nexus chat state: a pure reducer from gateway events (and a few local actions) to the chat's state.
// One transcript of rows (history messages, finished replies, failed rows), plus the single reply being streamed.
// Answer text and reasoning text grow separately, by deltas. Nothing here touches the gateway; the controller feeds it.
import type { ClarifyChoiceOption, RequestApprovalChoice, GatewayEvent, GroupRoomSettings, GroupTypingAgent, HistoryMessage, ModelInfo, RoutingInfo, SessionInteractiveMode, SessionSummary, TodoStep } from '../gateway/index.ts';
import { classifyMessage, type MessageClassification } from './routine-filter.ts';

export type ConnectionState = 'unknown' | 'connecting' | 'open' | 'closed';
export type ToolStatus = 'running' | 'complete' | 'error';
export type ToolCall = { callId: string; tool: string; status: ToolStatus; stoppedByOwner?: boolean; args?: unknown; argsDelta?: string; output?: string; error?: string; durationMs?: number };

/** The reply being streamed. Answer and reasoning are appended separately; tool calls pair up by callId. */
export type ReplyDraft = { requestId: string; kind: string; prompt?: string; answer: string; reasoning: string; tools: ToolCall[] };

/** A question from the agent awaiting the person's answer: an approval or a clarification. */
export type OpenRequest = {
  requestId: string;
  kind: string;
  prompt?: string;
  toolName?: string;
  command?: string;
  choices?: RequestApprovalChoice[];
  options?: ClarifyChoiceOption[];
  multiSelect?: boolean;
  allowFreeform?: boolean;
};

/** A message as history returned it, or as the person just typed it. */
export type MessageRow = { kind: 'message'; id: string; role: 'user' | 'assistant'; content: string; createdAt: number; error?: string; thinking?: string; tools?: ToolCall[]; images?: string[]; inputId?: string; metadata?: Record<string, unknown>; classification?: Exclude<MessageClassification, 'system'> };
export type SystemEventItem = { id: string; source: string; content: string; createdAt: number; metadata?: Record<string, unknown> };
export type ReplyStatus = 'complete' | 'stopped' | 'failed';
/** A finished (or failed) assistant reply. Honor an explicit provider veto on retries. */
export type ReplyRow = { kind: 'reply'; retryable?: boolean; modelReceipt?: Record<string, unknown>; id: string; requestId: string; answer: string; reasoning: string; tools: ToolCall[]; status: ReplyStatus; error?: string; prompt?: string };
/** A request that never reached the gateway. Retryable through its prompt, images, and stable inputId. */
export type FailedRow = { kind: 'failed'; retryable?: boolean; id: string; message: string; prompt?: string; images?: string[]; inputId?: string };
export type ChatRow = MessageRow | ReplyRow | FailedRow;

export type HealthInfo = { ok: boolean; version: string; model: string; workspaceCwd?: string };

export type ChatState = {
  sessionId: string | null;
  connection: ConnectionState;
  health: HealthInfo | null; // the last successful health() result
  healthFailed: boolean; // the last health() call failed or reported not ok
  rows: ChatRow[];
  loadingHistory?: boolean;
  pending: ReplyDraft | null; // the in-progress reply; null when nothing is streaming
  browserRequest?: { url: string; actionId: string };
  openRequest: OpenRequest | null; // an approval or clarification awaiting an answer; null otherwise
  turnState: string | null; // the last turn.state text, e.g. "thinking"
  todoRequestId?: string | null;
  todoSteps: TodoStep[]; // live ordered step checklist from update_steps
  sessionMode: SessionInteractiveMode; // active interactive mode ('agent' | 'plan' | 'chat')
  groupTyping: GroupTypingAgent[]; // individual or simultaneous active group chat speakers
  groupSettings: GroupRoomSettings | null; // active room settings for open group session
  sessions: SessionSummary[];
  sessionsLoaded: boolean;
  models: ModelInfo[];
  routing: RoutingInfo | null;
  systemEvents: SystemEventItem[];
};

/** Gateway events may carry the session they belong to; the controller adds it when the client does not. */
export type ChatEvent = GatewayEvent & { sessionId?: string };
export type ChatAction =
  | ChatEvent
  | { type: 'sent'; sessionId?: string; id: string; text: string; images?: string[]; inputId?: string }
  | { type: 'send.failed'; sessionId?: string; id: string; message: string }
  | { type: 'resend.failed'; sessionId?: string; message: string; prompt: string; images?: string[]; inputId?: string }
  | { type: 'control.failed'; sessionId: string; message: string }
  | { type: 'stopped'; sessionId?: string }
  | { type: 'browser.handled'; sessionId: string; actionId: string }
  | { type: 'request.answered'; requestId: string }
  | { type: 'sessions.loaded'; sessions: SessionSummary[] }
  | { type: 'session.added'; session: SessionSummary }
  | { type: 'session.selected'; sessionId: string; preview?: ChatRow[]; loading?: boolean }
  | { type: 'session.patch'; sessionId: string; patch: Partial<SessionSummary> }
  | { type: 'session.removed'; sessionId: string }
  | { type: 'health.checked'; health: HealthInfo | null }
  | { type: 'models.loaded'; models: ModelInfo[] }
  | { type: 'routing.set'; routing: RoutingInfo }
  | { type: 'session.mode.loaded'; sessionId?: string; mode: SessionInteractiveMode }
  | { type: 'group.settings.loaded'; sessionId?: string; settings: GroupRoomSettings | null };

export function emptyState(): ChatState {
  return {
    sessionId: null, connection: 'unknown', health: null, healthFailed: false, rows: [], pending: null, openRequest: null, turnState: null,
    todoSteps: [], sessionMode: 'agent', groupTyping: [], groupSettings: null,
    sessions: [], sessionsLoaded: false, models: [], routing: null, systemEvents: [],
  };
}

const SCOPED = new Set<ChatAction['type']>([
  'coordination.stream', 'browser.open', 'browser.handled',
  'connection', 'history', 'message.delta', 'tool.delta', 'tool.start', 'tool.complete', 'run.steered', 'request.open', 'message.complete', 'turn.state',
  'todo.updated', 'session.mode_changed', 'session.mode.loaded', 'error',
  'group.typing', 'group.speaker_completed', 'group.reaction', 'group.settings_updated', 'group.settings.loaded',
  'sent', 'send.failed', 'resend.failed', 'stopped',
]);

function toMessageRow(m: HistoryMessage, classification: Exclude<MessageClassification, 'system'> = 'chat'): MessageRow {
  return {
    kind: 'message',
    id: m.id,
    role: m.role,
    content: m.content,
    createdAt: m.createdAt,
    error: m.error,
    thinking: m.thinking,
    ...(m.tools?.length ? { tools: m.tools } : {}),
    ...(m.metadata ? { metadata: m.metadata } : {}),
    ...(classification !== 'chat' ? { classification } : {}),
  };
}

function finishDraft(draft: ReplyDraft, status: ReplyStatus, error?: string): ReplyRow {
  const tools = status === 'stopped' ? draft.tools.map((t): ToolCall =>
    t.status === 'running' ? { ...t, status: 'error', stoppedByOwner: true, error: 'Stopped by owner' } : t) : draft.tools;
  return { kind: 'reply', id: `reply:${draft.requestId}`, requestId: draft.requestId, answer: draft.answer, reasoning: draft.reasoning, tools, status, error, prompt: draft.prompt };
}

function lastUserText(state: ChatState): string | undefined {
  for (let i = state.rows.length - 1; i >= 0; i--) {
    const row = state.rows[i];
    if (row.kind === 'message' && row.role === 'user') return row.content;
  }
  return undefined;
}

/**
 * Apply a patch to the draft for `requestId`. Older tool events without a requestId join the open draft;
 * a draft opened by a tool before any request.open is keyed '' and re-keyed when the request's id arrives.
 */
function setDraft(state: ChatState, requestId: string | undefined, patch: Partial<ReplyDraft>): ChatState {
  const current = state.pending;
  let d: ReplyDraft;
  let rows = state.rows;
  if (current && (requestId === undefined || current.requestId === requestId || current.requestId === '')) {
    d = requestId !== undefined ? { ...current, requestId } : current;
  } else {
    if (current) rows = replaceReply(state.rows, finishDraft(current, 'complete'));
    d = { requestId: requestId ?? '', kind: 'chat', answer: '', reasoning: '', tools: [], prompt: lastUserText(state) };
  }
  return { ...state, rows, pending: { ...d, ...patch } };
}

/** Move a streamed draft into the transcript as a finished reply. */
function finishPending(state: ChatState, status: ReplyStatus = 'complete', error?: string): ChatState {
  if (!state.pending) return state;
  const row = finishDraft(state.pending, status, error);
  return { ...state, rows: replaceReply(state.rows, row), pending: null };
}

/** A reply row keyed by requestId replaces the earlier row for that request; otherwise it is appended. */
function replaceReply(rows: ChatRow[], row: ReplyRow): ChatRow[] {
  const index = rows.findIndex((r) => r.kind === 'reply' && r.requestId === row.requestId);
  if (index < 0) return [...rows, row];
  return rows.map((r, i) => (i === index ? row : r));
}

/** A prompt to resend for a failed row, or undefined when the row cannot be retried. */
export function retryPrompt(state: ChatState, rowId: string): string | undefined {
  const row = state.rows.find((r) => r.id === rowId);
  if (!row || row.kind === 'message' || row.retryable === false) return undefined;
  if (row.kind === 'failed') return row.prompt ?? lastUserTextBefore(state, rowId);
  if (row.status !== 'failed') return undefined;
  return row.prompt ?? lastUserTextBefore(state, rowId);
}

/** Images that must ride along with a retry, or undefined when the failed row had none. */
export function retryImages(state: ChatState, rowId: string): string[] | undefined {
  const row = state.rows.find((r) => r.id === rowId);
  if (row?.kind === 'failed') return row.images;
  if (row?.kind !== 'reply' || row.status !== 'failed') return;
  for (let i = state.rows.indexOf(row) - 1; i >= 0; i--) {
    const user = state.rows[i];
    if (user.kind === 'message' && user.role === 'user') {
      return !row.prompt || row.prompt === user.content ? user.images : undefined;
    }
  }
}

/** Stable inputId for retrying an unacknowledged failed submission (undefined for reply regeneration). */
export function retryInputId(state: ChatState, rowId: string): string | undefined {
  const row = state.rows.find((r) => r.id === rowId);
  return row?.kind === 'failed' ? row.inputId : undefined;
}

function lastUserTextBefore(state: ChatState, rowId: string): string | undefined {
  const end = state.rows.findIndex((r) => r.id === rowId);
  for (let i = (end < 0 ? state.rows.length : end) - 1; i >= 0; i--) {
    const r = state.rows[i];
    if (r.kind === 'message' && r.role === 'user') return r.content;
  }
  return undefined;
}

export function isStreaming(state: ChatState): boolean {
  return state.pending !== null || state.turnState === 'running' || state.turnState === 'recovering';
}

/** The gateway's `request.open` kinds that are questions for the person (approval, clarify); any other kind opens a reply. */
export function isQuestion(kind: string): boolean {
  const k = kind.trim().toLowerCase();
  return k === 'approval' || k === 'approve' || k === 'clarify' || k === 'question';
}

/** True while the gateway is unreachable: the socket is not open or the health check failed. */
export function isOffline(state: ChatState): boolean {
  return state.connection !== 'open' || state.healthFailed;
}

// Stop can settle the reply before the tool's final event arrives. Update
// that call in place even when another request has since started streaming.
function applyTool(state: ChatState, action: Extract<ChatEvent, { type: 'tool.start' | 'tool.complete' }>): ChatState {
  const { callId, tool, requestId } = action;
  const matches = (item: ToolCall) => item.callId === callId;
  const update = (old?: ToolCall): ToolCall => action.type === 'tool.start'
    ? { callId, tool, status: 'running', args: action.args }
    : { ...old, callId, tool, status: action.error ? 'error' : 'complete',
        output: action.output, error: action.error,
        ...(action.durationMs !== undefined ? {durationMs: action.durationMs} : {}) };
  const d = state.pending;
  if (action.type === 'tool.complete' && callId && (!d || (requestId && requestId !== d.requestId))) {
    const prior = state.rows.find((row): row is ReplyRow => row.kind === 'reply' &&
      (!requestId || row.requestId === requestId) && row.tools.some(matches));
    if (prior) {
      const tools = prior.tools.map(t => matches(t) ? update(t) : t);
      return { ...state, rows: replaceReply(state.rows, { ...prior, tools }) };
    }
    if (d?.requestId && requestId && d.requestId !== requestId) return state;
  }
  const current = d?.tools ?? [];
  const base = action.type === 'tool.start' ? current.filter(t => !t.callId.startsWith('__streaming_step_')) : current;
  const tools = base.some(matches) ? base.map(t => matches(t) ? update(t) : t) : [...base, update()];
  return setDraft(state, requestId, { tools });
}

function applySteering(state: ChatState, action: Extract<ChatEvent, { type: 'run.steered' }>): ChatState {
  const content = action.prompt.trim();
  if (!content) return state;
  const canonicalId = action.messageId || (action.receiptId ? 'steer:' + action.receiptId : 'steer:' + (action.requestId || 'live') + ':' + (action.createdAt ?? Date.now()));
  const dupIndex = state.rows.findIndex((r) => {
    if (r.kind !== 'message' || r.role !== 'user') return false;
    if (action.messageId && r.id === action.messageId) return true;
    if (r.id === canonicalId) return true;
    const meta = r.metadata;
    if (action.receiptId && typeof meta?.receipt_id === 'string' && meta.receipt_id === action.receiptId) return true;
    if (meta?.steered === true && r.content.trim() === content && (!action.requestId || meta?.parent_request_id === action.requestId)) return true;
    return false;
  });
  if (dupIndex >= 0) {
    const existing = state.rows[dupIndex];
    if (existing.kind === 'message' && action.messageId && existing.id !== action.messageId) {
      const rows = state.rows.map((r, i) => (i === dupIndex ? { ...existing, id: action.messageId! } : r));
      return { ...state, rows };
    }
    return state;
  }
  const steeredRow: MessageRow = {
    kind: 'message',
    id: canonicalId,
    role: 'user',
    content,
    createdAt: action.createdAt ?? Date.now() / 1000,
    metadata: {
      steered: true,
      ...(action.requestId ? { parent_request_id: action.requestId } : {}),
      ...(action.receiptId ? { receipt_id: action.receiptId } : {}),
    },
  };
  return { ...state, rows: [...state.rows, steeredRow] };
}

function applyHistory(state: ChatState, action: Extract<ChatEvent, { type: 'history' }>): ChatState {
  const sorted = [...action.messages].sort((a, b) => a.createdAt - b.createdAt);
  const rows: ChatRow[] = [];
  const systemEvents: SystemEventItem[] = [];
  for (const m of sorted) {
    const kind = classifyMessage({ role: m.role, content: m.content, metadata: m.metadata, sessionId: state.sessionId });
    if (kind === 'system') {
      const src = typeof m.metadata?.source === 'string' ? m.metadata.source : 'system';
      systemEvents.push({ id: m.id, source: src, content: m.content, createdAt: m.createdAt, metadata: m.metadata });
      continue;
    }
    if (kind === 'alert' || kind === 'handoff') {
      const src = typeof m.metadata?.source === 'string' ? m.metadata.source : kind;
      systemEvents.push({ id: m.id, source: src, content: m.content, createdAt: m.createdAt, metadata: m.metadata });
    }
    rows.push(toMessageRow(m, kind));
  }
  return { ...state, rows, systemEvents, loadingHistory: false, pending: action.continuing ? state.pending : null, openRequest: null, turnState: null };
}

export function reduce(state: ChatState, action: ChatAction): ChatState {
  if (SCOPED.has(action.type)) {
    const scoped = action as ChatEvent | { sessionId?: string };
    if (scoped.sessionId !== undefined && scoped.sessionId !== state.sessionId) return state; // another session's event: dropped
  }

  switch (action.type) {
    case 'browser.open':
      if (!action.sessionId || !action.actionId || state.browserRequest?.actionId === action.actionId) return state;
      return { ...state, browserRequest: { url: action.url, actionId: action.actionId } };
    case 'browser.handled':
      return state.browserRequest?.actionId === action.actionId ? { ...state, browserRequest: undefined } : state;
    case 'connection':
      return { ...state, connection: action.state };

    case 'history':
      return applyHistory(state, action);

    case 'coordination.stream': {
      const nextRow: MessageRow = {
        kind: 'message',
        id: action.messageId,
        role: 'assistant',
        content: action.content ?? (typeof action.metadata.preview === 'string' ? action.metadata.preview : ''),
        createdAt: action.createdAt ?? Date.now(),
        metadata: action.metadata,
        classification: 'chat',
      };
      const idx = state.rows.findIndex((r) => r.kind === 'message' && r.id === action.messageId);
      if (idx >= 0) {
        const rows = [...state.rows];
        const previous = rows[idx];
        const merged = { ...previous, ...nextRow };
        if (!nextRow.content && previous.kind === 'message' && previous.content) {
          merged.content = previous.content;
        }
        rows[idx] = merged;
        return { ...state, rows };
      }
      return { ...state, rows: [...state.rows, nextRow] };
    }

    case 'scheduled.result': {
      const ev: SystemEventItem = {
        id: 'sched:' + Date.now() + ':' + state.systemEvents.length,
        source: 'scheduled.result',
        content: action.summary ?? 'Scheduled routine completed',
        createdAt: Date.now(),
        metadata: action.payload,
      };
      return { ...state, systemEvents: [...state.systemEvents, ev] };
    }

    case 'message.delta': {
      if (!action.delta) return state;
      const d = state.pending && (state.pending.requestId === action.requestId || state.pending.requestId === '') ? state.pending : null;
      const key = action.channel === 'reasoning' ? 'reasoning' : 'answer';
      return setDraft(state, action.requestId, { [key]: (d ? d[key] : '') + action.delta });
    }

    case 'tool.delta': {
      if (!action.delta) return state;
      const key = action.callId || ('__streaming_step_' + (action.step ?? 0));
      const d = state.pending;
      const existing = d?.tools.find((t) => t.callId === key);
      const nextCall: ToolCall = existing
        ? { ...existing, ...(action.tool ? { tool: action.tool } : {}), argsDelta: (existing.argsDelta ?? '') + action.delta }
        : { callId: key, tool: action.tool || 'tool', status: 'running', argsDelta: action.delta };
      const tools = existing
        ? d!.tools.map((t) => (t.callId === key ? nextCall : t))
        : [...(d?.tools ?? []), nextCall];
      return setDraft(state, action.requestId || undefined, { tools });
    }

    case 'tool.start':
    case 'tool.complete':
      return applyTool(state, action);

    case 'run.steered':
      return applySteering(state, action);

    case 'request.open': {
      if (isQuestion(action.kind)) {
        const openRequest: OpenRequest = { requestId: action.requestId, kind: action.kind, prompt: action.prompt };
        if (action.toolName !== undefined) openRequest.toolName = action.toolName;
        if (action.command !== undefined) openRequest.command = action.command;
        if (action.choices !== undefined) openRequest.choices = action.choices;
        if (action.options !== undefined) openRequest.options = action.options;
        if (action.multiSelect !== undefined) openRequest.multiSelect = action.multiSelect;
        if (action.allowFreeform !== undefined) openRequest.allowFreeform = action.allowFreeform;
        return { ...state, openRequest };
      }
      // A new request starts a fresh reply: the previous in-progress reply is closed off, not carried over.
      const same = state.pending && (state.pending.requestId === action.requestId || (state.pending.requestId === '' && !state.pending.answer && !state.pending.reasoning));
      const settled = same ? state : finishPending(state);
      return {
        ...settled,
        pending: { ...(same ? state.pending! : {}), requestId: action.requestId, kind: action.kind, prompt: action.prompt ?? (same ? state.pending!.prompt : undefined) ?? lastUserText(settled), answer: same ? state.pending!.answer : '', reasoning: same ? state.pending!.reasoning : '', tools: same ? state.pending!.tools : [] },
      };
    }

    case 'request.answered':
      return state.openRequest && state.openRequest.requestId === action.requestId ? { ...state, openRequest: null } : state;

    case 'message.complete': {
      const d = state.pending;
      if (d && (d.requestId === action.requestId || d.requestId === '')) {
        const row = finishDraft(d.requestId === '' ? { ...d, requestId: action.requestId } : d, 'complete');
        if (action.modelReceipt) row.modelReceipt = action.modelReceipt;
        if (action.content && action.content !== row.answer) row.answer = action.content;
        return { ...state, rows: replaceReply(state.rows, row), pending: null, turnState: null, groupTyping: [] };
      }
      const stopped = state.rows.find((r): r is ReplyRow => r.kind === 'reply' && r.requestId === action.requestId && r.status === 'stopped');
      if (stopped) {
        const row = { ...stopped, answer: action.content || stopped.answer, modelReceipt: action.modelReceipt ?? stopped.modelReceipt };
        return { ...state, rows: replaceReply(state.rows, row) };
      }
      // No draft for this request: the final content still lands, as a reply row of its own.
      const row: ReplyRow = { kind: 'reply', ...(action.modelReceipt ? {modelReceipt:action.modelReceipt} : {}), id: `reply:${action.requestId}`, requestId: action.requestId, answer: action.content, reasoning: '', tools: [], status: 'complete', prompt: lastUserText(state) };
      return { ...state, rows: replaceReply(state.rows, row), turnState: null, groupTyping: [] };
    }

    case 'turn.state':
      return { ...state, turnState: action.state || null };

    case 'todo.updated':
      return { ...state, todoSteps: action.steps, todoRequestId: state.pending?.requestId ?? null };

    case 'session.mode_changed':
    case 'session.mode.loaded':
      return { ...state, sessionMode: action.mode };

    case 'group.typing':
      return { ...state, groupTyping: action.typingAgents };

    case 'group.speaker_completed':
      return state;

    case 'group.reaction': {
      const rows = state.rows.map((r): ChatRow => {
        if (r.kind !== 'message' || r.id !== action.messageId) return r;
        return { ...r, metadata: { ...(r.metadata ?? {}), reactions: action.reactions } };
      });
      return { ...state, rows };
    }

    case 'group.settings_updated':
    case 'group.settings.loaded':
      return { ...state, groupSettings: action.settings };

    case 'error': {
      const policy = action.retryable === undefined ? {} : { retryable: action.retryable };
      if (state.loadingHistory) state = { ...state, loadingHistory: false };
      const d = state.pending;
      if (d && (action.requestId === undefined || action.requestId === d.requestId)) {
        const row = { ...finishDraft(d, 'failed', action.message), ...policy };
        return { ...state, rows: replaceReply(state.rows, row), pending: null };
      }
      if (action.requestId !== undefined) {
        // An error for a reply already in the transcript marks that row failed.
        const rows = state.rows.map((r): ChatRow => (r.kind === 'reply' && r.requestId === action.requestId ? { ...r, ...policy, status: 'failed', error: action.message } : r));
        if (rows.some((r, i) => r !== state.rows[i])) return { ...state, rows };
        // Otherwise the request that failed is the message just sent: that row becomes retryable.
        for (let i = state.rows.length - 1; i >= 0; i--) {
          const r = state.rows[i];
          if (r.kind === 'message' && r.role === 'user') {
            const marked = [...state.rows];
            marked[i] = { kind: 'failed', ...policy, id: r.id, message: action.message, prompt: r.content, ...(r.images?.length ? { images: r.images } : {}), ...(r.inputId ? { inputId: r.inputId } : {}) };
            return { ...state, rows: marked };
          }
        }
      }
      const failed: FailedRow = { kind: 'failed', ...policy, id: `error:${action.requestId ?? Date.now()}:${action.message}`, message: action.message };
      return { ...state, rows: [...state.rows, failed] };
    }

    case 'sent': {
      const row: MessageRow = { kind: 'message', id: action.id, role: 'user', content: action.text, createdAt: Date.now(), ...(action.images?.length ? { images: action.images } : {}), ...(action.inputId ? { inputId: action.inputId } : {}) };
      return { ...state, rows: [...state.rows, row] };
    }

    case 'send.failed': {
      const rows = state.rows.map((r): ChatRow => (r.id === action.id && r.kind === 'message' ? { kind: 'failed', id: r.id, message: action.message, prompt: r.content, ...(r.images?.length ? { images: r.images } : {}), ...(r.inputId ? { inputId: r.inputId } : {}) } : r));
      return { ...state, rows };
    }

    case 'resend.failed':
      return { ...state, rows: [...state.rows, { kind: 'failed', id: `resend:${Date.now()}`, message: action.message, prompt: action.prompt, ...(action.images?.length ? { images: action.images } : {}), ...(action.inputId ? { inputId: action.inputId } : {}) }] };

    case 'control.failed': {
      if (action.sessionId !== state.sessionId) return state;
      const row: FailedRow = { kind: 'failed', id: 'control:' + Date.now(), message: action.message };
      return { ...state, rows: [...state.rows, row] };
    }
    case 'stopped': {
      if (action.sessionId && action.sessionId !== state.sessionId) return state;
      const busy = ['running', 'recovering', 'waiting_approval', 'waiting_clarification'].includes(state.turnState ?? '');
      return { ...finishPending(state, 'stopped'), groupTyping: [], openRequest: null, turnState: busy ? null : state.turnState };
    }

    case 'sessions.loaded': {
      // Preserve an open canonical specialist DM (e.g. sess_bot_*) even if /v1/sessions omits internal DMs.
      const active = state.sessionId ? state.sessions.find((s) => s.sessionId === state.sessionId) : undefined;
      const merged =
        active && !action.sessions.some((s) => s.sessionId === active.sessionId)
          ? [active, ...action.sessions]
          : action.sessions;
      return { ...state, sessions: merged, sessionsLoaded: true };
    }

    case 'session.added':
      return state.sessions.some((s) => s.sessionId === action.session.sessionId) ? state : { ...state, sessions: [action.session, ...state.sessions] };

    case 'session.selected':
      return { ...state, sessionId: action.sessionId, routing: action.sessionId === state.sessionId ? state.routing : null, browserRequest: undefined, rows: action.preview ?? [], systemEvents: [], loadingHistory: !!action.loading, pending: null, openRequest: null, turnState: null, todoSteps: [], sessionMode: 'agent', groupTyping: [], groupSettings: null };

    case 'session.patch':
      return { ...state, sessions: state.sessions.map((s) => (s.sessionId === action.sessionId ? { ...s, ...action.patch } : s)) };

    case 'session.removed':
      return { ...state, sessions: state.sessions.filter((s) => s.sessionId !== action.sessionId) };

    case 'health.checked':
      return { ...state, health: action.health && action.health.ok ? action.health : null, healthFailed: action.health === null || !action.health.ok };

    case 'models.loaded':
      return { ...state, models: action.models };

    case 'routing.set':
      return { ...state, routing: action.routing };

    default:
      return state;
  }
}

export type { ChatState as State };
