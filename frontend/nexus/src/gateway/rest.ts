// Plain HTTP layer of the gateway client: sessions, models, routing and health.
//
// Shapes read from the gateway source (`packages/jaeger-gateway/src/jaeger_gateway/`):
//  - `GET  /v1/sessions`               -> `{ok, sessions: [{session_id, title, status, created_at, updated_at, ...}]}`
//                                        (`routes_sessions.py:50-66`, row shape `session_repo.py:91-96`)
//  - `POST /v1/sessions {title}`       -> 201 `{ok, session}` (`routes_sessions.py:68-88`)
//  - `PATCH /v1/sessions/{id} {title}` -> `{ok, session}`; only `title` is accepted (`routes_sessions.py:90-104`)
//  - `DELETE /v1/sessions/{id}`        -> `{ok, deleted}` (`routes_sessions.py:106-115`)
//  - `GET  /v1/models`                 -> `{ok, active, models: [{id, label, provider, is_cloud, chat_capable, ...}]}`
//                                        (`routes_models.py:64-87`, `runtime_modules/model_catalog_service.py:209-222`)
//  - `GET  /v1/models/routing`         -> `{ok, active, routing: {primary, fallback, primary_pinned, ...}}`
//                                        (`routes_models.py:235-238`, `model_catalog_service.py:292-306`)
//  - `PUT  /v1/models/routing {patch}` -> same shape (`routes_models.py:240-257`)
//  - `GET  /health`                    -> `{ok, status, version, model, ...runtime_info}` (`routes_system_admin.py:58-81`)

import { supportsPreferences, validPreferences, validBackup, validUsageAnalyticsInput, validUsageInsights, validPluginActionInput, validPluginSettingsResult, validProvidersActionInput, validProvidersSettingsResult } from './settings.ts';
import type { MailStewardNativeProxy } from './mail-steward-auth.ts';
import {
  toMailStewardDiscoveryResult,
  toMailStewardLedgerResult,
  toMailStewardRunState,
  toMailStewardRunSummary,
  toMailStewardSettings,
  toMailStewardStatusSnapshot,
  type MailStewardDiscoveryResult,
  type MailStewardLedgerResult,
  type MailStewardMutationResult,
  type MailStewardRunResult,
  type MailStewardSettings,
  type MailStewardSettingsPatch,
  type MailStewardStatusSnapshot,
} from './mail-steward.ts';
import type { WorkPlanProposal, SlashSkillEntry, SlashCommandSpec, SessionModeInfo, SessionInteractiveMode, NavigationAgent, AgentIdentityPatch, AgentIdentityProfile, AgentIdentityResponse, RemoteHostRecord, MemoryRecordKind, MemoryRecordScope, ProjectMemoryScopeMode, MemoryRecord, MemoryRecordListQuery, MemoryRecordListResult, MemoryExplanation, MemoryRecordUpdateInput, MemoryForgetOptions, MemoryForgetResult, MemoryCitationInput, MemoryCitationResult, ProjectMemoryScope, OnboardingStatus, OnboardingCompleteInput, SystemBackupCreateInput, SystemBackupDbEntry, SystemBackupDetailResult, SystemBackupDiscoveredDb, SystemBackupListQuery, SystemBackupListResult, SystemBackupManifest, SystemBackupPruneInput, SystemBackupPruneReport, SystemBackupPruneResult, SystemBackupRestoreInput, SystemBackupRestoreReport, SystemBackupRestoreResult, SystemBackupVerifyReport, SystemBackupVerifyResult, BrowserActionInput, WorktreeCounts, WorktreeDetailQuery, WorktreeDetailResult, WorktreeGcInput, WorktreeGcResult, WorktreeLease, WorktreeListQuery, WorktreeListResult, WorktreeMergeInput, WorktreeMergeResponse, WorktreeMergeResult, WorktreeReleaseInput, WorktreeReleaseOutcome, WorktreeReleaseResponse, WorktreeRestoreResult, WorktreeSnapshotResult, SubagentAutoResumeDispatchError, SubagentAutoResumeResult, SubagentCheckpointInput, SubagentContinuationEntry, SubagentContinueInput, SubagentContinueResult, SubagentResumeAssignment, SubagentResumeCounts, SubagentResumeDetailQuery, SubagentResumeDetailResult, SubagentResumeEvent, SubagentResumeItem, SubagentResumeListQuery, SubagentResumeListResult, SubagentResumeSpec, SubagentResumeSpecInput, SubagentResumeSpecResult, SubagentResumeStopInput, SubagentResumeStopResult, SubagentValidateInput, SubagentValidateResult, DeliveryLedgerListResult, DeliveryLedgerQuery, DeliveryLedgerRecoverResult, DeliveryLedgerStats, DeliveryObligationRecord, GatewayReliabilityStatus, IdleRestartActiveMap, IdleRestartStatus, RestartCancelResult, RestartDrainInput, RestartDrainResult, RuntimeLockOwner, BrowserActionName, BrowserActionResult, BrowserGrantInput, BrowserGrantRecord, BrowserRevokeResult, BrowserSessionStatus, BrowserSnapshotHeading, BrowserStatusResult, BrowserStopResult, BrowserWorkerStatus, PermissionTier, GateDecisionKind, ObjectiveRollupStatus, ObjectiveStepRecord, ObjectiveGateDecision, ObjectiveDryRunReport, ObjectivePlanRecord, ObjectivePlanInput, ObjectivePlanResult, ObjectiveRollupCounts, ObjectiveRollupJob, ObjectiveRollup, ObjectiveAdvanceResult, VaultAuditEvent, VaultEntriesResult, VaultEntryCreateInput, VaultEntryKind, VaultEntryPatchInput, VaultEntryRecord, VaultRequestCreateInput, VaultRequestFulfillInput, VaultRequestFulfillResult, VaultRequestRecord, VaultRequestsResult, VaultRequestStatus, VaultSummary, PeerLinkRecord, PeerLinkSummary, PeerLinkListResult, PeerLinkCreateInput, PeerLinkCreateResult, PeerLinkPatchInput, PeerLinkPingResult, PeerExchangeRecord, PeerMessageInput, PeerMessageResult, BotDmMessage, BotDmSendInput, BotDmSendResult, BotDmThreadResult, BotExchangeRecord, BotExchangeSendInput, BotExchangeSendResult, BotPairExchangesResult, BotPendingQuestion, BotProfileRecord, BotUpsertInput, OpenAIResponseRecord, OpenAIResponseCreateInput, GatewayRunRecord, GatewayRunSubmitInput, GatewayRunCancelResult, WebPushVapidKey, WebPushSubscription, WebPushSubscriptionCreateInput, WebPushSubscriptionPatchInput, WebPushDelivery, WebPushSendInput, WebPushSendResult, InboundWakeRecord, InboundWakeCreateInput, InboundWakeCreateResult, WebPushStatusSnapshot, CatalogPluginEntry, InstalledPlugin, InstalledPluginsResult, SystemModuleEntry, SystemModulePreset, SystemModulesSnapshot, PluginHookTestResult, PluginSettingField, PluginSettingFieldType, MonitoringInsights, ApprovalHistoryResult, AutoReviewConfig, AutoReviewDecisionRecord, AutoReviewTestInput, AutoReviewTestResult, ExecutionModeOption, ExecutionModeState, ExecutionModeUpdateInput, ResolvedApprovalRecord, UnattendedApprovalPolicy, ChannelApprovedSender, ChannelDraft, ChannelPairingOverview, ChannelPairingPolicy, ChannelPairingPolicyUpdate, ChannelPairingRequest, ChannelPairingStatus, McpAuthState, McpCatalogInstallInput, McpCatalogPreset, McpOAuthClearResult, McpOAuthCompleteInput, McpOAuthCompleteResult, McpOAuthFlow, McpOAuthPublicToken, McpOAuthRefreshResult, McpOAuthStartInput, McpOAuthStartResult, McpOAuthStatusResult, McpServer, McpServerPatchInput, McpServersOverview, McpServerTool, McpServerToolsResult, McpToolPermission, McpToolPolicy, McpToolPolicyPatchInput, McpToolPolicyPatchResult, PermissionRule, PermissionRuleEffect, PermissionRuleSuggestion, SubagentMessageResult, SubagentProgressEvent, SubagentResumeResult, SubagentRun, SubagentStopResult, TaskBoardCreateInput, TaskBoardFilter, TaskBoardItem, TaskBoardAttachment, TaskBoardAttachmentCreateInput, TaskBoardComment, TaskBoardCommentCreateInput, TaskBoardCommentKind, TaskBoardEvent, TaskBoardMoveAction, TaskBoardNotification, TaskBoardNotificationsResult, TaskBoardReview, TaskBoardReviewChecklistItem, TaskBoardReviewDecisionInput, TaskBoardReviewDecisionResult, TaskBoardReviewRequestInput, TaskBoardReviewRequestResult, TaskBoardReviewsResult, TaskBoardReviewStatus, TaskLedgerStatus, TaskMessageLink, LivePage, LivePageFormat, LivePageInput, LivePageRevision, ChatSearchHit, DestinationsAPI, FooterAPI, LineageNode, ModelOptions, ModelInfo, Routine, RoutineControlsPatch, RoutineCreatedResult, RoutineDeliveryOptions, RoutineEventSource, RoutineEventActivationInput, RoutineEventActivationResult, RoutineEventMatch, RoutineCatchUpItem, RoutineCatchUpStatus, RoutineHealth, RoutineHealthState, RoutineIncident, RoutineRunEntry, RoutineRunsReport, RoutingInfo, SessionLineage, SessionCheckpoint, SessionCompressResult, SessionContextItem, SessionContextSnapshot, SessionDiffInfo, SessionRewindResult, SessionSummary, EstopStatus, SystemSnapshot, SessionExportFile, SessionExportFormat } from './types.ts';

export interface RestClientOptions {
  /** Origin of the gateway, e.g. `http://127.0.0.1:33418`. */
  baseUrl: string;
  fetchImpl?: typeof fetch;
  /** Optional owner bearer token for owner-local bearer-gated routes. */
  authToken?: string;
  /** Optional native WKWebView AF_UNIX proxy used exclusively for `/v1/addons/mail-steward/*`. */
  mailStewardNativeProxy?: MailStewardNativeProxy;
}

export class GatewayHttpError extends Error {
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = 'GatewayHttpError';
    this.status = status;
  }
}

export class DestinationUnsupportedError extends GatewayHttpError {
  constructor(status: number) {
    super('This gateway does not support the requested destination operation.', status);
    this.name = 'DestinationUnsupportedError';
  }
}

type Json = Record<string, unknown>;

