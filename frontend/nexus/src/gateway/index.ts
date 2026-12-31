import { fitPhotos } from './photo-budget.ts';
// The one gateway client for Nexus. Implements the contract in `types.ts` on top of the JSON-RPC
// WebSocket (`ws.ts`) and the plain HTTP routes (`rest.ts`), and translates the gateway's own
// event names into `GatewayEvent`s.
//
// Event names on the wire (`contracts/events.py`, mapping in `canonical_ws_helpers.translate_hub_event`):
//   message.delta   {session_id, request_id, execution_generation, delta, channel: answer|reasoning}
//   tool.start      {session_id, request_id, execution_generation, call_id, tool_name, step, summary, arguments}
//   tool.complete   {..., call_id, tool_name, ok, output_preview, error, duration_ms}
//   message.complete{session_id, request_id, execution_generation, message_id, content, verdict, error}
//   turn.state      {session_id, request_id, execution_generation, state: idle|running|waiting_approval|recovering|error, phase, queued_count}
//   request.open    {prompt: PendingPromptEntry}      request.cancel {session_id, prompt_id, execution_generation, reason}
//   turn.recovery_wait, session.updated, scheduled.result, gateway.ready  -> not part of the contract, dropped.
//
// Only events for the open session are emitted; the gateway keeps delivering events for every session
// the socket ever subscribed to, so others are dropped here.

import { createNativeMailStewardProxy } from './mail-steward-auth.ts';
import { createWorldviewClient } from './worldview.ts';
import { RestClient } from './rest.ts';
import { RpcSocket, RpcTimeoutError, toWebSocketUrl } from './ws.ts';
import { GlobalEventsClient, parseCoordinationStreamPayload } from './global-events.ts';
import {
  asPromptAdmission,
  asPromptControl,
  asRequestRespondResult,
  asSessionSnapshot,
  type ClarifyChoiceOption,
  type Gateway,
  type GatewayEvent,
  type GatewayOptions,
  type HistoryMessage,
  type HistoryToolCall,
  type RequestApprovalChoice,
  type PendingPrompt,
  type RequestDecision,
  type SessionInteractiveMode,
  type SessionSummary,
  type TodoStep,
  type TodoStepStatus,
  type WireEvent,
} from './types.ts';

export * from './types.ts';
export { DestinationUnsupportedError, GatewayHttpError } from './rest.ts';

const DEFAULT_ORIGIN = 'http://127.0.0.1:33418';
const HISTORY_LIMIT = 200;

function defaultOrigin(): string {
  const location = (globalThis as { location?: { origin?: string } }).location;
  return location?.origin && /^https?:/i.test(location.origin) ? location.origin : DEFAULT_ORIGIN;
}