function isRecord(value: unknown): value is Json {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function num(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function text(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : typeof value === 'number' && Number.isFinite(value) ? String(value) : fallback;
}

function secondsToMs(value: unknown): number {
  const n = typeof value === 'number' && Number.isFinite(value) ? value : typeof value === 'string' && Number.isFinite(Number(value)) ? Number(value) : 0;
  return Math.round(n * 1000);
}

function bool(value: unknown, fallback = false): boolean {
  return typeof value === 'boolean' ? value : fallback;
}

const SESSION_ARCHIVE_DAYS = new Set([0, 1, 3, 7, 30, 60, 90]);
const SESSION_IDLE_HIDE_HOURS = new Set([0, 12, 24, 48, 168]);

function validSessionPreferences(value: unknown, partial = false): boolean {
  if (!isRecord(value)) return false;
  const keys = Object.keys(value);
  if (keys.length === 0) return false;
  for (const key of keys) {
    const v = value[key];
    if (key === 'archive_days') {
      if (typeof v !== 'number' || !SESSION_ARCHIVE_DAYS.has(v)) return false;
    } else if (key === 'start_view') {
      if (v !== 'new' && v !== 'last') return false;
    } else if (key === 'idle_hide_hours') {
      if (typeof v !== 'number' || !SESSION_IDLE_HIDE_HOURS.has(v)) return false;
    } else {
      return false;
    }
  }
  if (!partial && (!Object.hasOwn(value, 'archive_days') || !Object.hasOwn(value, 'start_view'))) {
    return false;
  }
  return true;
}

/** `session_repo` row -> the contract's `SessionSummary`. */
export function toSessionSummary(row: unknown): SessionSummary | null {
  if (!isRecord(row)) return null;
  const sessionId = text(row.session_id);
  if (!sessionId) return null;
  const meta = isRecord(row.metadata) ? row.metadata : null;
  if (meta?.internal === true || meta?.hidden === true) return null;
  const summary: SessionSummary = {
    sessionId,
    title: text(row.title) || 'Untitled',
    updatedAt: secondsToMs(row.updated_at ?? row.created_at),
  };
  const status = text(row.status);
  if (status) summary.status = status;
  if (row.is_dispatch === true) summary.isDispatch = true;
  const pinned = typeof row.pinned === 'boolean' ? row.pinned : meta?.pinned === true;
  if (pinned) summary.pinned = true;
  if (row.archived === true || status === 'archived' || meta?.archived === true) {
    summary.archived = true;
  }
  if (
    sessionId.startsWith('group') ||
    sessionId.startsWith('sess_group_') ||
    meta?.kind === 'group' ||
    typeof meta?.group_id === 'string' ||
    typeof meta?.room_id === 'string' ||
    typeof meta?.hermes_room === 'string' ||
    meta?.source === 'bot_room' ||
    summary.title.toLowerCase().includes('· group only')
  ) {
    summary.isGroup = true;
    const gid = text(meta?.group_id) || text(meta?.room_id);
    if (gid) summary.groupId = gid;
    if (Array.isArray(meta?.agent_ids)) {
      const ids = meta.agent_ids.map((id) => text(id)).filter(Boolean);
      if (ids.length > 0) summary.agentIds = ids;
    }
  }
  const workspace = typeof row.workspace === 'string' && row.workspace.trim() ? row.workspace.trim() : undefined;
  if (workspace !== undefined) summary.workspace = workspace;
  if (Object.hasOwn(row, 'worktree')) {
    summary.worktree = typeof row.worktree === 'string' && row.worktree.trim() ? row.worktree.trim() : null;
  }
  const agentId = typeof row.agent_id === 'string' && row.agent_id.trim() ? row.agent_id.trim() : undefined;
  if (agentId !== undefined) summary.agentId = agentId;
  if (row.is_dispatcher === true) summary.isDispatcher = true;
  if (row.is_home === true) summary.isHome = true;
  const canonicalSessionId = text(row.canonical_session_id).trim();
  if (canonicalSessionId) summary.canonicalSessionId = canonicalSessionId;
  const legacySessionId = text(row.legacy_session_id).trim();
  if (legacySessionId) summary.legacySessionId = legacySessionId;
  return summary;
}

/** A /v1/chat/search row -> ChatSearchHit. The FTS path sends an excerpt; the substring fallback only content. */
export function toChatSearchHit(row: unknown): ChatSearchHit | null {
  if (!isRecord(row)) return null;
  const sessionId = text(row.session_id);
  const messageId = num(row.id);
  if (!sessionId || messageId === null) return null;
  return {
    messageId,
    sessionId,
    sessionTitle: text(row.session_title) || 'Untitled',
    role: text(row.role),
    excerpt: text(row.excerpt) || text(row.content).slice(0, 200),
    createdAt: secondsToMs(row.created_at),
  };
}

/** A lineage summary row -> LineageNode. */
export function toLineageNode(row: unknown): LineageNode | null {
  if (!isRecord(row)) return null;
  const sessionId = text(row.session_id);
  if (!sessionId) return null;
  const node: LineageNode = { sessionId, title: text(row.title) || (row.missing ? 'Deleted chat' : 'Untitled'), createdAt: secondsToMs(row.created_at) };
  const at = num(row.forked_at_message_id);
  if (at !== null) node.forkedAtMessageId = at;
  if (row.missing === true) node.missing = true;
  return node;
}

/** GET /v1/sessions/{id}/lineage -> SessionLineage. */
export function toSessionLineage(body: unknown): SessionLineage | null {
  if (!isRecord(body)) return null;
  const session = toLineageNode(body.session);
  if (!session) return null;
  const list = (value: unknown) => (Array.isArray(value) ? value.map(toLineageNode).filter((n): n is LineageNode => n !== null) : []);
  return { session, parent: toLineageNode(body.parent), ancestors: list(body.ancestors), children: list(body.children) };
}

const TRANSLATED = new Set(['primary', 'fallback', 'primary_pinned']);

/** `routing_cfg.to_dict()` (`jaeger_models/hybrid_routing.py`) -> the contract's `RoutingInfo`. */
export function toRoutingInfo(body: unknown): RoutingInfo {
  const b = isRecord(body) ? body : {};
  const routing = isRecord(b.routing) ? b.routing : {};
  const sessionModel = text(routing.session_model, text(b.session_model));
  const info: RoutingInfo = {
    primary: sessionModel || text(routing.primary, text(b.active)),
    fallback: text(routing.fallback),
    primaryPinned: bool(routing.primary_pinned, bool(b.primary_pinned)),
  };
  // The translated slots are not repeated under their wire names.
  for (const [key, value] of Object.entries(routing)) {
    if (!TRANSLATED.has(key)) info[key] = value;
  }
  return info;
}

/** One `models[]` entry of `GET /v1/models` -> the contract's `ModelInfo`. */
export function toModelInfo(entry: unknown): ModelInfo | null {
  if (!isRecord(entry)) return null;
  const id = text(entry.id) || text(entry.name);
  if (!id) return null;
  const model: ModelInfo = { id, label: text(entry.label, text(entry.name, id)) };
  const provider = text(entry.provider);
  if (provider) model.provider = provider;
  const route=entry.connection_info;
  if(isRecord(route)&&route.room_eligible===true&&entry.available===true&&entry.chat_capable===true) model.roomCompany=text(route.company);
  if(text(entry.provider_label)) model.providerLabel=text(entry.provider_label);
  const u=entry.provider_usage;
  if(isRecord(u)&&typeof u.remaining_percent==='number'&&u.remaining_percent>=0&&u.remaining_percent<=100){
    model.usage={remaining_percent:u.remaining_percent};
    if(text(u.resets_at)) model.usage.resets_at=text(u.resets_at);
    if(typeof u.five_hour_remaining_percent==='number'&&u.five_hour_remaining_percent>=0&&u.five_hour_remaining_percent<=100){
      model.usage.five_hour_remaining_percent=u.five_hour_remaining_percent;
    }
    if(typeof u.weekly_remaining_percent==='number'&&u.weekly_remaining_percent>=0&&u.weekly_remaining_percent<=100){
      model.usage.weekly_remaining_percent=u.weekly_remaining_percent;
    }
  }
  const c=entry.capabilities;
  const strings=(v:unknown)=>Array.isArray(v)?v.filter((s):s is string=>typeof s==='string'):undefined;
  if(isRecord(c))model.capabilities={fast:c.fast===true,reasoning_efforts:strings(c.reasoning_efforts),service_tiers:strings(c.service_tiers),context_tokens:typeof c.context_tokens==='number'?c.context_tokens:undefined};
  const o=entry.options;
  if(isRecord(o))model.options={effort:text(o.effort),fast:o.fast===true,service_tier:text(o.service_tier),extended_context:o.extended_context===true};
  const scores=entry.scores;
  if(isRecord(scores))model.scores={coding:typeof scores.coding==='number'?scores.coding:undefined,everyday:typeof scores.everyday==='number'?scores.everyday:undefined};
  if (typeof entry.is_cloud === 'boolean') model.isCloud = entry.is_cloud;
  if (entry.available === false) model.available = false;
  if (entry.chat_capable === false) model.chatCapable = false;
  return model;
}

export class RestClient {
  private readonly fetchImpl: typeof fetch;
  private readonly base: string;
  private readonly authToken: string;
  private readonly mailStewardNativeProxy?: MailStewardNativeProxy;

  constructor(opts: RestClientOptions) {
    this.base = opts.baseUrl.replace(/\/+$/, '');
    this.authToken = typeof opts.authToken === 'string' ? opts.authToken.trim() : '';
    this.mailStewardNativeProxy = opts.mailStewardNativeProxy;
    // Bind the native fetch: calling it as `this.fetchImpl(...)` would pass the client as `this`,
    // which browsers reject with "Illegal invocation" (Node does not, so unit tests cannot catch it).
    this.fetchImpl = opts.fetchImpl ?? ((input, init) => globalThis.fetch(input, init));
  }

  private async call<T extends Json>(method: string, path: string, body?: unknown): Promise<T> {
    const headers: Record<string, string> = body === undefined
      ? { Accept: 'application/json' }
      : { 'Content-Type': 'application/json', Accept: 'application/json' };
    if (this.authToken) headers.Authorization = `Bearer ${this.authToken}`;
    const response = await this.fetchImpl(this.base + path, {
      method,
      // Never replay profile creation on a redirected route (307/308).
      ...(path.startsWith('/v1/agent-profiles') ? {redirect: 'error' as const} : {}),
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    let parsed: unknown = null;
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
    const data = isRecord(parsed) ? parsed : {};
    // Deferred navigation routes must not treat an empty 2xx or HTML fallback as confirmation.
    if (path === '/v1/navigation/read' || path === '/v1/navigation/action') {
      if ([404, 405, 501].includes(response.status) || data.supported === false ||
          data.unsupported === true || data.error === 'unsupported' || data.code === 'unsupported') {
        throw new DestinationUnsupportedError(response.status);
      }
      if (!response.ok || data.ok !== true || data.error) {
        throw new GatewayHttpError('Destination request failed or was not confirmed.', response.status);
      }
    }
    if (!response.ok) {
      if (response.status === 401 && data.error === 'sign_in_required' && typeof window !== 'undefined' && (!this.base || this.base === location.origin)) {
        window.location.replace('/web/login');
      }
      throw new GatewayHttpError(text(data.error, `Gateway HTTP ${response.status}`) || `Gateway HTTP ${response.status}`, response.status);
    }
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error, 'Gateway refused the request'), response.status);
    }
    return data as T;
  }

  async listLearningKnowledge(): Promise<Array<{ id: string; kind: 'learning' | 'wiki'; title: string; summary: string; tags: string[]; updatedAt: number }>> {
    const [learnRes, wikiRes] = await Promise.allSettled([
      this.call<Json>('GET', '/v1/memory/learning'),
      this.call<Json>('GET', '/v1/memory/wiki'),
    ]);
    const out: Array<{ id: string; kind: 'learning' | 'wiki'; title: string; summary: string; tags: string[]; updatedAt: number }> = [];
    if (learnRes.status === 'fulfilled' && Array.isArray(learnRes.value.entries)) {
      for (const e of learnRes.value.entries) {
        if (!isRecord(e)) continue;
        const id = text(e.id) || text(e.entry_id);
        if (!id) continue;
        out.push({
          id: `learn:${id}`,
          kind: 'learning',
          title: text(e.title) || text(e.topic) || text(e.category) || 'Learned note',
          summary: text(e.content) || text(e.lesson) || text(e.summary),
          tags: Array.isArray(e.tags) ? e.tags.map(String) : text(e.category) ? [text(e.category)] : [],
          updatedAt: num(e.updated_at) ?? num(e.created_at) ?? 0,
        });
      }
    }
    if (wikiRes.status === 'fulfilled' && Array.isArray(wikiRes.value.pages)) {
      for (const p of wikiRes.value.pages) {
        if (!isRecord(p)) continue;
        const slug = text(p.slug) || text(p.title);
        if (!slug) continue;
        out.push({
          id: `wiki:${slug}`,
          kind: 'wiki',
          title: text(p.title) || slug,
          summary: (text(p.summary) || text(p.excerpt) || text(p.content)).slice(0, 280),
          tags: Array.isArray(p.tags) ? p.tags.map(String) : ['wiki'],
          updatedAt: num(p.updated_at) ?? num(p.mtime) ?? 0,
        });
      }
    }
    out.sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));
    return out;
  }

  async listSessions(opts?: { archived?: 'exclude' | 'only' | 'include'; limit?: number }): Promise<SessionSummary[]> {
    const limit = opts?.limit ?? 100;
    const suffix = opts?.archived && opts.archived !== 'exclude' ? `&archived=${encodeURIComponent(opts.archived)}` : '';
    const data = await this.call<Json>('GET', `/v1/sessions?limit=${limit}${suffix}`);
    const rows = Array.isArray(data.sessions) ? data.sessions : [];
    return rows.map(toSessionSummary).filter((s): s is SessionSummary => s !== null);
  }

  async createSession(title?: string): Promise<SessionSummary> {
    const data = await this.call<Json>('POST', '/v1/sessions', { title: title?.trim() || 'New Session' });
    const summary = toSessionSummary(data.session);
    if (!summary) throw new GatewayHttpError('Gateway created a session without an id', 500);
    return summary;
  }

  async renameSession(sessionId: string, title: string): Promise<void> {
    await this.call<Json>('PATCH', `/v1/sessions/${encodeURIComponent(sessionId)}`, { title });
  }

  async deleteSession(sessionId: string): Promise<void> {
    await this.call<Json>('DELETE', `/v1/sessions/${encodeURIComponent(sessionId)}`);
  }

  /** Archive a primary home chat and return the replacement session. Never creates a chat itself. */
  async archiveHomeSession(sessionId: string): Promise<SessionSummary> {
    const id = sessionId.trim();
    if (!id) throw new GatewayHttpError('Session id is required.', 400);
    const data = await this.call<Json>('POST', `/v1/sessions/${encodeURIComponent(id)}/archive-home`, {});
    if (data.ok !== true) throw new GatewayHttpError('Archive was not confirmed.', 502);
    const summary = toSessionSummary(data.session);
    if (!summary) throw new GatewayHttpError('Gateway archived the chat without a replacement session', 502);
    return summary;
  }

  async branchSession(sessionId: string, opts: { messageId?: number; idempotencyKey?: string } = {}): Promise<SessionSummary> {
    const body: Record<string, unknown> = {};
    if (opts.messageId !== undefined) body.message_id = opts.messageId;
    if (opts.idempotencyKey) body.idempotency_key = opts.idempotencyKey;
    const data = await this.call<Json>('POST', `/v1/sessions/${encodeURIComponent(sessionId)}/fork`, body);
    const summary = toSessionSummary(data.session);
    if (!summary) throw new GatewayHttpError('Gateway branched a chat without an id', 500);
    return summary;
  }

  async exportSession(sessionId: string, format: SessionExportFormat = 'md', only?: 'user-prompts'): Promise<SessionExportFile> {
    const query = new URLSearchParams({ format });
    if (only) query.set('only', only);
    const mime = format === 'jsonl' ? 'application/x-ndjson' : 'text/markdown';
    const headers: Record<string, string> = { Accept: mime };
    if (this.authToken) headers.Authorization = `Bearer ${this.authToken}`;
    const response = await this.fetchImpl(`${this.base}/v1/sessions/${encodeURIComponent(sessionId)}/export?${query}`, { method: 'GET', headers });
    if (!response.ok) {
      let detail = '';
      try { const data: unknown = await response.json(); detail = isRecord(data) ? text(data.error) : ''; } catch { detail = ''; }
      throw new GatewayHttpError(detail || `Gateway HTTP ${response.status}`, response.status);
    }
    const safe = sessionId.replace(/[^A-Za-z0-9._-]+/g, '_') || 'chat';
    return { filename: `${safe}${only ? '-prompts' : ''}.${format}`, mime, text: await response.text() };
  }

  async searchChats(query: string, opts: { sessionId?: string; limit?: number } = {}): Promise<ChatSearchHit[]> {
    const q = query.trim();
    if (!q) return [];
    const params = new URLSearchParams({ q: q.slice(0, 200), limit: String(Math.max(1, Math.min(50, opts.limit ?? 20))) });
    if (opts.sessionId) params.set('session_id', opts.sessionId);
    const data = await this.call<Json>('GET', '/v1/chat/search?' + params.toString());
    return Array.isArray(data.results) ? data.results.map(toChatSearchHit).filter((h): h is ChatSearchHit => h !== null) : [];
  }

  async sessionLineage(sessionId: string): Promise<SessionLineage> {
    const data = await this.call<Json>('GET', '/v1/sessions/' + encodeURIComponent(sessionId) + '/lineage');
    const lineage = toSessionLineage(data);
    if (!lineage) throw new GatewayHttpError('Gateway sent a lineage without a chat', 500);
    return lineage;
  }

  async getSessionDiff(sessionId: string, checkpointId?: string): Promise<SessionDiffInfo> {
    const query = checkpointId ? '?checkpoint_id=' + encodeURIComponent(checkpointId) : '';
    const data = await this.call<Json>('GET', '/v1/sessions/' + encodeURIComponent(sessionId) + '/diff' + query);
    const checkpoints: SessionCheckpoint[] = Array.isArray(data.checkpoints)
      ? data.checkpoints
          .filter((item): item is Json => isRecord(item) && typeof item.checkpoint_id === 'string' && item.checkpoint_id.trim().length > 0)
          .map((item) => ({
            checkpointId: text(item.checkpoint_id),
            workspace: text(item.workspace),
            label: text(item.label) || text(item.checkpoint_id),
            timestamp: typeof item.timestamp === 'number' && Number.isFinite(item.timestamp) ? item.timestamp : 0,
          }))
      : [];
    return {
      sessionId: text(data.session_id) || sessionId,
      workspace: text(data.workspace),
      changedFiles: Array.isArray(data.changed_files) ? data.changed_files.filter((x): x is string => typeof x === 'string') : [],
      unifiedDiff: text(data.unified_diff),
      shadowDiff: text(data.shadow_diff),
      checkpoints,
    };
  }

  async rewindSession(sessionId: string, opts: { checkpointId?: string; messageId?: number } = {}): Promise<SessionRewindResult> {
    const body: Record<string, unknown> = {};
    if (opts.checkpointId && opts.checkpointId.trim()) body.checkpoint_id = opts.checkpointId.trim();
    if (typeof opts.messageId === 'number' && Number.isInteger(opts.messageId) && opts.messageId >= 0) {
      body.message_id = opts.messageId;
    }
    const data = await this.call<Json>('POST', '/v1/sessions/' + encodeURIComponent(sessionId) + '/rewind', body);
    return {
      ok: data.ok === true,
      sessionId: text(data.session_id) || sessionId,
      workspace: text(data.workspace),
      restoredTo: typeof data.restored_to === 'string' && data.restored_to ? data.restored_to : null,
      undoCheckpointId: typeof data.undo_checkpoint_id === 'string' && data.undo_checkpoint_id ? data.undo_checkpoint_id : null,
      trimmedMessages: typeof data.trimmed_messages === 'number' && Number.isFinite(data.trimmed_messages) ? data.trimmed_messages : 0,
      ...(typeof data.error === 'string' && data.error ? { error: data.error } : {}),
    };
  }

  async compressSession(sessionId: string): Promise<SessionCompressResult> {
    const data = await this.call<Json>('POST', '/v1/sessions/' + encodeURIComponent(sessionId) + '/compress', {});
    return {
      ok: data.ok === true,
      sessionId: text(data.session_id) || sessionId,
      compacted: data.compacted === true,
      beforeMessages: typeof data.before_messages === 'number' && Number.isFinite(data.before_messages) ? data.before_messages : 0,
      beforeTokensEst: typeof data.before_tokens_est === 'number' && Number.isFinite(data.before_tokens_est) ? data.before_tokens_est : 0,
      afterTokensEst: typeof data.after_tokens_est === 'number' && Number.isFinite(data.after_tokens_est) ? data.after_tokens_est : 0,
      summary: text(data.summary),
      ...(typeof data.error === 'string' && data.error ? { error: data.error } : {}),
    };
  }

  private parseSessionContext(sessionId: string, data: Json): SessionContextSnapshot {
    const rawItems = Array.isArray(data.items) ? data.items : [];
    const items: SessionContextItem[] = rawItems
      .filter((it): it is Json => isRecord(it) && typeof it.id === 'string')
      .map((it) => ({
        id: String(it.id),
        kind: text(it.kind) || 'rule',
        label: text(it.label) || String(it.id),
        ...(text(it.path) ? { path: text(it.path) } : {}),
        estTokens: typeof it.est_tokens === 'number' && Number.isFinite(it.est_tokens) ? it.est_tokens : 0,
        enabled: it.enabled !== false,
        removable: it.removable !== false,
      }));
    const strList = (v: unknown) => (Array.isArray(v) ? v.filter((s): s is string => typeof s === 'string') : []);
    return {
      ok: data.ok === true,
      sessionId: text(data.session_id) || sessionId,
      items,
      disabledIds: strList(data.disabled_ids),
      attachedFiles: strList(data.attached_files),
      historyMessages: typeof data.history_messages === 'number' ? data.history_messages : 0,
      historyEstTokens: typeof data.history_est_tokens === 'number' ? data.history_est_tokens : 0,
      totalEstTokens: typeof data.total_est_tokens === 'number' ? data.total_est_tokens : 0,
      activeCount: typeof data.active_count === 'number' ? data.active_count : items.filter((i) => i.enabled).length,
      totalCount: typeof data.total_count === 'number' ? data.total_count : items.length,
    };
  }

  async getSessionContext(sessionId: string): Promise<SessionContextSnapshot> {
    const data = await this.call<Json>('GET', '/v1/sessions/' + encodeURIComponent(sessionId) + '/context');
    return this.parseSessionContext(sessionId, data);
  }

  async updateSessionContext(
    sessionId: string,
    patch: { disabledIds?: string[]; attachedFiles?: string[] },
  ): Promise<SessionContextSnapshot> {
    const body: Record<string, unknown> = {};
    if (patch.disabledIds !== undefined) body.disabled_ids = patch.disabledIds;
    if (patch.attachedFiles !== undefined) body.attached_files = patch.attachedFiles;
    const data = await this.call<Json>('PUT', '/v1/sessions/' + encodeURIComponent(sessionId) + '/context', body);
    return this.parseSessionContext(sessionId, data);
  }

  private parseRoutine(r: Json): Routine | null {
    const id = text(r.routine_id);
    if (!id || typeof r.enabled !== 'boolean') return null;
    const item: Routine = {id, name: text(r.name) || id, enabled: r.enabled};
    if (text(r.bot_id)) item.botId = text(r.bot_id);
    const triggerType = text(r.trigger_type);
    if (triggerType) item.triggerType = triggerType;
    const cronExpr = text(r.cron_expr);
    if (cronExpr) item.cronExpr = cronExpr;
    const eventSource = text(r.event_source);
    if (eventSource) item.eventSource = eventSource;
    const eventFilter = text(r.event_filter);
    if (eventFilter) item.eventFilter = eventFilter;
    if (text(r.webhook_token)) item.hasWebhookToken = true;
    const deliverTo = text(r.deliver_to);
    if (deliverTo) item.deliverTo = deliverTo;
    const deliveryChannel = text(r.delivery_channel);
    if (deliveryChannel) item.deliveryChannel = deliveryChannel;
    const deliveryRecipient = text(r.delivery_recipient);
    if (deliveryRecipient) item.deliveryRecipient = deliveryRecipient;
    if (typeof r.paused_until === 'number' && Number.isFinite(r.paused_until)) item.pausedUntil = r.paused_until;
    else if (r.paused_until === null) item.pausedUntil = null;
    if (typeof r.expires_at === 'number' && Number.isFinite(r.expires_at)) item.expiresAt = r.expires_at;
    else if (r.expires_at === null) item.expiresAt = null;
    if (typeof r.max_runs === 'number' && Number.isFinite(r.max_runs)) item.maxRuns = r.max_runs;
    else if (r.max_runs === null) item.maxRuns = null;
    if (typeof r.run_count === 'number' && Number.isFinite(r.run_count)) item.runCount = r.run_count;
    const activeHours = text(r.active_hours);
    if (activeHours) item.activeHours = activeHours;
    const activeDays = text(r.active_days);
    if (activeDays) item.activeDays = activeDays;
    if (typeof r.cooldown_s === 'number' && Number.isFinite(r.cooldown_s)) item.cooldownS = r.cooldown_s;
    else if (r.cooldown_s === null) item.cooldownS = null;
    const lifecycleStatus = text(r.lifecycle_status);
    if (lifecycleStatus) item.lifecycleStatus = lifecycleStatus;
    return item;
  }

  /** Live machine and gateway load from `GET /v1/system/monitor` (null values when the gateway does not report them). */
  async listRoutines(): Promise<Routine[]> {
    const data = await this.call<Json>('GET', '/v1/routines');
    if (!Array.isArray(data.routines)) throw new Error('Routines unavailable');
    return data.routines.filter(isRecord).flatMap(r => {
      const item = this.parseRoutine(r);
      return item ? [item] : [];
    });
  }

  async listRoutineEventSources(): Promise<RoutineEventSource[]> {
    const data = await this.call<Json>('GET', '/v1/routines/event-sources');
    if (!Array.isArray(data.sources)) return [];
    return data.sources.map(toRoutineEventSource).filter((s): s is RoutineEventSource => s !== null);
  }

  async enableRoutine(id: string, enabled: boolean) {
    const {routine} = await this.call<Json>('PATCH', `/v1/routines/${encodeURIComponent(id)}`, {enabled});
    if (!isRecord(routine) || routine.enabled !== enabled) throw new Error('Change not confirmed');
  }

  async pauseRoutine(id: string, options?: { durationS?: number; pausedUntil?: number }): Promise<Routine> {
    const body: Json = {};
    if (typeof options?.durationS === 'number' && Number.isFinite(options.durationS)) body.duration_s = options.durationS;
    if (typeof options?.pausedUntil === 'number' && Number.isFinite(options.pausedUntil)) body.paused_until = options.pausedUntil;
    const {routine} = await this.call<Json>('POST', `/v1/routines/${encodeURIComponent(id)}/pause`, body);
    const parsed = isRecord(routine) ? this.parseRoutine(routine) : null;
    if (!parsed) throw new Error('Pause not confirmed');
    return parsed;
  }

  async resumeRoutine(id: string, options?: { clearExpiry?: boolean }): Promise<Routine> {
    const body: Json = {};
    if (options?.clearExpiry === true) body.clear_expiry = true;
    const {routine} = await this.call<Json>('POST', `/v1/routines/${encodeURIComponent(id)}/resume`, body);
    const parsed = isRecord(routine) ? this.parseRoutine(routine) : null;
    if (!parsed) throw new Error('Resume not confirmed');
    return parsed;
  }

  async updateRoutineControls(id: string, patch: RoutineControlsPatch): Promise<Routine> {
    const body: Json = {};
    if (typeof patch.enabled === 'boolean') body.enabled = patch.enabled;
    if (patch.pausedUntil !== undefined) body.paused_until = patch.pausedUntil;
    if (patch.expiresAt !== undefined) body.expires_at = patch.expiresAt;
    if (patch.maxRuns !== undefined) body.max_runs = patch.maxRuns;
    if (patch.activeHours !== undefined) body.active_hours = patch.activeHours.trim();
    if (patch.activeDays !== undefined) body.active_days = patch.activeDays.trim();
    if (patch.cooldownS !== undefined) body.cooldown_s = patch.cooldownS;
    if (patch.eventSource !== undefined) body.event_source = patch.eventSource.trim();
    if (patch.eventFilter !== undefined) body.event_filter = patch.eventFilter.trim();
    if (Object.keys(body).length === 0) throw new Error('At least one routine control field is required');
    const {routine} = await this.call<Json>('PATCH', `/v1/routines/${encodeURIComponent(id)}`, body);
    const parsed = isRecord(routine) ? this.parseRoutine(routine) : null;
    if (!parsed) throw new Error('Routine update not confirmed');
    return parsed;
  }

  async createRoutine(
    name: string,
    instruction: string,
    cron: string,
    delivery?: RoutineDeliveryOptions,
  ): Promise<RoutineCreatedResult> {
    const triggerType = (delivery?.triggerType || 'cron').trim().toLowerCase();
    const deliverTo = (delivery?.deliverTo || 'bot_dm').trim().toLowerCase();
    const body: Json = {
      name, instruction, bot_id: delivery?.botId?.trim() || 'chief', trigger_type: triggerType,
      timezone: 'local', deliver_to: deliverTo, enabled: false,
    };
    if (triggerType === 'cron') {
      body.cron_expr = cron;
    } else if (triggerType === 'event') {
      const eventSource = (delivery?.eventSource || '').trim();
      if (!eventSource) {
        throw new Error('Event source is required for event-triggered routines');
      }
      body.event_source = eventSource;
      const eventFilter = (delivery?.eventFilter || '').trim();
      if (eventFilter) body.event_filter = eventFilter;
    }
    if (deliverTo === 'channel') {
      const ch = (delivery?.deliveryChannel || '').trim().toLowerCase();
      const rcpt = (delivery?.deliveryRecipient || '').trim();
      if (!ch || !rcpt) {
        throw new Error('Delivery channel and recipient are required when delivering to a channel');
      }
      body.delivery_channel = ch;
      body.delivery_recipient = rcpt;
    }
    if (delivery?.activeHours?.trim()) body.active_hours = delivery.activeHours.trim();
    if (delivery?.activeDays?.trim()) body.active_days = delivery.activeDays.trim();
    if (typeof delivery?.cooldownS === 'number' && Number.isFinite(delivery.cooldownS)) body.cooldown_s = delivery.cooldownS;
    if (typeof delivery?.pausedUntil === 'number' && Number.isFinite(delivery.pausedUntil)) body.paused_until = delivery.pausedUntil;
    if (typeof delivery?.expiresAt === 'number' && Number.isFinite(delivery.expiresAt)) body.expires_at = delivery.expiresAt;
    if (typeof delivery?.maxRuns === 'number' && Number.isFinite(delivery.maxRuns)) body.max_runs = delivery.maxRuns;
    const {routine} = await this.call<Json>('POST', '/v1/routines', body);
    if (!isRecord(routine)) throw new Error('Creation not confirmed');
    const parsed = this.parseRoutine(routine);
    if (!parsed) throw new Error('Creation not confirmed');
    const rawToken = text(routine.webhook_token);
    const webhookToken = rawToken && rawToken !== '***' ? rawToken : undefined;
    return webhookToken ? {routine: parsed, webhookToken} : {routine: parsed};
  }

  async rotateRoutineWebhookToken(id: string): Promise<RoutineCreatedResult> {
    const {routine} = await this.call<Json>('POST', `/v1/routines/${encodeURIComponent(id)}/webhook/rotate`, {});
    if (!isRecord(routine)) throw new Error('Webhook token rotation not confirmed');
    const parsed = this.parseRoutine(routine);
    const rawToken = text(routine.webhook_token);
    if (!parsed || !rawToken || rawToken === '***') {
      throw new Error('Webhook token rotation did not return a new token');
    }
    return {routine: parsed, webhookToken: rawToken};
  }

  async activateEventRoutines(input: RoutineEventActivationInput): Promise<RoutineEventActivationResult> {
    const eventSource = (input.eventSource || '').trim();
    if (!eventSource) throw new Error('Event source is required');
    const body: Json = {
      event_source: eventSource,
      dry_run: Boolean(input.dryRun),
    };
    const eventType = (input.eventType || '').trim();
    if (eventType) body.event_type = eventType;
    if (input.payload && isRecord(input.payload)) body.payload = input.payload;
    const data = await this.call<Json>('POST', '/v1/events/activate', body);
    const matched: RoutineEventMatch[] = Array.isArray(data.matched)
      ? data.matched.filter(isRecord).flatMap(m => {
          const routineId = text(m.routine_id);
          if (!routineId) return [];
          return [{
            routineId,
            botId: text(m.bot_id) || 'chief',
            name: text(m.name) || routineId,
            eventSource: text(m.event_source),
            eventFilter: text(m.event_filter),
          }];
        })
      : [];
    const errors = Array.isArray(data.errors)
      ? data.errors.filter(isRecord).flatMap(e => {
          const routineId = text(e.routine_id);
          const errMsg = text(e.error);
          if (!routineId && !errMsg) return [];
          return [{
            routineId,
            name: text(e.name) || routineId,
            error: errMsg || 'dispatch_failed',
          }];
        })
      : [];
    return {
      eventSource: text(data.event_source) || eventSource,
      eventType: text(data.event_type) || eventType,
      dryRun: Boolean(data.dry_run),
      matchedCount: typeof data.matched_count === 'number' ? data.matched_count : matched.length,
      triggeredCount: typeof data.triggered_count === 'number' ? data.triggered_count : 0,
      matched,
      errors,
    };
  }

  async getRoutineRuns(jobId: string, limit = 50): Promise<RoutineRunsReport> {
    const safeLimit = Math.max(1, Math.min(500, Math.trunc(limit) || 50));
    const data = await this.call<Json>(
      'GET',
      '/v1/sessions/' + MAIN_CHAT_SESSION_ID + '/jobs/' + encodeURIComponent(jobId) + '/runs?limit=' + safeLimit,
    );
    return {
      routineKey: text(data.routine_key) || jobId,
      health: toRoutineHealth(data.health),
      runs: Array.isArray(data.runs)
        ? data.runs.map(toRoutineRunEntry).filter((r): r is RoutineRunEntry => r !== null)
        : [],
      incidents: Array.isArray(data.incidents)
        ? data.incidents.map(toRoutineIncident).filter((i): i is RoutineIncident => i !== null)
        : [],
    };
  }

  async listRoutineIncidents(
    state: 'open' | 'resolved' | 'closed' | 'all' = 'open',
    limit = 50,
  ): Promise<RoutineIncident[]> {
    const safeLimit = Math.max(1, Math.min(500, Math.trunc(limit) || 50));
    const params = new URLSearchParams({ state, limit: String(safeLimit) });
    const data = await this.call<Json>(
      'GET',
      '/v1/sessions/' + MAIN_CHAT_SESSION_ID + '/routine-incidents?' + params.toString(),
    );
    return Array.isArray(data.incidents)
      ? data.incidents.map(toRoutineIncident).filter((i): i is RoutineIncident => i !== null)
      : [];
  }

  async closeRoutineIncident(incidentId: string, note = ''): Promise<RoutineIncident> {
    const data = await this.call<Json>(
      'POST',
      '/v1/sessions/' + MAIN_CHAT_SESSION_ID + '/routine-incidents/' + encodeURIComponent(incidentId) + '/close',
      note.trim() ? { note: note.trim() } : {},
    );
    const incident = toRoutineIncident(data.incident);
    if (!incident) throw new GatewayHttpError('Incident close was not confirmed', 502);
    return incident;
  }

  async getRoutineCatchUp(): Promise<RoutineCatchUpStatus> {
    const data = await this.call<Json>(
      'GET',
      '/v1/sessions/' + MAIN_CHAT_SESSION_ID + '/routine-catch-up',
    );
    return toRoutineCatchUpStatus(data);
  }

  async planRoutineCatchUp(): Promise<{ count: number }> {
    const data = await this.call<Json>(
      'POST',
      '/v1/sessions/' + MAIN_CHAT_SESSION_ID + '/routine-catch-up',
      {},
    );
    const count = typeof data.count === 'number' && Number.isFinite(data.count)
      ? Math.max(0, Math.trunc(data.count))
      : Array.isArray(data.planned) ? data.planned.length : 0;
    return { count };
  }

  async listPages(botId?: string, limit = 50): Promise<LivePage[]> {
    const q = new URLSearchParams();
    if (typeof botId === 'string' && botId.trim()) q.set('bot_id', botId.trim());
    const bounded = Math.max(1, Math.min(200, Math.trunc(Number.isFinite(limit) ? limit : 50)));
    q.set('limit', String(bounded));
    const data = await this.call<Json>('GET', '/v1/pages?' + q.toString());
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to list pages.', 400);
    }
    return Array.isArray(data.pages)
      ? data.pages.map(toLivePage).filter((p): p is LivePage => p !== null)
      : [];
  }

  async getPage(slug: string): Promise<LivePage> {
    const data = await this.call<Json>('GET', '/v1/pages/' + encodeURIComponent(slug));
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Page not found.', 404);
    }
    const page = toLivePage(data.page);
    if (!page) throw new GatewayHttpError('Invalid page response.', 502);
    return page;
  }

  async savePage(input: LivePageInput): Promise<LivePage> {
    const body: Json = {
      title: input.title,
      content: input.content,
    };
    if (typeof input.slug === 'string' && input.slug.trim()) body.slug = input.slug.trim();
    if (typeof input.botId === 'string' && input.botId.trim()) body.bot_id = input.botId.trim();
    if (input.format === 'html' || input.format === 'markdown') body.format = input.format;
    if (typeof input.summary === 'string') body.summary = input.summary;
    if (typeof input.pinned === 'boolean') body.pinned = input.pinned;
    const data = await this.call<Json>('POST', '/v1/pages', body);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to save page.', 400);
    }
    const page = toLivePage(data.page);
    if (!page) throw new GatewayHttpError('Invalid page response.', 502);
    return page;
  }

  async deletePage(slug: string): Promise<void> {
    const data = await this.call<Json>('DELETE', '/v1/pages/' + encodeURIComponent(slug));
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Page not found.', 404);
    }
  }

  async getPageRevisions(slug: string): Promise<LivePageRevision[]> {
    const data = await this.call<Json>('GET', '/v1/pages/' + encodeURIComponent(slug) + '/revisions');
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Page not found.', 404);
    }
    return Array.isArray(data.revisions)
      ? data.revisions.map(toLivePageRevision).filter((r): r is LivePageRevision => r !== null)
      : [];
  }

  pageRenderUrl(slug: string): string {
    return this.base + '/v1/pages/' + encodeURIComponent(slug) + '/render';
  }

  private _parseSystemModules(data: Json): SystemModulesSnapshot {
    if (data.ok !== true || !isRecord(data.modules)) {
      throw new GatewayHttpError('System modules snapshot was not confirmed', 502);
    }
    const modules: SystemModuleEntry[] = [];
    for (const [id, raw] of Object.entries(data.modules)) {
      if (!isRecord(raw)) continue;
      const entry: SystemModuleEntry = {
        id: text(raw.id) || id,
        kind: text(raw.kind) || 'capability',
        label: text(raw.label) || id,
        description: text(raw.description),
        enabled: bool(raw.enabled),
        requires_hardware: bool(raw.requires_hardware),
        tier: num(raw.tier) ?? 3,
      };
      if (typeof raw.available === 'boolean') entry.available = raw.available;
      if (typeof raw.running === 'boolean') entry.running = raw.running;
      const rsn = text(raw.reason);
      if (rsn) entry.reason = rsn;
      modules.push(entry);
    }
    const presets: SystemModulePreset[] = Array.isArray(data.presets)
      ? data.presets
          .filter(isRecord)
          .map(p => ({ id: text(p.id), label: text(p.label) || text(p.id), description: text(p.description) }))
          .filter(p => Boolean(p.id))
      : [];
    return {
      preset: text(data.preset) || 'custom',
      updated_at: num(data.updated_at) ?? 0,
      presets,
      modules,
    };
  }

  async getSystemModules(): Promise<SystemModulesSnapshot> {
    const data = await this.call<Json>('GET', '/v1/system/modules');
    return this._parseSystemModules(data);
  }

  async setSystemModule(moduleId: string, enabled: boolean): Promise<SystemModulesSnapshot> {
    const id = moduleId.trim();
    if (!/^[a-z0-9][a-z0-9_-]{0,63}$/i.test(id)) {
      throw new Error('Invalid module id');
    }
    const data = await this.call<Json>('POST', '/v1/system/modules/' + encodeURIComponent(id), {
      enabled: Boolean(enabled),
    });
    return this._parseSystemModules(data);
  }

  async applyModulePreset(presetId: string): Promise<SystemModulesSnapshot> {
    const id = presetId.trim();
    if (!/^[a-z0-9][a-z0-9_-]{0,63}$/i.test(id)) {
      throw new Error('Invalid module preset');
    }
    const data = await this.call<Json>('POST', '/v1/system/modules', { preset: id });
    return this._parseSystemModules(data);
  }

  async listPlugins(): Promise<InstalledPluginsResult> {
    const data = await this.call<Json>('GET', '/v1/plugins');
    if (data.ok !== true || !Array.isArray(data.plugins)) {
      throw new GatewayHttpError('Plugin list was not confirmed', 502);
    }
    return {
      plugins: data.plugins.map(toInstalledPlugin).filter((p): p is InstalledPlugin => p !== null),
      pluginsDir: text(data.plugins_dir),
    };
  }

  async listPluginCatalog(opts?: { query?: string; category?: string }): Promise<CatalogPluginEntry[]> {
    const params = new URLSearchParams();
    if (opts?.query && opts.query.trim()) params.set('q', opts.query.trim());
    if (opts?.category && opts.category.trim()) params.set('category', opts.category.trim());
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/plugins/catalog' + (qs ? '?' + qs : ''));
    if (data.ok !== true || !Array.isArray(data.catalog)) {
      throw new GatewayHttpError('Plugin catalog was not confirmed', 502);
    }
    return data.catalog.map(toCatalogPluginEntry).filter((p): p is CatalogPluginEntry => p !== null);
  }

  async installPlugin(pluginId: string): Promise<InstalledPlugin> {
    const id = requirePluginId(pluginId);
    const data = await this.call<Json>('POST', '/v1/plugins/install', { plugin_id: id });
    const plugin = toInstalledPlugin(data.plugin);
    if (data.ok !== true || !plugin) {
      throw new GatewayHttpError('Plugin install was not confirmed', 502);
    }
    return plugin;
  }

  async uninstallPlugin(pluginId: string): Promise<{ uninstalled: boolean; pluginId: string }> {
    const id = requirePluginId(pluginId);
    const data = await this.call<Json>('DELETE', '/v1/plugins/' + encodeURIComponent(id));
    if (data.ok !== true || data.uninstalled !== true) {
      throw new GatewayHttpError('Plugin uninstall was not confirmed', 502);
    }
    return { uninstalled: true, pluginId: text(data.plugin_id) || id };
  }

  async setPluginEnabled(pluginId: string, enabled: boolean): Promise<InstalledPlugin> {
    const id = requirePluginId(pluginId);
    const data = await this.call<Json>('PUT', '/v1/plugins/' + encodeURIComponent(id), { enabled: Boolean(enabled) });
    const plugin = toInstalledPlugin(data.plugin);
    if (data.ok !== true || !plugin) {
      throw new GatewayHttpError('Plugin state update was not confirmed', 502);
    }
    return plugin;
  }

  async reloadPlugin(pluginId: string): Promise<InstalledPlugin> {
    const id = requirePluginId(pluginId);
    const data = await this.call<Json>('POST', '/v1/plugins/' + encodeURIComponent(id) + '/reload');
    const plugin = toInstalledPlugin(data.plugin);
    if (data.ok !== true || !plugin) {
      throw new GatewayHttpError('Plugin reload was not confirmed', 502);
    }
    return plugin;
  }

  async updatePluginSettings(pluginId: string, values: Record<string, unknown>): Promise<InstalledPlugin> {
    const id = requirePluginId(pluginId);
    if (!validPluginActionInput('settings', { key: id, values })) {
      throw new Error('Invalid plugin settings values');
    }
    const data = await this.call<Json>('PUT', '/v1/plugins/' + encodeURIComponent(id) + '/settings', { values });
    const plugin = toInstalledPlugin(data.plugin);
    if (data.ok !== true || !plugin) {
      throw new GatewayHttpError('Plugin settings update was not confirmed', 502);
    }
    return plugin;
  }

  async testPluginHook(hookName: string, payload: Record<string, unknown> = {}): Promise<PluginHookTestResult> {
    const name = hookName.trim();
    if (!/^[a-z0-9][a-z0-9._-]{0,63}$/i.test(name)) {
      throw new Error('Invalid plugin hook name');
    }
    if (!isRecord(payload)) {
      throw new Error('Plugin hook payload must be an object');
    }
    const data = await this.call<Json>('POST', '/v1/plugins/hooks/' + encodeURIComponent(name) + '/test', { payload });
    if (data.ok !== true || !Array.isArray(data.results) || !Array.isArray(data.errors)) {
      throw new GatewayHttpError('Plugin hook test was not confirmed', 502);
    }
    return {
      hook: text(data.hook) || name,
      results: data.results
        .filter(isRecord)
        .map(r => ({ plugin_id: text(r.plugin_id), result: r.result })),
      errors: data.errors
        .filter(isRecord)
        .map(e => ({ plugin_id: text(e.plugin_id), error: text(e.error) })),
    };
  }

  async pendingApprovals(): Promise<number> {
    try {
      const data = await this.call<Json>('GET', '/v1/approvals');
      return Array.isArray(data.approvals) ? data.approvals.length : 0;
    } catch {
      return 0;
    }
  }

  private async settingsRequest(operation: string, body: Json): Promise<Json> {
    // Validate the actual JSON snapshot so custom serializers cannot add fields later.
    const payload: Json = JSON.parse(JSON.stringify(body));
    const tab = payload.tab;
    if (typeof tab !== 'string') throw new Error('Invalid settings tab');
    if (operation === 'action') {
      const input = payload.input;
      if (tab === 'backup' && (payload.action === 'import' || payload.action === 'export')) {
        if (payload.action === 'import' ? !validBackup(input) :
            !isRecord(input) || Object.keys(input).length !== 0) {
          throw new Error('Invalid backup data');
        }
      } else if (tab === 'usage' && payload.action === 'analytics') {
        if (!validUsageAnalyticsInput(input)) {
          throw new Error('Invalid usage analytics input');
        }
      } else if (tab === 'plugins' && typeof payload.action === 'string' &&
          (payload.action === 'manage' || payload.action === 'profile' || payload.action === 'settings')) {
        if (!validPluginActionInput(payload.action, input)) {
          throw new Error('Invalid plugins action input');
        }
      } else if (tab === 'providers' && typeof payload.action === 'string') {
        if (!validProvidersActionInput(payload.action, input)) {
          throw new Error('Invalid providers action input');
        }
      } else {
        throw new Error('Unsupported settings action');
      }
    } else if (operation === 'read' && (tab === 'usage' || tab === 'plugins' || tab === 'providers')) {
      // Owner usage insights, plugin, or provider settings snapshot read via POST /v1/settings/read.
    } else {
      if (!supportsPreferences(tab)) throw new Error('Unsupported settings tab');
      const validPatch = tab === 'sessions'
        ? validSessionPreferences(payload.patch, true)
        : validPreferences(tab, payload.patch, true);
      if (operation === 'save' && !validPatch) {
        throw new Error('Invalid settings patch');
      }
    }
    const data = await this.call<Json>('POST', `/v1/settings/${operation}`, payload);
    const actionName = operation === 'action' && typeof payload.action === 'string' ? payload.action : null;
    const validResult = tab === 'backup'
      ? validBackup(data.result)
      : tab === 'usage'
        ? validUsageInsights(data.result)
        : tab === 'plugins'
          ? validPluginSettingsResult(actionName, data.result)
          : tab === 'providers'
            ? validProvidersSettingsResult(actionName, data.result)
            : tab === 'sessions'
              ? validSessionPreferences(data.result)
              : validPreferences(tab, data.result);
    if (data.ok !== true || !isRecord(data.result) || !validResult) {
      throw new GatewayHttpError('Settings response was not confirmed', 502);
    }
    return data.result;
  }

  readonly settings = {
    read: (tab: string) => this.settingsRequest('read', {tab}),
    save: (tab: string, patch: Json) => this.settingsRequest('save', {tab, patch}),
    action: (tab: string, action: string, input: Json = {}) =>
      this.settingsRequest('action', {tab, action, input}),
  };

  readonly navigation={
    status:async()=>{
      const r=await this.call<Json>('GET','/v1/navigation/status');
      const count=r.inbox_unread;
      return {...(typeof count==='number'&&Number.isSafeInteger(count)&&count>=0?{inbox:count}:{}),
        ...(typeof r.routine_alert==='boolean'?{routineAlert:r.routine_alert}:{})};
    },
    agents:async():Promise<NavigationAgent[]>=>{
      const r=await this.call<Json>('GET','/v1/agents');
      if(!Array.isArray(r.agents))throw Error('Agent list unavailable');
      return r.agents.filter(isRecord).map(x=>{
        const item:NavigationAgent={id:text(x.agent_id)||text(x.id),name:text(x.name)};
        const callsign=text(x.callsign).trim();
        if(callsign)item.callsign=callsign;
        const role=text(x.role).trim();
        if(role)item.role=role;
        const kind=text(x.kind).trim().toLowerCase();
        if(kind==='agent'||kind==='runner')item.kind=kind;
        return item;
      }).filter(a=>a.name&&a.id);
    },
    agentIdentity:async(id:string,identity?:Record<string,string>)=>{
      const path=`/v1/agent-profiles/${encodeURIComponent(id)}/identity`;
      const r=await this.call<Json>(identity?'POST':'GET',path,identity?{identity}:undefined);
      if(r.ok!==true||r.agent_id!==id||!isRecord(r.identity)||typeof r.identity.backstory!=='string'||
         !Object.values(r.identity).every(v=>typeof v==='string')) throw Error('Identity not confirmed');
      return r.identity as Record<string,string>;
    },
    createAgent:async(name:string,identity?:Record<string,string>)=>{
      const result=await this.call<Json>('POST','/v1/agent-profiles',identity?{name,identity}:{name});
      const {agent}=result;
      if(result.ok!==true||result.error||result.supported===false||result.unsupported===true||
         result.code==='unsupported'||'role' in result||!isRecord(agent)||agent.name!==name||
         typeof agent.agent_id!=='string'||!agent.agent_id.trim())throw Error('Agent profile not confirmed');
      return {id:agent.agent_id,name};
    },
    createGroup:async(title:string,agentIds:string[],locks?:Record<string,string>,mode?:string)=>{
      const r=await this.call<Json>('POST','/v1/sessions/groups',{title,agent_ids:agentIds,...(locks?{room_models:locks}:{}),...(mode?{conversation_mode:mode}:{})});
      const session=toSessionSummary(r.session);if(!session)throw Error('Group not confirmed');return session;
    },
    listGroups:async()=>{
      const r=await this.call<Json>('GET','/v1/sessions/groups');
      const rows=Array.isArray(r.groups)?r.groups:[];
      return rows.filter(isRecord).map(g=>({
        sessionId:text(g.session_id)||text(g.group_id)||text(g.id),
        groupId:text(g.group_id)||text(g.id)||undefined,
        title:text(g.title)||'Group Chat',
        updatedAt:secondsToMs(g.updated_at),
        memberCount:Array.isArray(g.members)?g.members.length:0,
        conversationMode:text(g.conversation_mode)||undefined,
        roomPaused:g.room_paused===true,
      })).filter(g=>Boolean(g.sessionId));
    },
    chat:async(agentId:string,title?:string)=>{
      const r=await this.call<Json>('POST','/v1/sessions/with-agent',{agent_id:agentId,...(title?.trim()?{title:title.trim()}:{})});
      const session=toSessionSummary(r.session);
      const confirmed = isRecord(r.session) && typeof r.session.agent_id === 'string' && Boolean(r.session.agent_id.trim()) &&
        (r.session.agent_id === agentId || r.session.requested_agent_id === agentId);
      if(!session||!confirmed)throw Error('Agent not confirmed');return session;
    },
    openPersistent:async(agentId:string)=>{
      const r=await this.call<Json>('POST','/v1/sessions/with-agent',{agent_id:agentId,persistent:true,canonical:true});
      // Canonical DMs are internal to keep them out of general session lists.
      const row=r.session;
      const meta=isRecord(row) && isRecord(row.metadata) ? row.metadata : null;
      const direct=isRecord(row) && row.is_home===true && row.agent_id===agentId &&
        row.session_id===row.canonical_session_id && meta?.kind==='bot_dm' &&
        meta.bot_id===agentId && meta.internal===true;
      const session=toSessionSummary(direct ? {...row,metadata:{...meta,internal:false}} : row);
      if(!session)throw Error('Persistent session not confirmed');
      return session;
    },
  };
  readonly groups = {
    getSettings: async (groupId: string) => {
      const r = await this.call<Json>('GET', `/v1/groups/${encodeURIComponent(groupId)}/settings`);
      return {
        group: isRecord(r.group) ? r.group : {},
        settings: (isRecord(r.settings) ? r.settings : {}) as unknown as import('./types.ts').GroupRoomSettings,
      };
    },
    updateSettings: async (groupId: string, patch: Record<string, unknown>) => {
      const r = await this.call<Json>('PATCH', `/v1/groups/${encodeURIComponent(groupId)}/settings`, patch);
      return {
        group: isRecord(r.group) ? r.group : {},
        settings: (isRecord(r.settings) ? r.settings : {}) as unknown as import('./types.ts').GroupRoomSettings,
      };
    },
    listPresets: async () => {
      const r = await this.call<Json>('GET', '/v1/groups/presets');
      return {
        modes: Array.isArray(r.modes) ? r.modes.map((m) => text(m)).filter(Boolean) : [],
        speaker_selections: Array.isArray(r.speaker_selections) ? r.speaker_selections.map((s) => text(s)).filter(Boolean) : [],
        global_defaults: (isRecord(r.global_defaults) ? r.global_defaults : {}) as unknown as import('./types.ts').GroupRoomSettings,
        presets: (Array.isArray(r.presets) ? r.presets.filter(isRecord) : []) as unknown as import('./types.ts').GroupPresetEntry[],
      };
    },
    savePreset: (input: { name?: string; description?: string; settings: Record<string, unknown>; set_global_defaults?: boolean }) =>
      this.call<Json>('POST', '/v1/groups/presets', input),
    addMember: (groupId: string, member: { member_id: string; display_name: string }) =>
      this.call<Json>('POST', `/v1/groups/${encodeURIComponent(groupId)}/members`, { ...member, kind: 'agent', role: 'member' }),
    removeMember: (groupId: string, memberId: string) =>
      this.call<Json>('DELETE', `/v1/groups/${encodeURIComponent(groupId)}/members/${encodeURIComponent(memberId)}`),
    stop: (groupId: string, keepActive = true) =>
      this.call<Json>('POST', `/v1/groups/${encodeURIComponent(groupId)}/stop`, { keep_active: keepActive }),
    pause: async (groupId: string) => {
      const r = await this.call<Json>('POST', `/v1/groups/${encodeURIComponent(groupId)}/pause`, {});
      return { settings: (isRecord(r.settings) ? r.settings : {}) as unknown as import('./types.ts').GroupRoomSettings };
    },
    resume: async (groupId: string) => {
      const r = await this.call<Json>('POST', `/v1/groups/${encodeURIComponent(groupId)}/resume`, {});
      return { settings: (isRecord(r.settings) ? r.settings : {}) as unknown as import('./types.ts').GroupRoomSettings };
    },
    toggleReaction: async (groupId: string, input: { message_id?: string; session_message_id?: string; emoji: string; actor_id?: string; actor_name?: string }) => {
      const r = await this.call<Json>('POST', `/v1/groups/${encodeURIComponent(groupId)}/reactions`, input);
      return { reactions: (Array.isArray(r.reactions) ? r.reactions : []) as unknown as import('./types.ts').MessageReactionEntry[] };
    },
  };
  readonly destinations: DestinationsAPI = {
    read: (id, params = {}) => this.call<Json>('POST', '/v1/navigation/read', { id, params }),
    action: (id, action, input = {}) => this.call<Json>('POST', '/v1/navigation/action', { id, action, input }),
  };

  readonly sidebarTabs={
    list:async()=>{
      const {ids}=await this.call<Json>('GET','/v1/market/sidebar');
      if(!Array.isArray(ids)||!ids.every(id=>typeof id==='string'))throw Error('Sidebar sync unavailable');
      return ids as string[];
    },
    set:async(id:string,added:boolean)=>{
      const result=await this.call<Json>('PUT','/v1/market/sidebar',{id,added});
      if(result.id!==id||result.added!==added)throw Error('Sidebar change not confirmed');
    },
  };
  async pinChat(id:string,pinned:boolean){
    const result=await this.call<Json>('PUT',`/v1/sessions/${encodeURIComponent(id)}/pin`,{pinned});
    if(result.pinned!==pinned)throw Error('Pin not confirmed');
  }
  readonly footer:FooterAPI={
    notifications:async()=>{
      const {items}=await this.call<Json>('GET','/v1/notifications');
      if(!Array.isArray(items))throw Error('No notification feed');
      return items.filter(isRecord).filter(n=>text(n.id)&&text(n.title)).map(n=>({id:text(n.id),title:text(n.title),body:text(n.body),unread:n.unread===true}));
    },
    markRead:async ids=>{const r=await this.call<Json>('POST','/v1/notifications/read',{ids});if(r.ok!==true)throw Error();},
    dismiss:async id=>{const r=await this.call<Json>('POST','/v1/notifications/dismiss',{id});if(r.ok!==true)throw Error();},
    signIn:async()=>{
      const r=await this.call<Json>('POST','/v1/account/sign-in',{return_to:'/'});
      const path=text(r.path);
      if(!path.startsWith('/v1/account/')||/[\\\s]/.test(path)||!new URL(path,'https://localhost').pathname.startsWith('/v1/account/'))throw Error('Invalid sign-in path');
      return path;
    },
    projects:async()=>{
      const {repos}=await this.call<Json>('GET','/v1/workspace/projects');
      return Array.isArray(repos)?repos.filter(isRecord).filter(r=>text(r.root)).map(r=>({name:text(r.label),path:text(r.root)})):[];
    },
    change:async(session_id,path)=>{
      const r=await this.call<Json>('PUT','/v1/workspace/cwd',{session_id,path});
      if(r.session_id!==session_id||(path.trim()&&!text(r.cwd)))throw Error();return text(r.cwd);
    },
    reveal:async path=>{const r=await this.call<Json>('POST','/v1/workspace/reveal',{path});if(r.ok!==true)throw Error();},
    approval:async mode=>{
      const r=await this.call<Json>('PUT','/v1/approvals/mode',{mode});
      if(r.mode!==mode||(await this.health()).approvalMode!==mode)throw Error('Mode not confirmed');
    },
    updates:async target=>{
      const r=await this.call<Json>('GET','/v1/updates/'+target);
      if(typeof r.available!=='boolean'||!text(r.latest))throw Error();
      return {latest:text(r.latest),notes:text(r.notes),available:r.available};
    },
    apply:async(target,version)=>{const r=await this.call<Json>('POST','/v1/updates/'+target+'/apply',{version});if(r.accepted!==true)throw Error();},
  };

  readonly composer = {
    selectModel:async(sid:string|null,provider:string,id:string)=>{
      const data=await this.call<Json>('PUT','/v1/models/selection',{session_id:sid,provider,model:id});
      const routing=toRoutingInfo(data);
      if(data.session_id!==sid||data.provider!==provider||routing.primary!==id)throw new Error('Unconfirmed chat model');
      return routing;
    },
    modelOptions:async(provider:string,id:string,patch:ModelOptions)=>{
      const result=await this.call<Json>('PUT','/v1/models/options',{provider,model:id,patch});
      const saved=result.options;
      if(result.model!==id||result.provider!==provider||!isRecord(saved)||!Object.entries(patch).every(([k,v])=>saved[k]===v))throw new Error('Unconfirmed model options');
    },
    followDefault:async(sid:string|null)=>{
      const result=await this.call<Json>('POST','/v1/models/follow-default',{session_id:sid});
      const route=toRoutingInfo(result);
      if(result.follow_default!==true||!route.primary)throw new Error('Unconfirmed default');
      return route;
    },
    microphoneEnabled:async () => (await this.mediaPolicy()).policy.microphone_enabled,
    transcribe:async (clip:Blob,signal:AbortSignal)=>{
      if(!clip.size||clip.size>2097152)throw new Error('Record a shorter, audible clip.');
      const headers: Record<string, string> = {};
      if (this.authToken) headers.Authorization = `Bearer ${this.authToken}`;
      const response=await this.fetchImpl(this.base+'/v1/voice/transcribe',{method:'POST',headers,body:clip,signal});
      const result=await response.json();
      if(!response.ok||!result.transcript?.trim())throw new Error(result.error||result.notice||'No speech detected.');
      return String(result.transcript).trim();
    },
    speak:async (text:string,opts?:{voice?:string;format?:'pcm'|'wav'|'mp3';signal?:AbortSignal})=>{
      const headers: Record<string, string> = { 'Content-Type': 'application/json', Accept: 'application/json' };
      if (this.authToken) headers.Authorization = `Bearer ${this.authToken}`;
      const response = await this.fetchImpl(this.base + '/api/audio/speak', {
        method: 'POST',
        headers,
        body: JSON.stringify({ text, voice: opts?.voice || '', format: opts?.format || 'pcm' }),
        signal: opts?.signal,
      });
      const result = await response.json();
      if (!response.ok || !result.ok) throw new Error(result.error || 'Local speech synthesis failed.');
      return {
        pcm: typeof result.pcm === 'string' ? result.pcm : undefined,
        rate: typeof result.rate === 'number' ? result.rate : (typeof result.sample_rate === 'number' ? result.sample_rate : 24000),
        data_url: typeof result.data_url === 'string' ? result.data_url : undefined,
        provider: typeof result.provider === 'string' ? result.provider : undefined,
      };
    },
    openSpeakStream:()=>{
      const wsBase = this.base.replace(/^http/i, 'ws');
      const url = this.authToken
        ? `${wsBase}/api/audio/speak-stream?token=${encodeURIComponent(this.authToken)}`
        : `${wsBase}/api/audio/speak-stream`;
      return new WebSocket(url);
    },
    steer:async (sid:string,prompt:string)=>{
      const result=await this.call<Json>('POST',`/v1/sessions/${encodeURIComponent(sid)}/steer`,{prompt,existing_only:true});
      if(result.steered!==true)throw new Error('Reply no longer accepts steering.');
    }
  };
  readonly workspace = {
    defaultCwd: async()=>text((await this.call<Json>('GET','/v1/workspace/fs/default-cwd')).cwd),
    defaultBranch: async()=>text((await this.call<Json>('GET','/v1/workspace/fs/default-cwd')).branch),
    list: async (path:string,showIgnored=false) => {
      if(!path){
        const {repos}=await this.call<Json>('GET','/v1/workspace/projects');
        const projects=Array.isArray(repos)?repos.filter(isRecord).map(r=>({name:text(r.label),path:text(r.root),directory:true})):[];
        if(projects.length) return projects;
        path=text((await this.call<Json>('GET','/v1/workspace/fs/default-cwd')).cwd);
        if(!path) return [];
      }
      const {entries,show_ignored}=await this.call<Json>('GET','/v1/workspace/fs/list?path='+encodeURIComponent(path)+(showIgnored?'&show_ignored=true':''));
      if(showIgnored&&show_ignored!==true)throw Error('This gateway does not support showing ignored files.');
      return Array.isArray(entries)?entries.filter(isRecord).map(e=>({name:text(e.name),path:path+'/'+text(e.name),directory:e.isDirectory===true})):[];
    },
    read: async (path:string) => {
      const file=await this.call<Json>('GET','/v1/workspace/fs/read-text?path='+encodeURIComponent(path));
      return file.binary ? 'Binary file' : text(file.text);
    },
    diagnostics: async (path:string) => {
      const data=await this.call<Json>('GET','/v1/workspace/lsp/diagnostics?path='+encodeURIComponent(path));
      const rows=Array.isArray(data.diagnostics)?data.diagnostics.filter(isRecord).map(d=>({
        line: typeof d.line==='number'?d.line:1,
        col: typeof d.col==='number'?d.col:1,
        severity: text(d.severity)||'warning',
        message: text(d.message),
        source: text(d.source),
      })):[];
      return {
        ok: data.ok!==false,
        language: text(data.language),
        checker: text(data.checker),
        errorCount: typeof data.error_count==='number'?data.error_count:rows.filter(r=>r.severity==='error').length,
        warningCount: typeof data.warning_count==='number'?data.warning_count:rows.filter(r=>r.severity==='warning').length,
        diagnostics: rows,
      };
    },
    diff: async (sid:string) => {
      const data=await this.call<Json>('GET',`/v1/sessions/${encodeURIComponent(sid)}/diff`);
      return text(data.unified_diff) || (Array.isArray(data.changed_files)?data.changed_files.map(x=>isRecord(x)?text(x.path):text(x)).join('\n'):'');
    },
    terminal: async (sid:string,cols:number,rows:number) => {
      const url=new URL('/v1/workspace/terminal',this.base);
      if(url.origin!==location.origin) throw new Error('Open the local Jaeger gateway to use Terminal.');
      const {ticket}=await this.call<Json>('POST',url.pathname+'/ticket',{session_id:sid,cwd:''});
      if(typeof ticket!=='string'||!ticket) throw new Error('Terminal not authorized.');
      url.protocol=url.protocol==='https:'?'wss:':'ws:';
      url.search=new URLSearchParams({ticket,cols:String(cols),rows:String(rows)}).toString();
      return new WebSocket(url);
    }
  };

  async systemMonitor(): Promise<SystemSnapshot | null> {
    try {
      const data = await this.call<Json>('GET', '/v1/system/monitor');
      const c = isRecord(data.current) ? data.current : {};
      return {
        cpuPct: num(c.cpu_pct),
        gpuPct: num(c.gpu_utilization_pct),
        ramPct: num(c.ram_used_pct),
        swapGb: num(c.swap_used_gb),
        pressure: text(c.pressure_level) || null,
        cores: num(c.cpu_cores),
      };
    } catch {
      return null;
    }
  }

  async getEstop(): Promise<EstopStatus | null> {
    try {
      const data = await this.call<Json>('GET', '/v1/system/estop');
      return toEstopStatus(data);
    } catch {
      return null;
    }
  }

  async setEstop(active: boolean, reason?: string): Promise<EstopStatus> {
    const body: Json = { active };
    const clean = (reason ?? '').trim();
    if (active && clean) body.reason = clean;
    const data = await this.call<Json>('POST', '/v1/system/estop', body);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to update E-Stop state.', 400);
    }
    return toEstopStatus(data);
  }


  async listChannelDrafts(status = 'queued_for_approval', limit = 50): Promise<ChannelDraft[]> {
    const q = new URLSearchParams({ status, limit: String(limit) });
    const data = await this.call<Json>('GET', `/v1/channels/drafts?${q.toString()}`);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to list channel drafts.', 400);
    }
    return Array.isArray(data.drafts)
      ? data.drafts.map(toChannelDraft).filter((d): d is ChannelDraft => d !== null)
      : [];
  }

  async updateChannelDraft(messageId: string, patch: { recipient?: string; body?: string }): Promise<ChannelDraft> {
    const body: Json = {};
    if (typeof patch.recipient === 'string') body.recipient = patch.recipient;
    if (typeof patch.body === 'string') body.body = patch.body;
    const data = await this.call<Json>('PATCH', `/v1/channels/messages/${encodeURIComponent(messageId)}`, body);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to update channel draft.', 400);
    }
    const msg = toChannelDraft(data.message);
    if (!msg) throw new GatewayHttpError('Invalid channel draft response.', 502);
    return msg;
  }

  async approveChannelDraft(messageId: string, retry = false): Promise<ChannelDraft> {
    const data = await this.call<Json>(
      'POST',
      `/v1/channels/messages/${encodeURIComponent(messageId)}/approve`,
      { retry: Boolean(retry) },
    );
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to approve channel draft.', 400);
    }
    const msg = toChannelDraft(data.message);
    if (!msg) throw new GatewayHttpError('Invalid channel draft response.', 502);
    return msg;
  }

  async discardChannelDraft(messageId: string, reason?: string): Promise<ChannelDraft> {
    const clean = (reason ?? '').trim();
    const payload: Json = clean ? { reason: clean } : {};
    const data = await this.call<Json>(
      'POST',
      `/v1/channels/messages/${encodeURIComponent(messageId)}/discard`,
      payload,
    );
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to discard channel draft.', 400);
    }
    const msg = toChannelDraft(data.message);
    if (!msg) throw new GatewayHttpError('Invalid channel draft response.', 502);
    return msg;
  }

  async getChannelPairing(channel?: string): Promise<ChannelPairingOverview> {
    const query = channel && channel.trim() ? '?channel=' + encodeURIComponent(channel.trim()) : '';
    const data = await this.call<Json>('GET', '/v1/channels/pairing' + query);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to load channel pairing.', 400);
    }
    const policies: Record<string, ChannelPairingPolicy> = {};
    if (isRecord(data.policies)) {
      for (const [k, v] of Object.entries(data.policies)) {
        const pol = toChannelPairingPolicy(v);
        if (k && pol) policies[k] = pol;
      }
    }
    const supportedPolicies: ChannelPairingPolicy[] = Array.isArray(data.supported_policies)
      ? data.supported_policies
          .map(toChannelPairingPolicy)
          .filter((p): p is ChannelPairingPolicy => p !== null)
      : ['open', 'pairing', 'allowlist'];
    const pending = Array.isArray(data.pending)
      ? data.pending.map(toChannelPairingRequest).filter((r): r is ChannelPairingRequest => r !== null)
      : [];
    const approved = Array.isArray(data.approved)
      ? data.approved.map(toChannelApprovedSender).filter((a): a is ChannelApprovedSender => a !== null)
      : [];
    return {
      policies,
      supportedPolicies: supportedPolicies.length ? supportedPolicies : ['open', 'pairing', 'allowlist'],
      pending,
      approved,
      pendingCount: typeof data.pending_count === 'number' && Number.isFinite(data.pending_count) ? data.pending_count : pending.length,
      approvedCount: typeof data.approved_count === 'number' && Number.isFinite(data.approved_count) ? data.approved_count : approved.length,
    };
  }

  async setChannelPairingPolicy(channel: string, policy: ChannelPairingPolicy): Promise<ChannelPairingPolicyUpdate> {
    const data = await this.call<Json>('PUT', '/v1/channels/pairing/policy', {
      channel: channel.trim(),
      policy,
    });
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to update channel policy.', 400);
    }
    const updatedPolicy = toChannelPairingPolicy(data.policy);
    const updatedChannel = text(data.channel);
    if (!updatedChannel || !updatedPolicy) {
      throw new GatewayHttpError('Invalid channel policy response.', 502);
    }
    return {
      channel: updatedChannel,
      policy: updatedPolicy,
      updatedAt: num(data.updated_at) ?? 0,
    };
  }

  async requestChannelPairing(input: {
    channel: string;
    senderId: string;
    displayName?: string;
    ttlSeconds?: number;
  }): Promise<ChannelPairingRequest> {
    const body: Json = {
      channel: input.channel.trim(),
      sender_id: input.senderId.trim(),
    };
    if (typeof input.displayName === 'string' && input.displayName.trim()) {
      body.display_name = input.displayName.trim();
    }
    if (typeof input.ttlSeconds === 'number' && Number.isFinite(input.ttlSeconds) && input.ttlSeconds > 0) {
      body.ttl_seconds = input.ttlSeconds;
    }
    const data = await this.call<Json>('POST', '/v1/channels/pairing/request', body);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to create pairing request.', 400);
    }
    const req = toChannelPairingRequest(data.request);
    if (!req) throw new GatewayHttpError('Invalid pairing request response.', 502);
    return req;
  }

  async approveChannelPairing(
    code: string,
    label?: string,
  ): Promise<{ request: ChannelPairingRequest; approved: ChannelApprovedSender }> {
    const body: Json = { code: code.trim() };
    if (typeof label === 'string' && label.trim()) body.label = label.trim();
    const data = await this.call<Json>('POST', '/v1/channels/pairing/approve', body);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to approve pairing code.', 400);
    }
    const req = toChannelPairingRequest(data.request);
    const approved = toChannelApprovedSender(data.approved);
    if (!req || !approved) throw new GatewayHttpError('Invalid pairing approval response.', 502);
    return { request: req, approved };
  }

  async denyChannelPairing(code: string): Promise<ChannelPairingRequest> {
    const data = await this.call<Json>('POST', '/v1/channels/pairing/deny', { code: code.trim() });
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to deny pairing code.', 400);
    }
    const req = toChannelPairingRequest(data.request);
    if (!req) throw new GatewayHttpError('Invalid pairing denial response.', 502);
    return req;
  }

  async addApprovedChannelSender(input: {
    channel: string;
    senderId: string;
    label?: string;
  }): Promise<ChannelApprovedSender> {
    const body: Json = {
      channel: input.channel.trim(),
      sender_id: input.senderId.trim(),
    };
    if (typeof input.label === 'string' && input.label.trim()) body.label = input.label.trim();
    const data = await this.call<Json>('POST', '/v1/channels/pairing/approved', body);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to approve sender.', 400);
    }
    const approved = toChannelApprovedSender(data.approved);
    if (!approved) throw new GatewayHttpError('Invalid approved sender response.', 502);
    return approved;
  }

  async revokeApprovedChannelSender(channel: string, senderId: string): Promise<{ channel: string; senderId: string }> {
    const path =
      '/v1/channels/pairing/approved/' +
      encodeURIComponent(channel.trim()) +
      '/' +
      encodeURIComponent(senderId.trim());
    const data = await this.call<Json>('DELETE', path);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Approved sender not found.', 404);
    }
    const revoked = isRecord(data.revoked) ? data.revoked : {};
    return {
      channel: text(revoked.channel) || channel.trim().toLowerCase(),
      senderId: text(revoked.sender_id) || senderId.trim(),
    };
  }

  async listMcpServers(): Promise<McpServersOverview> {
    const data = await this.call<Json>('GET', '/v1/mcp/servers');
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to load MCP servers.', 400);
    }
    const servers = (Array.isArray(data.servers) ? data.servers : [])
      .map(toMcpServer)
      .filter((s): s is McpServer => s !== null);
    const presets = (Array.isArray(data.presets) ? data.presets : [])
      .map(toMcpCatalogPreset)
      .filter((p): p is McpCatalogPreset => p !== null);
    return {
      servers,
      presets,
      count: typeof data.count === 'number' && Number.isFinite(data.count) ? Math.max(0, Math.trunc(data.count)) : servers.length,
    };
  }

  async searchMcpCatalog(query?: string, category?: string): Promise<McpCatalogPreset[]> {
    const params = new URLSearchParams();
    if (query && query.trim()) params.set('q', query.trim());
    if (category && category.trim()) params.set('category', category.trim());
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/mcp/catalog' + (qs ? '?' + qs : ''));
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to search MCP catalog.', 400);
    }
    return (Array.isArray(data.presets) ? data.presets : [])
      .map(toMcpCatalogPreset)
      .filter((p): p is McpCatalogPreset => p !== null);
  }

  async installMcpCatalogPreset(input: McpCatalogInstallInput): Promise<McpServer[]> {
    const presetId = input.presetId.trim();
    if (!presetId) throw new GatewayHttpError('presetId is required.', 400);
    const body: Record<string, unknown> = { preset_id: presetId };
    if (input.accountLabel !== undefined && input.accountLabel.trim()) body.account_label = input.accountLabel.trim();
    if (input.instructions !== undefined) body.instructions = input.instructions;
    if (input.url !== undefined && input.url.trim()) body.url = input.url.trim();
    if (input.token !== undefined && input.token.trim()) body.token = input.token.trim();
    if (input.name !== undefined && input.name.trim()) body.name = input.name.trim();
    if (input.connect !== undefined) body.connect = input.connect;
    const data = await this.call<Json>('POST', '/v1/mcp/catalog/install', body);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to install MCP preset.', 400);
    }
    return (Array.isArray(data.servers) ? data.servers : [])
      .map(toMcpServer)
      .filter((s): s is McpServer => s !== null);
  }

  async patchMcpServer(name: string, patch: McpServerPatchInput): Promise<McpServer[]> {
    const cleanName = name.trim();
    if (!cleanName) throw new GatewayHttpError('MCP server name is required.', 400);
    const body: Record<string, unknown> = {};
    if (patch.instructions !== undefined) body.instructions = patch.instructions;
    if (patch.accountLabel !== undefined) body.account_label = patch.accountLabel;
    if (patch.enabled !== undefined) body.enabled = patch.enabled;
    if (patch.connect !== undefined) body.connect = patch.connect;
    const data = await this.call<Json>('PATCH', '/v1/mcp/servers/' + encodeURIComponent(cleanName), body);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to update MCP server.', 400);
    }
    return (Array.isArray(data.servers) ? data.servers : [])
      .map(toMcpServer)
      .filter((s): s is McpServer => s !== null);
  }

  async deleteMcpServer(name: string): Promise<McpServer[]> {
    const cleanName = name.trim();
    if (!cleanName) throw new GatewayHttpError('MCP server name is required.', 400);
    const data = await this.call<Json>('DELETE', '/v1/mcp/servers/' + encodeURIComponent(cleanName));
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to delete MCP server.', 400);
    }
    return (Array.isArray(data.servers) ? data.servers : [])
      .map(toMcpServer)
      .filter((s): s is McpServer => s !== null);
  }

  async reloadMcpServers(): Promise<McpServer[]> {
    const data = await this.call<Json>('POST', '/v1/mcp/reload', {});
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to reload MCP servers.', 400);
    }
    return (Array.isArray(data.servers) ? data.servers : [])
      .map(toMcpServer)
      .filter((s): s is McpServer => s !== null);
  }

  async startMcpOAuth(input: McpOAuthStartInput): Promise<McpOAuthStartResult> {
    const cleanName = input.name.trim();
    if (!cleanName) throw new GatewayHttpError('MCP server name is required.', 400);
    const body: Record<string, unknown> = {
      name: cleanName,
      ...(input.url ? { url: input.url.trim() } : {}),
      ...(input.scope ? { scope: input.scope.trim() } : {}),
      ...(typeof input.openBrowser === 'boolean' ? { open_browser: input.openBrowser } : {}),
    };
    const data = await this.call<Json>('POST', '/v1/mcp/oauth/start', body);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to start MCP OAuth.', 400);
    }
    const flow = toMcpOAuthFlow(data);
    if (!flow) {
      throw new GatewayHttpError('Invalid OAuth start response from gateway.', 502);
    }
    return {
      ok: true,
      browserOpened: data.browser_opened === true,
      flow,
    };
  }

  async getMcpOAuthStatus(flowId?: string): Promise<McpOAuthStatusResult> {
    const qs = flowId && flowId.trim() ? '?flow_id=' + encodeURIComponent(flowId.trim()) : '';
    const data = await this.call<Json>('GET', '/v1/mcp/oauth/status' + qs);
    const flowsRaw = Array.isArray(data.flows) ? data.flows : [];
    const serversRaw = Array.isArray(data.servers) ? data.servers : [];
    return {
      ok: data.ok !== false,
      flow: toMcpOAuthFlow(data.flow),
      flows: flowsRaw.map(toMcpOAuthFlow).filter((f): f is McpOAuthFlow => f !== null),
      tokens: toMcpOAuthTokenMap(data.tokens),
      servers: serversRaw.map(toMcpServer).filter((s): s is McpServer => s !== null),
    };
  }

  async completeMcpOAuth(input: McpOAuthCompleteInput): Promise<McpOAuthCompleteResult> {
    const callbackUrl = input.callbackUrl.trim();
    if (!callbackUrl) throw new GatewayHttpError('Callback URL is required.', 400);
    const body: Record<string, unknown> = {
      callback_url: callbackUrl,
      ...(input.flowId && input.flowId.trim() ? { flow_id: input.flowId.trim() } : {}),
    };
    const data = await this.call<Json>('POST', '/v1/mcp/oauth/complete', body);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to complete MCP OAuth callback.', 400);
    }
    const serversRaw = Array.isArray(data.servers) ? data.servers : [];
    return {
      ok: true,
      message: text(data.message),
      error: text(data.error),
      flow: toMcpOAuthFlow(data.flow),
      tokens: toMcpOAuthTokenMap(data.tokens),
      servers: serversRaw.map(toMcpServer).filter((s): s is McpServer => s !== null),
    };
  }

  async refreshMcpOAuth(name: string): Promise<McpOAuthRefreshResult> {
    const cleanName = name.trim();
    if (!cleanName) throw new GatewayHttpError('MCP server name is required.', 400);
    const data = await this.call<Json>('POST', '/v1/mcp/oauth/refresh', { name: cleanName });
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to refresh MCP OAuth token.', 400);
    }
    const serversRaw = Array.isArray(data.servers) ? data.servers : [];
    return {
      ok: true,
      oauth: toMcpOAuthPublicToken(data.oauth),
      servers: serversRaw.map(toMcpServer).filter((s): s is McpServer => s !== null),
    };
  }

  async clearMcpOAuth(name: string): Promise<McpOAuthClearResult> {
    const cleanName = name.trim();
    if (!cleanName) throw new GatewayHttpError('MCP server name is required.', 400);
    const data = await this.call<Json>('DELETE', '/v1/mcp/oauth/' + encodeURIComponent(cleanName));
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to clear MCP OAuth credentials.', 400);
    }
    const serversRaw = Array.isArray(data.servers) ? data.servers : [];
    return {
      ok: true,
      name: text(data.name) || cleanName,
      cleared: data.cleared === true,
      tokens: toMcpOAuthTokenMap(data.tokens),
      servers: serversRaw.map(toMcpServer).filter((s): s is McpServer => s !== null),
    };
  }

  async listMcpServerTools(name: string): Promise<McpServerToolsResult> {
    const cleanName = name.trim();
    if (!cleanName) throw new GatewayHttpError('MCP server name is required.', 400);
    const data = await this.call<Json>('GET', '/v1/mcp/servers/' + encodeURIComponent(cleanName) + '/tools');
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to load MCP server tools.', 400);
    }
    const toolsRaw = Array.isArray(data.tools) ? data.tools : [];
    return {
      server: text(data.server) || cleanName,
      policy: toMcpToolPolicy(data.policy) ?? { include: [], exclude: [], readOnly: [], maxTools: 0, gated: true },
      tools: toolsRaw.map(toMcpServerTool).filter((t): t is McpServerTool => t !== null),
    };
  }

  async patchMcpServerPolicy(name: string, patch: McpToolPolicyPatchInput): Promise<McpToolPolicyPatchResult> {
    const cleanName = name.trim();
    if (!cleanName) throw new GatewayHttpError('MCP server name is required.', 400);
    const body: Record<string, unknown> = {
      ...(patch.permissions ? { permissions: patch.permissions } : {}),
      ...(patch.include !== undefined ? { include: patch.include } : {}),
      ...(patch.exclude !== undefined ? { exclude: patch.exclude } : {}),
      ...(patch.readOnly !== undefined ? { read_only: patch.readOnly } : {}),
      ...(typeof patch.maxTools === 'number' ? { max_tools: patch.maxTools } : {}),
      ...(typeof patch.gated === 'boolean' ? { gated: patch.gated } : {}),
      ...(typeof patch.connect === 'boolean' ? { connect: patch.connect } : {}),
    };
    const data = await this.call<Json>('PATCH', '/v1/mcp/servers/' + encodeURIComponent(cleanName) + '/policy', body);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to update MCP tool policy.', 400);
    }
    const toolsRaw = Array.isArray(data.tools) ? data.tools : [];
    const serversRaw = Array.isArray(data.servers) ? data.servers : [];
    return {
      ok: true,
      server: text(data.server) || cleanName,
      policy: toMcpToolPolicy(data.policy) ?? { include: [], exclude: [], readOnly: [], maxTools: 0, gated: true },
      tools: toolsRaw.map(toMcpServerTool).filter((t): t is McpServerTool => t !== null),
      servers: serversRaw.map(toMcpServer).filter((s): s is McpServer => s !== null),
    };
  }

  async listPermissionRules(): Promise<PermissionRule[]> {
    const data = await this.call<Json>('GET', '/v1/permissions/rules');
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to list permission rules.', 400);
    }
    return Array.isArray(data.rules)
      ? data.rules.map(toPermissionRule).filter((r): r is PermissionRule => r !== null)
      : [];
  }

  async createPermissionRule(input: {
    pattern?: string;
    toolName?: string;
    label?: string;
    effect?: PermissionRuleEffect;
  }): Promise<PermissionRule> {
    const body: Json = {};
    if (typeof input.pattern === 'string' && input.pattern.trim()) body.pattern = input.pattern.trim();
    if (typeof input.toolName === 'string' && input.toolName.trim()) body.tool_name = input.toolName.trim();
    if (typeof input.label === 'string') body.label = input.label.trim();
    if (input.effect === 'allow' || input.effect === 'block') body.effect = input.effect;
    const data = await this.call<Json>('POST', '/v1/permissions/rules', body);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to create permission rule.', 400);
    }
    const rule = toPermissionRule(data.rule);
    if (!rule) throw new GatewayHttpError('Invalid permission rule response.', 502);
    return rule;
  }

  async updatePermissionRule(
    ruleId: string,
    patch: { pattern?: string; label?: string; effect?: PermissionRuleEffect },
  ): Promise<PermissionRule> {
    const body: Json = {};
    if (typeof patch.pattern === 'string') body.pattern = patch.pattern;
    if (typeof patch.label === 'string') body.label = patch.label;
    if (patch.effect === 'allow' || patch.effect === 'block') body.effect = patch.effect;
    const data = await this.call<Json>('PATCH', '/v1/permissions/rules/' + encodeURIComponent(ruleId), body);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to update permission rule.', 400);
    }
    const rule = toPermissionRule(data.rule);
    if (!rule) throw new GatewayHttpError('Invalid permission rule response.', 502);
    return rule;
  }

  async deletePermissionRule(ruleId: string): Promise<void> {
    const data = await this.call<Json>('DELETE', '/v1/permissions/rules/' + encodeURIComponent(ruleId));
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to delete permission rule.', 400);
    }
  }

  async listPermissionRuleSuggestions(minCount = 2): Promise<PermissionRuleSuggestion[]> {
    const bounded = Math.max(1, Math.min(50, Math.trunc(Number.isFinite(minCount) ? minCount : 2)));
    const q = new URLSearchParams({ min_count: String(bounded) });
    const data = await this.call<Json>('GET', '/v1/permissions/rules/suggestions?' + q.toString());
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to mine approval suggestions.', 400);
    }
    return Array.isArray(data.suggestions)
      ? data.suggestions.map(toPermissionRuleSuggestion).filter((s): s is PermissionRuleSuggestion => s !== null)
      : [];
  }

  async workProfiles(change?: import('./types').ProfileChange): Promise<import('./types').ProfileList> {
    const data = await this.call<Json>(change ? 'POST' : 'GET', '/v1/autonomy/work-profiles', change);
    if (!data.ok || !Array.isArray(data.profiles)) throw new GatewayHttpError(text(data.error) || 'Profiles unavailable.', 502);
    return {profiles: data.profiles, changed: text(data.changed)};
  }

  async listSubagents(): Promise<SubagentRun[]> {
    const data = await this.call<Json>('GET', '/v1/autonomy/subagents');
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to list subagents.', 400);
    }
    return Array.isArray(data.subagents)
      ? data.subagents.map(toSubagentRun).filter((s): s is SubagentRun => s !== null)
      : [];
  }

  async getSubagent(agentId: string): Promise<SubagentRun> {
    const data = await this.call<Json>('GET', '/v1/autonomy/subagents/' + encodeURIComponent(agentId));
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Subagent not found.', 404);
    }
    const sub = toSubagentRun(data.subagent);
    if (!sub) throw new GatewayHttpError('Invalid subagent response.', 502);
    return sub;
  }

  async messageSubagent(
    agentId: string,
    message: string,
    kind: 'steer' | 'instruction' | 'abort' = 'steer',
  ): Promise<SubagentMessageResult> {
    const data = await this.call<Json>(
      'POST',
      '/v1/autonomy/subagents/' + encodeURIComponent(agentId) + '/message',
      { message, kind },
    );
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to message subagent.', 400);
    }
    return {
      ok: true,
      delivered: data.delivered !== false,
      agentId: text(data.agent_id) || agentId,
      kind: text(data.kind) || kind,
    };
  }

  async stopSubagent(agentId: string, reason?: string): Promise<SubagentStopResult> {
    const body: Json = {};
    if (typeof reason === 'string' && reason.trim()) body.reason = reason.trim();
    const data = await this.call<Json>(
      'POST',
      '/v1/autonomy/subagents/' + encodeURIComponent(agentId) + '/stop',
      body,
    );
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to stop subagent.', 409);
    }
    return {
      ok: true,
      stopped: data.stopped !== false,
      agentId: text(data.agent_id) || agentId,
      status: text(data.status) || undefined,
    };
  }

  async resumeSubagent(agentId: string, prompt: string): Promise<SubagentResumeResult> {
    const data = await this.call<Json>(
      'POST',
      '/v1/autonomy/subagents/' + encodeURIComponent(agentId) + '/resume',
      { prompt },
    );
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.detail) || text(data.error) || 'Failed to resume subagent.', 409);
    }
    const newId = text(data.agent_id);
    if (!newId) throw new GatewayHttpError('Invalid resume response.', 502);
    return {
      ok: true,
      resumed: data.resumed !== false,
      agentId: newId,
      resumedFrom: text(data.resumed_from) || agentId,
      role: text(data.role) || undefined,
      status: text(data.status) || undefined,
    };
  }

  async listTaskBoard(filter?: TaskBoardFilter): Promise<TaskBoardItem[]> {
    const qs = new URLSearchParams();
    if (filter?.ledgerStatus) qs.set('ledger_status', filter.ledgerStatus);
    if (filter?.state?.trim()) qs.set('state', filter.state.trim());
    if (filter?.goalId?.trim()) qs.set('goal_id', filter.goalId.trim());
    if (filter?.taskKey?.trim()) qs.set('task_key', filter.taskKey.trim());
    const suffix = qs.toString() ? '?' + qs.toString() : '';
    const data = await this.call<Json>('GET', '/v1/autonomy/board' + suffix);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to load task board.', 400);
    }
    return Array.isArray(data.items)
      ? data.items.map(toTaskBoardItem).filter((it): it is TaskBoardItem => it !== null)
      : [];
  }

  async getTaskByKey(taskKey: string): Promise<TaskBoardItem | null> {
    const clean = taskKey.trim();
    if (!clean) throw new GatewayHttpError('Task key is required.', 400);
    try {
      const data = await this.call<Json>('GET', '/v1/autonomy/board/items/by-key/' + encodeURIComponent(clean));
      if (data.ok === false) {
        if (num(data.status) === 404 || text(data.code) === 'board_not_found') return null;
        throw new GatewayHttpError(text(data.error) || 'Failed to look up task key.', 400);
      }
      const item = toTaskBoardItem(data.item);
      if (!item) throw new GatewayHttpError('Invalid task board item response.', 502);
      return item;
    } catch (err) {
      if (err instanceof GatewayHttpError && err.status === 404) return null;
      throw err;
    }
  }

  async createTaskBoardItem(input: TaskBoardCreateInput): Promise<TaskBoardItem> {
    const title = input.title.trim();
    if (!title) throw new GatewayHttpError('Task title is required.', 400);
    const body: Json = { title };
    if (typeof input.brief === 'string' && input.brief.trim()) body.brief = input.brief.trim();
    if (typeof input.forBot === 'string' && input.forBot.trim()) body.for_bot = input.forBot.trim();
    if (typeof input.priority === 'number' && Number.isFinite(input.priority)) body.priority = Math.trunc(input.priority);
    if (typeof input.taskKey === 'string' && input.taskKey.trim()) body.task_key = input.taskKey.trim();
    if (typeof input.goalId === 'string' && input.goalId.trim()) body.goal_id = input.goalId.trim();
    if (input.labels && Object.keys(input.labels).length) body.labels = input.labels;
    if (Array.isArray(input.messageLinks) && input.messageLinks.length) {
      body.message_links = input.messageLinks.map(serializeTaskMessageLink);
    }
    const data = await this.call<Json>('POST', '/v1/autonomy/board/items', body);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to create task.', num(data.status) ?? 400);
    }
    const first = Array.isArray(data.items) ? data.items[0] : data.item;
    const item = toTaskBoardItem(first);
    if (!item) throw new GatewayHttpError('Invalid create task response.', 502);
    return item;
  }

  async moveTaskBoardItem(
    itemId: string,
    action: TaskBoardMoveAction,
    opts?: { text?: string; minutes?: number },
  ): Promise<TaskBoardItem> {
    const body: Json = { action };
    if (typeof opts?.text === 'string' && opts.text.trim()) body.text = opts.text.trim();
    if (typeof opts?.minutes === 'number' && Number.isFinite(opts.minutes)) body.minutes = opts.minutes;
    const data = await this.call<Json>(
      'POST',
      '/v1/autonomy/board/items/' + encodeURIComponent(itemId) + '/move',
      body,
    );
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to update task.', num(data.status) ?? 409);
    }
    const item = toTaskBoardItem(data.item);
    if (!item) throw new GatewayHttpError('Invalid move task response.', 502);
    return item;
  }

  async linkTaskBoardMessage(itemId: string, link: TaskMessageLink): Promise<TaskBoardItem> {
    const payload = serializeTaskMessageLink(link);
    if (!payload.session_id && !payload.message_id && !payload.url) {
      throw new GatewayHttpError('Message link requires sessionId, messageId, or url.', 400);
    }
    const data = await this.call<Json>(
      'POST',
      '/v1/autonomy/board/items/' + encodeURIComponent(itemId) + '/links',
      payload,
    );
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to link message.', num(data.status) ?? 400);
    }
    const item = toTaskBoardItem(data.item);
    if (!item) throw new GatewayHttpError('Invalid link message response.', 502);
    return item;
  }

  async listTaskBoardComments(itemId: string, limit?: number): Promise<TaskBoardComment[]> {
    const id = itemId.trim();
    if (!id) throw new GatewayHttpError('Task itemId is required.', 400);
    const qs = new URLSearchParams();
    if (typeof limit === 'number' && Number.isFinite(limit) && limit > 0) qs.set('limit', String(Math.trunc(limit)));
    const suffix = qs.toString() ? '?' + qs.toString() : '';
    const data = await this.call<Json>('GET', '/v1/autonomy/board/items/' + encodeURIComponent(id) + '/comments' + suffix);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to load task comments.', num(data.status) ?? 400);
    }
    return Array.isArray(data.comments)
      ? data.comments.map(toTaskBoardComment).filter((c): c is TaskBoardComment => c !== null)
      : [];
  }

  async addTaskBoardComment(itemId: string, input: TaskBoardCommentCreateInput): Promise<TaskBoardComment> {
    const id = itemId.trim();
    const bodyText = input.body.trim();
    if (!id) throw new GatewayHttpError('Task itemId is required.', 400);
    if (!bodyText) throw new GatewayHttpError('Comment body is required.', 400);
    const payload: Json = { body: bodyText };
    if (typeof input.author === 'string' && input.author.trim()) payload.author = input.author.trim();
    if (input.kind) payload.kind = input.kind;
    const data = await this.call<Json>('POST', '/v1/autonomy/board/items/' + encodeURIComponent(id) + '/comments', payload);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to add comment.', num(data.status) ?? 400);
    }
    const comment = toTaskBoardComment(data.comment);
    if (!comment) throw new GatewayHttpError('Invalid comment response.', 502);
    return comment;
  }

  async listTaskBoardAttachments(itemId: string, limit?: number): Promise<TaskBoardAttachment[]> {
    const id = itemId.trim();
    if (!id) throw new GatewayHttpError('Task itemId is required.', 400);
    const qs = new URLSearchParams();
    if (typeof limit === 'number' && Number.isFinite(limit) && limit > 0) qs.set('limit', String(Math.trunc(limit)));
    const suffix = qs.toString() ? '?' + qs.toString() : '';
    const data = await this.call<Json>('GET', '/v1/autonomy/board/items/' + encodeURIComponent(id) + '/attachments' + suffix);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to load task attachments.', num(data.status) ?? 400);
    }
    return Array.isArray(data.attachments)
      ? data.attachments.map(toTaskBoardAttachment).filter((a): a is TaskBoardAttachment => a !== null)
      : [];
  }

  async addTaskBoardAttachment(itemId: string, input: TaskBoardAttachmentCreateInput): Promise<TaskBoardAttachment> {
    const id = itemId.trim();
    const name = input.name.trim();
    const url = typeof input.url === 'string' ? input.url.trim() : '';
    const path = typeof input.path === 'string' ? input.path.trim() : '';
    if (!id) throw new GatewayHttpError('Task itemId is required.', 400);
    if (!name) throw new GatewayHttpError('Attachment name is required.', 400);
    if (!url && !path) throw new GatewayHttpError('Attachment requires a url or path.', 400);
    const payload: Json = { name };
    if (url) payload.url = url;
    if (path) payload.path = path;
    if (typeof input.mimeType === 'string' && input.mimeType.trim()) payload.mime_type = input.mimeType.trim();
    if (typeof input.sizeBytes === 'number' && Number.isFinite(input.sizeBytes) && input.sizeBytes >= 0) {
      payload.size_bytes = Math.trunc(input.sizeBytes);
    }
    if (typeof input.note === 'string' && input.note.trim()) payload.note = input.note.trim();
    if (typeof input.addedBy === 'string' && input.addedBy.trim()) payload.added_by = input.addedBy.trim();
    const data = await this.call<Json>('POST', '/v1/autonomy/board/items/' + encodeURIComponent(id) + '/attachments', payload);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to add attachment.', num(data.status) ?? 400);
    }
    const attachment = toTaskBoardAttachment(data.attachment);
    if (!attachment) throw new GatewayHttpError('Invalid attachment response.', 502);
    return attachment;
  }

  async deleteTaskBoardAttachment(itemId: string, attachmentId: string): Promise<{ deleted: boolean; attachmentId: string }> {
    const id = itemId.trim();
    const attId = attachmentId.trim();
    if (!id || !attId) throw new GatewayHttpError('Task itemId and attachmentId are required.', 400);
    const data = await this.call<Json>(
      'DELETE',
      '/v1/autonomy/board/items/' + encodeURIComponent(id) + '/attachments/' + encodeURIComponent(attId),
    );
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to delete attachment.', num(data.status) ?? 400);
    }
    return {
      deleted: data.deleted !== false,
      attachmentId: text(data.attachment_id) || attId,
    };
  }

  async listTaskBoardEvents(opts?: { itemId?: string; eventType?: string; limit?: number }): Promise<TaskBoardEvent[]> {
    const qs = new URLSearchParams();
    if (opts?.eventType?.trim()) qs.set('event_type', opts.eventType.trim());
    if (typeof opts?.limit === 'number' && Number.isFinite(opts.limit) && opts.limit > 0) {
      qs.set('limit', String(Math.trunc(opts.limit)));
    }
    const suffix = qs.toString() ? '?' + qs.toString() : '';
    const base = opts?.itemId?.trim()
      ? '/v1/autonomy/board/items/' + encodeURIComponent(opts.itemId.trim()) + '/events'
      : '/v1/autonomy/board/events';
    const data = await this.call<Json>('GET', base + suffix);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to load task events.', num(data.status) ?? 400);
    }
    return Array.isArray(data.events)
      ? data.events.map(toTaskBoardEvent).filter((ev): ev is TaskBoardEvent => ev !== null)
      : [];
  }

  async listTaskBoardNotifications(opts?: { recipient?: string; unreadOnly?: boolean; limit?: number }): Promise<TaskBoardNotificationsResult> {
    const qs = new URLSearchParams();
    if (opts?.recipient?.trim()) qs.set('recipient', opts.recipient.trim());
    if (opts?.unreadOnly) qs.set('unread_only', '1');
    if (typeof opts?.limit === 'number' && Number.isFinite(opts.limit) && opts.limit > 0) {
      qs.set('limit', String(Math.trunc(opts.limit)));
    }
    const suffix = qs.toString() ? '?' + qs.toString() : '';
    const data = await this.call<Json>('GET', '/v1/autonomy/board/notifications' + suffix);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to load task notifications.', num(data.status) ?? 400);
    }
    const notifications = Array.isArray(data.notifications)
      ? data.notifications.map(toTaskBoardNotification).filter((n): n is TaskBoardNotification => n !== null)
      : [];
    const unreadCount = typeof data.unread_count === 'number' && Number.isFinite(data.unread_count)
      ? Math.max(0, Math.trunc(data.unread_count))
      : notifications.filter((n) => !n.read).length;
    return { notifications, unreadCount };
  }

  async ackTaskBoardNotification(notificationId: string): Promise<TaskBoardNotification> {
    const nid = notificationId.trim();
    if (!nid) throw new GatewayHttpError('Notification ID is required.', 400);
    const data = await this.call<Json>(
      'POST',
      '/v1/autonomy/board/notifications/' + encodeURIComponent(nid) + '/ack',
    );
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to acknowledge notification.', num(data.status) ?? 400);
    }
    const notification = toTaskBoardNotification(data.notification);
    if (!notification) throw new GatewayHttpError('Invalid notification response.', 502);
    return notification;
  }

  async ackAllTaskBoardNotifications(recipient?: string): Promise<number> {
    const payload: Json = {};
    if (typeof recipient === 'string' && recipient.trim()) payload.recipient = recipient.trim();
    const data = await this.call<Json>('POST', '/v1/autonomy/board/notifications/ack-all', payload);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to acknowledge notifications.', num(data.status) ?? 400);
    }
    return Math.max(0, Math.trunc(num(data.acked) ?? 0));
  }

  async listTaskBoardReviews(opts?: { itemId?: string; status?: TaskBoardReviewStatus; reviewer?: string; limit?: number }): Promise<TaskBoardReviewsResult> {
    const qs = new URLSearchParams();
    if (opts?.status) qs.set('status', opts.status);
    if (opts?.reviewer?.trim()) qs.set('reviewer', opts.reviewer.trim());
    if (typeof opts?.limit === 'number' && Number.isFinite(opts.limit) && opts.limit > 0) {
      qs.set('limit', String(Math.trunc(opts.limit)));
    }
    const suffix = qs.toString() ? '?' + qs.toString() : '';
    const itemId = opts?.itemId?.trim() || '';
    const base = itemId
      ? '/v1/autonomy/board/items/' + encodeURIComponent(itemId) + '/reviews'
      : '/v1/autonomy/board/reviews';
    const data = await this.call<Json>('GET', base + suffix);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to load task reviews.', num(data.status) ?? 400);
    }
    const reviews = Array.isArray(data.reviews)
      ? data.reviews.map(toTaskBoardReview).filter((r): r is TaskBoardReview => r !== null)
      : [];
    const pendingCount = Math.max(
      0,
      Math.trunc(num(data.pending_count) ?? reviews.filter((r) => r.status === 'pending').length),
    );
    const out: TaskBoardReviewsResult = { reviews, pendingCount };
    const returnedItemId = text(data.item_id).trim() || itemId;
    if (returnedItemId) out.itemId = returnedItemId;
    return out;
  }

  async requestTaskBoardReview(itemId: string, input?: TaskBoardReviewRequestInput): Promise<TaskBoardReviewRequestResult> {
    const id = itemId.trim();
    if (!id) throw new GatewayHttpError('Task itemId is required.', 400);
    const payload: Json = {};
    if (typeof input?.reviewer === 'string' && input.reviewer.trim()) payload.reviewer = input.reviewer.trim();
    if (typeof input?.requestedBy === 'string' && input.requestedBy.trim()) payload.requested_by = input.requestedBy.trim();
    if (typeof input?.summary === 'string' && input.summary.trim()) payload.summary = input.summary.trim();
    if (Array.isArray(input?.checklist) && input.checklist.length > 0) payload.checklist = input.checklist;
    const data = await this.call<Json>(
      'POST',
      '/v1/autonomy/board/items/' + encodeURIComponent(id) + '/review/request',
      payload,
    );
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to request task review.', num(data.status) ?? 400);
    }
    const review = toTaskBoardReview(data.review);
    const item = toTaskBoardItem(data.item);
    if (!review || !item) throw new GatewayHttpError('Invalid task review response.', 502);
    return { review, item };
  }

  async approveTaskBoardReview(itemId: string, input?: TaskBoardReviewDecisionInput): Promise<TaskBoardReviewDecisionResult> {
    const id = itemId.trim();
    if (!id) throw new GatewayHttpError('Task itemId is required.', 400);
    const payload: Json = {};
    if (typeof input?.feedback === 'string' && input.feedback.trim()) payload.feedback = input.feedback.trim();
    if (typeof input?.decidedBy === 'string' && input.decidedBy.trim()) payload.decided_by = input.decidedBy.trim();
    if (typeof input?.reviewId === 'string' && input.reviewId.trim()) payload.review_id = input.reviewId.trim();
    if (typeof input?.targetState === 'string' && input.targetState.trim()) payload.target_state = input.targetState.trim();
    const data = await this.call<Json>(
      'POST',
      '/v1/autonomy/board/items/' + encodeURIComponent(id) + '/review/approve',
      payload,
    );
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to approve task review.', num(data.status) ?? 400);
    }
    const review = toTaskBoardReview(data.review);
    const item = toTaskBoardItem(data.item);
    if (!review || !item) throw new GatewayHttpError('Invalid task review approval response.', 502);
    const unlocked = Array.isArray(data.unlocked)
      ? data.unlocked.map((u) => text(u).trim()).filter(Boolean)
      : [];
    return { review, item, unlocked };
  }

  async requestTaskBoardChanges(itemId: string, input: TaskBoardReviewDecisionInput): Promise<TaskBoardReviewDecisionResult> {
    const id = itemId.trim();
    const feedback = typeof input?.feedback === 'string' ? input.feedback.trim() : '';
    if (!id) throw new GatewayHttpError('Task itemId is required.', 400);
    if (!feedback) throw new GatewayHttpError('Feedback is required when requesting changes.', 400);
    const payload: Json = { feedback };
    if (typeof input.decidedBy === 'string' && input.decidedBy.trim()) payload.decided_by = input.decidedBy.trim();
    if (typeof input.reviewId === 'string' && input.reviewId.trim()) payload.review_id = input.reviewId.trim();
    if (typeof input.targetState === 'string' && input.targetState.trim()) payload.target_state = input.targetState.trim();
    const data = await this.call<Json>(
      'POST',
      '/v1/autonomy/board/items/' + encodeURIComponent(id) + '/review/request-changes',
      payload,
    );
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to request changes.', num(data.status) ?? 400);
    }
    const review = toTaskBoardReview(data.review);
    const item = toTaskBoardItem(data.item);
    if (!review || !item) throw new GatewayHttpError('Invalid task review changes response.', 502);
    const unlocked = Array.isArray(data.unlocked)
      ? data.unlocked.map((u) => text(u).trim()).filter(Boolean)
      : [];
    return { review, item, unlocked };
  }

  async listModels(refresh=false): Promise<ModelInfo[]> {
    const data = await this.call<Json>('GET', refresh?'/v1/models?refresh=1':'/v1/models');
    const entries = Array.isArray(data.models) ? data.models : Array.isArray(data.data) ? data.data : [];
    // Only chat-capable models belong in a chat picker (`chat_capable`, `model_catalog_service.py:208`);
    // entries without the flag (the OpenAI-style list) are kept.
    const chat = entries.filter((entry) => !isRecord(entry) || entry.chat_capable !== false);
    return chat.map(toModelInfo).filter((m): m is ModelInfo => m !== null);
  }

  async getRouting(sessionId?: string | null): Promise<RoutingInfo> {
    const path = sessionId ? `/v1/models/routing?session_id=${encodeURIComponent(sessionId)}` : '/v1/models/routing';
    return toRoutingInfo(await this.call<Json>('GET', path));
  }

  async setRouting(patch: Record<string, unknown>): Promise<RoutingInfo> {
    return toRoutingInfo(await this.call<Json>('PUT', '/v1/models/routing', patch));
  }

  async health(): Promise<{ ok: boolean; version: string; model: string; machineName?: string; autonomyMode?: string; sandbox?: string; unreadNotifications?:number; workspaceCwd?:string; approvalMode?:string; statusMetrics?:Record<string,string>; accountName?:string }> {
    const data = await this.call<Json>('GET', '/health');
    const out: { ok: boolean; version: string; model: string; machineName?: string; autonomyMode?: string; sandbox?: string; unreadNotifications?:number; workspaceCwd?:string; approvalMode?:string; statusMetrics?:Record<string,string>; accountName?:string } = {
      ok: text(data.status, 'ok') !== 'error' && data.ok !== false,
      version: text(data.version),
      model: text(data.model),
    };
    if (data.sign_in_required === true && typeof window !== 'undefined' && (!this.base || this.base === location.origin)) window.location.replace('/web/login');
    const machineName = text(data.machine_name).trim() || text(data.hostname).trim();
    if (machineName) out.machineName = machineName;
    if(text(data.approval_mode))out.approvalMode=text(data.approval_mode);
    if(text(data.account_name))out.accountName=text(data.account_name);
    if(isRecord(data.status_metrics))out.statusMetrics=Object.fromEntries(Object.entries(data.status_metrics).filter((entry):entry is [string,string]=>typeof entry[1]==='string'));
    if (text(data.autonomy_mode)) out.autonomyMode = text(data.autonomy_mode);
    if (typeof data.unread_notifications==='number'&&Number.isSafeInteger(data.unread_notifications)&&data.unread_notifications>=0) out.unreadNotifications=data.unread_notifications;
    const wsCwd = text(data.workspace_cwd) || text(data.workspace);
    if (wsCwd) out.workspaceCwd = wsCwd;
    if (text(data.sandbox)) out.sandbox = text(data.sandbox);
    return out;
  }

  async getMonitoringInsights(opts?: { days?: number; agentId?: string }): Promise<MonitoringInsights> {
    const days = opts?.days ?? 30;
    const agentId = (opts?.agentId ?? 'all').trim() || 'all';
    if (!Number.isInteger(days) || days < 1 || days > 365) {
      throw new Error('days must be an integer between 1 and 365');
    }
    if (agentId.length > 128) {
      throw new Error('agentId must be at most 128 characters');
    }
    const qs = new URLSearchParams({ days: String(days), agent_id: agentId });
    const data = await this.call<Json>('GET', '/v1/monitoring/insights?' + qs.toString());
    if (data.ok === false || !validUsageInsights(data)) {
      throw new GatewayHttpError(text(data.error) || 'Usage insights unavailable.', num(data.status) ?? 502);
    }
    const rawTotals = isRecord(data.totals) ? data.totals : {};
    const nonNegInt = (v: unknown) => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0 ? v : 0;
    const nonNegNum = (v: unknown) => typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : 0;
    const daily = Array.isArray(data.daily)
      ? data.daily.filter(isRecord).flatMap((row) => {
          const day = text(row.day).trim();
          if (!day) return [];
          return [{
            day,
            input_tokens: nonNegInt(row.input_tokens),
            output_tokens: nonNegInt(row.output_tokens),
            cached_tokens: nonNegInt(row.cached_tokens),
            api_calls: nonNegInt(row.api_calls),
            estimated_cost_usd: nonNegNum(row.estimated_cost_usd),
            error_count: nonNegInt(row.error_count),
          }];
        })
      : [];
    const byModel = Array.isArray(data.by_model)
      ? data.by_model.filter(isRecord).flatMap((row) => {
          const model = text(row.model).trim();
          if (!model) return [];
          const provider = text(row.provider).trim();
          return [{
            model,
            ...(provider ? { provider } : {}),
            input_tokens: nonNegInt(row.input_tokens),
            output_tokens: nonNegInt(row.output_tokens),
            cached_tokens: nonNegInt(row.cached_tokens),
            api_calls: nonNegInt(row.api_calls),
            estimated_cost_usd: nonNegNum(row.estimated_cost_usd),
            error_count: nonNegInt(row.error_count),
            avg_latency_ms: nonNegInt(row.avg_latency_ms),
          }];
        })
      : [];
    const skillsRaw = isRecord(data.skills) && Array.isArray(data.skills.top_skills) ? data.skills.top_skills : [];
    const topSkills = skillsRaw.filter(isRecord).flatMap((row) => {
      const skill = text(row.skill).trim();
      return skill ? [{ skill, total_count: nonNegInt(row.total_count) }] : [];
    });
    const toolsRaw = isRecord(data.tools) && Array.isArray(data.tools.top_tools) ? data.tools.top_tools : [];
    const topTools = toolsRaw.filter(isRecord).flatMap((row) => {
      const tool = text(row.tool).trim();
      return tool ? [{ tool, total_count: nonNegInt(row.total_count) }] : [];
    });
    const rawActivity = isRecord(data.activity) ? data.activity : {};
    const totalInput = nonNegInt(rawTotals.total_input);
    const totalOutput = nonNegInt(rawTotals.total_output);
    return {
      available: true,
      period_days: nonNegInt(data.period_days) || days,
      agent_id: text(data.agent_id).trim() || agentId,
      totals: {
        total_sessions: nonNegInt(rawTotals.total_sessions),
        total_api_calls: nonNegInt(rawTotals.total_api_calls),
        total_input: totalInput,
        total_output: totalOutput,
        total_cached: nonNegInt(rawTotals.total_cached),
        total_tokens: nonNegInt(rawTotals.total_tokens) || (totalInput + totalOutput),
        estimated_cost_usd: nonNegNum(rawTotals.estimated_cost_usd),
        error_count: nonNegInt(rawTotals.error_count),
        rate_limited_count: nonNegInt(rawTotals.rate_limited_count),
        avg_latency_ms: nonNegInt(rawTotals.avg_latency_ms),
      },
      daily,
      by_model: byModel,
      skills: { top_skills: topSkills },
      tools: { top_tools: topTools },
      activity: {
        active_days: nonNegInt(rawActivity.active_days),
        sessions_per_day: nonNegNum(rawActivity.sessions_per_day),
        peak_day: typeof rawActivity.peak_day === 'string' && rawActivity.peak_day.trim() ? rawActivity.peak_day.trim() : null,
        peak_tokens: nonNegInt(rawActivity.peak_tokens),
        top_model: typeof rawActivity.top_model === 'string' && rawActivity.top_model.trim() ? rawActivity.top_model.trim() : null,
        top_tool: typeof rawActivity.top_tool === 'string' && rawActivity.top_tool.trim() ? rawActivity.top_tool.trim() : null,
      },
    };
  }
  async getExecutionMode(): Promise<ExecutionModeState> {
    const data = await this.call<Json>('GET', '/v1/execution-mode');
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to load execution mode.', num(data.status) ?? 400);
    }
    return toExecutionModeState(data);
  }

  async updateExecutionMode(input: ExecutionModeUpdateInput): Promise<ExecutionModeState> {
    const payload: Json = {};
    if (typeof input?.autonomyMode === 'string' && input.autonomyMode.trim()) {
      payload.autonomy_mode = input.autonomyMode.trim();
    } else if (typeof input?.elevated === 'boolean') {
      payload.elevated = input.elevated;
    }
    if (input?.autoReview && typeof input.autoReview === 'object') {
      const ar: Json = {};
      if (typeof input.autoReview.enabled === 'boolean') ar.enabled = input.autoReview.enabled;
      if (typeof input.autoReview.minConfidence === 'number' && Number.isFinite(input.autoReview.minConfidence)) {
        ar.min_confidence = input.autoReview.minConfidence;
      }
      if (typeof input.autoReview.taintedConfidence === 'number' && Number.isFinite(input.autoReview.taintedConfidence)) {
        ar.tainted_confidence = input.autoReview.taintedConfidence;
      }
      if (typeof input.autoReview.unattendedPolicy === 'string' && input.autoReview.unattendedPolicy.trim()) {
        ar.unattended_policy = input.autoReview.unattendedPolicy.trim();
      }
      if (typeof input.autoReview.deciderId === 'string') {
        ar.decider_id = input.autoReview.deciderId.trim();
      }
      payload.auto_review = ar;
    }
    if (!('autonomy_mode' in payload) && !('elevated' in payload) && !('auto_review' in payload)) {
      throw new GatewayHttpError('Execution mode or auto_review update is required.', 400);
    }
    const data = await this.call<Json>('PUT', '/v1/execution-mode', payload);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to update execution mode.', num(data.status) ?? 400);
    }
    return toExecutionModeState(data);
  }

  async getApprovalHistory(opts?: { limit?: number; status?: 'approved' | 'denied' }): Promise<ApprovalHistoryResult> {
    const params = new URLSearchParams();
    if (typeof opts?.limit === 'number' && Number.isFinite(opts.limit)) {
      params.set('limit', String(Math.max(1, Math.min(200, Math.round(opts.limit)))));
    }
    if (opts?.status === 'approved' || opts?.status === 'denied') {
      params.set('status', opts.status);
    }
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/approvals/history' + (qs ? '?' + qs : ''));
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to load approval history.', num(data.status) ?? 400);
    }
    const approvals = Array.isArray(data.approvals)
      ? data.approvals.map(toResolvedApprovalRecord).filter((r): r is ResolvedApprovalRecord => r !== null)
      : [];
    const autoReviewDecisions = Array.isArray(data.auto_review_decisions)
      ? data.auto_review_decisions.map(toAutoReviewDecisionRecord).filter((r): r is AutoReviewDecisionRecord => r !== null)
      : [];
    return { approvals, autoReviewDecisions };
  }

  async testAutoReview(input: AutoReviewTestInput): Promise<AutoReviewTestResult> {
    const toolName = typeof input?.toolName === 'string' ? input.toolName.trim() : '';
    if (!toolName) throw new GatewayHttpError('Tool name is required for Auto-review test.', 400);
    const payload: Json = { tool_name: toolName };
    if (input.arguments && typeof input.arguments === 'object') payload.arguments = input.arguments;
    if (typeof input.ownerPrompt === 'string') payload.owner_prompt = input.ownerPrompt;
    if (typeof input.tier === 'string' && input.tier.trim()) payload.tier = input.tier.trim();
    if (typeof input.tainted === 'boolean') payload.tainted = input.tainted;
    if (typeof input.unattended === 'boolean') payload.unattended = input.unattended;
    if (typeof input.botId === 'string' && input.botId.trim()) payload.bot_id = input.botId.trim();
    const data = await this.call<Json>('POST', '/v1/approvals/auto-review/test', payload);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Auto-review test failed.', num(data.status) ?? 400);
    }
    return {
      approved: data.approved === true,
      reason: text(data.reason),
      decision: toAutoReviewDecisionRecord(data.decision),
    };
  }

  /** H14: list stored OpenAI-compatible responses (GET /v1/responses). */
  async listOpenAIResponses(opts?: { sessionId?: string; limit?: number }): Promise<OpenAIResponseRecord[]> {
    const params = new URLSearchParams();
    if (opts?.sessionId && opts.sessionId.trim()) params.set('session_id', opts.sessionId.trim());
    if (typeof opts?.limit === 'number' && Number.isFinite(opts.limit)) {
      params.set('limit', String(Math.max(1, Math.min(200, Math.trunc(opts.limit)))));
    }
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/responses' + (qs ? '?' + qs : ''));
    const rows = Array.isArray(data.data) ? data.data : [];
    return rows.map(toOpenAIResponseRecord).filter((r): r is OpenAIResponseRecord => r !== null);
  }

  /** H14: fetch one stored OpenAI-compatible response (GET /v1/responses/{response_id}). */
  async getOpenAIResponse(responseId: string): Promise<OpenAIResponseRecord> {
    const id = responseId.trim();
    if (!id) throw new GatewayHttpError('Response ID is required.', 400);
    const data = await this.call<Json>('GET', '/v1/responses/' + encodeURIComponent(id));
    const record = toOpenAIResponseRecord(data);
    if (!record) throw new GatewayHttpError('Invalid OpenAI response payload.', 502);
    return record;
  }

  /** H14: create a non-streaming OpenAI-compatible response (POST /v1/responses). */
  async createOpenAIResponse(input: OpenAIResponseCreateInput): Promise<OpenAIResponseRecord> {
    const prompt = typeof input?.input === 'string' ? input.input.trim() : '';
    if (!prompt) throw new GatewayHttpError('Input is required to create a response.', 400);
    const payload: Json = { input: prompt, stream: false };
    if (typeof input.model === 'string' && input.model.trim()) payload.model = input.model.trim();
    if (typeof input.instructions === 'string' && input.instructions.trim()) payload.instructions = input.instructions.trim();
    if (typeof input.session_id === 'string' && input.session_id.trim()) payload.session_id = input.session_id.trim();
    if (typeof input.previous_response_id === 'string' && input.previous_response_id.trim()) {
      payload.previous_response_id = input.previous_response_id.trim();
    }
    if (typeof input.store === 'boolean') payload.store = input.store;
    if (input.metadata && isRecord(input.metadata)) payload.metadata = input.metadata;
    const data = await this.call<Json>('POST', '/v1/responses', payload);
    const record = toOpenAIResponseRecord(data);
    if (!record) throw new GatewayHttpError('Invalid OpenAI response payload.', 502);
    return record;
  }

  /** H14: delete one stored OpenAI-compatible response (DELETE /v1/responses/{response_id}). */
  async deleteOpenAIResponse(responseId: string): Promise<{ id: string; deleted: boolean }> {
    const id = responseId.trim();
    if (!id) throw new GatewayHttpError('Response ID is required.', 400);
    const data = await this.call<Json>('DELETE', '/v1/responses/' + encodeURIComponent(id));
    return {
      id: text(data.id) || id,
      deleted: data.deleted === true,
    };
  }

  /** H14: list top-level runs (GET /v1/runs). */
  async listRuns(opts?: { sessionId?: string; status?: string; limit?: number }): Promise<GatewayRunRecord[]> {
    const params = new URLSearchParams();
    if (opts?.sessionId && opts.sessionId.trim()) params.set('session_id', opts.sessionId.trim());
    if (opts?.status && opts.status.trim()) params.set('status', opts.status.trim());
    if (typeof opts?.limit === 'number' && Number.isFinite(opts.limit)) {
      params.set('limit', String(Math.max(1, Math.min(200, Math.trunc(opts.limit)))));
    }
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/runs' + (qs ? '?' + qs : ''));
    const rows = Array.isArray(data.runs) ? data.runs : [];
    return rows.map(toGatewayRunRecord).filter((r): r is GatewayRunRecord => r !== null);
  }

  /** H14: fetch one top-level run (GET /v1/runs/{run_id}). */
  async getRun(runId: string): Promise<GatewayRunRecord> {
    const id = runId.trim();
    if (!id) throw new GatewayHttpError('Run ID is required.', 400);
    const data = await this.call<Json>('GET', '/v1/runs/' + encodeURIComponent(id));
    const record = toGatewayRunRecord(data);
    if (!record) throw new GatewayHttpError('Invalid run payload.', 502);
    return record;
  }

  /** H14: submit a top-level run (POST /v1/runs). */
  async submitRun(input: GatewayRunSubmitInput): Promise<GatewayRunRecord> {
    const prompt = typeof input?.prompt === 'string' ? input.prompt.trim() : '';
    const altInput = typeof input?.input === 'string' ? input.input.trim() : '';
    if (!prompt && !altInput) throw new GatewayHttpError('Prompt or input is required to submit a run.', 400);
    const payload: Json = {};
    if (prompt) payload.prompt = prompt;
    if (altInput) payload.input = altInput;
    if (typeof input.instructions === 'string' && input.instructions.trim()) payload.instructions = input.instructions.trim();
    if (typeof input.session_id === 'string' && input.session_id.trim()) payload.session_id = input.session_id.trim();
    if (typeof input.wait === 'boolean') payload.wait = input.wait;
    if (typeof input.multitask_strategy === 'string' && input.multitask_strategy.trim()) {
      payload.multitask_strategy = input.multitask_strategy.trim();
    }
    if (typeof input.request_id === 'string' && input.request_id.trim()) payload.request_id = input.request_id.trim();
    const data = await this.call<Json>('POST', '/v1/runs', payload);
    const record = toGatewayRunRecord(data);
    if (!record) throw new GatewayHttpError('Invalid run payload.', 502);
    return record;
  }

  /** H14: cancel a queued or active top-level run (POST /v1/runs/{run_id}/cancel). */
  async cancelRun(runId: string): Promise<GatewayRunCancelResult> {
    const id = runId.trim();
    if (!id) throw new GatewayHttpError('Run ID is required.', 400);
    const data = await this.call<Json>('POST', '/v1/runs/' + encodeURIComponent(id) + '/cancel', {});
    return {
      ok: data.ok !== false,
      run_id: text(data.run_id) || id,
      session_id: text(data.session_id),
      cancelled: data.cancelled === true,
      scope: text(data.scope),
      status: text(data.status),
    };
  }

  /** G13: inspect Web Push VAPID status, subscription counts, and recent deliveries/wakes (GET /v1/push/status). */
  async getWebPushStatus(): Promise<WebPushStatusSnapshot> {
    const data = await this.call<Json>('GET', '/v1/push/status');
    return toWebPushStatusSnapshot(data);
  }

  /** G13: fetch the current EC P-256 VAPID public key (GET /v1/push/vapid-public-key). */
  async getWebPushVapidKey(): Promise<WebPushVapidKey> {
    const data = await this.call<Json>('GET', '/v1/push/vapid-public-key');
    return {
      public_key: text(data.public_key),
      subject: text(data.subject),
      created_at: num(data.created_at) ?? 0,
    };
  }

  /** G13: rotate the VAPID keypair (POST /v1/push/vapid-rotate). */
  async rotateWebPushVapidKeys(subject?: string): Promise<WebPushVapidKey> {
    const payload: Json = {};
    if (typeof subject === 'string' && subject.trim()) payload.subject = subject.trim();
    const data = await this.call<Json>('POST', '/v1/push/vapid-rotate', payload);
    return {
      public_key: text(data.public_key),
      subject: text(data.subject),
      created_at: num(data.created_at) ?? 0,
    };
  }

  /** G13: list registered Web Push subscriptions (GET /v1/push/subscriptions). */
  async listWebPushSubscriptions(): Promise<WebPushSubscription[]> {
    const data = await this.call<Json>('GET', '/v1/push/subscriptions');
    const rows = Array.isArray(data.subscriptions) ? data.subscriptions : [];
    return rows.map(toWebPushSubscription).filter((r): r is WebPushSubscription => r !== null);
  }

  /** G13: register or update a Web Push subscription (POST /v1/push/subscriptions). */
  async upsertWebPushSubscription(input: WebPushSubscriptionCreateInput): Promise<WebPushSubscription> {
    const endpoint = typeof input?.endpoint === 'string' ? input.endpoint.trim() : '';
    const p256dh = typeof input?.keys?.p256dh === 'string' ? input.keys.p256dh.trim() : '';
    const auth = typeof input?.keys?.auth === 'string' ? input.keys.auth.trim() : '';
    if (!endpoint) throw new GatewayHttpError('Subscription endpoint is required.', 400);
    if (!p256dh || !auth) throw new GatewayHttpError('Subscription keys.p256dh and keys.auth are required.', 400);
    const payload: Json = { endpoint, keys: { p256dh, auth } };
    if (typeof input.device_label === 'string') payload.device_label = input.device_label;
    if (typeof input.user_agent === 'string') payload.user_agent = input.user_agent;
    if (Array.isArray(input.categories)) payload.categories = input.categories;
    if (typeof input.enabled === 'boolean') payload.enabled = input.enabled;
    const data = await this.call<Json>('POST', '/v1/push/subscriptions', payload);
    const sub = toWebPushSubscription(data.subscription);
    if (!sub) throw new GatewayHttpError('Invalid Web Push subscription payload.', 502);
    return sub;
  }

  /** G13: update a Web Push subscription's label, categories, or enabled state (PATCH /v1/push/subscriptions/{id}). */
  async updateWebPushSubscription(
    subscriptionId: string,
    patch: WebPushSubscriptionPatchInput,
  ): Promise<WebPushSubscription> {
    const id = subscriptionId.trim();
    if (!id) throw new GatewayHttpError('Subscription ID is required.', 400);
    const payload: Json = {};
    if (typeof patch.device_label === 'string') payload.device_label = patch.device_label;
    if (Array.isArray(patch.categories)) payload.categories = patch.categories;
    if (typeof patch.enabled === 'boolean') payload.enabled = patch.enabled;
    const data = await this.call<Json>('PATCH', '/v1/push/subscriptions/' + encodeURIComponent(id), payload);
    const sub = toWebPushSubscription(data.subscription);
    if (!sub) throw new GatewayHttpError('Invalid Web Push subscription payload.', 502);
    return sub;
  }

  /** G13: delete a Web Push subscription (DELETE /v1/push/subscriptions/{id}). */
  async deleteWebPushSubscription(subscriptionId: string): Promise<{ subscription_id: string; deleted: boolean }> {
    const id = subscriptionId.trim();
    if (!id) throw new GatewayHttpError('Subscription ID is required.', 400);
    const data = await this.call<Json>('DELETE', '/v1/push/subscriptions/' + encodeURIComponent(id));
    return {
      subscription_id: text(data.subscription_id) || id,
      deleted: data.deleted === true,
    };
  }

  /** G13: send a Web Push notification (or dry-run) (POST /v1/push/send). */
  async sendWebPushNotification(input: WebPushSendInput): Promise<WebPushSendResult> {
    const title = typeof input?.title === 'string' ? input.title.trim() : '';
    if (!title) throw new GatewayHttpError('Notification title is required.', 400);
    const payload: Json = { title };
    if (typeof input.body === 'string') payload.body = input.body;
    if (typeof input.category === 'string' && input.category.trim()) payload.category = input.category.trim();
    if (typeof input.url === 'string' && input.url.trim()) payload.url = input.url.trim();
    if (typeof input.tag === 'string' && input.tag.trim()) payload.tag = input.tag.trim();
    if (typeof input.urgency === 'string' && input.urgency.trim()) payload.urgency = input.urgency.trim();
    if (typeof input.ttl_seconds === 'number' && Number.isFinite(input.ttl_seconds)) {
      payload.ttl_seconds = Math.max(0, Math.trunc(input.ttl_seconds));
    }
    if (typeof input.subscription_id === 'string' && input.subscription_id.trim()) {
      payload.subscription_id = input.subscription_id.trim();
    }
    if (typeof input.dry_run === 'boolean') payload.dry_run = input.dry_run;
    if (input.data && isRecord(input.data)) payload.data = input.data;
    const data = await this.call<Json>('POST', '/v1/push/send', payload);
    return toWebPushSendResult(data);
  }

  /** G13: list recent Web Push delivery attempts (GET /v1/push/deliveries). */
  async listWebPushDeliveries(opts?: { limit?: number }): Promise<WebPushDelivery[]> {
    const params = new URLSearchParams();
    if (typeof opts?.limit === 'number' && Number.isFinite(opts.limit)) {
      params.set('limit', String(Math.max(1, Math.min(200, Math.trunc(opts.limit)))));
    }
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/push/deliveries' + (qs ? '?' + qs : ''));
    const rows = Array.isArray(data.deliveries) ? data.deliveries : [];
    return rows.map(toWebPushDelivery).filter((r): r is WebPushDelivery => r !== null);
  }

  /** G13: submit an inbound wake event (POST /v1/wakes/inbound). */
  async createInboundWake(input: InboundWakeCreateInput): Promise<InboundWakeCreateResult> {
    const title = typeof input?.title === 'string' ? input.title.trim() : '';
    if (!title) throw new GatewayHttpError('Wake title is required.', 400);
    const payload: Json = { title };
    if (typeof input.source === 'string' && input.source.trim()) payload.source = input.source.trim();
    if (typeof input.body === 'string') payload.body = input.body;
    if (typeof input.priority === 'string' && input.priority.trim()) payload.priority = input.priority.trim();
    if (typeof input.session_id === 'string' && input.session_id.trim()) payload.session_id = input.session_id.trim();
    if (input.metadata && isRecord(input.metadata)) payload.metadata = input.metadata;
    if (typeof input.trigger_run === 'boolean') payload.trigger_run = input.trigger_run;
    if (typeof input.notify_push === 'boolean') payload.notify_push = input.notify_push;
    if (typeof input.dry_run === 'boolean') payload.dry_run = input.dry_run;
    const data = await this.call<Json>('POST', '/v1/wakes/inbound', payload);
    const wake = toInboundWakeRecord(data.wake);
    if (!wake) throw new GatewayHttpError('Invalid inbound wake payload.', 502);
    const push = isRecord(data.push) ? toWebPushSendResult(data.push) : null;
    return { wake, push };
  }

  /** G13: list recent inbound wakes (GET /v1/wakes/inbound). */
  async listInboundWakes(opts?: { source?: string; status?: string; limit?: number }): Promise<InboundWakeRecord[]> {
    const params = new URLSearchParams();
    if (opts?.source && opts.source.trim()) params.set('source', opts.source.trim());
    if (opts?.status && opts.status.trim()) params.set('status', opts.status.trim());
    if (typeof opts?.limit === 'number' && Number.isFinite(opts.limit)) {
      params.set('limit', String(Math.max(1, Math.min(200, Math.trunc(opts.limit)))));
    }
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/wakes/inbound' + (qs ? '?' + qs : ''));
    const rows = Array.isArray(data.wakes) ? data.wakes : [];
    return rows.map(toInboundWakeRecord).filter((r): r is InboundWakeRecord => r !== null);
  }

  /** G13: fetch one inbound wake (GET /v1/wakes/inbound/{wake_id}). */
  async getInboundWake(wakeId: string): Promise<InboundWakeRecord> {
    const id = wakeId.trim();
    if (!id) throw new GatewayHttpError('Wake ID is required.', 400);
    const data = await this.call<Json>('GET', '/v1/wakes/inbound/' + encodeURIComponent(id));
    const wake = toInboundWakeRecord(data.wake);
    if (!wake) throw new GatewayHttpError('Invalid inbound wake payload.', 502);
    return wake;
  }

  /** G13: delete one inbound wake (DELETE /v1/wakes/inbound/{wake_id}). */
  async deleteInboundWake(wakeId: string): Promise<{ wake_id: string; deleted: boolean }> {
    const id = wakeId.trim();
    if (!id) throw new GatewayHttpError('Wake ID is required.', 400);
    const data = await this.call<Json>('DELETE', '/v1/wakes/inbound/' + encodeURIComponent(id));
    return {
      wake_id: text(data.wake_id) || id,
      deleted: data.deleted === true,
    };
  }

  // ---- Control Plane (settings/control-plane.tsx) ----

  /** Control Plane: configured providers and reachability (GET /v1/models/providers). Raw body; see control-plane-model.ts. */
  async getModelProviders(): Promise<Record<string, unknown>> {
    return this.call<Json>('GET', '/v1/models/providers');
  }

  /** Control Plane: providers cooling down after errors/limits (GET /v1/models/rests) -> {ok, rests: [{provider_key, reason, streak, until, updated_at}], count}. */
  async getModelRests(): Promise<Record<string, unknown>> {
    return this.call<Json>('GET', '/v1/models/rests');
  }

  /** Control Plane: usage ledger and live provider telemetry (GET /v1/models/telemetry). */
  async getModelTelemetry(windowDays?: number): Promise<Record<string, unknown>> {
    const qs = typeof windowDays === 'number' && Number.isFinite(windowDays) && windowDays > 0 ? '?window_days=' + encodeURIComponent(String(windowDays)) : '';
    return this.call<Json>('GET', '/v1/models/telemetry' + qs);
  }

  /** Control Plane: business team and budget summary (GET /v1/business/team) -> {ok, team, budgets, projects}. */
  async getBusinessTeam(): Promise<Record<string, unknown>> {
    return this.call<Json>('GET', '/v1/business/team');
  }

  /** Control Plane: 24h cloud spend, budget caps and governor previews (GET /v1/system/efficiency). */
  async getSystemEfficiency(): Promise<Record<string, unknown>> {
    return this.call<Json>('GET', '/v1/system/efficiency');
  }

  /** H23: list configured LAN peer links and summary (GET /v1/peers). */
  async listPeers(): Promise<PeerLinkListResult> {
    const data = await this.call<Json>('GET', '/v1/peers');
    const raw = Array.isArray(data.peers) ? data.peers : [];
    const peers = raw.map(toPeerLinkRecord).filter((r): r is PeerLinkRecord => r !== null);
    return { peers, summary: toPeerLinkSummary(data.summary, peers) };
  }

  /** H23: fetch one LAN peer link (GET /v1/peers/{peer_id}). */
  async getPeer(peerId: string): Promise<PeerLinkRecord> {
    const id = peerId.trim();
    if (!id) throw new GatewayHttpError('Peer ID is required.', 400);
    const data = await this.call<Json>('GET', '/v1/peers/' + encodeURIComponent(id));
    const peer = toPeerLinkRecord(data.peer);
    if (!peer) throw new GatewayHttpError('Invalid peer link payload.', 502);
    return peer;
  }

  /** H23: create a LAN peer link (POST /v1/peers). */
  async createPeer(input: PeerLinkCreateInput): Promise<PeerLinkCreateResult> {
    const name = input.name.trim();
    const baseUrl = input.base_url.trim();
    if (!name) throw new GatewayHttpError('Peer name is required.', 400);
    if (!baseUrl) throw new GatewayHttpError('Peer base_url is required.', 400);
    const body: Json = { name, base_url: baseUrl };
    if (input.remote_bot_id !== undefined && input.remote_bot_id.trim()) body.remote_bot_id = input.remote_bot_id.trim();
    if (input.local_bot_id !== undefined && input.local_bot_id.trim()) body.local_bot_id = input.local_bot_id.trim();
    if (input.scope !== undefined && input.scope.trim()) body.scope = input.scope.trim();
    if (input.outbound_token !== undefined) body.outbound_token = input.outbound_token;
    if (input.enabled !== undefined) body.enabled = input.enabled;
    if (input.notes !== undefined) body.notes = input.notes;
    if (input.peer_id !== undefined && input.peer_id.trim()) body.peer_id = input.peer_id.trim();
    const data = await this.call<Json>('POST', '/v1/peers', body);
    const peer = toPeerLinkRecord(data.peer);
    if (!peer) throw new GatewayHttpError('Invalid peer link payload.', 502);
    return { peer, inbound_token_once: text(data.inbound_token_once) };
  }

  /** H23: update a LAN peer link (PATCH /v1/peers/{peer_id}). */
  async updatePeer(peerId: string, patch: PeerLinkPatchInput): Promise<PeerLinkRecord> {
    const id = peerId.trim();
    if (!id) throw new GatewayHttpError('Peer ID is required.', 400);
    const body: Json = {};
    if (patch.name !== undefined) body.name = patch.name;
    if (patch.base_url !== undefined) body.base_url = patch.base_url;
    if (patch.remote_bot_id !== undefined) body.remote_bot_id = patch.remote_bot_id;
    if (patch.local_bot_id !== undefined) body.local_bot_id = patch.local_bot_id;
    if (patch.scope !== undefined) body.scope = patch.scope;
    if (patch.outbound_token !== undefined) body.outbound_token = patch.outbound_token;
    if (patch.enabled !== undefined) body.enabled = patch.enabled;
    if (patch.notes !== undefined) body.notes = patch.notes;
    const data = await this.call<Json>('PATCH', '/v1/peers/' + encodeURIComponent(id), body);
    const peer = toPeerLinkRecord(data.peer);
    if (!peer) throw new GatewayHttpError('Invalid peer link payload.', 502);
    return peer;
  }

  /** H23: delete a LAN peer link (DELETE /v1/peers/{peer_id}). */
  async deletePeer(peerId: string): Promise<{ peer_id: string; deleted: boolean }> {
    const id = peerId.trim();
    if (!id) throw new GatewayHttpError('Peer ID is required.', 400);
    const data = await this.call<Json>('DELETE', '/v1/peers/' + encodeURIComponent(id));
    return { peer_id: text(data.peer_id) || id, deleted: data.deleted === true };
  }

  /** H23: rotate a peer's inbound bearer token (POST /v1/peers/{peer_id}/rotate-token). */
  async rotatePeerToken(peerId: string): Promise<PeerLinkCreateResult> {
    const id = peerId.trim();
    if (!id) throw new GatewayHttpError('Peer ID is required.', 400);
    const data = await this.call<Json>('POST', '/v1/peers/' + encodeURIComponent(id) + '/rotate-token');
    const peer = toPeerLinkRecord(data.peer);
    if (!peer) throw new GatewayHttpError('Invalid peer link payload.', 502);
    return { peer, inbound_token_once: text(data.inbound_token_once) };
  }

  /** H23: health-ping a LAN peer gateway (POST /v1/peers/{peer_id}/ping). */
  async pingPeer(peerId: string): Promise<PeerLinkPingResult> {
    const id = peerId.trim();
    if (!id) throw new GatewayHttpError('Peer ID is required.', 400);
    const data = await this.call<Json>('POST', '/v1/peers/' + encodeURIComponent(id) + '/ping');
    const peer = toPeerLinkRecord(data.peer);
    if (!peer) throw new GatewayHttpError('Invalid peer ping payload.', 502);
    return {
      ok: data.ok === true,
      reachable: data.reachable === true,
      http_status: numOrNull(data.http_status),
      latency_ms: numOrNull(data.latency_ms),
      error: typeof data.error === 'string' && data.error ? data.error : null,
      peer,
    };
  }

  /** H23: send an authenticated bot-to-bot message to a LAN peer (POST /v1/peers/{peer_id}/message). */
  async sendPeerMessage(peerId: string, input: PeerMessageInput): Promise<PeerMessageResult> {
    const id = peerId.trim();
    if (!id) throw new GatewayHttpError('Peer ID is required.', 400);
    const content = input.content.trim();
    if (!content) throw new GatewayHttpError('Message content is required.', 400);
    const body: Json = { content };
    if (input.from_bot !== undefined && input.from_bot.trim()) body.from_bot = input.from_bot.trim();
    if (input.to_bot !== undefined && input.to_bot.trim()) body.to_bot = input.to_bot.trim();
    if (input.dispatch !== undefined) body.dispatch = input.dispatch;
    if (input.metadata !== undefined) body.metadata = input.metadata;
    const data = await this.call<Json>('POST', '/v1/peers/' + encodeURIComponent(id) + '/message', body);
    const exchange = toPeerExchangeRecord(data.exchange);
    if (!exchange) throw new GatewayHttpError('Invalid peer exchange payload.', 502);
    return {
      ok: data.ok === true,
      exchange,
      peer: toPeerLinkRecord(data.peer),
    };
  }

  /** H23: list recent peer message exchanges (GET /v1/peers/exchanges or /v1/peers/{peer_id}/exchanges). */
  async listPeerExchanges(opts?: { peer_id?: string; direction?: 'inbound' | 'outbound'; limit?: number }): Promise<PeerExchangeRecord[]> {
    const params = new URLSearchParams();
    if (opts?.direction) params.set('direction', opts.direction);
    if (opts?.limit !== undefined && Number.isFinite(opts.limit)) params.set('limit', String(Math.max(1, Math.min(200, Math.floor(opts.limit)))));
    const peerId = opts?.peer_id?.trim();
    const qs = params.toString();
    const path = peerId
      ? '/v1/peers/' + encodeURIComponent(peerId) + '/exchanges' + (qs ? '?' + qs : '')
      : '/v1/peers/exchanges' + (qs ? '?' + qs : '');
    const data = await this.call<Json>('GET', path);
    const raw = Array.isArray(data.exchanges) ? data.exchanges : [];
    return raw.map(toPeerExchangeRecord).filter((r): r is PeerExchangeRecord => r !== null);
  }

  /** G1/H22: list specialist bots with presence and DM preview (GET /v1/bots). */
  async specialistWorkspace(id: string, patch?: {memory?:string; skills?:string[]}) {
    const path = `/v1/bots/${encodeURIComponent(id)}/workspace`;
    const data = await this.call<Json>(patch ? 'POST' : 'GET', path, patch);
    if (data.bot_id !== id || typeof data.memory !== 'string' || !Array.isArray(data.skills) || !Array.isArray(data.files)) {
      throw new Error('Invalid agent workspace');
    }
    return {bot_id:id, memory:data.memory, skills:toStringList(data.skills), directory:text(data.directory), files:toStringList(data.files)};
  }

  async listBots(opts?: { includeDisabled?: boolean }): Promise<BotProfileRecord[]> {
    const q = opts?.includeDisabled ? '?include_disabled=1' : '';
    const data = await this.call<Json>('GET', '/v1/bots' + q);
    const raw = Array.isArray(data.bots) ? data.bots : [];
    return raw.map(toBotProfileRecord).filter((r): r is BotProfileRecord => r !== null);
  }

  /** G1/H22: create or update a specialist bot profile (POST /v1/bots). */
  async upsertBot(input: BotUpsertInput): Promise<BotProfileRecord> {
    const name = input.name.trim();
    if (!name) throw new GatewayHttpError('Bot name is required.', 400);
    const payload: Json = { ...input, name };
    if (typeof input.bot_id === 'string') payload.bot_id = input.bot_id.trim().toLowerCase();
    const data = await this.call<Json>('POST', '/v1/bots', payload);
    const bot = toBotProfileRecord(data.bot);
    if (!bot) throw new GatewayHttpError('Invalid bot profile payload.', 502);
    return bot;
  }

  /** G1/H22: delete a custom specialist bot (DELETE /v1/bots/{bot_id}). */
  async deleteBot(botId: string): Promise<{ bot_id: string; deleted: boolean }> {
    const id = botId.trim();
    if (!id) throw new GatewayHttpError('Bot ID is required.', 400);
    const data = await this.call<Json>('DELETE', '/v1/bots/' + encodeURIComponent(id));
    return {
      bot_id: text(data.bot_id) || id,
      deleted: data.deleted === true,
    };
  }

  /** G1/H22: fetch 1-on-1 DM thread and live assignments for a bot (GET /v1/bots/{bot_id}/messages). */
  async getBotMessages(botId: string, opts?: { limit?: number }): Promise<BotDmThreadResult> {
    const id = botId.trim();
    if (!id) throw new GatewayHttpError('Bot ID is required.', 400);
    const qs = opts?.limit && opts.limit > 0 ? '?limit=' + Math.min(200, Math.floor(opts.limit)) : '';
    const data = await this.call<Json>('GET', '/v1/bots/' + encodeURIComponent(id) + '/messages' + qs);
    const botRaw = isRecord(data.bot) ? data.bot : {};
    const messagesRaw = Array.isArray(data.messages) ? data.messages : [];
    const assignmentsRaw = Array.isArray(data.assignments) ? data.assignments : [];
    return {
      bot: {
        bot_id: text(botRaw.bot_id) || id,
        name: text(botRaw.name) || id,
        role: text(botRaw.role),
        color: text(botRaw.color) || '#6366f1',
        specialties: toStringList(botRaw.specialties),
      },
      session_id: text(data.session_id) || 'sess_bot_' + id,
      messages: messagesRaw.map(toBotDmMessage).filter((m): m is BotDmMessage => m !== null),
      assignments: assignmentsRaw.filter(isRecord),
      running: isRecord(data.running) ? data.running : null,
    };
  }

  /** G1/H22: send a 1-on-1 direct message to a specialist bot (POST /v1/bots/{bot_id}/chat). */
  async sendBotDm(botId: string, input: BotDmSendInput): Promise<BotDmSendResult> {
    const id = botId.trim();
    if (!id) throw new GatewayHttpError('Bot ID is required.', 400);
    const message = input.message.trim();
    if (!message) throw new GatewayHttpError('Message is required.', 400);
    const payload: Json = { message, mode: input.mode === 'consult' ? 'consult' : 'work' };
    if (input.title?.trim()) payload.title = input.title.trim();
    if (input.assignment_id?.trim()) payload.assignment_id = input.assignment_id.trim();
    if (typeof input.rework === 'boolean') payload.rework = input.rework;
    const data = await this.call<Json>('POST', '/v1/bots/' + encodeURIComponent(id) + '/chat', payload);
    return {
      ok: data.ok !== false,
      bot_id: text(data.bot_id) || id,
      session_id: text(data.session_id) || 'sess_bot_' + id,
      message_id: numOrNull(data.message_id),
      action: text(data.action) || 'dispatched',
      assignment_id: typeof data.assignment_id === 'string' && data.assignment_id ? data.assignment_id : undefined,
    };
  }

  async listAgentHistory(botId: string): Promise<BotExchangeRecord[]> {
    const data = await this.call<Json>('GET', '/v1/bots/' + encodeURIComponent(botId) + '/exchanges');
    if (!Array.isArray(data.exchanges)) throw new Error('Invalid handoff history');
    return data.exchanges.map(toBotExchangeRecord).filter((row): row is BotExchangeRecord => row !== null);
  }

  /** G1/H22: list direct bot-to-bot exchanges between two bots (GET /v1/bots/{bot_id}/exchanges/{peer_id}). */
  async listBotExchanges(botId: string, peerId: string, opts?: { limit?: number }): Promise<BotPairExchangesResult> {
    const a = botId.trim();
    const b = peerId.trim();
    if (!a || !b) throw new GatewayHttpError('Both bot ID and peer bot ID are required.', 400);
    const qs = opts?.limit && opts.limit > 0 ? '?limit=' + Math.min(200, Math.floor(opts.limit)) : '';
    const data = await this.call<Json>('GET', '/v1/bots/' + encodeURIComponent(a) + '/exchanges/' + encodeURIComponent(b) + qs);
    const raw = Array.isArray(data.exchanges) ? data.exchanges : [];
    const exchanges = raw.map(toBotExchangeRecord).filter((r): r is BotExchangeRecord => r !== null);
    return { exchanges, count: num(data.count) ?? exchanges.length };
  }

  /** G1/H22: send a direct bot-to-bot message (POST /v1/bots/message). */
  async sendBotMessage(input: BotExchangeSendInput): Promise<BotExchangeSendResult> {
    const target = input.target_bot_id.trim();
    if (!target) throw new GatewayHttpError('Target bot ID is required.', 400);
    const content = input.text.trim();
    if (!content) throw new GatewayHttpError('Message text is required.', 400);
    const payload: Json = {
      source_bot_id: (input.source_bot_id || 'chief').trim() || 'chief',
      target_bot_id: target,
      text: content,
      dispatch: input.dispatch !== false,
      wait: input.wait === true,
    };
    const data = await this.call<Json>('POST', '/v1/bots/message', payload);
    return {
      ok: data.ok !== false,
      exchange: toBotExchangeRecord(data.exchange ?? data),
      raw: isRecord(data) ? data : {},
    };
  }

  /** List authorized remote hosts (GET /v1/remote/hosts). */
  async listRemoteHosts(): Promise<RemoteHostRecord[]> {
    const data = await this.call<Json>('GET', '/v1/remote/hosts');
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to list remote hosts.', 400);
    }
    return Array.isArray(data.hosts)
      ? data.hosts.map(toRemoteHostRecord).filter((h): h is RemoteHostRecord => h !== null)
      : [];
  }

  /** G9: list local credential vault entries and summary (GET /v1/vault/entries). */
  async listVaultEntries(opts?: {
    kind?: VaultEntryKind;
    site_domain?: string;
    q?: string;
    tag?: string;
  }): Promise<VaultEntriesResult> {
    const params = new URLSearchParams();
    if (opts?.kind) params.set('kind', opts.kind);
    if (opts?.site_domain && opts.site_domain.trim()) params.set('site_domain', opts.site_domain.trim());
    if (opts?.q && opts.q.trim()) params.set('q', opts.q.trim());
    if (opts?.tag && opts.tag.trim()) params.set('tag', opts.tag.trim());
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/vault/entries' + (qs ? '?' + qs : ''));
    const raw = Array.isArray(data.entries) ? data.entries : [];
    const entries = raw.map(toVaultEntryRecord).filter((r): r is VaultEntryRecord => r !== null);
    return { entries, summary: toVaultSummary(data.summary, entries) };
  }

  /** G9: fetch one credential vault entry metadata record (GET /v1/vault/entries/{entry_id}). */
  async getVaultEntry(entryId: string): Promise<VaultEntryRecord> {
    const id = entryId.trim();
    if (!id) throw new GatewayHttpError('Vault entry ID is required.', 400);
    const data = await this.call<Json>('GET', '/v1/vault/entries/' + encodeURIComponent(id));
    const entry = toVaultEntryRecord(data.entry);
    if (!entry) throw new GatewayHttpError('Invalid vault entry payload.', 502);
    return entry;
  }

  /** G9: create a credential vault entry (POST /v1/vault/entries). */
  async createVaultEntry(input: VaultEntryCreateInput): Promise<VaultEntryRecord> {
    const label = input.label.trim();
    if (!label) throw new GatewayHttpError('Vault entry label is required.', 400);
    const secrets: Record<string, string> = {};
    for (const [k, v] of Object.entries(input.secrets || {})) {
      const key = k.trim();
      if (key && typeof v === 'string' && v.length > 0) secrets[key] = v;
    }
    if (Object.keys(secrets).length === 0) {
      throw new GatewayHttpError('At least one non-empty secret field is required.', 400);
    }
    const body: Json = { label, secrets };
    if (input.kind) body.kind = input.kind;
    if (input.site_domain !== undefined) body.site_domain = input.site_domain;
    if (input.username !== undefined) body.username = input.username;
    if (input.tags !== undefined) body.tags = input.tags;
    if (input.notes !== undefined) body.notes = input.notes;
    if (input.entry_id !== undefined && input.entry_id.trim()) body.entry_id = input.entry_id.trim();
    const data = await this.call<Json>('POST', '/v1/vault/entries', body);
    const entry = toVaultEntryRecord(data.entry);
    if (!entry) throw new GatewayHttpError('Invalid vault entry payload.', 502);
    return entry;
  }

  /** G9: update credential vault entry metadata or rotate secrets (PATCH /v1/vault/entries/{entry_id}). */
  async updateVaultEntry(entryId: string, patch: VaultEntryPatchInput): Promise<VaultEntryRecord> {
    const id = entryId.trim();
    if (!id) throw new GatewayHttpError('Vault entry ID is required.', 400);
    const body: Json = {};
    if (patch.label !== undefined) body.label = patch.label;
    if (patch.kind !== undefined) body.kind = patch.kind;
    if (patch.secrets !== undefined) body.secrets = patch.secrets;
    if (patch.site_domain !== undefined) body.site_domain = patch.site_domain;
    if (patch.username !== undefined) body.username = patch.username;
    if (patch.tags !== undefined) body.tags = patch.tags;
    if (patch.notes !== undefined) body.notes = patch.notes;
    const data = await this.call<Json>('PATCH', '/v1/vault/entries/' + encodeURIComponent(id), body);
    const entry = toVaultEntryRecord(data.entry);
    if (!entry) throw new GatewayHttpError('Invalid vault entry payload.', 502);
    return entry;
  }

  /** G9: delete a credential vault entry (DELETE /v1/vault/entries/{entry_id}). */
  async deleteVaultEntry(entryId: string): Promise<{ entry_id: string; deleted: boolean }> {
    const id = entryId.trim();
    if (!id) throw new GatewayHttpError('Vault entry ID is required.', 400);
    const data = await this.call<Json>('DELETE', '/v1/vault/entries/' + encodeURIComponent(id));
    return { entry_id: text(data.entry_id) || id, deleted: data.deleted === true };
  }

  /** G9: list masked secret requests and summary (GET /v1/vault/requests). */
  async listVaultRequests(opts?: {
    status?: VaultRequestStatus;
    limit?: number;
  }): Promise<VaultRequestsResult> {
    const params = new URLSearchParams();
    if (opts?.status) params.set('status', opts.status);
    if (opts?.limit !== undefined) params.set('limit', String(opts.limit));
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/vault/requests' + (qs ? '?' + qs : ''));
    const raw = Array.isArray(data.requests) ? data.requests : [];
    const requests = raw.map(toVaultRequestRecord).filter((r): r is VaultRequestRecord => r !== null);
    return { requests, summary: toVaultSummary(data.summary, []) };
  }

  /** G9: fetch one masked secret request (GET /v1/vault/requests/{request_id}). */
  async getVaultRequest(requestId: string): Promise<VaultRequestRecord> {
    const id = requestId.trim();
    if (!id) throw new GatewayHttpError('Vault request ID is required.', 400);
    const data = await this.call<Json>('GET', '/v1/vault/requests/' + encodeURIComponent(id));
    const req = toVaultRequestRecord(data.request);
    if (!req) throw new GatewayHttpError('Invalid vault request payload.', 502);
    return req;
  }

  /** G9: create a masked secret request (POST /v1/vault/requests). */
  async createVaultRequest(input: VaultRequestCreateInput): Promise<VaultRequestRecord> {
    const label = input.label.trim();
    if (!label) throw new GatewayHttpError('Vault request label is required.', 400);
    const body: Json = { label };
    if (input.kind) body.kind = input.kind;
    if (input.site_domain !== undefined) body.site_domain = input.site_domain;
    if (input.reason !== undefined) body.reason = input.reason;
    if (input.requested_by !== undefined) body.requested_by = input.requested_by;
    if (input.session_id !== undefined) body.session_id = input.session_id;
    if (input.fields !== undefined) body.fields = input.fields;
    if (input.expires_in_seconds !== undefined) body.expires_in_seconds = input.expires_in_seconds;
    const data = await this.call<Json>('POST', '/v1/vault/requests', body);
    const req = toVaultRequestRecord(data.request);
    if (!req) throw new GatewayHttpError('Invalid vault request payload.', 502);
    return req;
  }

  /** G9: fulfill a pending masked secret request (POST /v1/vault/requests/{request_id}/fulfill). */
  async fulfillVaultRequest(requestId: string, input: VaultRequestFulfillInput): Promise<VaultRequestFulfillResult> {
    const id = requestId.trim();
    if (!id) throw new GatewayHttpError('Vault request ID is required.', 400);
    const secrets: Record<string, string> = {};
    for (const [k, v] of Object.entries(input.secrets || {})) {
      const key = k.trim();
      if (key && typeof v === 'string' && v.length > 0) secrets[key] = v;
    }
    if (Object.keys(secrets).length === 0) {
      throw new GatewayHttpError('At least one non-empty secret value is required to fulfill the request.', 400);
    }
    const body: Json = { secrets };
    if (input.username !== undefined) body.username = input.username;
    if (input.label !== undefined) body.label = input.label;
    if (input.tags !== undefined) body.tags = input.tags;
    if (input.notes !== undefined) body.notes = input.notes;
    const data = await this.call<Json>('POST', '/v1/vault/requests/' + encodeURIComponent(id) + '/fulfill', body);
    const request = toVaultRequestRecord(data.request);
    const entry = toVaultEntryRecord(data.entry);
    if (!request || !entry) throw new GatewayHttpError('Invalid vault fulfill payload.', 502);
    return { request, entry };
  }

  /** G9: deny a pending masked secret request (POST /v1/vault/requests/{request_id}/deny). */
  async denyVaultRequest(requestId: string, note = ''): Promise<VaultRequestRecord> {
    const id = requestId.trim();
    if (!id) throw new GatewayHttpError('Vault request ID is required.', 400);
    const data = await this.call<Json>('POST', '/v1/vault/requests/' + encodeURIComponent(id) + '/deny', { note });
    const req = toVaultRequestRecord(data.request);
    if (!req) throw new GatewayHttpError('Invalid vault request payload.', 502);
    return req;
  }

  /** G9: list recent vault audit events (GET /v1/vault/audit). */
  async listVaultAudit(opts?: { limit?: number }): Promise<VaultAuditEvent[]> {
    const params = new URLSearchParams();
    if (opts?.limit !== undefined) params.set('limit', String(opts.limit));
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/vault/audit' + (qs ? '?' + qs : ''));
    const raw = Array.isArray(data.events) ? data.events : [];
    return raw.map(toVaultAuditEvent).filter((e): e is VaultAuditEvent => e !== null);
  }

  /** Slice 4: plan an objective DAG (preview in plan/chat mode, enqueue in agent mode). */
  async planObjective(input: ObjectivePlanInput): Promise<ObjectivePlanResult> {
    const objective = (input.objective || '').trim();
    const hasSteps = Array.isArray(input.steps) && input.steps.length > 0;
    if (!objective && !hasSteps) {
      throw new Error('Objective text or steps are required.');
    }
    const payload: Json = { objective };
    if (input.title !== undefined && input.title.trim()) payload.title = input.title.trim();
    if (input.objective_id !== undefined && input.objective_id.trim()) payload.objective_id = input.objective_id.trim();
    if (input.mode !== undefined) payload.mode = input.mode;
    if (input.cleared_tiers !== undefined) payload.cleared_tiers = input.cleared_tiers;
    if (input.steps !== undefined) payload.steps = input.steps;
    const data = await this.call<Json>('POST', '/v1/autonomy/objectives/plan', payload);
    const plan = toObjectivePlanRecord(data.plan);
    if (!plan) throw new Error('Malformed objective plan response.');
    const rawItems = Array.isArray(data.items) ? data.items : [];
    const items = rawItems.map(toTaskBoardItem).filter((it): it is TaskBoardItem => it !== null);
    const rollup = data.rollup ? toObjectiveRollup(data.rollup) : null;
    return {
      mode: text(data.mode) || input.mode || 'agent',
      enqueued: data.enqueued === true,
      objective_id: text(data.objective_id).trim() || plan.objective_id,
      plan,
      items,
      rollup,
    };
  }

  /** Slice 4: list single status roll-ups for objectives. */
  async listObjectives(opts?: { limit?: number }): Promise<ObjectiveRollup[]> {
    const params = new URLSearchParams();
    if (opts?.limit !== undefined) params.set('limit', String(opts.limit));
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/autonomy/objectives' + (qs ? '?' + qs : ''));
    const raw = Array.isArray(data.objectives) ? data.objectives : [];
    return raw.map(toObjectiveRollup).filter((r): r is ObjectiveRollup => r !== null);
  }

  /** Slice 4: fetch one objective's single status roll-up. */
  async getObjectiveRollup(objectiveId: string): Promise<ObjectiveRollup> {
    const id = objectiveId.trim();
    if (!id) throw new Error('Objective id is required.');
    const data = await this.call<Json>('GET', '/v1/autonomy/objectives/' + encodeURIComponent(id) + '/rollup');
    const rollup = toObjectiveRollup(data.rollup);
    if (!rollup) throw new Error('Malformed objective rollup response.');
    return rollup;
  }

  /** Slice 4: re-evaluate waiting objective steps against permission-tier gate. */
  async advanceObjectiveGate(
    objectiveId: string,
    opts?: { cleared_tiers?: PermissionTier[] },
  ): Promise<ObjectiveAdvanceResult> {
    const id = objectiveId.trim();
    if (!id) throw new Error('Objective id is required.');
    const payload: Json = {};
    if (opts?.cleared_tiers !== undefined) payload.cleared_tiers = opts.cleared_tiers;
    const data = await this.call<Json>('POST', '/v1/autonomy/objectives/' + encodeURIComponent(id) + '/advance', payload);
    const rollup = toObjectiveRollup(data.rollup);
    if (!rollup) throw new Error('Malformed objective advance response.');
    return {
      mutated_count: num(data.mutated_count) ?? 0,
      rollup,
    };
  }

  /** List proposed/running TaskBoard work plans (GET /v1/autonomy/board/plans). */
  async listWorkPlans(): Promise<WorkPlanProposal[]> {
    const data = await this.call<Json>('GET', '/v1/autonomy/board/plans');
    const raw = Array.isArray(data.plans) ? data.plans : [];
    const out: WorkPlanProposal[] = [];
    for (const entry of raw) {
      if (!isRecord(entry)) continue;
      const id = text(entry.id).trim();
      const title = text(entry.title).trim();
      if (!id || !title) continue;
      const src = isRecord(entry.source) ? entry.source : null;
      const rawItems = Array.isArray(entry.items) ? entry.items : [];
      const items = rawItems
        .filter(isRecord)
        .map((it) => ({
          key: text(it.key).trim() || text(it.title).trim(),
          title: text(it.title).trim() || text(it.key).trim(),
          forBot: text(it.for_bot).trim() || undefined,
          brief: text(it.brief).trim() || undefined,
        }))
        .filter((it) => Boolean(it.title));
      out.push({
        id,
        title,
        reason: text(entry.reason).trim() || undefined,
        state: text(entry.state).trim() || 'suggested',
        sessionId: src ? text(src.session_id).trim() || undefined : undefined,
        items,
        itemIds: Array.isArray(entry.item_ids) ? entry.item_ids.map((v) => text(v).trim()).filter(Boolean) : undefined,
        createdAt: num(entry.created_at) ?? undefined,
      });
    }
    return out;
  }

  /** Move a TaskBoard work plan: run (Proceed), dismiss, pause, or cancel. */
  async moveWorkPlan(
    planId: string,
    move: 'run' | 'dismiss' | 'pause' | 'cancel',
  ): Promise<WorkPlanProposal | null> {
    const id = planId.trim();
    if (!id) throw new Error('Plan id is required.');
    const data = await this.call<Json>('POST', '/v1/autonomy/board/plans/' + encodeURIComponent(id), { move });
    const entry = isRecord(data.plan) ? data.plan : null;
    if (!entry) return null;
    const src = isRecord(entry.source) ? entry.source : null;
    const rawItems = Array.isArray(entry.items) ? entry.items : [];
    return {
      id: text(entry.id).trim() || id,
      title: text(entry.title).trim() || 'Work plan',
      reason: text(entry.reason).trim() || undefined,
      state: text(entry.state).trim() || move,
      sessionId: src ? text(src.session_id).trim() || undefined : undefined,
      items: rawItems
        .filter(isRecord)
        .map((it) => ({
          key: text(it.key).trim() || text(it.title).trim(),
          title: text(it.title).trim() || text(it.key).trim(),
          forBot: text(it.for_bot).trim() || undefined,
          brief: text(it.brief).trim() || undefined,
        }))
        .filter((it) => Boolean(it.title)),
      itemIds: Array.isArray(entry.item_ids) ? entry.item_ids.map((v) => text(v).trim()).filter(Boolean) : undefined,
      createdAt: num(entry.created_at) ?? undefined,
    };
  }

  /** List canonical slash commands & skills from the Gateway SSOT (GET /v1/commands). */
  async listSlashCommands(): Promise<SlashCommandSpec[]> {
    const data = await this.call<Json>('GET', '/v1/commands');
    const raw = Array.isArray(data.commands) ? data.commands : [];
    const seen = new Set<string>();
    const out: SlashCommandSpec[] = [];
    for (const item of raw) {
      if (!isRecord(item)) continue;
      const name = text(item.name).trim().replace(/^\/+/, '');
      const key = name.toLowerCase();
      if (!name || seen.has(key)) continue;
      seen.add(key);
      out.push({
        name,
        usage: text(item.usage).trim() || `/${name}`,
        summary: text(item.summary).trim() || text(item.description).trim(),
        kind: text(item.kind).trim() || text(item.category).trim() || 'workflow',
        ...(typeof item.takes_args === 'boolean' ? { takesArgs: item.takes_args } : {}),
      });
    }
    return out;
  }

  /** Inspect effective interactive mode ('agent' | 'plan' | 'chat') for a session (GET /v1/sessions/{id}/mode). */
  async getSessionMode(sessionId: string): Promise<SessionModeInfo> {
    const sid = sessionId.trim();
    const data = await this.call<Json>('GET', `/v1/sessions/${encodeURIComponent(sid)}/mode`);
    const rawMode = text(data.mode).trim().toLowerCase();
    const mode: SessionInteractiveMode = rawMode === 'plan' || rawMode === 'chat' ? rawMode : 'agent';
    return {
      sessionId: text(data.session_id) || sid,
      mode,
      override: data.override === true,
      ...(typeof data.global_mode === 'string' ? { globalMode: data.global_mode } : {}),
    };
  }

  /** Switch per-session interactive mode ('agent' | 'plan' | 'chat' | 'default') (POST /v1/sessions/{id}/mode). */
  async setSessionMode(sessionId: string, mode: SessionInteractiveMode | 'default'): Promise<SessionModeInfo> {
    const sid = sessionId.trim();
    const data = await this.call<Json>('POST', `/v1/sessions/${encodeURIComponent(sid)}/mode`, { mode });
    const rawMode = text(data.mode).trim().toLowerCase();
    const resolved: SessionInteractiveMode = rawMode === 'plan' || rawMode === 'chat' ? rawMode : 'agent';
    return {
      sessionId: text(data.session_id) || sid,
      mode: resolved,
      override: data.override === true,
      ...(typeof data.global_mode === 'string' ? { globalMode: data.global_mode } : {}),
    };
  }

  /** List discovered skills for inline `/<skill>` slash autocomplete (GET /v1/skills). */
  async listSkillCommands(): Promise<SlashSkillEntry[]> {
    const data = await this.call<Json>('GET', '/v1/skills');
    const raw = Array.isArray(data.skills) ? data.skills : [];
    const seen = new Set<string>();
    const out: SlashSkillEntry[] = [];
    for (const item of raw) {
      if (!isRecord(item)) continue;
      const name = text(item.name).trim();
      const key = name.toLowerCase();
      if (!name || seen.has(key)) continue;
      seen.add(key);
      out.push({
        name,
        description: text(item.description).trim() || undefined,
        source: text(item.source).trim() || undefined,
      });
    }
    return out;
  }

  /** G10/H28: inspect local Chromium worker status without spawning Chromium. */
  async getBrowserStatus(): Promise<BrowserStatusResult> {
    const data = await this.call<Json>('GET', '/v1/browser/status');
    return {
      local_only: data.local_only !== false,
      worker: toBrowserWorkerStatus(data.worker),
      session: data.session !== undefined ? toBrowserSessionStatus(data.session) ?? undefined : undefined,
    };
  }

  /** G10/H28: inspect local Chromium worker + session supervision status. */
  async getSessionBrowserStatus(sessionId: string): Promise<BrowserStatusResult> {
    const sid = sessionId.trim();
    if (!sid) throw new Error('Session id is required.');
    const data = await this.call<Json>('GET', '/v1/sessions/' + encodeURIComponent(sid) + '/browser/status');
    const session = toBrowserSessionStatus(data.session);
    if (!session) throw new Error('Malformed session browser status response.');
    return {
      local_only: data.local_only !== false,
      worker: toBrowserWorkerStatus(data.worker),
      session,
    };
  }

  /** G10/H28: mint an owner-local exact-URL browser grant on a dedicated tab. */
  async grantSupervisedBrowser(sessionId: string, input: BrowserGrantInput): Promise<BrowserGrantRecord> {
    const sid = sessionId.trim();
    if (!sid) throw new Error('Session id is required.');
    const url = (input.url || '').trim();
    if (!url) throw new Error('URL is required.');
    const payload: Json = { url };
    if (input.interactive !== undefined) payload.interactive = Boolean(input.interactive);
    const data = await this.call<Json>('POST', '/v1/sessions/' + encodeURIComponent(sid) + '/browser/grant', payload);
    const grant = toBrowserGrantRecord(data.grant);
    if (!grant) throw new Error('Malformed browser grant response.');
    return grant;
  }

  /** G10/H28: execute one supervised browser action on a granted tab. */
  async executeSupervisedBrowserAction(sessionId: string, input: BrowserActionInput): Promise<BrowserActionResult> {
    const sid = sessionId.trim();
    if (!sid) throw new Error('Session id is required.');
    const validActions: BrowserActionName[] = ['pause', 'resume', 'select', 'back', 'forward', 'reload', 'resize', 'open', 'observe', 'scroll', 'screenshot', 'click', 'type'];
    if (!validActions.includes(input.action)) {
      throw new Error('Action must be one of ' + validActions.join(', ') + '.');
    }
    const payload: Json = { action: input.action };
    if (input.page_id) payload.page_id = input.page_id;
    if (input.direction !== undefined) payload.direction = input.direction;
    if (input.selector !== undefined && input.selector.trim()) payload.selector = input.selector.trim();
    if (input.element !== undefined) payload.element = input.element;
    if (input.text !== undefined && input.text !== '') payload.text = input.text;
    const data = await this.call<Json>('POST', '/v1/sessions/' + encodeURIComponent(sid) + '/browser/action', payload);
    return toBrowserActionResult(data.result);
  }

  /** G10/H28: revoke one active browser grant and close its dedicated tab. */
  async revokeSupervisedBrowserGrant(sessionId: string, pageId: string): Promise<BrowserRevokeResult> {
    const sid = sessionId.trim();
    if (!sid) throw new Error('Session id is required.');
    const pid = pageId.trim();
    if (!pid) throw new Error('Page id is required.');
    const data = await this.call<Json>('POST', '/v1/sessions/' + encodeURIComponent(sid) + '/browser/revoke', { page_id: pid });
    const revoked = toBrowserRevokeResult(data.revoked);
    if (!revoked) throw new Error('Malformed browser revoke response.');
    return revoked;
  }

  /** G10/H28: visibly stop a session's supervised browser, latching it off and closing its tabs. */
  async stopSupervisedBrowser(sessionId: string): Promise<BrowserStopResult> {
    const sid = sessionId.trim();
    if (!sid) throw new Error('Session id is required.');
    const data = await this.call<Json>('POST', '/v1/sessions/' + encodeURIComponent(sid) + '/browser/stop', {});
    const stopped = toBrowserStopResult(data.stopped);
    if (!stopped) throw new Error('Malformed browser stop response.');
    return stopped;
  }

  /** P1-2/M4: inspect idle-restart drain status, delivery ledger stats, and runtime lock owner. */
  async getReliabilityStatus(): Promise<GatewayReliabilityStatus> {
    const data = await this.call<Json>('GET', '/v1/system/reliability');
    return {
      idle_restart: toIdleRestartStatus(data.idle_restart),
      delivery_ledger: toDeliveryLedgerStats(data.delivery_ledger),
      runtime_lock: toRuntimeLockOwner(data.runtime_lock),
    };
  }

  /** P1-2/M4: initiate a graceful idle-restart drain (handles 200 drained and 409 timed_out). */
  async requestRestartDrain(input?: RestartDrainInput): Promise<RestartDrainResult> {
    const payload: Json = {};
    if (typeof input?.reason === 'string' && input.reason.trim()) {
      payload.reason = input.reason.trim();
    }
    if (typeof input?.drain_timeout_seconds === 'number' && Number.isFinite(input.drain_timeout_seconds)) {
      payload.drain_timeout_seconds = input.drain_timeout_seconds;
    }
    const response = await this.fetchImpl(this.base + '/v1/system/restart/drain', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(payload),
    });
    let parsed: unknown = null;
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
    const data = isRecord(parsed) ? parsed : {};
    if (response.ok || (response.status === 409 && typeof data.drained === 'boolean')) {
      return {
        ok: data.ok === true,
        drained: data.drained === true,
        timed_out: data.timed_out === true,
        reason: text(data.reason, payload.reason ? String(payload.reason) : 'owner_http_drain'),
        elapsed_seconds: num(data.elapsed_seconds) ?? 0,
        remaining: toIdleRestartActiveMap(data.remaining),
        status: toIdleRestartStatus(data.status),
      };
    }
    const fallbackErr = 'Gateway HTTP ' + String(response.status);
    throw new GatewayHttpError(text(data.error, fallbackErr) || fallbackErr, response.status);
  }

  /** P1-2/M4: cancel an active or timed-out idle-restart drain. */
  async cancelRestartDrain(): Promise<RestartCancelResult> {
    const data = await this.call<Json>('POST', '/v1/system/restart/cancel', {});
    return {
      cancelled: data.cancelled === true,
      status: toIdleRestartStatus(data.status),
    };
  }

  /** P1-2/M4: list delivery ledger obligations and summary stats. */
  async listDeliveryLedger(query?: DeliveryLedgerQuery): Promise<DeliveryLedgerListResult> {
    const params = new URLSearchParams();
    if (query?.status) params.set('status', query.status);
    if (typeof query?.channel === 'string' && query.channel.trim()) params.set('channel', query.channel.trim());
    if (typeof query?.limit === 'number' && Number.isFinite(query.limit) && query.limit > 0) {
      params.set('limit', String(Math.floor(query.limit)));
    }
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/system/delivery-ledger' + (qs ? '?' + qs : ''));
    const obligations = (Array.isArray(data.obligations) ? data.obligations : [])
      .map(toDeliveryObligationRecord)
      .filter((item): item is DeliveryObligationRecord => item !== null);
    return {
      stats: toDeliveryLedgerStats(data.stats),
      obligations,
    };
  }

  /** P1-2/M4: recover crashed in-flight delivery obligations back to pending. */
  async recoverDeliveryLedger(owner?: string): Promise<DeliveryLedgerRecoverResult> {
    const payload: Json = {};
    if (typeof owner === 'string' && owner.trim()) payload.owner = owner.trim();
    const data = await this.call<Json>('POST', '/v1/system/delivery-ledger/recover', payload);
    return {
      recovered: num(data.recovered) ?? 0,
      stats: toDeliveryLedgerStats(data.stats),
    };
  }

  /** Create and acquire a new isolated Git worktree lease for a repo/session (POST /v1/system/worktrees). */
  async acquireWorktree(input: { repo: string; name?: string; base_ref?: string; session_id?: string }): Promise<WorktreeLease> {
    const data = await this.call<Json>('POST', '/v1/system/worktrees', {
      repo: input.repo,
      ...(input.name ? { name: input.name } : {}),
      ...(input.base_ref ? { base_ref: input.base_ref } : {}),
      ...(input.session_id ? { session_id: input.session_id } : {}),
    });
    const lease = toWorktreeLease(data.lease);
    if (!lease) {
      throw new GatewayHttpError('Malformed worktree lease response.', 500);
    }
    return lease;
  }

  /** Inspect Git branch and dirty files for a repo path (GET /v1/git/status). */
  async getGitStatus(repo?: string): Promise<{ ok: boolean; repo: string; branch: string; dirty_count: number; files: Array<{ status: string; path: string }> }> {
    const qs = repo && repo.trim() ? '?repo=' + encodeURIComponent(repo.trim()) : '';
    const data = await this.call<Json>('GET', '/v1/git/status' + qs);
    const files = Array.isArray(data.files)
      ? data.files.filter(isRecord).map((f) => ({ status: text(f.status), path: text(f.path) }))
      : [];
    return {
      ok: data.ok !== false,
      repo: text(data.repo),
      branch: text(data.branch),
      dirty_count: num(data.dirty_count) ?? files.length,
      files,
    };
  }

  /** List local Git branches for a repo path (GET /v1/git/branches). */
  async listGitBranches(repo?: string): Promise<{ ok: boolean; repo: string; branches: Array<{ current: boolean; name: string; sha: string; subject: string }> }> {
    const qs = repo && repo.trim() ? '?repo=' + encodeURIComponent(repo.trim()) : '';
    const data = await this.call<Json>('GET', '/v1/git/branches' + qs);
    const branches = Array.isArray(data.branches)
      ? data.branches
          .filter(isRecord)
          .map((b) => ({
            current: Boolean(b.current),
            name: text(b.name),
            sha: text(b.sha),
            subject: text(b.subject),
          }))
          .filter((b) => Boolean(b.name))
      : [];
    return { ok: data.ok !== false, repo: text(data.repo), branches };
  }

  /** Switch the active Git branch in a repo checkout (POST /v1/git/branch/switch). */
  async switchGitBranch(repo: string, branch: string): Promise<{ ok: boolean; branch: string; output?: string; error?: string }> {
    const data = await this.call<Json>('POST', '/v1/git/branch/switch', { repo, branch });
    return {
      ok: data.ok === true,
      branch: text(data.branch, branch),
      output: typeof data.output === 'string' ? data.output : undefined,
      error: typeof data.error === 'string' ? data.error : undefined,
    };
  }

  /** P1-6: list worktree pool leases and per-state summary counts. */
  async listWorktrees(query?: WorktreeListQuery): Promise<WorktreeListResult> {
    const params = new URLSearchParams();
    if (query?.state) params.set('state', query.state);
    if (typeof query?.repo === 'string' && query.repo.trim()) params.set('repo', query.repo.trim());
    if (typeof query?.limit === 'number' && Number.isFinite(query.limit) && query.limit > 0) {
      params.set('limit', String(Math.floor(query.limit)));
    }
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/system/worktrees' + (qs ? '?' + qs : ''));
    const leases = (Array.isArray(data.leases) ? data.leases : [])
      .map(toWorktreeLease)
      .filter((item): item is WorktreeLease => item !== null);
    return {
      base_dir: text(data.base_dir),
      db_path: text(data.db_path),
      total: num(data.total) ?? leases.length,
      counts: toWorktreeCounts(data.counts),
      leases,
    };
  }

  /** P1-6: inspect a single worktree lease and optional working-tree diff. */
  async getWorktree(leaseId: string, query?: WorktreeDetailQuery): Promise<WorktreeDetailResult> {
    const id = encodeURIComponent(leaseId.trim());
    const params = new URLSearchParams();
    if (query?.include_diff) params.set('include_diff', '1');
    if (typeof query?.max_chars === 'number' && Number.isFinite(query.max_chars) && query.max_chars > 0) {
      params.set('max_chars', String(Math.floor(query.max_chars)));
    }
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/system/worktrees/' + id + (qs ? '?' + qs : ''));
    const lease = toWorktreeLease(data.lease);
    if (!lease) {
      throw new GatewayHttpError('Malformed worktree lease response.', 500);
    }
    const out: WorktreeDetailResult = { lease };
    if (typeof data.diff === 'string') {
      out.diff = data.diff;
    }
    return out;
  }

  /** P1-6: create a crash-safe synthetic snapshot commit for a worktree lease. */
  async snapshotWorktree(leaseId: string, message?: string): Promise<WorktreeSnapshotResult> {
    const id = encodeURIComponent(leaseId.trim());
    const payload: Json = {};
    if (typeof message === 'string' && message.trim()) {
      payload.message = message.trim();
    }
    const data = await this.call<Json>('POST', '/v1/system/worktrees/' + id + '/snapshot', payload);
    return {
      lease_id: text(data.lease_id, leaseId.trim()),
      snapshot_ref: text(data.snapshot_ref),
      lease: toWorktreeLease(data.lease),
    };
  }

  /** P1-6: restore a snapshotted worktree lease back into an active worktree. */
  async restoreWorktree(leaseId: string, ownerRun?: string): Promise<WorktreeRestoreResult> {
    const id = encodeURIComponent(leaseId.trim());
    const payload: Json = {};
    if (typeof ownerRun === 'string' && ownerRun.trim()) {
      payload.owner_run = ownerRun.trim();
    }
    const data = await this.call<Json>('POST', '/v1/system/worktrees/' + id + '/restore', payload);
    const lease = toWorktreeLease(data.lease);
    if (!lease) {
      throw new GatewayHttpError('Malformed restored worktree lease response.', 500);
    }
    return { lease };
  }

  /** P1-6: merge a worktree lease back (handles 200 merged and 409 structured conflict payload). */
  async mergeBackWorktree(leaseId: string, input?: WorktreeMergeInput): Promise<WorktreeMergeResponse> {
    const id = encodeURIComponent(leaseId.trim());
    const payload: Json = {};
    if (input?.strategy) {
      payload.strategy = input.strategy;
    }
    if (typeof input?.target_ref === 'string' && input.target_ref.trim()) {
      payload.target_ref = input.target_ref.trim();
    }
    const response = await this.fetchImpl(this.base + '/v1/system/worktrees/' + id + '/merge-back', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(payload),
    });
    let parsed: unknown = null;
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
    const data = isRecord(parsed) ? parsed : {};
    if (response.ok || (response.status === 409 && isRecord(data.result))) {
      const result = toWorktreeMergeResult(data.result, input?.strategy ?? 'cherry-pick');
      return {
        ok: data.ok === true && result.ok,
        result,
        lease: toWorktreeLease(data.lease),
      };
    }
    const fallbackErr = 'Gateway HTTP ' + String(response.status);
    throw new GatewayHttpError(text(data.error, fallbackErr) || fallbackErr, response.status);
  }

  /** P1-6: release a worktree lease, optionally discarding changes or deleting its branch. */
  async releaseWorktree(leaseId: string, input?: WorktreeReleaseInput): Promise<WorktreeReleaseResponse> {
    const id = encodeURIComponent(leaseId.trim());
    const payload: Json = {};
    if (typeof input?.discard === 'boolean') payload.discard = input.discard;
    if (typeof input?.delete_branch === 'boolean') payload.delete_branch = input.delete_branch;
    const data = await this.call<Json>('POST', '/v1/system/worktrees/' + id + '/release', payload);
    return {
      outcome: toWorktreeReleaseOutcome(data.outcome, leaseId.trim()),
      lease: toWorktreeLease(data.lease),
    };
  }

  /** P1-6: garbage-collect idle or excess worktree leases. */
  async gcWorktrees(input?: WorktreeGcInput): Promise<WorktreeGcResult> {
    const payload: Json = {};
    if (typeof input?.idle_days === 'number' && Number.isFinite(input.idle_days)) {
      payload.idle_days = input.idle_days;
    }
    if (typeof input?.keep_max === 'number' && Number.isFinite(input.keep_max)) {
      payload.keep_max = Math.floor(input.keep_max);
    }
    const data = await this.call<Json>('POST', '/v1/system/worktrees/gc', payload);
    const removedIds = toStringList(data.removed_ids);
    return {
      removed_ids: removedIds,
      removed_count: num(data.removed_count) ?? removedIds.length,
    };
  }

  /** P1-1/M1: list assignments with durable resume specs, filters, and summary counts. */
  async listSubagentResumes(query?: SubagentResumeListQuery): Promise<SubagentResumeListResult> {
    const params = new URLSearchParams();
    if (typeof query?.status === 'string' && query.status.trim()) params.set('status', query.status.trim());
    if (query?.resumable_only) params.set('resumable_only', '1');
    if (query?.with_schema) params.set('with_schema', '1');
    if (query?.with_worktree) params.set('with_worktree', '1');
    if (typeof query?.limit === 'number' && Number.isFinite(query.limit) && query.limit > 0) {
      params.set('limit', String(Math.floor(query.limit)));
    }
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/system/subagents/resume' + (qs ? '?' + qs : ''));
    const items = (Array.isArray(data.items) ? data.items : [])
      .map(toSubagentResumeItem)
      .filter((item): item is SubagentResumeItem => item !== null);
    return {
      total: num(data.total) ?? items.length,
      counts: toSubagentResumeCounts(data.counts),
      items,
    };
  }

  /** P1-1/M1: inspect a single assignment resume spec with optional effective brief and event log. */
  async getSubagentResume(
    assignmentId: string,
    query?: SubagentResumeDetailQuery,
  ): Promise<SubagentResumeDetailResult> {
    const id = encodeURIComponent(assignmentId.trim());
    const params = new URLSearchParams();
    if (query?.include_brief) params.set('include_brief', '1');
    if (query?.include_events) params.set('include_events', '1');
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/system/subagents/resume/' + id + (qs ? '?' + qs : ''));
    const assignment = toSubagentResumeAssignment(data.assignment);
    if (!assignment) {
      throw new GatewayHttpError('Malformed subagent resume detail response.', 500);
    }
    const out: SubagentResumeDetailResult = {
      assignment,
      resume_spec: toSubagentResumeSpec(data.resume_spec),
      continuable: Boolean(data.continuable),
    };
    if (typeof data.brief === 'string') out.brief = data.brief;
    if (Array.isArray(data.events)) {
      out.events = data.events
        .map(toSubagentResumeEvent)
        .filter((ev): ev is SubagentResumeEvent => ev !== null);
    }
    return out;
  }

  /** P1-1/M1: configure output-schema contract, worktree retention, and auto-resume policy. */
  async setSubagentResumeSpec(
    assignmentId: string,
    input: SubagentResumeSpecInput,
  ): Promise<SubagentResumeSpecResult> {
    const id = encodeURIComponent(assignmentId.trim());
    const body: Json = {};
    if (input.output_schema !== undefined) body.output_schema = input.output_schema;
    if (typeof input.max_schema_retries === 'number' && Number.isFinite(input.max_schema_retries)) {
      body.max_schema_retries = Math.max(0, Math.floor(input.max_schema_retries));
    }
    if (typeof input.keeps_worktree === 'boolean') body.keeps_worktree = input.keeps_worktree;
    if (typeof input.worktree_path === 'string') body.worktree_path = input.worktree_path;
    if (typeof input.worktree_lease_id === 'string') body.worktree_lease_id = input.worktree_lease_id;
    if (typeof input.auto_resume_enabled === 'boolean') body.auto_resume_enabled = input.auto_resume_enabled;
    if (typeof input.max_auto_resumes === 'number' && Number.isFinite(input.max_auto_resumes)) {
      body.max_auto_resumes = Math.max(0, Math.floor(input.max_auto_resumes));
    }
    const data = await this.call<Json>('POST', '/v1/system/subagents/resume/' + id + '/spec', body);
    return {
      assignment_id: text(data.assignment_id) || assignmentId.trim(),
      resume_spec: toSubagentResumeSpec(data.resume_spec),
    };
  }

  /** P1-1/M1: persist an incremental progress checkpoint on a subagent assignment. */
  async checkpointSubagent(
    assignmentId: string,
    input: SubagentCheckpointInput,
  ): Promise<SubagentResumeSpecResult> {
    const id = encodeURIComponent(assignmentId.trim());
    const body: Json = {
      step: Math.max(0, Math.floor(input.step)),
    };
    if (typeof input.summary === 'string') body.summary = input.summary;
    if (Array.isArray(input.artifacts)) body.artifacts = input.artifacts;
    if (input.evidence && typeof input.evidence === 'object') body.evidence = input.evidence;
    const data = await this.call<Json>('POST', '/v1/system/subagents/resume/' + id + '/checkpoint', body);
    return {
      assignment_id: text(data.assignment_id) || assignmentId.trim(),
      resume_spec: toSubagentResumeSpec(data.resume_spec),
    };
  }

  /** P1-1/M1: record a resumable stop/pause while preserving worktree retention metadata. */
  async stopSubagentResume(
    assignmentId: string,
    input?: SubagentResumeStopInput,
  ): Promise<SubagentResumeStopResult> {
    const id = encodeURIComponent(assignmentId.trim());
    const body: Json = {};
    if (typeof input?.reason === 'string' && input.reason.trim()) body.reason = input.reason.trim();
    if (typeof input?.keeps_worktree === 'boolean') body.keeps_worktree = input.keeps_worktree;
    if (typeof input?.pause === 'boolean') body.pause = input.pause;
    const data = await this.call<Json>('POST', '/v1/system/subagents/resume/' + id + '/stop', body);
    return {
      assignment_id: text(data.assignment_id) || assignmentId.trim(),
      status: text(data.status) || 'unknown',
      keeps_worktree: Boolean(data.keeps_worktree),
      worktree_path: text(data.worktree_path),
      worktree_lease_id: text(data.worktree_lease_id),
    };
  }

  /** P1-1/M1: durably continue a paused, completed, or failed subagent (returns structured 409 when non-continuable). */
  async continueSubagent(
    assignmentId: string,
    input?: SubagentContinueInput,
  ): Promise<SubagentContinueResult> {
    const id = encodeURIComponent(assignmentId.trim());
    const body: Json = {};
    if (typeof input?.instruction === 'string') body.instruction = input.instruction;
    if (typeof input?.reset_schema_retries === 'boolean') {
      body.reset_schema_retries = input.reset_schema_retries;
    }
    if (typeof input?.requester === 'string' && input.requester.trim()) {
      body.requester = input.requester.trim();
    }
    if (typeof input?.dispatch === 'boolean') body.dispatch = input.dispatch;
    const response = await this.fetchImpl(this.base + '/v1/system/subagents/resume/' + id + '/continue', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(body),
    });
    const textBody = await response.text();
    let parsed: Json | null = null;
    try {
      const raw = textBody ? JSON.parse(textBody) : {};
      parsed = raw && typeof raw === 'object' ? (raw as Json) : null;
    } catch {
      parsed = null;
    }
    if (!response.ok && response.status !== 409) {
      const msg = (parsed && text(parsed.error)) || textBody || response.statusText || 'Request failed';
      throw new GatewayHttpError(msg, response.status);
    }
    const data = parsed ?? {};
    const out: SubagentContinueResult = {
      ok: Boolean(data.ok),
      assignment_id: text(data.assignment_id) || assignmentId.trim(),
      status: text(data.status) || 'unknown',
    };
    const continuations = num(data.continuations); if (continuations !== null) out.continuations = continuations;
    if (typeof data.keeps_worktree === 'boolean') out.keeps_worktree = data.keeps_worktree;
    if (typeof data.worktree_path === 'string') out.worktree_path = data.worktree_path;
    if (typeof data.worktree_lease_id === 'string') out.worktree_lease_id = data.worktree_lease_id;
    if (typeof data.brief === 'string') out.brief = data.brief;
    if (typeof data.dispatched === 'boolean') out.dispatched = data.dispatched;
    if (typeof data.dispatch_error === 'string') out.dispatch_error = data.dispatch_error;
    if (typeof data.error === 'string') out.error = data.error;
    return out;
  }

  /** P1-1/M1: validate output against output_schema and settle or schedule retry (returns structured 422 on exhausted retries). */
  async validateSubagentOutput(
    assignmentId: string,
    input: SubagentValidateInput,
  ): Promise<SubagentValidateResult> {
    const id = encodeURIComponent(assignmentId.trim());
    const body: Json = {
      result_text: input.result_text,
    };
    if (typeof input.verdict === 'string' && input.verdict.trim()) body.verdict = input.verdict.trim();
    if (input.evidence && typeof input.evidence === 'object') body.evidence = input.evidence;
    const response = await this.fetchImpl(this.base + '/v1/system/subagents/resume/' + id + '/validate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(body),
    });
    const textBody = await response.text();
    let parsed: Json | null = null;
    try {
      const raw = textBody ? JSON.parse(textBody) : {};
      parsed = raw && typeof raw === 'object' ? (raw as Json) : null;
    } catch {
      parsed = null;
    }
    if (!response.ok && response.status !== 422) {
      const msg = (parsed && text(parsed.error)) || textBody || response.statusText || 'Request failed';
      throw new GatewayHttpError(msg, response.status);
    }
    const data = parsed ?? {};
    const out: SubagentValidateResult = {
      ok: Boolean(data.ok),
      status: text(data.status) || 'unknown',
      valid: Boolean(data.valid),
      retrying: Boolean(data.retrying),
      errors: Array.isArray(data.errors) ? data.errors.map((e) => String(e)) : [],
    };
    const attempt = num(data.attempt); if (attempt !== null) out.attempt = attempt;
    const maxRetries = num(data.max_retries); if (maxRetries !== null) out.max_retries = maxRetries;
    if (typeof data.retry_message === 'string') out.retry_message = data.retry_message;
    if ('parsed_output' in data) out.parsed_output = data.parsed_output;
    if (typeof data.raw_json === 'string') out.raw_json = data.raw_json;
    return out;
  }

  /** P1-1/M1: run post-restart reconciliation and bounded auto-resume for eligible assignments. */
  async runSubagentAutoResume(dispatch = false): Promise<SubagentAutoResumeResult> {
    const data = await this.call<Json>('POST', '/v1/system/subagents/resume/auto-resume', {
      dispatch: Boolean(dispatch),
    });
    const dispatchErrors: SubagentAutoResumeDispatchError[] = Array.isArray(data.dispatch_errors)
      ? data.dispatch_errors
          .filter((item): item is Json => Boolean(item) && typeof item === 'object')
          .map((item) => ({
            assignment_id: text(item.assignment_id),
            error: text(item.error),
          }))
      : [];
    return {
      reconciled: data.reconciled && typeof data.reconciled === 'object' ? (data.reconciled as Record<string, unknown>) : {},
      resumed: Array.isArray(data.resumed) ? data.resumed.map((x) => String(x)) : [],
      deferred_manual: Array.isArray(data.deferred_manual) ? data.deferred_manual.map((x) => String(x)) : [],
      skipped_outward: Array.isArray(data.skipped_outward) ? data.skipped_outward.map((x) => String(x)) : [],
      dispatch_errors: dispatchErrors,
    };
  }

  /** P1-4 / M7: list discovered SQLite databases and atomic backup snapshots. */
  async listBackups(query?: SystemBackupListQuery): Promise<SystemBackupListResult> {
    const params = new URLSearchParams();
    if (typeof query?.limit === 'number' && Number.isFinite(query.limit) && query.limit > 0) {
      params.set('limit', String(Math.max(1, Math.min(200, Math.floor(query.limit)))));
    }
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/system/backups' + (qs ? '?' + qs : ''));
    const discovered = (Array.isArray(data.discovered_databases) ? data.discovered_databases : [])
      .map(toSystemBackupDiscoveredDb)
      .filter((item): item is SystemBackupDiscoveredDb => item !== null);
    const backups = (Array.isArray(data.backups) ? data.backups : [])
      .map(toSystemBackupManifest)
      .filter((item): item is SystemBackupManifest => item !== null);
    return {
      state_dir: text(data.state_dir),
      backup_root: text(data.backup_root),
      discovered_databases: discovered,
      total: num(data.total) ?? backups.length,
      total_bytes: num(data.total_bytes) ?? backups.reduce((sum, item) => sum + item.total_bytes, 0),
      backups,
    };
  }

  /** P1-4 / M7: inspect a single SQLite backup manifest. */
  async getBackup(backupId: string): Promise<SystemBackupDetailResult> {
    const id = encodeURIComponent(backupId.trim());
    const data = await this.call<Json>('GET', '/v1/system/backups/' + id);
    const backup = toSystemBackupManifest(data.backup);
    if (!backup) {
      throw new GatewayHttpError('Malformed SQLite backup manifest response.', 500);
    }
    return { backup };
  }

  /** P1-4 / M7: create an online WAL-safe atomic SQLite backup snapshot. */
  async createBackup(input?: SystemBackupCreateInput): Promise<SystemBackupDetailResult> {
    const payload: Json = {};
    if (typeof input?.label === 'string' && input.label.trim()) {
      payload.label = input.label.trim();
    }
    if (typeof input?.verify === 'boolean') {
      payload.verify = input.verify;
    }
    if (Array.isArray(input?.include_paths)) {
      payload.include_paths = input.include_paths.map((p) => String(p)).filter(Boolean);
    }
    const data = await this.call<Json>('POST', '/v1/system/backups', payload);
    const backup = toSystemBackupManifest(data.backup);
    if (!backup) {
      throw new GatewayHttpError('Malformed created SQLite backup manifest response.', 500);
    }
    return { backup };
  }

  /** P1-4 / M7: verify SHA-256 digests and SQLite integrity_check for a backup. */
  async verifyBackup(backupId: string, full = true): Promise<SystemBackupVerifyResult> {
    const id = encodeURIComponent(backupId.trim());
    const data = await this.call<Json>('POST', '/v1/system/backups/' + id + '/verify', {
      full: Boolean(full),
    });
    const verification = toSystemBackupVerifyReport(data.verification);
    if (!verification) {
      throw new GatewayHttpError('Malformed SQLite backup verification response.', 500);
    }
    return {
      valid: typeof data.valid === 'boolean' ? data.valid : verification.ok,
      verification,
    };
  }

  /** P1-4 / M7: restore a verified SQLite backup into state_dir with explicit confirmation. */
  async restoreBackup(backupId: string, input: SystemBackupRestoreInput): Promise<SystemBackupRestoreResult> {
    const id = encodeURIComponent(backupId.trim());
    const payload: Json = {
      confirm: Boolean(input.confirm),
    };
    if (typeof input.create_safety_backup === 'boolean') {
      payload.create_safety_backup = input.create_safety_backup;
    }
    if (typeof input.verify_first === 'boolean') {
      payload.verify_first = input.verify_first;
    }
    const data = await this.call<Json>('POST', '/v1/system/backups/' + id + '/restore', payload);
    const restore = toSystemBackupRestoreReport(data.restore);
    if (!restore) {
      throw new GatewayHttpError('Malformed SQLite backup restore response.', 500);
    }
    return { restore };
  }

  /** P1-4 / M7: prune older SQLite backup snapshots. */
  async pruneBackups(input?: SystemBackupPruneInput): Promise<SystemBackupPruneResult> {
    const payload: Json = {};
    if (typeof input?.keep_last === 'number' && Number.isFinite(input.keep_last) && input.keep_last >= 0) {
      payload.keep_last = Math.floor(input.keep_last);
    }
    if (Array.isArray(input?.keep_labels)) {
      payload.keep_labels = input.keep_labels.map((lbl) => String(lbl).trim()).filter(Boolean);
    }
    const data = await this.call<Json>('POST', '/v1/system/backups/prune', payload);
    const prune = toSystemBackupPruneReport(data.prune);
    if (!prune) {
      throw new GatewayHttpError('Malformed SQLite backup prune response.', 500);
    }
    return { prune };
  }

  async listAdapters(): Promise<Json> {
    return this.call<Json>('GET', '/v1/adapters');
  }

  async probeAdapter(adapterType: string): Promise<Json> {
    return this.call<Json>('POST', `/v1/adapters/${encodeURIComponent(adapterType)}/probe`, {});
  }

  async importAgentProfile(payload: Json): Promise<Json> {
    return this.call<Json>('POST', '/v1/profiles/import', payload);
  }

  async getLocalModelsStatus(): Promise<Json> {
    return this.call<Json>('GET', '/v1/local-models/status');
  }

  async getLocalModelsHardware(): Promise<Json> {
    return this.call<Json>('GET', '/v1/local-models/hardware');
  }

  async getLocalModelsCatalog(): Promise<Json> {
    return this.call<Json>('GET', '/v1/local-models/catalog');
  }

  async ejectLocalModel(modelId: string): Promise<Json> {
    return this.call<Json>('POST', '/v1/local-models/eject', { model_id: modelId });
  }

  mediaPolicy() { return this.call<{policy:{camera_enabled:boolean;microphone_enabled:boolean}}>('GET','/v1/perception/policy'); }
  setMediaPolicy(patch:Record<string,boolean>) { return this.call<{policy:{camera_enabled:boolean;microphone_enabled:boolean}}>('PUT','/v1/perception/policy',patch); }
  pairChatPhone() { return this.call<{device:{device_id:string;pair_token:string}}>('POST','/v1/mobile/pair',{name:'iPhone',capabilities:['jaeger_chat']}); }
  chatPhones() { return this.call<{devices:{device_id:string;name:string;revoked:boolean;expired:boolean}[]}>('GET','/v1/mobile/devices'); }
  revokeChatPhone(id:string) { return this.call<Json>('POST','/v1/mobile/devices/'+encodeURIComponent(id)+'/revoke',{}); }
  planSummary() { return this.call<import('./types.ts').PlanSummary>('GET','/v1/intelligence/connections'); }
  planLogin() { return this.call<{url:string}>('POST','/v1/intelligence/connections',{provider_id:'chatgpt',action:'sign_in'}); }
  planLogout() { return this.call<{remote_revoked:boolean}>('DELETE','/v1/intelligence/connections/chatgpt'); }
  grokLogin() { return this.call<{status:string;user_code?:string;verification_uri?:string;verification_uri_complete?:string;expires_at?:number}>('POST','/v1/intelligence/connections',{provider_id:'grok',action:'sign_in'}); }
  grokLogout() { return this.call<{ok:boolean;status:string}>('DELETE','/v1/intelligence/connections/grok'); }
  planVerify() { return this.call<{ok:boolean}>('POST','/v1/intelligence/connections/chatgpt/qualify',{action:'verify'}); }
  planUsage() { return this.call<{by_provider:{provider_id:string;requests:number;tokens_in:number;tokens_out:number}[];active_reservations:number}>('GET','/v1/intelligence/usage'); }
  guidedLessons() { return this.call<{lessons:import('./types.ts').GuidedLesson[]}>('GET','/v1/onboarding/lessons'); }
  saveOwnerName(name:string) { return this.call<Json>('POST','/v1/onboarding/complete',{owner_name:name}); }
  setupReadiness() { return this.call<{ready:boolean;missing:string[]}>('GET','/v1/onboarding/readiness'); }

  async getProvidersStatus(): Promise<Json> {
    return this.call<Json>('GET', '/v1/providers/status');
  }

  private async callMailSteward<T extends Json>(
    method: 'GET' | 'PUT' | 'POST',
    path: string,
    body?: unknown,
    allowOkFalse = false,
  ): Promise<T> {
    if (!this.authToken && this.mailStewardNativeProxy?.isAvailable()) {
      const proxied = await this.mailStewardNativeProxy.request({ method, path, body });
      if (proxied) {
        if (proxied.status < 200 || proxied.status >= 300) {
          throw new GatewayHttpError(
            text(proxied.data.error, `Gateway HTTP ${proxied.status}`) || `Gateway HTTP ${proxied.status}`,
            proxied.status,
          );
        }
        if (!allowOkFalse && proxied.data.ok === false) {
          throw new GatewayHttpError(text(proxied.data.error, 'Gateway refused the request'), proxied.status);
        }
        return proxied.data as T;
      }
    }

    const headers: Record<string, string> = body === undefined
      ? { Accept: 'application/json' }
      : { 'Content-Type': 'application/json', Accept: 'application/json' };
    if (this.authToken) headers.Authorization = `Bearer ${this.authToken}`;
    const response = await this.fetchImpl(this.base + path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    let parsed: unknown = null;
    try {
      parsed = await response.json();
    } catch {
      parsed = null;
    }
    const data: Json = isRecord(parsed) ? parsed : {};
    if (!response.ok) {
      throw new GatewayHttpError(
        text(data.error, `Gateway HTTP ${response.status}`) || `Gateway HTTP ${response.status}`,
        response.status,
      );
    }
    if (!allowOkFalse && data.ok === false) {
      throw new GatewayHttpError(text(data.error, 'Gateway refused the request'), response.status);
    }
    return data as T;
  }

  async getMailStewardStatus(): Promise<MailStewardStatusSnapshot> {
    const data = await this.callMailSteward<Json>('GET', '/v1/addons/mail-steward/status');
    return toMailStewardStatusSnapshot(data);
  }

  async getMailStewardSettings(): Promise<MailStewardSettings> {
    const data = await this.callMailSteward<Json>('GET', '/v1/addons/mail-steward/settings');
    return toMailStewardSettings(data.settings);
  }

  async updateMailStewardSettings(patch: MailStewardSettingsPatch): Promise<MailStewardMutationResult> {
    const data = await this.callMailSteward<Json>('PUT', '/v1/addons/mail-steward/settings', patch);
    return {
      settings: toMailStewardSettings(data.settings),
      state: toMailStewardRunState(data.state),
    };
  }

  async disableMailSteward(): Promise<MailStewardMutationResult> {
    const data = await this.callMailSteward<Json>('POST', '/v1/addons/mail-steward/disable', {});
    return {
      settings: toMailStewardSettings(data.settings),
      state: toMailStewardRunState(data.state),
    };
  }

  async runMailSteward(): Promise<MailStewardRunResult> {
    const data = await this.callMailSteward<Json>('POST', '/v1/addons/mail-steward/run', {});
    const run = isRecord(data.run) ? data.run : {};
    return {
      ok: data.ok === true && run.ok !== false,
      ...(typeof run.skipped === 'boolean' ? { skipped: run.skipped } : {}),
      ...(typeof run.reason === 'string' && run.reason ? { reason: run.reason } : {}),
      ...(run.mode === 'read_only' || run.mode === 'execute' ? { mode: run.mode } : {}),
      ...(typeof run.status === 'string' && run.status ? { status: run.status } : {}),
      ...(typeof run.error === 'string' && run.error ? { error: run.error } : {}),
      ...(isRecord(run.summary) ? { summary: toMailStewardRunSummary(run.summary) } : {}),
      state: toMailStewardRunState(data.state),
    };
  }

  async listMailStewardLedger(limit = 50): Promise<MailStewardLedgerResult> {
    const safeLimit = Math.max(1, Math.min(200, Math.trunc(Number.isFinite(limit) ? limit : 50)));
    const data = await this.callMailSteward<Json>('GET', `/v1/addons/mail-steward/ledger?limit=${safeLimit}`);
    return toMailStewardLedgerResult(data);
  }

  async discoverMailStewardAccounts(): Promise<MailStewardDiscoveryResult> {
    const data = await this.callMailSteward<Json>('GET', '/v1/addons/mail-steward/accounts/discover', undefined, true);
    return toMailStewardDiscoveryResult(data);
  }

  /** P2-3: inspect Day-1 onboarding status (GET /v1/onboarding/status). */
  async getOnboardingStatus(): Promise<OnboardingStatus> {
    const data = await this.call<Json>('GET', '/v1/onboarding/status');
    return toOnboardingStatus(data);
  }

  /** P2-3: complete Day-1 onboarding (POST /v1/onboarding/complete). */
  async completeOnboarding(input: OnboardingCompleteInput = {}): Promise<OnboardingStatus> {
    const data = await this.call<Json>('POST', '/v1/onboarding/complete', input);
    return toOnboardingStatus(data);
  }

  /** Inspect persisted agent identity & editable persona (GET /v1/identity). */
  async getIdentity(): Promise<AgentIdentityResponse> {
    const data = await this.call<Json>('GET', '/v1/identity');
    return toAgentIdentityResponse(data);
  }

  /** Save editable agent persona fields to ~/.jaeger/identity.json (PUT /v1/identity). */
  async updateIdentity(patch: AgentIdentityPatch): Promise<AgentIdentityResponse> {
    const data = await this.call<Json>('PUT', '/v1/identity', patch);
    return toAgentIdentityResponse(data);
  }

  /** Reset editable mission, style, and custom instructions to clean defaults (POST /v1/identity/reset). */
  async resetIdentityPersona(): Promise<AgentIdentityResponse> {
    const data = await this.call<Json>('POST', '/v1/identity/reset', {});
    return toAgentIdentityResponse(data);
  }

  /** P2-6: list/filter unified memory records (GET /v1/memory/records). */
  async listMemoryRecords(query: MemoryRecordListQuery = {}): Promise<MemoryRecordListResult> {
    const params = new URLSearchParams();
    if (query.scope && query.scope.trim()) params.set('scope', query.scope.trim());
    if (query.project_id && query.project_id.trim()) params.set('project_id', query.project_id.trim());
    if (query.kind && query.kind.trim()) params.set('kind', query.kind.trim());
    if (query.q && query.q.trim()) params.set('q', query.q.trim());
    if (typeof query.limit === 'number' && Number.isFinite(query.limit) && query.limit > 0) {
      params.set('limit', String(Math.floor(query.limit)));
    }
    if (query.respect_project_mode) params.set('respect_project_mode', 'true');
    const qs = params.toString();
    const data = await this.call<Json>('GET', '/v1/memory/records' + (qs ? '?' + qs : ''));
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to list memory records.', 400);
    }
    const rawList = Array.isArray(data.records) ? data.records : [];
    const records = rawList.map(toMemoryRecord).filter((r): r is MemoryRecord => r !== null);
    return {
      records,
      count: num(data.count) ?? records.length,
    };
  }

  /** P2-6: inspect a single unified memory record (GET /v1/memory/records/{record_id}). */
  async getMemoryRecord(recordId: string): Promise<MemoryRecord | null> {
    const cleanId = recordId.trim();
    if (!cleanId) throw new GatewayHttpError('Memory record id is required.', 400);
    try {
      const data = await this.call<Json>('GET', '/v1/memory/records/' + encodeURIComponent(cleanId));
      if (data.ok === false) {
        throw new GatewayHttpError(text(data.error) || 'Failed to load memory record.', 400);
      }
      return toMemoryRecord(data.record);
    } catch (err) {
      if (err instanceof GatewayHttpError && err.status === 404) return null;
      throw err;
    }
  }

  /** P2-6: explain provenance and source excerpt for a memory record (GET /v1/memory/records/{record_id}/why). */
  async explainMemoryRecord(recordId: string): Promise<MemoryExplanation> {
    const cleanId = recordId.trim();
    if (!cleanId) throw new GatewayHttpError('Memory record id is required.', 400);
    const data = await this.call<Json>('GET', '/v1/memory/records/' + encodeURIComponent(cleanId) + '/why');
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to explain memory record.', 400);
    }
    const explanation = toMemoryExplanation(data.explanation);
    if (!explanation) {
      throw new GatewayHttpError('Gateway returned an invalid memory explanation.', 500);
    }
    return explanation;
  }

  /** P2-6: update a memory record (PATCH /v1/memory/records/{record_id}). */
  async updateMemoryRecord(recordId: string, input: MemoryRecordUpdateInput): Promise<MemoryRecord> {
    const cleanId = recordId.trim();
    if (!cleanId) throw new GatewayHttpError('Memory record id is required.', 400);
    const payload: Json = {};
    if (input.text !== undefined) payload.text = input.text;
    if (input.scope !== undefined) payload.scope = input.scope;
    if (input.project_id !== undefined) payload.project_id = input.project_id === null ? '' : input.project_id;
    if (input.reason !== undefined) payload.reason = input.reason;
    if (input.session_id) payload.session_id = input.session_id;
    if (input.turn_id) payload.turn_id = input.turn_id;
    const data = await this.call<Json>('PATCH', '/v1/memory/records/' + encodeURIComponent(cleanId), payload);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to update memory record.', 400);
    }
    const record = toMemoryRecord(data.record);
    if (!record) {
      throw new GatewayHttpError('Gateway returned an invalid memory record.', 500);
    }
    return record;
  }

  /** P2-6: forget a memory record (DELETE /v1/memory/records/{record_id}). */
  async forgetMemoryRecord(recordId: string, opts: MemoryForgetOptions = {}): Promise<MemoryForgetResult> {
    const cleanId = recordId.trim();
    if (!cleanId) throw new GatewayHttpError('Memory record id is required.', 400);
    const params = new URLSearchParams();
    if (typeof opts.cascade === 'boolean') params.set('cascade', opts.cascade ? 'true' : 'false');
    if (opts.session_id && opts.session_id.trim()) params.set('session_id', opts.session_id.trim());
    if (opts.turn_id && opts.turn_id.trim()) params.set('turn_id', opts.turn_id.trim());
    const qs = params.toString();
    const data = await this.call<Json>(
      'DELETE',
      '/v1/memory/records/' + encodeURIComponent(cleanId) + (qs ? '?' + qs : ''),
    );
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to forget memory record.', 400);
    }
    const removed = Array.isArray(data.removed)
      ? data.removed.map((id) => String(id)).filter(Boolean)
      : [cleanId];
    return {
      removed,
      count: num(data.count) ?? removed.length,
      cascade: typeof data.cascade === 'boolean' ? data.cascade : opts.cascade !== false,
    };
  }

  /** P2-6: emit memory citations for a turn (POST /v1/memory/citations). */
  async recordMemoryCitations(input: MemoryCitationInput): Promise<MemoryCitationResult> {
    const records = (input.records ?? []).map((id) => String(id).trim()).filter(Boolean);
    if (!records.length) throw new GatewayHttpError('At least one memory record id is required.', 400);
    const payload: Json = { records };
    if (input.turn_id) payload.turn_id = input.turn_id;
    if (input.session_id) payload.session_id = input.session_id;
    const data = await this.call<Json>('POST', '/v1/memory/citations', payload);
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to record memory citations.', 400);
    }
    return {
      records: Array.isArray(data.records) ? data.records.map((id) => String(id)).filter(Boolean) : records,
      turn_id: typeof data.turn_id === 'string' && data.turn_id ? data.turn_id : null,
      session_id: typeof data.session_id === 'string' && data.session_id ? data.session_id : null,
    };
  }

  /** P2-6: inspect per-project memory scope mode (GET /v1/projects/{project_id}/memory-scope). */
  async getProjectMemoryScope(projectId: string): Promise<ProjectMemoryScope> {
    const cleanProject = projectId.trim();
    if (!cleanProject) throw new GatewayHttpError('project_id is required.', 400);
    const data = await this.call<Json>(
      'GET',
      '/v1/projects/' + encodeURIComponent(cleanProject) + '/memory-scope',
    );
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to load project memory scope.', 400);
    }
    return toProjectMemoryScope(data, cleanProject);
  }

  /** P2-6: update per-project memory scope mode (PUT /v1/projects/{project_id}/memory-scope). */
  async setProjectMemoryScope(projectId: string, mode: ProjectMemoryScopeMode): Promise<ProjectMemoryScope> {
    const cleanProject = projectId.trim();
    if (!cleanProject) throw new GatewayHttpError('project_id is required.', 400);
    const data = await this.call<Json>(
      'PUT',
      '/v1/projects/' + encodeURIComponent(cleanProject) + '/memory-scope',
      { mode },
    );
    if (data.ok === false) {
      throw new GatewayHttpError(text(data.error) || 'Failed to update project memory scope.', 400);
    }
    return toProjectMemoryScope(data, cleanProject);
  }

}

export function toEstopStatus(value: unknown): EstopStatus {
  const r = isRecord(value) ? value : {};
  const active = r.active === true;
  return {
    active,
    dispatchPaused: r.dispatch_paused === true || active,
    reason: active ? text(r.reason) : '',
  };
}


const MAIN_CHAT_SESSION_ID = 'sess_jaeger_chat';

function numOrNull(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

export function toRoutineHealth(raw: unknown): RoutineHealth {
  const row = isRecord(raw) ? raw : {};
  const rawState = text(row.state);
  const state: RoutineHealthState =
    rawState === 'degraded' || rawState === 'failing' || rawState === 'stopped' ? rawState : 'ok';
  return {
    state,
    consecutiveFailures: typeof row.consecutive_failures === 'number' && Number.isFinite(row.consecutive_failures)
      ? Math.max(0, Math.trunc(row.consecutive_failures))
      : 0,
    lastSuccessAt: numOrNull(row.last_success_at),
    lastFailureAt: numOrNull(row.last_failure_at),
    openIncidents: typeof row.open_incidents === 'number' && Number.isFinite(row.open_incidents)
      ? Math.max(0, Math.trunc(row.open_incidents))
      : 0,
  };
}

export function toRoutineIncident(raw: unknown): RoutineIncident | null {
  if (!isRecord(raw)) return null;
  const incidentId = text(raw.incident_id);
  if (!incidentId) return null;
  const rawState = text(raw.state);
  const state: RoutineIncident['state'] =
    rawState === 'resolved' || rawState === 'closed' ? rawState : 'open';
  return {
    incidentId,
    routineKey: text(raw.routine_key) || incidentId,
    state,
    failureType: text(raw.failure_type) || 'unknown',
    error: text(raw.error),
    firstSeenAt: numOrNull(raw.first_seen_at) ?? 0,
    lastSeenAt: numOrNull(raw.last_seen_at) ?? 0,
    occurrences: typeof raw.occurrences === 'number' && Number.isFinite(raw.occurrences)
      ? Math.max(1, Math.trunc(raw.occurrences))
      : 1,
    lastJobId: text(raw.last_job_id),
    resolvedAt: numOrNull(raw.resolved_at),
    closedAt: numOrNull(raw.closed_at),
    resolution: text(raw.resolution),
  };
}

export function toRoutineRunEntry(raw: unknown): RoutineRunEntry | null {
  if (!isRecord(raw)) return null;
  const jobId = text(raw.job_id);
  if (!jobId) return null;
  return {
    jobId,
    runId: typeof raw.run_id === 'string' && raw.run_id ? raw.run_id : null,
    fireSeq: typeof raw.fire_seq === 'number' && Number.isFinite(raw.fire_seq) ? Math.trunc(raw.fire_seq) : 0,
    status: text(raw.status) || 'unknown',
    trigger: text(raw.trigger) || 'schedule',
    runKind: text(raw.run_kind) || 'agent',
    dueAt: numOrNull(raw.due_at),
    startedAt: numOrNull(raw.started_at),
    completedAt: numOrNull(raw.completed_at),
    durationS: numOrNull(raw.duration_s),
    summary: text(raw.summary),
    caughtUp: raw.caught_up === true,
    missedSlots: typeof raw.missed_slots === 'number' && Number.isFinite(raw.missed_slots)
      ? Math.max(0, Math.trunc(raw.missed_slots))
      : 0,
  };
}

function toCatchUpItem(raw: unknown): RoutineCatchUpItem | null {
  if (!isRecord(raw)) return null;
  const jobId = text(raw.job_id);
  if (!jobId) return null;
  return {
    jobId,
    routineKey: text(raw.routine_key) || jobId,
    dueAt: numOrNull(raw.due_at),
    policy: text(raw.policy) || 'collapse',
    missedSlots: typeof raw.missed_slots === 'number' && Number.isFinite(raw.missed_slots)
      ? Math.max(0, Math.trunc(raw.missed_slots))
      : 0,
    notBefore: numOrNull(raw.not_before),
  };
}

export function toRoutineCatchUpStatus(raw: unknown): RoutineCatchUpStatus {
  const row = isRecord(raw) ? raw : {};
  return {
    overdue: Array.isArray(row.overdue)
      ? row.overdue.map(toCatchUpItem).filter((i): i is RoutineCatchUpItem => i !== null)
      : [],
    planned: Array.isArray(row.planned)
      ? row.planned.map(toCatchUpItem).filter((i): i is RoutineCatchUpItem => i !== null)
      : [],
  };
}

export function toChannelDraft(raw: unknown): ChannelDraft | null {
  if (!isRecord(raw)) return null;
  const messageId = text(raw.message_id);
  if (!messageId) return null;
  return {
    messageId,
    channel: text(raw.channel) || 'local_log',
    recipient: text(raw.recipient),
    body: text(raw.body),
    status: text(raw.status) || 'queued_for_approval',
    dryRun: raw.dry_run === true,
    approved: raw.approved === true,
    receipt: isRecord(raw.receipt) ? raw.receipt : {},
    createdAt: num(raw.created_at) ?? 0,
  };
}

export function toPermissionRule(raw: unknown): PermissionRule | null {
  if (!isRecord(raw)) return null;
  const ruleId = text(raw.rule_id);
  const pattern = text(raw.pattern);
  if (!ruleId || !pattern) return null;
  const rawEffect = text(raw.effect).toLowerCase();
  const effect: PermissionRuleEffect = rawEffect === 'block' || rawEffect === 'deny' ? 'block' : 'allow';
  return {
    ruleId,
    toolName: text(raw.tool_name) || pattern.split(':', 1)[0] || 'tool',
    pattern,
    effect,
    label: text(raw.label),
    createdAt: num(raw.created_at) ?? 0,
    updatedAt: numOrNull(raw.updated_at),
  };
}

export function toPermissionRuleSuggestion(raw: unknown): PermissionRuleSuggestion | null {
  if (!isRecord(raw)) return null;
  const pattern = text(raw.pattern);
  if (!pattern) return null;
  const rawEffect = text(raw.effect).toLowerCase();
  const effect: PermissionRuleEffect = rawEffect === 'block' || rawEffect === 'deny' ? 'block' : 'allow';
  const samples = Array.isArray(raw.sample_prompts)
    ? raw.sample_prompts.filter((s): s is string => typeof s === 'string' && s.trim().length > 0)
    : [];
  return {
    toolName: text(raw.tool_name) || pattern.split(':', 1)[0] || 'tool',
    pattern,
    label: text(raw.label),
    effect,
    approvedCount: typeof raw.approved_count === 'number' && Number.isFinite(raw.approved_count)
      ? Math.max(0, Math.trunc(raw.approved_count))
      : 0,
    lastApprovedAt: num(raw.last_approved_at) ?? 0,
    samplePrompts: samples,
  };
}


export function toSubagentRun(raw: unknown): SubagentRun | null {
  if (!isRecord(raw)) return null;
  const agentId = text(raw.agent_id);
  if (!agentId) return null;
  const status = text(raw.status) || 'unknown';
  const progress: SubagentProgressEvent[] = Array.isArray(raw.progress)
    ? raw.progress
        .filter(isRecord)
        .map((p): SubagentProgressEvent | null => {
          const event = text(p.event);
          if (!event) return null;
          const item: SubagentProgressEvent = { event };
          if (text(p.tool)) item.tool = text(p.tool);
          if (typeof p.ok === 'boolean') item.ok = p.ok;
          return item;
        })
        .filter((p): p is SubagentProgressEvent => p !== null)
    : [];
  const out: SubagentRun = {
    agentId,
    role: text(raw.role) || 'worker',
    title: text(raw.title) || agentId,
    status,
    steps: typeof raw.steps === 'number' && Number.isFinite(raw.steps) ? Math.max(0, Math.trunc(raw.steps)) : 0,
    startedAt: numOrNull(raw.started_at),
    finishedAt: numOrNull(raw.finished_at),
    controlRevision: typeof raw.control_revision === 'number' && Number.isFinite(raw.control_revision)
      ? Math.max(0, Math.trunc(raw.control_revision))
      : 0,
    controlState: text(raw.control_state),
    deliveryIncomplete: raw.delivery_incomplete === true,
    progress,
  };
  if (text(raw.project)) out.project = text(raw.project);
  if (typeof raw.read_only === 'boolean') out.readOnly = raw.read_only;
  if (text(raw.selected_model)) out.selectedModel = text(raw.selected_model);
  if (text(raw.origin_session)) out.originSession = text(raw.origin_session);
  if (text(raw.resumed_from)) out.resumedFrom = text(raw.resumed_from);
  if (text(raw.direct_session)) out.directSession = text(raw.direct_session);
  if (text(raw.goal_id)) out.goalId = text(raw.goal_id);
  if (typeof raw.result_ready === 'boolean') out.resultReady = raw.result_ready;
  out.canStop = typeof raw.can_stop === 'boolean' ? raw.can_stop : status === 'running';
  out.canResume = typeof raw.can_resume === 'boolean' ? raw.can_resume : status !== 'running';
  return out;
}
export function toLivePage(raw: unknown): LivePage | null {
  if (!isRecord(raw)) return null;
  const pageId = text(raw.page_id);
  const slug = text(raw.slug);
  const title = text(raw.title);
  if (!pageId || !slug || !title) return null;
  const rawFmt = text(raw.format).toLowerCase();
  const format: LivePageFormat = rawFmt === 'html' ? 'html' : 'markdown';
  return {
    pageId,
    slug,
    title,
    botId: text(raw.bot_id) || 'chief',
    format,
    content: typeof raw.content === 'string' ? raw.content : '',
    summary: text(raw.summary),
    version: typeof raw.version === 'number' && Number.isFinite(raw.version)
      ? Math.max(1, Math.trunc(raw.version))
      : 1,
    pinned: raw.pinned === true || raw.pinned === 1,
    createdAt: num(raw.created_at) ?? 0,
    updatedAt: num(raw.updated_at) ?? 0,
  };
}

export function toLivePageRevision(raw: unknown): LivePageRevision | null {
  if (!isRecord(raw)) return null;
  if (typeof raw.version !== 'number' || !Number.isFinite(raw.version)) return null;
  return {
    version: Math.max(1, Math.trunc(raw.version)),
    updatedBy: text(raw.updated_by) || 'chief',
    createdAt: num(raw.created_at) ?? 0,
    bytes: typeof raw.bytes === 'number' && Number.isFinite(raw.bytes) ? Math.max(0, Math.trunc(raw.bytes)) : 0,
  };
}

function toChannelPairingPolicy(raw: unknown): ChannelPairingPolicy | null {
  const value = text(raw).toLowerCase();
  if (value === 'open' || value === 'pairing' || value === 'allowlist') return value;
  return null;
}

export function toChannelPairingRequest(raw: unknown): ChannelPairingRequest | null {
  if (!isRecord(raw)) return null;
  const code = text(raw.code);
  const channel = text(raw.channel);
  const senderId = text(raw.sender_id);
  if (!code || !channel || !senderId) return null;
  const rawStatus = text(raw.status).toLowerCase();
  const status: ChannelPairingStatus =
    rawStatus === 'approved' || rawStatus === 'denied' || rawStatus === 'expired' ? rawStatus : 'pending';
  return {
    code,
    channel,
    senderId,
    displayName: text(raw.display_name),
    createdAt: num(raw.created_at) ?? 0,
    expiresAt: num(raw.expires_at) ?? 0,
    status,
  };
}

export function toChannelApprovedSender(raw: unknown): ChannelApprovedSender | null {
  if (!isRecord(raw)) return null;
  const channel = text(raw.channel);
  const senderId = text(raw.sender_id);
  if (!channel || !senderId) return null;
  return {
    channel,
    senderId,
    label: text(raw.label),
    approvedAt: num(raw.approved_at) ?? 0,
    approvedVia: text(raw.approved_via) || 'manual',
  };
}

function normalizeMcpAuthState(raw: unknown, enabled: boolean, connected: boolean, error: string): McpAuthState {
  const s = text(raw).toLowerCase();
  if (s === 'disabled' || s === 'pending' || s === 'connected' || s === 'needs_auth' || s === 'failed' || s === 'unknown') {
    return s;
  }
  if (!enabled) return 'disabled';
  if (connected) return 'connected';
  if (error) return 'failed';
  return 'unknown';
}

export function toMcpToolPolicy(raw: unknown): McpToolPolicy | null {
  if (!isRecord(raw)) return null;
  const strArr = (v: unknown) => (Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : []);
  return {
    include: strArr(raw.include),
    exclude: strArr(raw.exclude),
    readOnly: strArr(raw.read_only ?? raw.readOnly),
    maxTools: typeof raw.max_tools === 'number' && Number.isFinite(raw.max_tools)
      ? Math.max(0, Math.trunc(raw.max_tools))
      : 0,
    gated: raw.gated === undefined ? true : raw.gated === true,
  };
}

export function toMcpOAuthPublicToken(raw: unknown): McpOAuthPublicToken | null {
  if (!isRecord(raw)) return null;
  const serverName = text(raw.server_name ?? raw.serverName);
  if (!serverName) return null;
  const expiresInS = typeof raw.expires_in_s === 'number' && Number.isFinite(raw.expires_in_s)
    ? Math.max(0, Math.trunc(raw.expires_in_s))
    : null;
  return {
    serverName,
    mcpUrl: text(raw.mcp_url ?? raw.mcpUrl),
    issuer: text(raw.issuer),
    clientId: text(raw.client_id ?? raw.clientId),
    hasAccessToken: raw.has_access_token === true,
    hasRefreshToken: raw.has_refresh_token === true,
    scope: text(raw.scope),
    expiresAt: num(raw.expires_at ?? raw.expiresAt) ?? 0,
    expiresInS,
    expired: raw.expired === true,
    updatedAt: num(raw.updated_at ?? raw.updatedAt) ?? 0,
  };
}

function toMcpOAuthTokenMap(raw: unknown): Record<string, McpOAuthPublicToken> {
  const out: Record<string, McpOAuthPublicToken> = {};
  if (!isRecord(raw)) return out;
  for (const [k, v] of Object.entries(raw)) {
    const parsed = toMcpOAuthPublicToken(v);
    if (parsed) out[k] = parsed;
  }
  return out;
}

export function toMcpOAuthFlow(raw: unknown): McpOAuthFlow | null {
  if (!isRecord(raw)) return null;
  const flowId = text(raw.flow_id ?? raw.flowId);
  const serverName = text(raw.server_name ?? raw.serverName);
  if (!flowId || !serverName) return null;
  return {
    flowId,
    serverName,
    mcpUrl: text(raw.mcp_url ?? raw.mcpUrl),
    authorizationUrl: text(raw.authorization_url ?? raw.authorizationUrl),
    redirectUri: text(raw.redirect_uri ?? raw.redirectUri),
    scope: text(raw.scope),
    status: text(raw.status) || 'pending',
    error: text(raw.error),
    createdAt: num(raw.created_at ?? raw.createdAt) ?? 0,
  };
}

export function toMcpServerTool(raw: unknown): McpServerTool | null {
  if (!isRecord(raw)) return null;
  const name = text(raw.name);
  if (!name) return null;
  const permRaw = text(raw.permission).toLowerCase();
  const permission: McpToolPermission =
    permRaw === 'allow' || permRaw === 'ask' || permRaw === 'block' ? permRaw : 'ask';
  return {
    name,
    agentName: text(raw.agent_name ?? raw.agentName) || name,
    description: text(raw.description),
    permission,
    readOnly: raw.read_only === true || permission === 'allow',
    blocked: raw.blocked === true || permission === 'block',
  };
}

export function toMcpServer(raw: unknown): McpServer | null {
  if (!isRecord(raw)) return null;
  const name = text(raw.name);
  if (!name) return null;
  const url = text(raw.url);
  const enabled = raw.enabled === undefined ? true : raw.enabled === true;
  const connected = raw.connected === true;
  const error = text(raw.error);
  const oauth = toMcpOAuthPublicToken(raw.oauth);
  const toolPolicy = toMcpToolPolicy(raw.tool_policy ?? raw.toolPolicy);
  return {
    name,
    transport: text(raw.transport) || 'stdio',
    connected,
    enabled,
    authState: normalizeMcpAuthState(raw.auth_state ?? raw.authState, enabled, connected, error),
    toolsCount: typeof raw.tools_count === 'number' && Number.isFinite(raw.tools_count)
      ? Math.max(0, Math.trunc(raw.tools_count))
      : 0,
    error,
    lastCheckedAt: num(raw.last_checked_at) ?? 0,
    ...(url ? { url } : {}),
    accountLabel: text(raw.account_label),
    instructions: text(raw.instructions),
    presetId: text(raw.preset_id),
    ...(oauth ? { oauth } : {}),
    ...(toolPolicy ? { toolPolicy } : {}),
  };
}

export function toMcpCatalogPreset(raw: unknown): McpCatalogPreset | null {
  if (!isRecord(raw)) return null;
  const presetId = text(raw.preset_id);
  const name = text(raw.name);
  if (!presetId || !name) return null;
  const defaultArgs = Array.isArray(raw.default_args)
    ? raw.default_args.filter((a): a is string => typeof a === 'string')
    : [];
  const tags = Array.isArray(raw.tags)
    ? raw.tags.filter((t): t is string => typeof t === 'string')
    : [];
  return {
    presetId,
    name,
    title: text(raw.title) || name,
    description: text(raw.description),
    transport: text(raw.transport) || 'stdio',
    defaultUrl: text(raw.default_url),
    defaultCommand: text(raw.default_command),
    defaultArgs,
    requiresToken: raw.requires_token === true,
    tokenLabel: text(raw.token_label) || 'Bearer Token (optional)',
    category: text(raw.category) || 'ecosystem',
    instructions: text(raw.instructions),
    tags,
    supportsMultiAccount: raw.supports_multi_account === true,
  };
}


function serializeTaskMessageLink(link: TaskMessageLink): Json {
  const out: Json = {};
  if (typeof link.sessionId === 'string' && link.sessionId.trim()) out.session_id = link.sessionId.trim();
  if (typeof link.messageId === 'string' && link.messageId.trim()) out.message_id = link.messageId.trim();
  if (typeof link.channel === 'string' && link.channel.trim()) out.channel = link.channel.trim();
  if (typeof link.label === 'string' && link.label.trim()) out.label = link.label.trim();
  if (typeof link.url === 'string' && link.url.trim()) out.url = link.url.trim();
  return out;
}

const LEDGER_STATUS_SET = new Set<TaskLedgerStatus>(['queued', 'in_progress', 'for_review', 'done', 'canceled']);

function normalizeLedgerStatus(raw: unknown, state: string): TaskLedgerStatus {
  const s = text(raw).trim().toLowerCase() as TaskLedgerStatus;
  if (LEDGER_STATUS_SET.has(s)) return s;
  switch (state) {
    case 'waiting':
    case 'ready':
      return 'queued';
    case 'working':
    case 'needs_person':
      return 'in_progress';
    case 'for_review':
      return 'for_review';
    case 'done':
      return 'done';
    default:
      return 'canceled';
  }
}

export function toTaskMessageLink(raw: unknown): TaskMessageLink | null {
  if (!isRecord(raw)) return null;
  const sessionId = text(raw.session_id).trim();
  const messageId = text(raw.message_id).trim();
  const channel = text(raw.channel).trim();
  const label = text(raw.label).trim();
  const url = text(raw.url).trim();
  if (!sessionId && !messageId && !url) return null;
  return {
    ...(sessionId ? { sessionId } : {}),
    ...(messageId ? { messageId } : {}),
    ...(channel ? { channel } : {}),
    ...(label ? { label } : {}),
    ...(url ? { url } : {}),
  };
}

export function toTaskBoardItem(raw: unknown): TaskBoardItem | null {
  if (!isRecord(raw)) return null;
  const itemId = text(raw.item_id).trim();
  const title = text(raw.title).trim();
  if (!itemId || !title) return null;
  const state = text(raw.state).trim() || 'ready';
  const ledgerStatus = normalizeLedgerStatus(raw.ledger_status, state);
  const needs = Array.isArray(raw.needs) ? raw.needs.filter((x): x is string => typeof x === 'string') : [];
  const labels: Record<string, string> = {};
  if (isRecord(raw.labels)) {
    for (const [k, v] of Object.entries(raw.labels)) {
      if (typeof v === 'string') labels[k] = v;
    }
  }
  const messageLinks = Array.isArray(raw.message_links)
    ? raw.message_links.map(toTaskMessageLink).filter((m): m is TaskMessageLink => m !== null)
    : [];
  return {
    itemId,
    title,
    brief: text(raw.brief),
    state,
    ledgerStatus,
    humanStatus: text(raw.human_status) || ledgerStatus.replace('_', ' '),
    needs,
    forBot: text(raw.for_bot),
    holder: text(raw.holder),
    holderSince: num(raw.holder_since) ?? 0,
    attempts: Math.max(0, Math.trunc(num(raw.attempts) ?? 0)),
    question: text(raw.question),
    laterAt: num(raw.later_at),
    laterNote: text(raw.later_note),
    result: text(raw.result),
    priority: Math.trunc(num(raw.priority) ?? 2),
    labels,
    goalId: text(raw.goal_id),
    taskKey: text(raw.task_key),
    messageLinks,
    createdBy: text(raw.created_by) || 'owner',
    createdAt: num(raw.created_at) ?? 0,
    updatedAt: num(raw.updated_at) ?? 0,
  };
}

function normalizeCommentKind(raw: unknown): TaskBoardCommentKind {
  const s = text(raw).trim().toLowerCase();
  if (s === 'review' || s === 'status' || s === 'system') return s;
  return 'comment';
}

export function toTaskBoardComment(raw: unknown): TaskBoardComment | null {
  if (!isRecord(raw)) return null;
  const commentId = text(raw.comment_id).trim();
  const itemId = text(raw.item_id).trim();
  const body = text(raw.body).trim();
  if (!commentId || !itemId || !body) return null;
  return {
    commentId,
    itemId,
    author: text(raw.author).trim() || 'owner',
    body,
    kind: normalizeCommentKind(raw.kind),
    createdAt: num(raw.created_at) ?? 0,
  };
}

export function toTaskBoardAttachment(raw: unknown): TaskBoardAttachment | null {
  if (!isRecord(raw)) return null;
  const attachmentId = text(raw.attachment_id).trim();
  const itemId = text(raw.item_id).trim();
  const name = text(raw.name).trim();
  if (!attachmentId || !itemId || !name) return null;
  return {
    attachmentId,
    itemId,
    name,
    mimeType: text(raw.mime_type).trim() || 'application/octet-stream',
    url: text(raw.url).trim(),
    path: text(raw.path).trim(),
    sizeBytes: Math.max(0, Math.trunc(num(raw.size_bytes) ?? 0)),
    note: text(raw.note),
    addedBy: text(raw.added_by).trim() || 'owner',
    createdAt: num(raw.created_at) ?? 0,
  };
}

export function toTaskBoardEvent(raw: unknown): TaskBoardEvent | null {
  if (!isRecord(raw)) return null;
  const eventId = text(raw.event_id).trim();
  const itemId = text(raw.item_id).trim();
  const eventType = text(raw.event_type).trim();
  if (!eventId || !itemId || !eventType) return null;
  return {
    eventId,
    itemId,
    eventType,
    actor: text(raw.actor).trim() || 'owner',
    summary: text(raw.summary),
    payload: isRecord(raw.payload) ? raw.payload : {},
    createdAt: num(raw.created_at) ?? 0,
  };
}

export function toTaskBoardNotification(raw: unknown): TaskBoardNotification | null {
  if (!isRecord(raw)) return null;
  const notificationId = text(raw.notification_id).trim();
  const itemId = text(raw.item_id).trim();
  const title = text(raw.title).trim();
  if (!notificationId || !itemId || !title) return null;
  const readAt = num(raw.read_at);
  return {
    notificationId,
    itemId,
    eventId: text(raw.event_id).trim(),
    recipient: text(raw.recipient).trim() || 'owner',
    eventType: text(raw.event_type).trim(),
    title,
    body: text(raw.body),
    read: raw.read === true || readAt !== null,
    readAt,
    createdAt: num(raw.created_at) ?? 0,
  };
}

function normalizeReviewStatus(raw: unknown): TaskBoardReviewStatus {
  const s = text(raw).trim().toLowerCase();
  if (s === 'approved' || s === 'changes_requested' || s === 'superseded') return s;
  return 'pending';
}

export function toTaskBoardReview(raw: unknown): TaskBoardReview | null {
  if (!isRecord(raw)) return null;
  const reviewId = text(raw.review_id).trim();
  const itemId = text(raw.item_id).trim();
  if (!reviewId || !itemId) return null;
  const checklist: TaskBoardReviewChecklistItem[] = Array.isArray(raw.checklist)
    ? raw.checklist
        .map((entry): TaskBoardReviewChecklistItem | null => {
          if (typeof entry === 'string') {
            const label = entry.trim();
            return label ? { label, passed: false } : null;
          }
          if (!isRecord(entry)) return null;
          const label = text(entry.label || entry.item).trim();
          return label ? { label, passed: entry.passed === true } : null;
        })
        .filter((e): e is TaskBoardReviewChecklistItem => e !== null)
    : [];
  const decidedAt = num(raw.decided_at);
  const out: TaskBoardReview = {
    reviewId,
    itemId,
    status: normalizeReviewStatus(raw.status),
    requestedBy: text(raw.requested_by).trim() || 'owner',
    reviewer: text(raw.reviewer).trim() || 'owner',
    summary: text(raw.summary),
    checklist,
    feedback: text(raw.feedback),
    decidedBy: text(raw.decided_by).trim(),
    createdAt: num(raw.created_at) ?? 0,
    decidedAt,
  };
  const itemTitle = text(raw.item_title).trim();
  if (itemTitle) out.itemTitle = itemTitle;
  const itemState = text(raw.item_state).trim();
  if (itemState) out.itemState = itemState;
  const itemLedger = text(raw.item_ledger_status).trim();
  if (itemLedger) out.itemLedgerStatus = normalizeLedgerStatus(itemLedger, itemState);
  const itemTaskKey = text(raw.item_task_key).trim();
  if (itemTaskKey) out.itemTaskKey = itemTaskKey;
  return out;
}

function normalizeUnattendedPolicy(raw: unknown): UnattendedApprovalPolicy {
  const s = text(raw).trim().toLowerCase();
  if (s === 'auto_review' || s === 'deny') return s;
  return 'ask';
}

function toAutoReviewConfig(raw: unknown): AutoReviewConfig {
  const r = isRecord(raw) ? raw : {};
  return {
    enabled: r.enabled === true,
    minConfidence: num(r.min_confidence) ?? 0.72,
    taintedConfidence: num(r.tainted_confidence) ?? 0.95,
    unattendedPolicy: normalizeUnattendedPolicy(r.unattended_policy),
    deciderId: text(r.decider_id).trim(),
  };
}

function toExecutionModeState(raw: Json): ExecutionModeState {
  const modes: ExecutionModeOption[] = Array.isArray(raw.modes)
    ? raw.modes
        .filter(isRecord)
        .map((m) => ({
          id: text(m.id).trim(),
          label: text(m.label).trim() || text(m.id).trim(),
          description: text(m.description),
        }))
        .filter((m) => Boolean(m.id))
    : [];
  return {
    autonomyMode: text(raw.autonomy_mode).trim() || 'ask_on_write',
    elevated: raw.elevated === true,
    sandbox: text(raw.sandbox).trim(),
    profile: text(raw.profile).trim() || 'full',
    autoReview: toAutoReviewConfig(raw.auto_review),
    modes,
  };
}

function toResolvedApprovalRecord(raw: unknown): ResolvedApprovalRecord | null {
  if (!isRecord(raw)) return null;
  const approvalId = text(raw.approval_id || raw.id).trim();
  const toolName = text(raw.tool_name).trim();
  if (!approvalId && !toolName) return null;
  const rawArgs = raw.arguments_preview ?? raw.arguments;
  const argumentsPreview = typeof rawArgs === 'string'
    ? rawArgs
    : isRecord(rawArgs)
      ? JSON.stringify(rawArgs)
      : '';
  return {
    approvalId: approvalId || 'appr_' + String(num(raw.created_at) ?? 0),
    sessionId: text(raw.session_id).trim(),
    toolName: toolName || 'unknown',
    status: text(raw.status).trim() || 'resolved',
    reason: text(raw.reason || raw.decision_reason),
    argumentsPreview,
    createdAt: num(raw.created_at) ?? 0,
    resolvedAt: num(raw.resolved_at),
  };
}

function toAutoReviewDecisionRecord(raw: unknown): AutoReviewDecisionRecord | null {
  if (!isRecord(raw)) return null;
  const reviewId = text(raw.review_id).trim();
  const toolName = text(raw.tool_name).trim();
  if (!reviewId && !toolName) return null;
  return {
    reviewId: reviewId || 'arev_unknown',
    toolName: toolName || 'unknown',
    argumentsPreview: text(raw.arguments_preview),
    approved: raw.approved === true,
    reason: text(raw.reason),
    mode: text(raw.mode).trim(),
    tainted: raw.tainted === true,
    unattended: raw.unattended === true,
    sessionId: text(raw.session_id).trim(),
    botId: text(raw.bot_id).trim(),
    dryRun: raw.dry_run === true,
    timestamp: num(raw.timestamp) ?? 0,
  };
}

const PLUGIN_ID_RE = /^[a-z0-9][a-z0-9._-]{0,63}$/i;

function requirePluginId(raw: string): string {
  const id = typeof raw === 'string' ? raw.trim() : '';
  if (!PLUGIN_ID_RE.test(id)) throw new Error('Invalid plugin id');
  return id;
}

function toStringList(raw: unknown): string[] {
  return Array.isArray(raw) ? raw.filter((v): v is string => typeof v === 'string') : [];
}

function toPluginSettingField(raw: unknown): PluginSettingField | null {
  if (!isRecord(raw)) return null;
  const key = text(raw.key).trim();
  const rawType = text(raw.type).trim();
  if (!key || !['boolean', 'number', 'enum', 'json', 'string'].includes(rawType)) return null;
  const field: PluginSettingField = {
    key,
    type: rawType as PluginSettingFieldType,
    label: text(raw.label) || key.replaceAll('_', ' '),
    description: text(raw.description),
  };
  if ('default' in raw) field.default = raw.default;
  if ('value' in raw) field.value = raw.value;
  if (Array.isArray(raw.choices)) field.choices = toStringList(raw.choices);
  return field;
}

function toInstalledPlugin(raw: unknown): InstalledPlugin | null {
  if (!isRecord(raw)) return null;
  const id = (text(raw.id) || text(raw.key)).trim();
  if (!id) return null;
  const name = text(raw.name) || text(raw.title) || id;
  return {
    id,
    key: text(raw.key) || id,
    name,
    title: text(raw.title) || name,
    version: text(raw.version) || '0.0.0',
    description: text(raw.description),
    author: text(raw.author),
    category: text(raw.category) || 'general',
    tags: toStringList(raw.tags),
    entry: typeof raw.entry === 'string' ? raw.entry : null,
    source: text(raw.source) || 'local',
    installed: raw.installed !== false,
    enabled: raw.enabled === true,
    loaded: raw.loaded === true,
    healthy: typeof raw.healthy === 'boolean' ? raw.healthy : null,
    error: text(raw.error),
    hooks: toStringList(raw.hooks),
    tools: toStringList(raw.tools),
    config: isRecord(raw.config) ? raw.config : {},
    settings_schema: Array.isArray(raw.settings_schema)
      ? raw.settings_schema.map(toPluginSettingField).filter((f): f is PluginSettingField => f !== null)
      : [],
    installed_at: text(raw.installed_at),
    updated_at: text(raw.updated_at),
  };
}

function toCatalogPluginEntry(raw: unknown): CatalogPluginEntry | null {
  if (!isRecord(raw)) return null;
  const id = text(raw.id).trim();
  if (!id) return null;
  return {
    id,
    name: text(raw.name) || id,
    version: text(raw.version) || '0.0.0',
    description: text(raw.description),
    author: text(raw.author),
    category: text(raw.category) || 'general',
    tags: toStringList(raw.tags),
    hooks: toStringList(raw.hooks),
    tools: toStringList(raw.tools),
    installed: raw.installed === true,
    enabled: raw.enabled === true,
    featured: raw.featured === true,
  };
}

export function toRoutineEventSource(raw: unknown): RoutineEventSource | null {
  if (!isRecord(raw)) return null;
  const id = text(raw.id);
  if (!id) return null;
  return {
    id,
    label: text(raw.label) || id,
    category: text(raw.category) || 'generic',
    eventTypes: Array.isArray(raw.event_types) ? raw.event_types.filter((v): v is string => typeof v === 'string' && v.length > 0) : [],
    filterHints: Array.isArray(raw.filter_hints) ? raw.filter_hints.filter((v): v is string => typeof v === 'string' && v.length > 0) : [],
  };
}

export function toOpenAIResponseRecord(raw: unknown): OpenAIResponseRecord | null {
  if (!isRecord(raw)) return null;
  const id = text(raw.id).trim();
  if (!id) return null;
  const usageRaw = isRecord(raw.usage) ? raw.usage : {};
  const errRaw = isRecord(raw.error) ? raw.error : null;
  return {
    id,
    object: text(raw.object) || 'response',
    created_at: num(raw.created_at) ?? 0,
    status: text(raw.status) || 'completed',
    model: text(raw.model),
    session_id: text(raw.session_id),
    previous_response_id: typeof raw.previous_response_id === 'string' && raw.previous_response_id ? raw.previous_response_id : null,
    output_text: text(raw.output_text),
    usage: {
      input_tokens: num(usageRaw.input_tokens) ?? 0,
      output_tokens: num(usageRaw.output_tokens) ?? 0,
      total_tokens: num(usageRaw.total_tokens) ?? 0,
    },
    error: errRaw ? { code: text(errRaw.code) || 'error', message: text(errRaw.message) } : null,
    metadata: isRecord(raw.metadata) ? raw.metadata : {},
  };
}

export function toGatewayRunRecord(raw: unknown): GatewayRunRecord | null {
  if (!isRecord(raw)) return null;
  const runId = text(raw.run_id).trim() || text(raw.request_id).trim();
  if (!runId) return null;
  return {
    run_id: runId,
    request_id: text(raw.request_id).trim() || runId,
    session_id: text(raw.session_id),
    status: text(raw.status) || 'unknown',
    prompt: text(raw.prompt),
    created_at: numOrNull(raw.created_at),
    started_at: numOrNull(raw.started_at),
    completed_at: numOrNull(raw.completed_at),
    error: text(raw.error),
    result: isRecord(raw.result) ? raw.result : {},
  };
}


export function toWebPushSubscription(raw: unknown): WebPushSubscription | null {
  if (!isRecord(raw)) return null;
  const subscriptionId = text(raw.subscription_id).trim();
  if (!subscriptionId) return null;
  return {
    subscription_id: subscriptionId,
    endpoint_origin: text(raw.endpoint_origin),
    device_label: text(raw.device_label),
    user_agent: text(raw.user_agent),
    categories: toStringList(raw.categories),
    enabled: raw.enabled !== false,
    has_keys: raw.has_keys === true,
    created_at: num(raw.created_at) ?? 0,
    updated_at: num(raw.updated_at) ?? 0,
    last_sent_at: numOrNull(raw.last_sent_at),
    last_error: text(raw.last_error),
    failure_count: num(raw.failure_count) ?? 0,
  };
}

export function toWebPushDelivery(raw: unknown): WebPushDelivery | null {
  if (!isRecord(raw)) return null;
  const deliveryId = text(raw.delivery_id).trim();
  if (!deliveryId) return null;
  return {
    delivery_id: deliveryId,
    subscription_id: text(raw.subscription_id),
    category: text(raw.category) || 'system',
    title: text(raw.title),
    body: text(raw.body),
    status: text(raw.status) || 'unknown',
    http_status: numOrNull(raw.http_status),
    error: text(raw.error),
    created_at: num(raw.created_at) ?? 0,
  };
}

export function toWebPushSendResult(raw: unknown): WebPushSendResult {
  const rec = isRecord(raw) ? raw : {};
  const deliveriesRaw = Array.isArray(rec.deliveries) ? rec.deliveries : [];
  return {
    targeted: num(rec.targeted) ?? 0,
    sent: num(rec.sent) ?? 0,
    failed: num(rec.failed) ?? 0,
    expired: num(rec.expired) ?? 0,
    dry_run: rec.dry_run === true,
    deliveries: deliveriesRaw
      .filter((d): d is Json => isRecord(d))
      .map((d) => ({
        delivery_id: text(d.delivery_id),
        subscription_id: text(d.subscription_id),
        status: text(d.status) || 'unknown',
        http_status: numOrNull(d.http_status),
        error: text(d.error),
      })),
  };
}

export function toInboundWakeRecord(raw: unknown): InboundWakeRecord | null {
  if (!isRecord(raw)) return null;
  const wakeId = text(raw.wake_id).trim();
  if (!wakeId) return null;
  return {
    wake_id: wakeId,
    source: text(raw.source) || 'external',
    title: text(raw.title),
    body: text(raw.body),
    priority: text(raw.priority) || 'normal',
    session_id: typeof raw.session_id === 'string' && raw.session_id ? raw.session_id : null,
    run_id: typeof raw.run_id === 'string' && raw.run_id ? raw.run_id : null,
    metadata: isRecord(raw.metadata) ? raw.metadata : {},
    status: text(raw.status) || 'received',
    push_sent_count: num(raw.push_sent_count) ?? 0,
    created_at: num(raw.created_at) ?? 0,
  };
}

export function toWebPushStatusSnapshot(raw: unknown): WebPushStatusSnapshot {
  const rec = isRecord(raw) ? raw : {};
  const deliveriesRaw = Array.isArray(rec.recent_deliveries) ? rec.recent_deliveries : [];
  const wakesRaw = Array.isArray(rec.recent_wakes) ? rec.recent_wakes : [];
  return {
    vapid_public_key: text(rec.vapid_public_key),
    subject: text(rec.subject),
    vapid_created_at: num(rec.vapid_created_at) ?? 0,
    subscription_count: num(rec.subscription_count) ?? 0,
    enabled_count: num(rec.enabled_count) ?? 0,
    supported_categories: toStringList(rec.supported_categories),
    recent_deliveries: deliveriesRaw.map(toWebPushDelivery).filter((r): r is WebPushDelivery => r !== null),
    recent_wakes: wakesRaw.map(toInboundWakeRecord).filter((r): r is InboundWakeRecord => r !== null),
  };
}

export function toPeerLinkRecord(raw: unknown): PeerLinkRecord | null {
  if (!isRecord(raw)) return null;
  const peerId = text(raw.peer_id).trim();
  if (!peerId) return null;
  return {
    peer_id: peerId,
    name: text(raw.name) || peerId,
    base_url: text(raw.base_url),
    remote_bot_id: text(raw.remote_bot_id) || 'jaeger',
    local_bot_id: text(raw.local_bot_id) || 'jaeger',
    scope: text(raw.scope) || 'message',
    has_outbound_token: raw.has_outbound_token === true,
    has_inbound_token: raw.has_inbound_token === true,
    enabled: raw.enabled !== false,
    status: text(raw.status) || 'unknown',
    last_seen_at: numOrNull(raw.last_seen_at),
    last_error: typeof raw.last_error === 'string' && raw.last_error ? raw.last_error : null,
    last_latency_ms: numOrNull(raw.last_latency_ms),
    notes: text(raw.notes),
    created_at: num(raw.created_at) ?? 0,
    updated_at: num(raw.updated_at) ?? 0,
  };
}

export function toPeerLinkSummary(raw: unknown, peers: PeerLinkRecord[]): PeerLinkSummary {
  const rec = isRecord(raw) ? raw : {};
  return {
    total: num(rec.total) ?? peers.length,
    enabled: num(rec.enabled) ?? peers.filter((p) => p.enabled).length,
    online: num(rec.online) ?? peers.filter((p) => p.status === 'online').length,
  };
}

export function toPeerExchangeRecord(raw: unknown): PeerExchangeRecord | null {
  if (!isRecord(raw)) return null;
  const exchangeId = text(raw.exchange_id).trim();
  const peerId = text(raw.peer_id).trim();
  if (!exchangeId || !peerId) return null;
  return {
    exchange_id: exchangeId,
    peer_id: peerId,
    direction: text(raw.direction) || 'outbound',
    from_bot: text(raw.from_bot) || 'jaeger',
    to_bot: text(raw.to_bot) || 'jaeger',
    content: text(raw.content),
    reply_content: typeof raw.reply_content === 'string' ? raw.reply_content : null,
    session_id: typeof raw.session_id === 'string' && raw.session_id ? raw.session_id : null,
    run_id: typeof raw.run_id === 'string' && raw.run_id ? raw.run_id : null,
    status: text(raw.status) || 'unknown',
    error: typeof raw.error === 'string' && raw.error ? raw.error : null,
    metadata: isRecord(raw.metadata) ? raw.metadata : {},
    created_at: num(raw.created_at) ?? 0,
  };
}

export function toBotProfileRecord(raw: unknown): BotProfileRecord | null {
  if (!isRecord(raw)) return null;
  const botId = text(raw.bot_id).trim();
  if (!botId) return null;
  const pendingRaw = Array.isArray(raw.pending_questions) ? raw.pending_questions : [];
  const pending_questions: BotPendingQuestion[] = pendingRaw
    .filter(isRecord)
    .map((q) => ({
      assignment_id: text(q.assignment_id),
      title: text(q.title),
      question: text(q.question),
      updated_at: num(q.updated_at) ?? 0,
    }))
    .filter((q) => q.assignment_id || q.question || q.title);
  const kindRaw = text(raw.kind).trim().toLowerCase();
  const kind: 'agent' | 'runner' | undefined = kindRaw === 'agent' || kindRaw === 'runner' ? kindRaw : undefined;
  const aliases = Array.isArray(raw.aliases) ? toStringList(raw.aliases).map((a) => a.trim()).filter(Boolean) : undefined;
  return {
    bot_id: botId,
    name: text(raw.name) || botId,
    role: text(raw.role) || text(raw.specialty) || text(raw.name) || botId,
    specialty: text(raw.specialty),
    instructions: text(raw.instructions),
    model_override: text(raw.model_override),
    backend: text(raw.backend) || 'jaeger_loop',
    acp_agent: text(raw.acp_agent),
    use_worktree: raw.use_worktree !== false,
    enabled: raw.enabled !== false,
    approval_level: text(raw.approval_level) || 'full_access',
    is_chief: raw.is_chief === true,
    color: text(raw.color) || '#6366f1',
    specialties: toStringList(raw.specialties),
    presence: text(raw.presence) || 'idle',
    status_line: text(raw.status_line),
    running_agent_id: text(raw.running_agent_id),
    pending_questions,
    waiting_count: num(raw.waiting_count) ?? pending_questions.length,
    message_count: num(raw.message_count) ?? 0,
    last_message: text(raw.last_message),
    last_activity_at: num(raw.last_activity_at) ?? 0,
    ...(kind ? { kind } : {}),
    ...(aliases !== undefined ? { aliases } : {}),
  };
}

export function toBotDmMessage(raw: unknown): BotDmMessage | null {
  if (!isRecord(raw)) return null;
  const content = text(raw.content);
  const role = text(raw.role) || 'assistant';
  const rawId = raw.id ?? raw.message_id;
  const id = typeof rawId === 'number' || typeof rawId === 'string' ? rawId : role + '-' + String(num(raw.created_at) ?? 0);
  return {
    id,
    role,
    content,
    created_at: num(raw.created_at) ?? 0,
    metadata: isRecord(raw.metadata) ? raw.metadata : {},
  };
}

export function toBotExchangeRecord(raw: unknown): BotExchangeRecord | null {
  if (!isRecord(raw)) return null;
  const exchangeId = text(raw.exchange_id || raw.id).trim();
  const source = text(raw.source_bot_id || raw.from_bot).trim();
  const target = text(raw.target_bot_id || raw.to_bot).trim();
  const body = text(raw.request_text || raw.text || raw.content);
  if (!exchangeId && !source && !target) return null;
  return {
    exchange_id: exchangeId || source + '-' + target + '-' + String(num(raw.created_at) ?? 0),
    source_bot_id: source,
    target_bot_id: target,
    reply_text: text(raw.reply_text),
    updated_at: num(raw.updated_at) ?? undefined,
    text: body,
    created_at: num(raw.created_at) ?? 0,
    hops: num(raw.hops) ?? 0,
    hop_chain: toStringList(raw.hop_chain),
    status: text(raw.status) || 'sent',
  };
}

export function toRemoteHostRecord(raw: unknown): RemoteHostRecord | null {
  if (!isRecord(raw)) return null;
  const alias = text(raw.alias || raw.name || raw.id).trim();
  const hostname = text(raw.hostname || raw.host || raw.base_url).trim();
  if (!alias && !hostname) return null;
  return {
    alias: alias || hostname,
    hostname: hostname || alias,
    user: text(raw.user),
    port: num(raw.port) ?? 22,
    enabled: raw.enabled !== false,
    notes: text(raw.notes),
    status: text(raw.status).trim() || undefined,
    online: typeof raw.online === 'boolean' ? raw.online : undefined,
    latencyMs: num(raw.latency_ms ?? raw.latencyMs) ?? null,
    lastSeenAt: num(raw.last_seen_at ?? raw.lastSeenAt) ?? null,
  };
}

const VALID_VAULT_KINDS = new Set<VaultEntryKind>(['login', 'api_key', 'token', 'note', 'custom']);
const VALID_VAULT_STATUSES = new Set<VaultRequestStatus>(['pending', 'fulfilled', 'denied', 'expired']);

function toVaultKind(value: unknown): VaultEntryKind {
  const s = text(value).trim().toLowerCase() as VaultEntryKind;
  return VALID_VAULT_KINDS.has(s) ? s : 'login';
}

function toVaultStatus(value: unknown): VaultRequestStatus {
  const s = text(value).trim().toLowerCase() as VaultRequestStatus;
  return VALID_VAULT_STATUSES.has(s) ? s : 'pending';
}

export function toVaultSummary(raw: unknown, fallbackEntries: VaultEntryRecord[]): VaultSummary {
  if (!isRecord(raw)) {
    const byKind: Record<string, number> = {};
    for (const e of fallbackEntries) byKind[e.kind] = (byKind[e.kind] ?? 0) + 1;
    return {
      backend: 'unknown',
      total_entries: fallbackEntries.length,
      by_kind: byKind,
      pending_requests: 0,
    };
  }
  const byKind: Record<string, number> = {};
  if (isRecord(raw.by_kind)) {
    for (const [k, v] of Object.entries(raw.by_kind)) {
      const n = num(v);
      if (n !== null) byKind[k] = n;
    }
  }
  return {
    backend: text(raw.backend) || 'unknown',
    total_entries: num(raw.total_entries) ?? fallbackEntries.length,
    by_kind: byKind,
    pending_requests: num(raw.pending_requests) ?? 0,
  };
}

export function toVaultEntryRecord(raw: unknown): VaultEntryRecord | null {
  if (!isRecord(raw)) return null;
  const entryId = text(raw.entry_id).trim();
  if (!entryId) return null;
  const fieldNames = toStringList(raw.field_names);
  const masked: Record<string, string> = {};
  if (isRecord(raw.masked_fields)) {
    for (const [k, v] of Object.entries(raw.masked_fields)) {
      masked[k] = text(v) || '••••••••';
    }
  } else {
    for (const f of fieldNames) masked[f] = '••••••••';
  }
  return {
    entry_id: entryId,
    label: text(raw.label) || entryId,
    kind: toVaultKind(raw.kind),
    site_domain: text(raw.site_domain),
    username: text(raw.username),
    field_names: fieldNames,
    masked_fields: masked,
    has_secret: raw.has_secret === true || fieldNames.length > 0,
    tags: toStringList(raw.tags),
    notes: text(raw.notes),
    backend: text(raw.backend) || 'unknown',
    created_at: num(raw.created_at) ?? 0,
    updated_at: num(raw.updated_at) ?? 0,
    last_used_at: num(raw.last_used_at),
  };
}

export function toVaultRequestRecord(raw: unknown): VaultRequestRecord | null {
  if (!isRecord(raw)) return null;
  const requestId = text(raw.request_id).trim();
  if (!requestId) return null;
  const fields = toStringList(raw.fields);
  return {
    request_id: requestId,
    label: text(raw.label) || requestId,
    kind: toVaultKind(raw.kind),
    site_domain: text(raw.site_domain),
    reason: text(raw.reason),
    requested_by: text(raw.requested_by) || 'agent',
    session_id: text(raw.session_id),
    fields: fields.length > 0 ? fields : ['password'],
    status: toVaultStatus(raw.status),
    entry_id: typeof raw.entry_id === 'string' && raw.entry_id.trim() ? raw.entry_id.trim() : null,
    created_at: num(raw.created_at) ?? 0,
    updated_at: num(raw.updated_at) ?? 0,
    expires_at: num(raw.expires_at) ?? 0,
    resolved_at: num(raw.resolved_at),
    resolution_note: text(raw.resolution_note),
  };
}

export function toVaultAuditEvent(raw: unknown): VaultAuditEvent | null {
  if (!isRecord(raw)) return null;
  const id = num(raw.id);
  const eventType = text(raw.event_type).trim();
  if (id === null || !eventType) return null;
  return {
    id,
    event_type: eventType,
    entry_id: typeof raw.entry_id === 'string' && raw.entry_id.trim() ? raw.entry_id.trim() : null,
    request_id: typeof raw.request_id === 'string' && raw.request_id.trim() ? raw.request_id.trim() : null,
    actor: text(raw.actor) || 'owner',
    detail: text(raw.detail),
    created_at: num(raw.created_at) ?? 0,
  };
}


const VALID_PERMISSION_TIERS: ReadonlySet<PermissionTier> = new Set([
  'read_only',
  'local_safe',
  'workspace_write',
  'external_write',
  'actuation',
  'privileged',
]);

function toPermissionTier(raw: unknown): PermissionTier {
  const s = text(raw).trim().toLowerCase() as PermissionTier;
  return VALID_PERMISSION_TIERS.has(s) ? s : 'read_only';
}

function toGateDecisionKind(raw: unknown): GateDecisionKind {
  const s = text(raw).trim().toLowerCase();
  if (s === 'require_approval' || s === 'simulate_only') return s;
  return 'auto_execute';
}

function toObjectiveRollupStatus(raw: unknown): ObjectiveRollupStatus {
  const s = text(raw).trim().toLowerCase();
  if (s === 'empty' || s === 'running' || s === 'waiting_approval' || s === 'completed' || s === 'failed' || s === 'cancelled') {
    return s;
  }
  return 'running';
}

export function toObjectiveStepRecord(raw: unknown): ObjectiveStepRecord | null {
  if (!isRecord(raw)) return null;
  const key = text(raw.key).trim();
  const title = text(raw.title).trim();
  if (!key || !title) return null;
  return {
    key,
    title,
    brief: text(raw.brief),
    needs: toStringList(raw.needs),
    tier: toPermissionTier(raw.tier),
    for_bot: text(raw.for_bot),
    priority: num(raw.priority) ?? 2,
    is_hardware: raw.is_hardware === true,
    action: text(raw.action),
  };
}

export function toObjectiveGateDecision(raw: unknown): ObjectiveGateDecision | null {
  if (!isRecord(raw)) return null;
  const stepKey = text(raw.step_key).trim();
  if (!stepKey) return null;
  return {
    step_key: stepKey,
    tier: toPermissionTier(raw.tier),
    decision: toGateDecisionKind(raw.decision),
    simulation_only: raw.simulation_only === true,
    reason: text(raw.reason),
  };
}

function toObjectiveDryRunReport(raw: unknown): ObjectiveDryRunReport {
  const r = isRecord(raw) ? raw : {};
  const steps = Array.isArray(r.steps) ? r.steps.length : (num(r.steps_count) ?? 0);
  return {
    summary: text(r.summary),
    risk_level: text(r.risk_level) || 'low',
    reversible: r.reversible !== false,
    steps_count: steps,
    raw: r,
  };
}

export function toObjectivePlanRecord(raw: unknown): ObjectivePlanRecord | null {
  if (!isRecord(raw)) return null;
  const objectiveId = text(raw.objective_id).trim();
  if (!objectiveId) return null;
  const steps = (Array.isArray(raw.steps) ? raw.steps : [])
    .map(toObjectiveStepRecord)
    .filter((s): s is ObjectiveStepRecord => s !== null);
  const decisions = (Array.isArray(raw.decisions) ? raw.decisions : [])
    .map(toObjectiveGateDecision)
    .filter((d): d is ObjectiveGateDecision => d !== null);
  const clearedTiers = toStringList(raw.cleared_tiers).map(toPermissionTier);
  return {
    objective_id: objectiveId,
    title: text(raw.title) || objectiveId,
    objective: text(raw.objective),
    cleared_tiers: clearedTiers,
    created_at: num(raw.created_at) ?? 0,
    steps,
    decisions,
    dry_run: toObjectiveDryRunReport(raw.dry_run),
  };
}

export function toObjectiveRollupJob(raw: unknown): ObjectiveRollupJob | null {
  if (!isRecord(raw)) return null;
  const itemId = text(raw.item_id).trim();
  if (!itemId) return null;
  return {
    item_id: itemId,
    step_key: text(raw.step_key).trim() || itemId,
    title: text(raw.title) || itemId,
    state: text(raw.state) || 'waiting',
    ledger_status: text(raw.ledger_status) || text(raw.state) || 'waiting',
    permission_tier: toPermissionTier(raw.permission_tier),
    gate_decision: toGateDecisionKind(raw.gate_decision),
    simulation_only: raw.simulation_only === true,
    needs: toStringList(raw.needs),
    question: text(raw.question),
    result: text(raw.result),
  };
}

export function toObjectiveRollup(raw: unknown): ObjectiveRollup | null {
  if (!isRecord(raw)) return null;
  const objectiveId = text(raw.objective_id).trim();
  if (!objectiveId) return null;
  const c = isRecord(raw.counts) ? raw.counts : {};
  const jobs = (Array.isArray(raw.jobs) ? raw.jobs : [])
    .map(toObjectiveRollupJob)
    .filter((j): j is ObjectiveRollupJob => j !== null);
  const counts: ObjectiveRollupCounts = {
    total: num(c.total) ?? jobs.length,
    done: num(c.done) ?? 0,
    simulated: num(c.simulated) ?? 0,
    working: num(c.working) ?? 0,
    ready: num(c.ready) ?? 0,
    waiting: num(c.waiting) ?? 0,
    needs_approval: num(c.needs_approval) ?? 0,
    for_review: num(c.for_review) ?? 0,
    failed: num(c.failed) ?? 0,
    cancelled: num(c.cancelled) ?? 0,
  };
  return {
    objective_id: objectiveId,
    title: text(raw.title) || objectiveId,
    status: toObjectiveRollupStatus(raw.status),
    all_settled: raw.all_settled === true,
    updated_at: num(raw.updated_at) ?? 0,
    counts,
    summary: text(raw.summary),
    jobs,
  };
}

export function toBrowserWorkerStatus(raw: unknown): BrowserWorkerStatus {
  const r = isRecord(raw) ? raw : {};
  const port = num(r.port);
  const pid = num(r.pid);
  const result: BrowserWorkerStatus = {
    mode: text(r.mode) || 'unknown',
    running: r.running === true,
    port: port !== null ? port : null,
  };
  if (pid !== null) result.pid = pid;
  if (isRecord(raw)) result.raw = raw;
  return result;
}

export function toBrowserGrantRecord(raw: unknown): BrowserGrantRecord | null {
  if (!isRecord(raw)) return null;
  const pageId = text(raw.page_id).trim();
  const url = text(raw.url).trim();
  if (!pageId || !url) return null;
  const rec: BrowserGrantRecord = {
    ...(typeof raw.paused === 'boolean' ? {paused: raw.paused} : {}),
    ...(typeof raw.selected === 'boolean' ? {selected: raw.selected} : {}),
    url,
    origin: text(raw.origin).trim(),
    page_id: pageId,
    interactive: raw.interactive === true,
    expires_in_s: num(raw.expires_in_s) ?? 0,
  };
  const sid = text(raw.session_id).trim();
  if (sid) rec.session_id = sid;
  return rec;
}

export function toBrowserSessionStatus(raw: unknown): BrowserSessionStatus | null {
  if (!isRecord(raw)) return null;
  const sid = text(raw.session_id).trim();
  if (!sid) return null;
  const activeGrants = (Array.isArray(raw.active_grants) ? raw.active_grants : [])
    .map(toBrowserGrantRecord)
    .filter((g): g is BrowserGrantRecord => g !== null);
  return {
    session_id: sid,
    stopped: raw.stopped === true,
    in_flight: num(raw.in_flight) ?? 0,
    total_grants_used: num(raw.total_grants_used) ?? 0,
    max_total_grants: num(raw.max_total_grants) ?? 20,
    max_active_grants: num(raw.max_active_grants) ?? 4,
    grant_ttl_s: num(raw.grant_ttl_s) ?? 600,
    active_grants: activeGrants,
  };
}

export function toBrowserActionResult(raw: unknown): BrowserActionResult {
  const r = isRecord(raw) ? raw : {};
  const headings: BrowserSnapshotHeading[] | undefined = Array.isArray(r.headings)
    ? r.headings
        .filter(isRecord)
        .map((h) => ({ level: text(h.level), text: text(h.text) }))
    : undefined;
  const out: BrowserActionResult = {
    ok: isRecord(raw) && r.ok !== false,
  };
  if (typeof r.page_id === 'string') out.page_id = r.page_id;
  if (isRecord(r.viewport)) {
    const width = num(r.viewport.width), height = num(r.viewport.height);
    if (width && height) out.viewport = {width, height};
  }
  if (Array.isArray(r.elements)) out.elements = r.elements.slice(0, 80).filter(isRecord)
    .filter(el => Number.isSafeInteger(el.index))
    .map(el => ({index: Number(el.index), tag: text(el.tag), text: text(el.text).slice(0, 120)}));
  if (typeof r.action === 'string') out.action = r.action;
  if (typeof r.url === 'string') out.url = r.url;
  if (typeof r.origin === 'string') out.origin = r.origin;
  if (typeof r.title === 'string') out.title = r.title;
  if (typeof r.text === 'string') out.text = r.text;
  if (headings) out.headings = headings;
  if (typeof r.mime === 'string') out.mime = r.mime;
  if (typeof r.png_base64 === 'string') out.png_base64 = r.png_base64;
  const bytes = num(r.bytes);
  if (bytes !== null) out.bytes = bytes;
  if (typeof r.untrusted === 'boolean') out.untrusted = r.untrusted;
  if (typeof r.note === 'string') out.note = r.note;
  return out;
}

export function toBrowserRevokeResult(raw: unknown): BrowserRevokeResult | null {
  if (!isRecord(raw)) return null;
  const sid = text(raw.session_id).trim();
  const pid = text(raw.page_id).trim();
  if (!sid || !pid) return null;
  return {
    session_id: sid,
    page_id: pid,
    origin: text(raw.origin).trim(),
    closed: raw.closed === true,
  };
}

export function toBrowserStopResult(raw: unknown): BrowserStopResult | null {
  if (!isRecord(raw)) return null;
  const sid = text(raw.session_id).trim();
  if (!sid) return null;
  return {
    session_id: sid,
    stopped: raw.stopped !== false,
    closed_pages: toStringList(raw.closed_pages),
  };
}

export function toIdleRestartActiveMap(raw: unknown): IdleRestartActiveMap {
  if (!isRecord(raw)) return {};
  const out: IdleRestartActiveMap = {};
  for (const [k, v] of Object.entries(raw)) {
    out[k] = toStringList(v);
  }
  return out;
}

export function toIdleRestartStatus(raw: unknown): IdleRestartStatus {
  const r = isRecord(raw) ? raw : {};
  const active = toIdleRestartActiveMap(r.active);
  const activeCounts: Record<string, number> = {};
  if (isRecord(r.active_counts)) {
    for (const [k, v] of Object.entries(r.active_counts)) {
      activeCounts[k] = num(v) ?? 0;
    }
  } else {
    for (const [k, ids] of Object.entries(active)) {
      activeCounts[k] = ids.length;
    }
  }
  const computedTotal = Object.values(activeCounts).reduce((acc, n) => acc + n, 0);
  const state = text(r.state, 'running') || 'running';
  return {
    state,
    accepting_work: typeof r.accepting_work === 'boolean' ? r.accepting_work : state === 'running',
    reason: typeof r.reason === 'string' && r.reason.trim() ? r.reason.trim() : null,
    active,
    active_counts: activeCounts,
    active_total: num(r.active_total) ?? computedTotal,
  };
}

export function toRuntimeLockOwner(raw: unknown): RuntimeLockOwner | null {
  if (!isRecord(raw)) return null;
  const pid = num(raw.pid);
  if (pid === null) return null;
  return {
    pid,
    hostname: text(raw.hostname),
    instance_id: text(raw.instance_id),
    state_dir: text(raw.state_dir),
    started_at: num(raw.started_at) ?? 0,
  };
}

export function toDeliveryLedgerStats(raw: unknown): DeliveryLedgerStats {
  const r = isRecord(raw) ? raw : {};
  const pending = num(r.pending) ?? 0;
  const in_flight = num(r.in_flight) ?? 0;
  const delivered = num(r.delivered) ?? 0;
  const dead_letter = num(r.dead_letter) ?? 0;
  return {
    pending,
    in_flight,
    delivered,
    dead_letter,
    total: num(r.total) ?? (pending + in_flight + delivered + dead_letter),
  };
}

export function toDeliveryObligationRecord(raw: unknown): DeliveryObligationRecord | null {
  if (!isRecord(raw)) return null;
  const obligationId = text(raw.obligation_id).trim();
  if (!obligationId) return null;
  return {
    obligation_id: obligationId,
    channel: text(raw.channel),
    target: text(raw.target),
    direction: text(raw.direction),
    dedupe_key: text(raw.dedupe_key),
    payload: isRecord(raw.payload) ? raw.payload : {},
    status: text(raw.status, 'pending') || 'pending',
    attempt_count: num(raw.attempt_count) ?? 0,
    max_attempts: num(raw.max_attempts) ?? 0,
    retry_not_before: num(raw.retry_not_before) ?? 0,
    last_error: typeof raw.last_error === 'string' && raw.last_error.trim() ? raw.last_error : null,
    claimed_by: typeof raw.claimed_by === 'string' && raw.claimed_by.trim() ? raw.claimed_by : null,
    created_at: num(raw.created_at) ?? 0,
    updated_at: num(raw.updated_at) ?? 0,
    delivered_at: raw.delivered_at === null || raw.delivered_at === undefined ? null : num(raw.delivered_at),
  };
}

export function toWorktreeLease(raw: unknown): WorktreeLease | null {
  if (!isRecord(raw)) return null;
  const leaseId = text(raw.lease_id).trim();
  if (!leaseId) return null;
  return {
    lease_id: leaseId,
    repo: text(raw.repo),
    path: text(raw.path),
    branch: text(raw.branch),
    base_sha: text(raw.base_sha),
    owner_run: text(raw.owner_run),
    created_at: num(raw.created_at) ?? 0,
    heartbeat_at: num(raw.heartbeat_at) ?? 0,
    state: text(raw.state, 'active') || 'active',
    snapshot_ref: typeof raw.snapshot_ref === 'string' && raw.snapshot_ref.trim() ? raw.snapshot_ref.trim() : null,
    metadata: isRecord(raw.metadata) ? raw.metadata : {},
  };
}

export function toWorktreeCounts(raw: unknown): WorktreeCounts {
  const r = isRecord(raw) ? raw : {};
  const out: WorktreeCounts = {
    active: num(r.active) ?? 0,
    idle: num(r.idle) ?? 0,
    snapshotted: num(r.snapshotted) ?? 0,
    released: num(r.released) ?? 0,
  };
  for (const [k, v] of Object.entries(r)) {
    const n = num(v);
    if (n !== null) out[k] = n;
  }
  return out;
}

export function toWorktreeMergeResult(raw: unknown, fallbackStrategy = 'cherry-pick'): WorktreeMergeResult {
  const r = isRecord(raw) ? raw : {};
  return {
    ok: r.ok === true,
    strategy: text(r.strategy, fallbackStrategy) || fallbackStrategy,
    applied_commits: toStringList(r.applied_commits),
    conflicts: toStringList(r.conflicts),
    patch_preview: text(r.patch_preview),
    error: text(r.error),
  };
}

export function toWorktreeReleaseOutcome(raw: unknown, fallbackLeaseId = ''): WorktreeReleaseOutcome {
  const r = isRecord(raw) ? raw : {};
  return {
    lease_id: text(r.lease_id, fallbackLeaseId) || fallbackLeaseId,
    removed: r.removed === true,
    preserved: r.preserved === true,
    snapshot_ref: typeof r.snapshot_ref === 'string' && r.snapshot_ref.trim() ? r.snapshot_ref.trim() : null,
    branch: text(r.branch),
    branch_deleted: r.branch_deleted === true,
    reason: text(r.reason),
  };
}

function toSubagentResumeAssignment(raw: unknown): SubagentResumeAssignment | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Json;
  const assignmentId = text(r.assignment_id);
  if (!assignmentId) return null;
  return {
    assignment_id: assignmentId,
    root_id: text(r.root_id),
    parent_id: text(r.parent_id),
    depth: num(r.depth) ?? 0,
    origin: text(r.origin),
    requester: text(r.requester),
    assignee: text(r.assignee),
    title: text(r.title),
    brief: text(r.brief),
    mode: text(r.mode) || 'work',
    status: text(r.status) || 'unknown',
    outcome: text(r.outcome),
    outcome_detail: text(r.outcome_detail),
    result: text(r.result),
    executions: num(r.executions) ?? 0,
    continuations: num(r.continuations) ?? 0,
    restarts: num(r.restarts) ?? 0,
    last_error_text: text(r.last_error_text),
    agent_id: text(r.agent_id),
    created_at: num(r.created_at) ?? 0,
    updated_at: num(r.updated_at) ?? 0,
    started_at: num(r.started_at) ?? null,
    finished_at: num(r.finished_at) ?? null,
  };
}