function newClientId(): string {
  const cryptoApi = (globalThis as { crypto?: { randomUUID?: () => string } }).crypto;
  if (cryptoApi?.randomUUID) return cryptoApi.randomUUID();
  return `nexus-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

/** `StoredMessageRecord` -> `HistoryMessage`. System and tool rows and internal bookkeeping rows are skipped. */
export function toHistoryMessage(row: unknown): HistoryMessage | null {
  if (!isRecord(row)) return null;
  const role = row.role === 'user' ? 'user' : row.role === 'assistant' ? 'assistant' : null;
  if (!role) return null;
  const metadata = isRecord(row.metadata) ? row.metadata : {};
  if (metadata.internal === true) return null;
  const presentation = Array.isArray(metadata.presentation) ? metadata.presentation : [];
  const thinking = presentation
    .filter((part) => isRecord(part) && part.type === 'thinking' && typeof part.text === 'string')
    .map((part) => text(part.text))
    .join('');
  const tools: HistoryToolCall[] = [];
  for (let i = 0; i < presentation.length; i++) {
    const part = presentation[i];
    if (!isRecord(part) || part.type !== 'tool') continue;
    const rawStatus = text(part.status).toLowerCase();
    const status: HistoryToolCall['status'] =
      rawStatus === 'failed' || rawStatus === 'error'
        ? 'error'
        : rawStatus === 'running'
          ? 'running'
          : 'complete';
    const toolName = text(part.toolName) || text(part.tool_name) || text(part.tool) || 'tool';
    const callId = text(part.callId) || text(part.call_id) || `hist_tool_${i}`;
    const entry: HistoryToolCall = { callId, tool: toolName, status };
    if (part.arguments !== undefined) entry.args = part.arguments;
    else if (part.args !== undefined) entry.args = part.args;
    const output = text(part.output) || text(part.output_preview);
    if (output) entry.output = output;
    const err = text(part.error);
    if (err) entry.error = err;
    if (typeof part.durationMs === 'number' && Number.isFinite(part.durationMs)) entry.durationMs = part.durationMs;
    else if (typeof part.duration_ms === 'number' && Number.isFinite(part.duration_ms)) entry.durationMs = part.duration_ms;
    tools.push(entry);
  }
  const created = typeof row.created_at === 'number' ? row.created_at : 0;
  const message: HistoryMessage = {
    id: String(row.id ?? ''),
    role,
    content: text(row.content),
    createdAt: Math.round(created * 1000),
  };
  if (typeof metadata.error === 'string' && metadata.error) message.error = metadata.error;
  if (thinking) message.thinking = thinking;
  if (tools.length > 0) message.tools = tools;
  if (Object.keys(metadata).length > 0) message.metadata = metadata;
  return message;
}

const VALID_APPROVAL_CHOICES: ReadonlySet<RequestApprovalChoice> = new Set(['approve', 'allow_session', 'allow_always', 'deny']);

/** The text a pending prompt shows to the user. */
export function pendingPromptText(prompt: PendingPrompt): string | undefined {
  if (prompt.kind === 'clarify') return text(prompt.clarify?.question) || undefined;
  return text(prompt.approval?.summary) || text(prompt.approval?.command) || undefined;
}

/** Builds a request.open GatewayEvent, preserving optional approval/clarify metadata only when present. */
export function toRequestOpenEvent(prompt: PendingPrompt): Extract<GatewayEvent, { type: 'request.open' }> {
  const kind = text(prompt.kind) || 'approval';
  const promptText = pendingPromptText(prompt);
  const event: Extract<GatewayEvent, { type: 'request.open' }> = {
    type: 'request.open',
    requestId: prompt.prompt_id,
    kind,
    ...(promptText !== undefined ? { prompt: promptText } : {}),
  };
  if (kind === 'clarify' && prompt.clarify) {
    if (Array.isArray(prompt.clarify.options) && prompt.clarify.options.length > 0) {
      const options: ClarifyChoiceOption[] = [];
      for (const item of prompt.clarify.options) {
        if (!isRecord(item)) continue;
        const id = text(item.id).trim();
        const label = text(item.label).trim();
        if (!id || !label) continue;
        const opt: ClarifyChoiceOption = { id, label };
        const desc = text(item.description).trim();
        if (desc) opt.description = desc;
        if (item.recommended === true) opt.recommended = true;
        options.push(opt);
      }
      if (options.length > 0) event.options = options;
    }
    if (prompt.clarify.multi_select === true) event.multiSelect = true;
    if (prompt.clarify.allow_freeform === false) event.allowFreeform = false;
  } else if (kind !== 'clarify' && prompt.approval) {
    const toolName = text(prompt.approval.tool_name);
    if (toolName) event.toolName = toolName;
    const command = text(prompt.approval.command);
    if (command) event.command = command;
    if (Array.isArray(prompt.approval.choices)) {
      const choices = prompt.approval.choices.filter((c): c is RequestApprovalChoice => VALID_APPROVAL_CHOICES.has(c));
      if (choices.length > 0) event.choices = choices;
    }
  }
  return event;
}

/** Translates one wire event of the open session into contract events (possibly none). */
export function translateEvent(event: WireEvent, drafts: Map<string, { answer: string; reasoning: string }>): GatewayEvent[] {
  const p = event.payload;
  const requestId = text(p.request_id);
  switch (event.event) {
    case 'message.delta': {
      const delta = text(p.delta);
      const channel = p.channel === 'reasoning' ? 'reasoning' : 'answer';
      const draft = drafts.get(requestId) ?? { answer: '', reasoning: '' };
      draft[channel] += delta;
      drafts.set(requestId, draft);
      return delta ? [{ type: 'message.delta', channel, delta, requestId }] : [];
    }
    case 'browser.open': {
      const url = text(p.url), actionId = text(p.action_id);
      if (!event.session_id || !actionId || !/^https?:\/\//i.test(url)) return [];
      return [{type:'browser.open', sessionId:event.session_id, url, actionId, requestId}];
    }
    case 'message.complete': {
      const draft = drafts.get(requestId);
      drafts.delete(requestId);
      if (p.cleared === true) {
        return [{ type: 'history', messages: [] }];
      }
      // A cancelled or failed turn may seal with empty content; the streamed text is then the message.
      const content = text(p.content) || draft?.answer || '';
      const out: GatewayEvent[] = [{ type: 'message.complete', requestId, content,
        ...(isRecord(p.model_receipt) ? {modelReceipt:p.model_receipt} : {}) }];
      if (text(p.error)) out.push({ type: 'error', message: text(p.error), requestId });
      return out;
    }
    case 'tool.delta': {
      const delta = text(p.delta);
      if (!delta) return [];
      const callId = text(p.call_id) || undefined;
      const tool = text(p.tool_name) || undefined;
      const step = typeof p.step === 'number' && Number.isFinite(p.step) ? p.step : undefined;
      return [{ type: 'tool.delta', delta, ...(callId ? { callId } : {}), ...(tool ? { tool } : {}), ...(step !== undefined ? { step } : {}), ...(requestId ? { requestId } : {}) }];
    }
    case 'session.cleared':
      return [{ type: 'history', messages: [] }];
    case 'tool.start':
      return [{ type: 'tool.start', callId: text(p.call_id), tool: text(p.tool_name) || 'tool', args: p.arguments ?? undefined, ...(text(p.sender_id) ? { senderId: text(p.sender_id) } : {}), ...(text(p.sender_name) ? { senderName: text(p.sender_name) } : {}) }];
    case 'tool.complete': {
      const error = text(p.error) || (p.ok === false ? 'tool failed' : undefined);
      const durationMs = typeof p.duration_ms === 'number' && Number.isFinite(p.duration_ms) ? p.duration_ms : undefined;
      return [{ type: 'tool.complete', callId: text(p.call_id), tool: text(p.tool_name) || 'tool', output: text(p.output_preview) || undefined, error, ...(durationMs !== undefined ? { durationMs } : {}), ...(text(p.sender_id) ? { senderId: text(p.sender_id) } : {}), ...(text(p.sender_name) ? { senderName: text(p.sender_name) } : {}) }];
    }
    case 'run.steered': {
      const prompt = text(p.prompt).trim();
      if (!prompt) return [];
      const rawMid = p.message_id;
      const messageId = rawMid !== undefined && rawMid !== null && String(rawMid).trim() ? String(rawMid).trim() : undefined;
      const receiptId = text(p.receipt_id) || undefined;
      const createdAt = typeof p.created_at === 'number' && Number.isFinite(p.created_at) ? p.created_at : undefined;
      return [{ type: 'run.steered', prompt, ...(requestId ? { requestId } : {}), ...(messageId ? { messageId } : {}), ...(receiptId ? { receiptId } : {}), ...(createdAt !== undefined ? { createdAt } : {}) }];
    }
    case 'turn.state':
      return [{ type: 'turn.state', state: text(p.state) }];
    case 'turn.recovery_wait':
      // A visible backoff is the gateway's `recovering` state (`ExecutionState`, `contracts/events.py:18`).
      return [{ type: 'turn.state', state: 'recovering' }];
    case 'todo.updated': {
      const rawSteps = Array.isArray(p.steps) ? p.steps : [];
      const validStatuses = new Set<TodoStepStatus>(['pending', 'in_progress', 'done', 'skipped', 'failed']);
      const steps: TodoStep[] = [];
      for (let i = 0; i < rawSteps.length; i++) {
        const item = rawSteps[i];
        if (!isRecord(item)) continue;
        const title = text(item.title).trim();
        if (!title) continue;
        const rawStatus = text(item.status).trim().toLowerCase() as TodoStepStatus;
        steps.push({
          id: text(item.id).trim() || `step_${i + 1}`,
          title,
          status: validStatuses.has(rawStatus) ? rawStatus : 'pending',
        });
      }
      return [{ type: 'todo.updated', steps, ...(requestId ? { requestId } : {}) }];
    }
    case 'session.mode_changed': {
      const rawMode = text(p.mode).trim().toLowerCase();
      const mode: SessionInteractiveMode = rawMode === 'plan' || rawMode === 'chat' ? rawMode : 'agent';
      return [{ type: 'session.mode_changed', mode, ...(typeof p.override === 'boolean' ? { override: p.override } : {}) }];
    }
    case 'coordination.stream': {
      const parsed = parseCoordinationStreamPayload({ ...p, session_id: text(p.session_id) || event.session_id });
      return parsed ? [parsed] : [];
    }
    case 'scheduled.result':
      return [{ type: 'scheduled.result', summary: text(p.summary) || text(p.title) || text(p.content) || undefined, payload: p }];
    case 'worldview.eventSelected':
      return [{ type: 'worldview.eventSelected', payload: p }];
    case 'worldview.command':
      return [{ type: 'worldview.command', payload: p }];
    case 'group.typing': {
      const rawList = Array.isArray(p.typing_agents) ? p.typing_agents : [];
      const typingAgents = rawList
        .filter(isRecord)
        .map((item) => ({
          agentId: text(item.agent_id),
          name: text(item.name) || text(item.agent_id) || 'Agent',
          ...(text(item.role) ? { role: text(item.role) } : {}),
          ...(text(item.phase) ? { phase: text(item.phase) } : {}),
        }))
        .filter((a) => Boolean(a.agentId || a.name));
      return [{ type: 'group.typing', mode: text(p.mode) || 'natural', typingAgents, ...(requestId ? { requestId } : {}) }];
    }
    case 'group.speaker_completed': {
      const senderId = text(p.sender_id);
      const content = text(p.content);
      if (!senderId || !content) return [];
      return [{
        type: 'group.speaker_completed',
        senderId,
        senderName: text(p.sender_name) || senderId,
        ...(text(p.sender_role) ? { senderRole: text(p.sender_role) } : {}),
        ...(text(p.model_id) ? { modelId: text(p.model_id) } : {}),
        ...(typeof p.hop_count === 'number' ? { hopCount: p.hop_count } : {}),
        ...(p.consensus === true ? { consensus: true } : {}),
        content,
        ...(requestId ? { requestId } : {}),
      }];
    }
    case 'group.reaction': {
      const messageId = text(p.message_id);
      const reactions = Array.isArray(p.reactions) ? (p.reactions as import('./types.ts').MessageReactionEntry[]) : [];
      if (!messageId) return [];
      return [{ type: 'group.reaction', groupId: text(p.group_id), messageId, reactions, ...(requestId ? { requestId } : {}) }];
    }
    case 'group.settings_updated': {
      if (!isRecord(p.settings)) return [];
      return [{ type: 'group.settings_updated', groupId: text(p.group_id), settings: p.settings as unknown as import('./types.ts').GroupRoomSettings }];
    }
    case 'settings.updated': {
      const keys = Array.isArray(p.changed_keys) ? p.changed_keys.map((k) => text(k)).filter(Boolean) : [];
      return [{ type: 'settings.updated', revisionId: text(p.revision_id), changedKeys: keys, actor: text(p.actor) || undefined }];
    }
    default:
      return [];
  }
}

export function createGateway(options: GatewayOptions = {}): Gateway {
  const origin = (options.url ?? defaultOrigin()).replace(/\/+$/, '');
  const mailStewardNativeProxy = options.mailStewardNativeProxy ?? createNativeMailStewardProxy();
  const rest = new RestClient({ baseUrl: origin, authToken: options.authToken, mailStewardNativeProxy });
  const background = new Set<(sid: string, event: GatewayEvent) => void>();
  const handlers = new Set<(event: GatewayEvent) => void>();
  const drafts = new Map<string, { answer: string; reasoning: string }>();
  const openRequests = new Map<string, PendingPrompt>();
  const generations = new Map<string, number>();
  let activeSessionId: string | null = null;
  let resuming: Promise<HistoryMessage[]> | null = null;
  let selection = 0;
  const resumingIds = new Map<string, number>();
  let lastSettingsRevision = '';

  const emit = (event: GatewayEvent) => {
    // Keys with an undefined value are dropped so listeners can compare events with deepEqual.
    const compact: GatewayEvent = Object.fromEntries(Object.entries(event).filter(([, value]) => value !== undefined)) as GatewayEvent;
    for (const handler of handlers) {
      try {
        handler(compact);
      } catch (error) {
        // A broken listener must not take the transport down.
        console.error('[gateway] event handler failed', error);
      }
    }
  };

  const wsBaseUrl = toWebSocketUrl(origin);
  const authTok = typeof options.authToken === 'string' ? options.authToken.trim() : '';
  const wsUrl = authTok ? `${wsBaseUrl}${wsBaseUrl.includes('?') ? '&' : '?'}token=${encodeURIComponent(authTok)}` : wsBaseUrl;
  const socket = new RpcSocket({
    url: wsUrl,
    clientId: newClientId(),
    reconnect: options.reconnect,
    reconnectDelaysMs: options.reconnectDelaysMs,
    requestTimeoutMs: options.requestTimeoutMs,
    onState: (state) => emit({ type: 'connection', state }),
    onEvent: (event) => {
      if (event.event === 'gateway.ready') return;
      if (event.event === 'settings.updated') {
        const revId = text(event.payload.revision_id);
        if (revId && revId === lastSettingsRevision) return;
        if (revId) lastSettingsRevision = revId;
        for (const translated of translateEvent(event, drafts)) emit(translated);
        return;
      }
      if (event.session_id && event.session_id !== activeSessionId) {
        // Only passive transcript events. Never route prompts or actions to a hidden view.
        if (background.size && !resumingIds.has(event.session_id)) {
          for (const item of translateEvent(event, new Map())) {
            if (['message.delta','message.complete','history','turn.state','todo.updated','tool.start','tool.delta','tool.complete','error'].includes(item.type)) {
              for (const handler of background) handler(event.session_id, item);
            }
          }
        }
        return;
      }
      if (typeof event.execution_generation === 'number' && event.execution_generation > 0 && event.session_id) {
        generations.set(event.session_id, event.execution_generation);
      }
      if (event.event === 'request.open') {
        const prompt = isRecord(event.payload.prompt) ? (event.payload.prompt as unknown as PendingPrompt) : null;
        if (prompt && typeof prompt.prompt_id === 'string') {
          openRequests.set(prompt.prompt_id, prompt);
          emit(toRequestOpenEvent(prompt));
        }
        return;
      }
      if (event.event === 'request.cancel') {
        const promptId = text(event.payload.prompt_id);
        if (promptId) {
          openRequests.delete(promptId);
          emit({ type: 'request.answered', requestId: promptId });
        }
        return;
      }
      for (const translated of translateEvent(event, drafts)) emit(translated);
    },
    onResumed: () => {
      if (activeSessionId && !resuming) void open(activeSessionId, true).catch((error: unknown) => emit({ type: 'error', message: error instanceof Error ? error.message : String(error) }));
    },
  });

  const open = (sessionId: string, isResume: boolean): Promise<HistoryMessage[]> => {
    // Change the event filter before awaiting I/O. A previous tab may still be streaming.
    activeSessionId = sessionId;
    const ticket = ++selection;
    resumingIds.set(sessionId, ticket);
    resuming = (async () => {
      // A slow history fetch must not serialize otherwise independent tab opens.
      await socket.connect();
      if (ticket !== selection || sessionId !== activeSessionId) return [];
      drafts.clear();
      openRequests.clear();
      const fetchSnapshot = () => socket.request('session.resume', {
        session_id: sessionId,
        after_seq: 0, // 0 = replay the active run from its first event (`stream.py history_cursor`)
        subscribe: true,
        include_messages: true,
        message_limit: HISTORY_LIMIT,
      }).then(asSessionSnapshot);
      // Retry only a missing snapshot, never the prompt or a tool action.
      const snapshot = await fetchSnapshot().catch(async (error: unknown) => {
        if (!(error instanceof RpcTimeoutError)) throw error;
        if (ticket !== selection || !socket.isOpen) return null;
        return fetchSnapshot();
      });
      if (!snapshot) return [];
      if (ticket !== selection || sessionId !== activeSessionId) return [];
      if (typeof snapshot.handle.execution_generation === 'number' && snapshot.handle.execution_generation > 0) {
        generations.set(sessionId, snapshot.handle.execution_generation);
      }
      const messages = snapshot.messages.map(toHistoryMessage).filter((m): m is HistoryMessage => m !== null);
      // Existing subscriptions keep pumping on the same socket; reconnects replay instead.
      const continuing = !isResume && ['running','recovering'].includes(snapshot.handle.execution_state ?? '');
      emit({ type: 'history', messages, ...(continuing ? {continuing: true} : {}) });
      for (const prompt of snapshot.open_requests ?? []) {
        openRequests.set(prompt.prompt_id, prompt);
        emit(toRequestOpenEvent(prompt));
      }
      if (snapshot.handle.execution_state && (!isResume || snapshot.handle.execution_state !== 'idle')) {
        emit({ type: 'turn.state', state: snapshot.handle.execution_state });
      }
      return messages;
    })().finally(() => {
      if (resumingIds.get(sessionId) === ticket) resumingIds.delete(sessionId);
      if (ticket === selection) resuming = null;
    });
    return resuming;
  };

  const globalEvents = new GlobalEventsClient(origin);
  globalEvents.subscribe((ev) => {
    if (!activeSessionId || ev.sessionId === activeSessionId) emit(ev);
  });

  const ensureGeneration = (sessionId: string): number => generations.get(sessionId) ?? 0;

  return {
    connect: () => { globalEvents.start(); return socket.connect(); },
    close: () => { globalEvents.close(); socket.close(); },

    async openSession(sessionId: string): Promise<HistoryMessage[]> {
      return open(sessionId, false);
    },

    async send(sessionId: string, prompt: string, images?: string[], clientInputId?: string): Promise<string> {
      activeSessionId = sessionId;
      await socket.connect();
      const fitted = await fitPhotos(prompt, images ?? []);
      const inputId = clientInputId?.trim() || newClientId();
      // `PromptSubmitParams` (`contracts/canonical.py:226-232`); `input_id` is the idempotency key.
      const admission = await socket
        .request('prompt.submit', {
          session_id: sessionId,
          input_id: inputId,
          prompt,
          attachments: [],
          images: fitted,
        })
        .then(asPromptAdmission);
      if (admission.execution_generation > 0) generations.set(sessionId, admission.execution_generation);
      if (!admission.admitted) {
        const reason = admission.refusal_reason || 'The gateway refused the prompt.';
        if (activeSessionId === sessionId) emit({ type: 'error', message: reason, requestId: admission.request_id || inputId });
        throw new Error(reason);
      }
      return admission.request_id || inputId;
    },

    async stop(sessionId: string): Promise<void> {
      // Pin the click before connecting. A stale refusal describes another turn, not a retry target.
      const known = Math.max(1, ensureGeneration(sessionId));
      await socket.connect();
      const result = await socket.request('prompt.stop', { session_id: sessionId, execution_generation: known }).then(asPromptControl);
      // message.complete retires its own draft; a late Stop must not clear a newer one.
      if (!result.ok && result.detail !== 'no_active_run') throw new Error(result.detail || 'The gateway could not stop the turn.');
    },

    async respond(requestId: string, decision: RequestDecision, value?: string, selectedIds?: string[]): Promise<void> {
      await socket.connect();
      const prompt = openRequests.get(requestId) ?? null;
      const sessionId = prompt?.session_id || activeSessionId;
      if (!sessionId) throw new Error('No session is open; open a session before answering a request.');
      const generation = Math.max(1, prompt?.execution_generation ?? ensureGeneration(sessionId));
      const trimmedNote = typeof value === 'string' ? value.trim() : '';
      const cleanIds = Array.isArray(selectedIds) ? selectedIds.map((id) => String(id).trim()).filter(Boolean) : [];
      const payload: Record<string, unknown> =
        decision === 'answer'
          ? { selected_ids: cleanIds, freeform_text: value ?? '' }
          : trimmedNote
            ? { decision, note: trimmedNote }
            : { decision };
      const result = await socket
        .request('request.respond', { prompt_id: requestId, session_id: sessionId, execution_generation: generation, payload })
        .then(asRequestRespondResult);
      openRequests.delete(requestId);
      if (!result.ok) throw new Error(`The gateway could not apply the decision (${result.status}).`);
    },

    listSessions: (opts) => rest.listSessions(opts),

    async createSession(title?: string): Promise<SessionSummary> {
      const session = await rest.createSession(title);
      activeSessionId = session.sessionId;
      drafts.clear();
      openRequests.clear();
      return session;
    },

    async renameSession(sessionId: string, title: string): Promise<void> {
      await rest.renameSession(sessionId, title);
    },

    archiveHomeSession: (sessionId: string) => rest.archiveHomeSession(sessionId),

    async deleteSession(sessionId: string): Promise<void> {
      await rest.deleteSession(sessionId);
      if (sessionId === activeSessionId) {
        activeSessionId = null;
        drafts.clear();
        openRequests.clear();
      }
    },

    listModels: (refresh?:boolean) => rest.listModels(refresh),
    getRouting: (sessionId?: string | null) => rest.getRouting(sessionId),
    setRouting: (patch: Record<string, unknown>) => rest.setRouting(patch),
    health: () => rest.health(),
    getModelProviders: () => rest.getModelProviders(),
    getModelRests: () => rest.getModelRests(),
    getModelTelemetry: (windowDays?: number) => rest.getModelTelemetry(windowDays),
    getBusinessTeam: () => rest.getBusinessTeam(),
    getSystemEfficiency: () => rest.getSystemEfficiency(),
    settings: rest.settings,
    navigation: rest.navigation,
    destinations: rest.destinations,
    sidebarTabs: rest.sidebarTabs,
    pinChat: (id,pinned)=>rest.pinChat(id,pinned),
    branchSession: (id, opts) => rest.branchSession(id, opts),
    exportSession: (id, format, only) => rest.exportSession(id, format, only),
    searchChats: (query, opts) => rest.searchChats(query, opts),
    sessionLineage: (id) => rest.sessionLineage(id),
    getSessionDiff: (id, checkpointId) => rest.getSessionDiff(id, checkpointId),
    rewindSession: (id, opts) => rest.rewindSession(id, opts),
    compressSession: (id) => rest.compressSession(id),
    getSessionContext: (id) => rest.getSessionContext(id),
    updateSessionContext: (id, patch) => rest.updateSessionContext(id, patch),
    footer: rest.footer,
    workspace: rest.workspace,
    composer: rest.composer,
    systemMonitor: () => rest.systemMonitor(),
    getEstop: () => rest.getEstop(),
    setEstop: (active: boolean, reason?: string) => rest.setEstop(active, reason),
    listRoutines: () => rest.listRoutines(),
    listRoutineEventSources: () => rest.listRoutineEventSources(),
    enableRoutine: (id, enabled) => rest.enableRoutine(id, enabled),
    pauseRoutine: (id, options) => rest.pauseRoutine(id, options),
    resumeRoutine: (id, options) => rest.resumeRoutine(id, options),
    updateRoutineControls: (id, patch) => rest.updateRoutineControls(id, patch),
    createRoutine: (name, instruction, cron, delivery) => rest.createRoutine(name, instruction, cron, delivery),
    rotateRoutineWebhookToken: (id) => rest.rotateRoutineWebhookToken(id),
    activateEventRoutines: (input) => rest.activateEventRoutines(input),
    getRoutineRuns: (jobId, limit) => rest.getRoutineRuns(jobId, limit),
    listRoutineIncidents: (state, limit) => rest.listRoutineIncidents(state, limit),
    closeRoutineIncident: (incidentId, note) => rest.closeRoutineIncident(incidentId, note),
    getRoutineCatchUp: () => rest.getRoutineCatchUp(),
    planRoutineCatchUp: () => rest.planRoutineCatchUp(),
    listChannelDrafts: (status, limit) => rest.listChannelDrafts(status, limit),
    updateChannelDraft: (messageId, patch) => rest.updateChannelDraft(messageId, patch),
    approveChannelDraft: (messageId, retry) => rest.approveChannelDraft(messageId, retry),
    discardChannelDraft: (messageId, reason) => rest.discardChannelDraft(messageId, reason),
    getChannelPairing: (channel) => rest.getChannelPairing(channel),
    setChannelPairingPolicy: (channel, policy) => rest.setChannelPairingPolicy(channel, policy),
    requestChannelPairing: (input) => rest.requestChannelPairing(input),
    approveChannelPairing: (code, label) => rest.approveChannelPairing(code, label),
    denyChannelPairing: (code) => rest.denyChannelPairing(code),
    addApprovedChannelSender: (input) => rest.addApprovedChannelSender(input),
    revokeApprovedChannelSender: (channel, senderId) => rest.revokeApprovedChannelSender(channel, senderId),
    listMcpServers: () => rest.listMcpServers(),
    searchMcpCatalog: (query, category) => rest.searchMcpCatalog(query, category),
    installMcpCatalogPreset: (input) => rest.installMcpCatalogPreset(input),
    patchMcpServer: (name, patch) => rest.patchMcpServer(name, patch),
    deleteMcpServer: (name) => rest.deleteMcpServer(name),
    reloadMcpServers: () => rest.reloadMcpServers(),
    startMcpOAuth: (input) => rest.startMcpOAuth(input),
    getMcpOAuthStatus: (flowId) => rest.getMcpOAuthStatus(flowId),
    completeMcpOAuth: (input) => rest.completeMcpOAuth(input),
    refreshMcpOAuth: (name) => rest.refreshMcpOAuth(name),
    clearMcpOAuth: (name) => rest.clearMcpOAuth(name),
    listMcpServerTools: (name) => rest.listMcpServerTools(name),
    patchMcpServerPolicy: (name, patch) => rest.patchMcpServerPolicy(name, patch),
    listPermissionRules: () => rest.listPermissionRules(),
    createPermissionRule: (input) => rest.createPermissionRule(input),
    updatePermissionRule: (ruleId, patch) => rest.updatePermissionRule(ruleId, patch),
    deletePermissionRule: (ruleId) => rest.deletePermissionRule(ruleId),
    listPermissionRuleSuggestions: (minCount) => rest.listPermissionRuleSuggestions(minCount),
    workProfiles: change => rest.workProfiles(change),
    listSubagents: () => rest.listSubagents(),
    getSubagent: (agentId) => rest.getSubagent(agentId),
    messageSubagent: (agentId, message, kind) => rest.messageSubagent(agentId, message, kind),
    stopSubagent: (agentId, reason) => rest.stopSubagent(agentId, reason),
    resumeSubagent: (agentId, prompt) => rest.resumeSubagent(agentId, prompt),
    listTaskBoard: (filter) => rest.listTaskBoard(filter),
    getTaskByKey: (taskKey) => rest.getTaskByKey(taskKey),
    createTaskBoardItem: (input) => rest.createTaskBoardItem(input),
    moveTaskBoardItem: (itemId, action, opts) => rest.moveTaskBoardItem(itemId, action, opts),
    linkTaskBoardMessage: (itemId, link) => rest.linkTaskBoardMessage(itemId, link),
    listTaskBoardComments: (itemId, limit) => rest.listTaskBoardComments(itemId, limit),
    addTaskBoardComment: (itemId, input) => rest.addTaskBoardComment(itemId, input),
    listTaskBoardAttachments: (itemId, limit) => rest.listTaskBoardAttachments(itemId, limit),
    addTaskBoardAttachment: (itemId, input) => rest.addTaskBoardAttachment(itemId, input),
    deleteTaskBoardAttachment: (itemId, attachmentId) => rest.deleteTaskBoardAttachment(itemId, attachmentId),
    listTaskBoardEvents: (opts) => rest.listTaskBoardEvents(opts),
    listTaskBoardNotifications: (opts) => rest.listTaskBoardNotifications(opts),
    ackTaskBoardNotification: (notificationId) => rest.ackTaskBoardNotification(notificationId),
    ackAllTaskBoardNotifications: (recipient) => rest.ackAllTaskBoardNotifications(recipient),
    listTaskBoardReviews: (opts) => rest.listTaskBoardReviews(opts),
    requestTaskBoardReview: (itemId, input) => rest.requestTaskBoardReview(itemId, input),
    approveTaskBoardReview: (itemId, input) => rest.approveTaskBoardReview(itemId, input),
    requestTaskBoardChanges: (itemId, input) => rest.requestTaskBoardChanges(itemId, input),
    listPages: (botId, limit) => rest.listPages(botId, limit),
    listLearningKnowledge: () => rest.listLearningKnowledge(),
    getPage: (slug) => rest.getPage(slug),
    savePage: (input) => rest.savePage(input),
    deletePage: (slug) => rest.deletePage(slug),
    getPageRevisions: (slug) => rest.getPageRevisions(slug),
    pageRenderUrl: (slug) => rest.pageRenderUrl(slug),
    getMonitoringInsights: (opts) => rest.getMonitoringInsights(opts),
    getSystemModules: () => rest.getSystemModules(),
    setSystemModule: (moduleId, enabled) => rest.setSystemModule(moduleId, enabled),
    applyModulePreset: (presetId) => rest.applyModulePreset(presetId),
    listPlugins: () => rest.listPlugins(),
    listPluginCatalog: (opts) => rest.listPluginCatalog(opts),
    installPlugin: (pluginId) => rest.installPlugin(pluginId),
    uninstallPlugin: (pluginId) => rest.uninstallPlugin(pluginId),
    setPluginEnabled: (pluginId, enabled) => rest.setPluginEnabled(pluginId, enabled),
    reloadPlugin: (pluginId) => rest.reloadPlugin(pluginId),
    updatePluginSettings: (pluginId, values) => rest.updatePluginSettings(pluginId, values),
    testPluginHook: (hookName, payload) => rest.testPluginHook(hookName, payload),
    getExecutionMode: () => rest.getExecutionMode(),
    updateExecutionMode: (input) => rest.updateExecutionMode(input),
    getApprovalHistory: (opts) => rest.getApprovalHistory(opts),
    testAutoReview: (input) => rest.testAutoReview(input),
    listRemoteHosts: () => rest.listRemoteHosts(),
    pendingApprovals: () => rest.pendingApprovals(),
    listOpenAIResponses: (opts) => rest.listOpenAIResponses(opts),
    getOpenAIResponse: (responseId) => rest.getOpenAIResponse(responseId),
    createOpenAIResponse: (input) => rest.createOpenAIResponse(input),
    deleteOpenAIResponse: (responseId) => rest.deleteOpenAIResponse(responseId),
    listRuns: (opts) => rest.listRuns(opts),
    getRun: (runId) => rest.getRun(runId),
    submitRun: (input) => rest.submitRun(input),
    cancelRun: (runId) => rest.cancelRun(runId),
    getWebPushStatus: () => rest.getWebPushStatus(),
    getWebPushVapidKey: () => rest.getWebPushVapidKey(),
    rotateWebPushVapidKeys: (subject) => rest.rotateWebPushVapidKeys(subject),
    listWebPushSubscriptions: () => rest.listWebPushSubscriptions(),
    upsertWebPushSubscription: (input) => rest.upsertWebPushSubscription(input),
    updateWebPushSubscription: (subscriptionId, patch) => rest.updateWebPushSubscription(subscriptionId, patch),
    deleteWebPushSubscription: (subscriptionId) => rest.deleteWebPushSubscription(subscriptionId),
    sendWebPushNotification: (input) => rest.sendWebPushNotification(input),
    listWebPushDeliveries: (opts) => rest.listWebPushDeliveries(opts),
    createInboundWake: (input) => rest.createInboundWake(input),
    listInboundWakes: (opts) => rest.listInboundWakes(opts),
    getInboundWake: (wakeId) => rest.getInboundWake(wakeId),
    deleteInboundWake: (wakeId) => rest.deleteInboundWake(wakeId),
    listPeers: () => rest.listPeers(),
    getPeer: (peerId) => rest.getPeer(peerId),
    createPeer: (input) => rest.createPeer(input),
    updatePeer: (peerId, patch) => rest.updatePeer(peerId, patch),
    deletePeer: (peerId) => rest.deletePeer(peerId),
    rotatePeerToken: (peerId) => rest.rotatePeerToken(peerId),
    pingPeer: (peerId) => rest.pingPeer(peerId),
    sendPeerMessage: (peerId, input) => rest.sendPeerMessage(peerId, input),
    listPeerExchanges: (opts) => rest.listPeerExchanges(opts),
    specialistWorkspace: (id, patch) => rest.specialistWorkspace(id, patch),
    listBots: (opts) => rest.listBots(opts),
    upsertBot: (input) => rest.upsertBot(input),
    deleteBot: (botId) => rest.deleteBot(botId),
    getBotMessages: (botId, opts) => rest.getBotMessages(botId, opts),
    sendBotDm: (botId, input) => rest.sendBotDm(botId, input),
    listAgentHistory: (botId) => rest.listAgentHistory(botId),
    listBotExchanges: (botId, peerId, opts) => rest.listBotExchanges(botId, peerId, opts),
    sendBotMessage: (input) => rest.sendBotMessage(input),
    listVaultEntries: (opts) => rest.listVaultEntries(opts),
    getVaultEntry: (entryId) => rest.getVaultEntry(entryId),
    createVaultEntry: (input) => rest.createVaultEntry(input),
    updateVaultEntry: (entryId, patch) => rest.updateVaultEntry(entryId, patch),
    deleteVaultEntry: (entryId) => rest.deleteVaultEntry(entryId),
    listVaultRequests: (opts) => rest.listVaultRequests(opts),
    getVaultRequest: (requestId) => rest.getVaultRequest(requestId),
    createVaultRequest: (input) => rest.createVaultRequest(input),
    fulfillVaultRequest: (requestId, input) => rest.fulfillVaultRequest(requestId, input),
    denyVaultRequest: (requestId, note) => rest.denyVaultRequest(requestId, note),
    listVaultAudit: (opts) => rest.listVaultAudit(opts),
    planObjective: (input) => rest.planObjective(input),
    listObjectives: (opts) => rest.listObjectives(opts),
    getObjectiveRollup: (objectiveId) => rest.getObjectiveRollup(objectiveId),
    advanceObjectiveGate: (objectiveId, opts) => rest.advanceObjectiveGate(objectiveId, opts),
    getBrowserStatus: () => rest.getBrowserStatus(),
    getSessionBrowserStatus: (sessionId) => rest.getSessionBrowserStatus(sessionId),
    grantSupervisedBrowser: (sessionId, input) => rest.grantSupervisedBrowser(sessionId, input),
    executeSupervisedBrowserAction: (sessionId, input) => rest.executeSupervisedBrowserAction(sessionId, input),
    revokeSupervisedBrowserGrant: (sessionId, pageId) => rest.revokeSupervisedBrowserGrant(sessionId, pageId),
    stopSupervisedBrowser: (sessionId) => rest.stopSupervisedBrowser(sessionId),
    getReliabilityStatus: () => rest.getReliabilityStatus(),
    requestRestartDrain: (input) => rest.requestRestartDrain(input),
    cancelRestartDrain: () => rest.cancelRestartDrain(),
    listDeliveryLedger: (query) => rest.listDeliveryLedger(query),
    recoverDeliveryLedger: (owner) => rest.recoverDeliveryLedger(owner),
    listWorktrees: (query) => rest.listWorktrees(query),
    acquireWorktree: (input) => rest.acquireWorktree(input),
    getGitStatus: (repo) => rest.getGitStatus(repo),
    listGitBranches: (repo) => rest.listGitBranches(repo),
    switchGitBranch: (repo, branch) => rest.switchGitBranch(repo, branch),
    getWorktree: (leaseId, query) => rest.getWorktree(leaseId, query),
    snapshotWorktree: (leaseId, message) => rest.snapshotWorktree(leaseId, message),
    restoreWorktree: (leaseId, ownerRun) => rest.restoreWorktree(leaseId, ownerRun),
    mergeBackWorktree: (leaseId, input) => rest.mergeBackWorktree(leaseId, input),
    releaseWorktree: (leaseId, input) => rest.releaseWorktree(leaseId, input),
    gcWorktrees: (input) => rest.gcWorktrees(input),
    listSubagentResumes: (query) => rest.listSubagentResumes(query),
    getSubagentResume: (assignmentId, query) => rest.getSubagentResume(assignmentId, query),
    setSubagentResumeSpec: (assignmentId, input) => rest.setSubagentResumeSpec(assignmentId, input),
    checkpointSubagent: (assignmentId, input) => rest.checkpointSubagent(assignmentId, input),
    stopSubagentResume: (assignmentId, input) => rest.stopSubagentResume(assignmentId, input),
    continueSubagent: (assignmentId, input) => rest.continueSubagent(assignmentId, input),
    validateSubagentOutput: (assignmentId, input) => rest.validateSubagentOutput(assignmentId, input),
    runSubagentAutoResume: (dispatch) => rest.runSubagentAutoResume(dispatch),
    listBackups: (query) => rest.listBackups(query),
    getBackup: (backupId) => rest.getBackup(backupId),
    createBackup: (input) => rest.createBackup(input),
    verifyBackup: (backupId, full) => rest.verifyBackup(backupId, full),
    restoreBackup: (backupId, input) => rest.restoreBackup(backupId, input),
    pruneBackups: (input) => rest.pruneBackups(input),
    listAdapters: () => rest.listAdapters(),
    probeAdapter: (adapterType) => rest.probeAdapter(adapterType),
    importAgentProfile: (payload) => rest.importAgentProfile(payload),
    getLocalModelsStatus: () => rest.getLocalModelsStatus(),
    getLocalModelsHardware: () => rest.getLocalModelsHardware(),
    getLocalModelsCatalog: () => rest.getLocalModelsCatalog(),
    ejectLocalModel: (modelId) => rest.ejectLocalModel(modelId),
    mediaPolicy: () => rest.mediaPolicy(),
    setMediaPolicy: patch => rest.setMediaPolicy(patch),
    pairChatPhone: () => rest.pairChatPhone(),
    chatPhones: () => rest.chatPhones(),
    revokeChatPhone: id => rest.revokeChatPhone(id),
    planSummary: () => rest.planSummary(),
    planLogin: () => rest.planLogin(),
    planLogout: () => rest.planLogout(),
    grokLogin: () => rest.grokLogin(),
    grokLogout: () => rest.grokLogout(),
    planVerify: () => rest.planVerify(),
    planUsage: () => rest.planUsage(),
    guidedLessons: () => rest.guidedLessons(),
    saveOwnerName: name => rest.saveOwnerName(name),
    setupReadiness: () => rest.setupReadiness(),
    getProvidersStatus: () => rest.getProvidersStatus(),
    getMailStewardStatus: () => rest.getMailStewardStatus(),
    getMailStewardSettings: () => rest.getMailStewardSettings(),
    updateMailStewardSettings: (patch) => rest.updateMailStewardSettings(patch),
    disableMailSteward: () => rest.disableMailSteward(),
    runMailSteward: () => rest.runMailSteward(),
    listMailStewardLedger: (limit) => rest.listMailStewardLedger(limit),
    discoverMailStewardAccounts: () => rest.discoverMailStewardAccounts(),
    getOnboardingStatus: () => rest.getOnboardingStatus(),
    completeOnboarding: (input) => rest.completeOnboarding(input),
    getIdentity: () => rest.getIdentity(),
    updateIdentity: (patch) => rest.updateIdentity(patch),
    resetIdentityPersona: () => rest.resetIdentityPersona(),
    listMemoryRecords: (query) => rest.listMemoryRecords(query),
    getMemoryRecord: (recordId) => rest.getMemoryRecord(recordId),
    explainMemoryRecord: (recordId) => rest.explainMemoryRecord(recordId),
    updateMemoryRecord: (recordId, input) => rest.updateMemoryRecord(recordId, input),
    forgetMemoryRecord: (recordId, opts) => rest.forgetMemoryRecord(recordId, opts),
    recordMemoryCitations: (input) => rest.recordMemoryCitations(input),
    getProjectMemoryScope: (projectId) => rest.getProjectMemoryScope(projectId),
    setProjectMemoryScope: (projectId, mode) => rest.setProjectMemoryScope(projectId, mode),
    listWorkPlans: () => rest.listWorkPlans(),
    moveWorkPlan: (planId, move) => rest.moveWorkPlan(planId, move),
    listSlashCommands: () => rest.listSlashCommands(),
    getSessionMode: (sessionId) => rest.getSessionMode(sessionId),
    setSessionMode: (sessionId, mode) => rest.setSessionMode(sessionId, mode),
    listSkillCommands: () => rest.listSkillCommands(),
    groups: rest.groups,
    worldview: createWorldviewClient(origin, options.authToken),

    onBackgroundEvent(handler: (sid: string, event: GatewayEvent) => void) {
      background.add(handler);
      return () => { background.delete(handler); };
    },
    onEvent(handler: (event: GatewayEvent) => void): () => void {
      handlers.add(handler);
      return () => {
        handlers.delete(handler);
      };
    },
  };
}