function toSubagentResumeSpec(raw: unknown): SubagentResumeSpec {
  const r = raw && typeof raw === 'object' ? (raw as Json) : {};
  const schema =
    r.output_schema && typeof r.output_schema === 'object' && !Array.isArray(r.output_schema)
      ? (r.output_schema as Record<string, unknown>)
      : null;
  const history: SubagentContinuationEntry[] = Array.isArray(r.continuation_history)
    ? r.continuation_history
        .filter((entry): entry is Json => Boolean(entry) && typeof entry === 'object')
        .map((entry) => ({
          at: num(entry.at) ?? null,
          requester: text(entry.requester),
          from_status: text(entry.from_status),
          instruction: text(entry.instruction),
        }))
    : [];
  return {
    output_schema: schema,
    max_schema_retries: num(r.max_schema_retries) ?? 2,
    schema_retries: num(r.schema_retries) ?? 0,
    keeps_worktree: Boolean(r.keeps_worktree),
    worktree_path: text(r.worktree_path),
    worktree_lease_id: text(r.worktree_lease_id),
    auto_resume_enabled: r.auto_resume_enabled === undefined ? true : Boolean(r.auto_resume_enabled),
    max_auto_resumes: num(r.max_auto_resumes) ?? 1,
    checkpoint_step: num(r.checkpoint_step) ?? 0,
    checkpoint_summary: text(r.checkpoint_summary),
    checkpoint_artifacts: Array.isArray(r.checkpoint_artifacts)
      ? r.checkpoint_artifacts.map((x) => String(x)).filter(Boolean)
      : [],
    checkpoint_updated_at: num(r.checkpoint_updated_at) ?? null,
    last_stop_reason: text(r.last_stop_reason),
    last_validation_errors: Array.isArray(r.last_validation_errors)
      ? r.last_validation_errors.map((x) => String(x)).filter(Boolean)
      : [],
    parsed_output: 'parsed_output' in r ? r.parsed_output : null,
    continuation_history: history,
  };
}

function toSubagentResumeItem(raw: unknown): SubagentResumeItem | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Json;
  const assignment = toSubagentResumeAssignment(r.assignment);
  if (!assignment) return null;
  return {
    assignment,
    resume_spec: toSubagentResumeSpec(r.resume_spec),
    continuable: Boolean(r.continuable),
  };
}

function toSubagentResumeCounts(raw: unknown): SubagentResumeCounts {
  const r = raw && typeof raw === 'object' ? (raw as Json) : {};
  const byStatus: Record<string, number> = {};
  if (r.by_status && typeof r.by_status === 'object' && !Array.isArray(r.by_status)) {
    for (const [k, v] of Object.entries(r.by_status as Json)) {
      const n = num(v);
      if (n !== null) byStatus[k] = n;
    }
  }
  return {
    by_status: byStatus,
    resumable: num(r.resumable) ?? 0,
    with_schema: num(r.with_schema) ?? 0,
    with_worktree: num(r.with_worktree) ?? 0,
    auto_resume_enabled: num(r.auto_resume_enabled) ?? 0,
  };
}

function toSubagentResumeEvent(raw: unknown): SubagentResumeEvent | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Json;
  const eventType = text(r.event_type) || text(r.kind) || text(r.type);
  if (!eventType) return null;
  const ev: SubagentResumeEvent = {
    event_type: eventType,
    detail: text(r.detail) || text(r.message),
    created_at: num(r.created_at) ?? num(r.at) ?? null,
  };
  const id = num(r.id);
  if (id !== null) ev.id = id;
  return ev;
}

function toSystemBackupDiscoveredDb(raw: unknown): SystemBackupDiscoveredDb | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Json;
  const relPath = text(r.rel_path);
  if (!relPath) return null;
  return {
    rel_path: relPath,
    size_bytes: num(r.size_bytes) ?? 0,
  };
}

function toSystemBackupDbEntry(raw: unknown): SystemBackupDbEntry | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Json;
  const relPath = text(r.rel_path);
  if (!relPath) return null;
  return {
    rel_path: relPath,
    size_bytes: num(r.size_bytes) ?? 0,
    sha256: text(r.sha256),
    integrity_ok: Boolean(r.integrity_ok),
    integrity_detail: text(r.integrity_detail),
    journal_mode: text(r.journal_mode),
    table_count: num(r.table_count) ?? 0,
  };
}

function toSystemBackupManifest(raw: unknown): SystemBackupManifest | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Json;
  const backupId = text(r.backup_id);
  if (!backupId) return null;
  const databases = (Array.isArray(r.databases) ? r.databases : [])
    .map(toSystemBackupDbEntry)
    .filter((entry): entry is SystemBackupDbEntry => entry !== null);
  return {
    schema_version: num(r.schema_version) ?? 1,
    backup_id: backupId,
    created_at: text(r.created_at),
    label: text(r.label),
    source_dir: text(r.source_dir),
    total_bytes: num(r.total_bytes) ?? databases.reduce((sum, entry) => sum + entry.size_bytes, 0),
    verified: Boolean(r.verified),
    databases,
  };
}

function toSystemBackupVerifyReport(raw: unknown): SystemBackupVerifyReport | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Json;
  const backupId = text(r.backup_id);
  if (!backupId) return null;
  const entries = (Array.isArray(r.entries) ? r.entries : [])
    .map(toSystemBackupDbEntry)
    .filter((entry): entry is SystemBackupDbEntry => entry !== null);
  return {
    backup_id: backupId,
    backup_dir: text(r.backup_dir),
    ok: Boolean(r.ok),
    checked_count: num(r.checked_count) ?? entries.length,
    errors: Array.isArray(r.errors) ? r.errors.map((e) => String(e)).filter(Boolean) : [],
    entries,
  };
}

function toSystemBackupRestoreReport(raw: unknown): SystemBackupRestoreReport | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Json;
  const backupId = text(r.backup_id);
  if (!backupId) return null;
  return {
    backup_id: backupId,
    target_dir: text(r.target_dir),
    restored_paths: Array.isArray(r.restored_paths) ? r.restored_paths.map((p) => String(p)).filter(Boolean) : [],
    safety_backup_id: typeof r.safety_backup_id === 'string' && r.safety_backup_id ? r.safety_backup_id : null,
    verified: Boolean(r.verified),
  };
}

function toSystemBackupPruneReport(raw: unknown): SystemBackupPruneReport | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Json;
  return {
    kept_ids: Array.isArray(r.kept_ids) ? r.kept_ids.map((id) => String(id)).filter(Boolean) : [],
    removed_ids: Array.isArray(r.removed_ids) ? r.removed_ids.map((id) => String(id)).filter(Boolean) : [],
    freed_bytes: num(r.freed_bytes) ?? 0,
  };
}

function toAgentIdentityResponse(raw: unknown): AgentIdentityResponse {
  const r = isRecord(raw) ? raw : {};
  const id = isRecord(r.identity) ? r.identity : {};
  const identity: AgentIdentityProfile = {
    ai_name: text(id.ai_name),
    owner_name: text(id.owner_name),
    mission: text(id.mission),
    personality: text(id.personality),
    custom_instructions: text(id.custom_instructions),
    ...(typeof id.start_mode === 'string' ? { start_mode: id.start_mode } : {}),
    ...(typeof id.updated_at === 'number' ? { updated_at: id.updated_at } : {}),
  };
  return {
    identity,
    compiled_prompt: text(r.compiled_prompt),
  };
}

function toOnboardingStatus(raw: unknown): OnboardingStatus {
  const r = raw && typeof raw === 'object' ? (raw as Json) : {};
  const routingRaw = r.model_routing && typeof r.model_routing === 'object' ? (r.model_routing as Record<string, unknown>) : {};
  const identityRaw = r.identity && typeof r.identity === 'object' ? (r.identity as Record<string, unknown>) : {};
  return {
    completed: Boolean(r.completed),
    completed_at: num(r.completed_at) ?? null,
    identity: identityRaw,
    identity_customized: Boolean(r.identity_customized),
    model_routing: routingRaw,
    starter_skills_count: num(r.starter_skills_count) ?? 0,
    channels_configured: Array.isArray(r.channels_configured)
      ? r.channels_configured.map((c) => String(c)).filter(Boolean)
      : [],
    active_goals_count: num(r.active_goals_count) ?? 0,
    droid_available: Boolean(r.droid_available),
    living_avatar_configured: Boolean(r.living_avatar_configured),
    autonomy_enabled: r.autonomy_enabled === undefined ? true : Boolean(r.autonomy_enabled),
    next_steps: Array.isArray(r.next_steps) ? r.next_steps.map((s) => String(s)).filter(Boolean) : [],
  };
}

const MEMORY_RECORD_KINDS = new Set<MemoryRecordKind>(['fact', 'learning', 'user', 'wiki']);
const MEMORY_RECORD_SCOPES = new Set<MemoryRecordScope>(['global', 'project']);
const PROJECT_MEMORY_MODES = new Set<ProjectMemoryScopeMode>(['default', 'project_only', 'off']);

export function toMemoryRecord(raw: unknown): MemoryRecord | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Json;
  const id = text(r.id);
  if (!id) return null;
  const rawKind = text(r.kind) as MemoryRecordKind;
  const kind: MemoryRecordKind = MEMORY_RECORD_KINDS.has(rawKind) ? rawKind : 'fact';
  const rawScope = text(r.scope) as MemoryRecordScope;
  const scope: MemoryRecordScope = MEMORY_RECORD_SCOPES.has(rawScope) ? rawScope : 'global';
  return {
    id,
    kind,
    key: text(r.key),
    text: typeof r.text === 'string' ? r.text : '',
    scope,
    project_id: typeof r.project_id === 'string' && r.project_id.trim() ? r.project_id.trim() : null,
    source_session_id: typeof r.source_session_id === 'string' && r.source_session_id.trim() ? r.source_session_id.trim() : null,
    source_turn_id: typeof r.source_turn_id === 'string' && r.source_turn_id.trim() ? r.source_turn_id.trim() : null,
    created_at: num(r.created_at) ?? 0,
    updated_at: num(r.updated_at) ?? 0,
    reason: typeof r.reason === 'string' && r.reason.trim() ? r.reason.trim() : null,
    category: typeof r.category === 'string' && r.category.trim() ? r.category.trim() : null,
    tags: Array.isArray(r.tags) ? r.tags.map((t) => String(t).trim()).filter(Boolean) : [],
  };
}

export function toMemoryExplanation(raw: unknown): MemoryExplanation | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Json;
  const record = toMemoryRecord(r.record);
  if (!record) return null;
  return {
    record,
    reason: text(r.reason),
    source_session_id: typeof r.source_session_id === 'string' && r.source_session_id.trim() ? r.source_session_id.trim() : null,
    source_turn_id: typeof r.source_turn_id === 'string' && r.source_turn_id.trim() ? r.source_turn_id.trim() : null,
    source_excerpt: typeof r.source_excerpt === 'string' && r.source_excerpt.trim() ? r.source_excerpt : null,
    origin_store: text(r.origin_store) || record.kind,
    recall_count: num(r.recall_count) ?? 0,
    parent_ids: Array.isArray(r.parent_ids) ? r.parent_ids.map((p) => String(p).trim()).filter(Boolean) : [],
  };
}

export function toProjectMemoryScope(raw: unknown, fallbackProjectId = ''): ProjectMemoryScope {
  const r = raw && typeof raw === 'object' ? (raw as Json) : {};
  const rawMode = text(r.mode) as ProjectMemoryScopeMode;
  const mode: ProjectMemoryScopeMode = PROJECT_MEMORY_MODES.has(rawMode) ? rawMode : 'default';
  return {
    project_id: text(r.project_id) || fallbackProjectId,
    mode,
    updated_at: num(r.updated_at) ?? null,
  };
}
