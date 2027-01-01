// The one contract between Nexus and the Jaeger gateway. Every screen imports the gateway from
// `src/gateway`; nothing else may open a socket or call the backend.
//
// Two wire shapes live behind this file and are translated inside the package:
//  - JSON-RPC 2.0 over the WebSocket at `/v1/rpc/ws` (`jaeger-gateway-v1`, see
//    `packages/jaeger-gateway/src/jaeger_gateway/contracts/{base,canonical,events}.py`).
//  - Plain HTTP JSON routes (`routes_sessions.py`, `routes_models.py`, `routes_system_admin.py`).

import type { MailStewardNativeProxy } from './mail-steward-auth.ts';
export type { MailStewardNativeProxy } from './mail-steward-auth.ts';
import type {
  MailStewardDiscoveryResult,
  MailStewardLedgerResult,
  MailStewardMutationResult,
  MailStewardRunResult,
  MailStewardSettings,
  MailStewardSettingsPatch,
  MailStewardStatusSnapshot,
} from './mail-steward.ts';
export * from './mail-steward.ts';
import type { WorldviewAPI } from './worldview.ts';
export * from './worldview.ts';

export type HistoryToolCall = {
  callId: string;
  tool: string;
  status: 'running' | 'complete' | 'error';
  args?: unknown;
  output?: string;
  error?: string;
  durationMs?: number;
};

export type HistoryMessage = {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  createdAt: number; // epoch milliseconds
  error?: string;
  thinking?: string;
  tools?: HistoryToolCall[];
  metadata?: Record<string, unknown>;
};

export type SessionSummary = {
  sessionId: string;
  title: string;
  updatedAt: number;
  pinned?: boolean;
  archived?: boolean;
  status?: string;
  isGroup?: boolean;
  groupId?: string;
  agentIds?: string[];
  isDispatch?: boolean;
  isHome?: boolean;
  workspace?: string | null;
  worktree?: string | null;
  agentId?: string | null;
  isDispatcher?: boolean;
  canonicalSessionId?: string;
  legacySessionId?: string;
};
export type SessionListOptions = { archived?: 'exclude' | 'only' | 'include'; limit?: number };
export type SessionExportFormat = 'md' | 'jsonl';
export type SessionExportFile = { filename: string; mime: string; text: string };
/** One message match from GET /v1/chat/search. The excerpt marks matched words with [brackets]. */
export type ChatSearchHit = { messageId: number; sessionId: string; sessionTitle: string; role: string; excerpt: string; createdAt: number };
/** A chat in a branch lineage (GET /v1/sessions/{id}/lineage). `missing` marks a parent that was deleted. */
export type LineageNode = { sessionId: string; title: string; createdAt: number; forkedAtMessageId?: number; missing?: boolean };
/** Parents (nearest first) and direct branches of a chat. */
export type SessionLineage = { session: LineageNode; parent: LineageNode | null; ancestors: LineageNode[]; children: LineageNode[] };
export type SessionCheckpoint = { checkpointId: string; workspace: string; label: string; timestamp: number };
export type SessionDiffInfo = {
  sessionId: string;
  workspace: string;
  changedFiles: string[];
  unifiedDiff: string;
  shadowDiff: string;
  checkpoints: SessionCheckpoint[];
};
export type SessionRewindResult = {
  ok: boolean;
  sessionId: string;
  workspace: string;
  restoredTo: string | null;
  undoCheckpointId: string | null;
  trimmedMessages: number;
  error?: string;
};
export type SessionCompressResult = {
  ok: boolean;
  sessionId: string;
  compacted: boolean;
  beforeMessages: number;
  beforeTokensEst: number;
  afterTokensEst: number;
  summary: string;
  error?: string;
};

export type SessionContextItem = {
  id: string;
  kind: 'system' | 'rule' | 'skill' | 'memory' | 'file' | string;
  label: string;
  path?: string;
  estTokens: number;
  enabled: boolean;
  removable: boolean;
};

export type SessionContextSnapshot = {
  ok: boolean;
  sessionId: string;
  items: SessionContextItem[];
  disabledIds: string[];
  attachedFiles: string[];
  historyMessages: number;
  historyEstTokens: number;
  totalEstTokens: number;
  activeCount: number;
  totalCount: number;
};

export type ModelOptions = { effort?:string; fast?:boolean; service_tier?:string; extended_context?:boolean };
export type ModelInfo = {
  roomCompany?:string;
  providerLabel?:string;
  usage?:{remaining_percent:number;resets_at?:string;five_hour_remaining_percent?:number;weekly_remaining_percent?:number};
  capabilities?:{fast?:boolean;reasoning_efforts?:string[];service_tiers?:string[];context_tokens?:number};
  options?:ModelOptions;
  scores?:{coding?:number;everyday?:number};
  available?:boolean;
  chatCapable?:boolean;
  id: string; label: string; provider?: string; isCloud?: boolean };

export type RoutingInfo = { primary: string; fallback: string; primaryPinned: boolean; [k: string]: unknown };

export type RequestApprovalChoice = 'approve' | 'allow_session' | 'allow_always' | 'deny';
export type RequestDecision = RequestApprovalChoice | 'answer';

export type ClarifyChoiceOption = {
  id: string;
  label: string;
  description?: string;
  recommended?: boolean;
};

export type TodoStepStatus = 'pending' | 'in_progress' | 'done' | 'skipped' | 'failed';
export type TodoStep = {
  id: string;
  title: string;
  status: TodoStepStatus;
};

export type SessionInteractiveMode = 'agent' | 'plan' | 'chat';
export type SessionModeInfo = {
  sessionId: string;
  mode: SessionInteractiveMode;
  override: boolean;
  globalMode?: string;
};

export type SlashCommandSpec = {
  name: string;
  usage: string;
  summary: string;
  kind: 'rpc' | 'workflow' | 'mode' | 'skill' | string;
  takesArgs?: boolean;
};

export type CoordinationStreamMetadata = {
  source: 'coordination_stream';
  kind?: 'peer_message' | 'peer_reply' | 'routine_wake' | string;
  from_bot?: string;
  to_bot?: string;
  target_session_id?: string;
  status?: 'queued' | 'completed' | 'failed' | string;
  hop?: number;
  hop_chain?: string[];
  preview?: string;
  routine_id?: string;
  routine_name?: string;
  trigger_type?: string;
  chain_id?: string;
  [key: string]: unknown;
};

export type GroupConversationMode =
  | 'natural'
  | 'casual'
  | 'round_robin'
  | 'independent'
  | 'debate'
  | 'consensus'
  | 'collaboration'
  | 'lead_reviewer'
  | 'mention_only'
  | 'custom';

export type GroupAgentRoomConfig = {
  muted?: boolean;
  model?: string;
  personality?: string;
  speaking_weight?: number;
  tool_permission?: 'default' | 'read_only' | 'disabled' | 'full' | string;
  max_tokens?: number;
};

export type GroupRoomSettings = {
  conversation_mode: GroupConversationMode | string;
  speaker_selection: 'intelligent' | 'round_robin' | 'weighted_random' | 'leader_first' | 'mention_only' | string;
  default_leader: string;
  room_paused: boolean;
  auto_participation: boolean;
  agent_discussion: boolean;
  independent_thinking: boolean;
  suppress_repetitive: boolean;
  allow_disagreements: boolean;
  allow_silence: boolean;
  owner_interruption: boolean;
  auto_followups: number;
  max_rounds: number;
  response_delay: 'adaptive' | 'instant' | 'paced' | string;
  participation_balance: 'balanced' | 'expertise_first' | 'free' | string;
  shared_room_history: boolean;
  individual_agent_memory: boolean;
  shared_project_knowledge: boolean;
  cross_room_memory: 'off' | 'opt_in' | 'on' | string;
  agent_configs: Record<string, GroupAgentRoomConfig>;
  token_budget: number;
  cost_budget_usd: number;
  custom_rules: string;
  routing_diagnostics: boolean;
  round_robin_cursor?: number;
};

export type GroupTypingAgent = {
  agentId: string;
  name: string;
  role?: string;
  phase?: string;
};

export type MessageReactionEntry = {
  emoji: string;
  count: number;
  actors: Array<{ id: string; name: string }>;
};

export type GroupPresetEntry = {
  id: string;
  name: string;
  description: string;
  custom?: boolean;
  settings: GroupRoomSettings;
};

export type GatewayEvent =
  | { type: 'connection'; state: 'connecting' | 'open' | 'closed' }
  | { type: 'history'; messages: HistoryMessage[]; continuing?: boolean }
  | { type: 'message.delta'; channel: 'answer' | 'reasoning'; delta: string; requestId: string }
  | { type: 'tool.delta'; callId?: string; tool?: string; step?: number; delta: string; requestId?: string }
  | { type: 'tool.start' | 'tool.complete'; callId: string; tool: string; args?: unknown; output?: string; error?: string; durationMs?: number; senderId?: string; senderName?: string }
  | { type: 'run.steered'; prompt: string; requestId?: string; messageId?: string; receiptId?: string; createdAt?: number }
  | {
      type: 'request.open';
      requestId: string;
      kind: string;
      prompt?: string;
      toolName?: string;
      command?: string;
      choices?: RequestApprovalChoice[];
      options?: ClarifyChoiceOption[];
      multiSelect?: boolean;
      allowFreeform?: boolean;
    }
  | { type: 'request.answered'; requestId: string }
  | { type: 'message.complete'; requestId: string; content: string; modelReceipt?: Record<string, unknown> }
  | { type: 'browser.open'; sessionId: string; url: string; actionId: string; requestId: string }
  | { type: 'turn.state'; state: string }
  | { type: 'todo.updated'; steps: TodoStep[]; requestId?: string }
  | { type: 'session.mode_changed'; mode: SessionInteractiveMode; override?: boolean }
  | { type: 'scheduled.result'; summary?: string; payload?: Record<string, unknown> }
  | { type: 'coordination.stream'; sessionId: string; messageId: string; content?: string; createdAt?: number; metadata: CoordinationStreamMetadata }
  | { type: 'group.typing'; mode: string; typingAgents: GroupTypingAgent[]; requestId?: string }
  | { type: 'group.speaker_completed'; senderId: string; senderName: string; senderRole?: string; modelId?: string; hopCount?: number; content: string; consensus?: boolean; requestId?: string }
  | { type: 'group.reaction'; groupId: string; messageId: string; reactions: MessageReactionEntry[]; requestId?: string }
  | { type: 'group.settings_updated'; groupId: string; settings: GroupRoomSettings }
  | { type: 'worldview.eventSelected'; payload: Record<string, unknown> }
  | { type: 'worldview.command'; payload: Record<string, unknown> }
  | { type: 'settings.updated'; revisionId: string; changedKeys: string[]; actor?: string }
  | { type: 'error'; message: string; requestId?: string };

export type RoutineTriggerType = 'cron' | 'interval' | 'webhook' | 'event';
export type RoutineDeliverTo = 'bot_dm' | 'main_chat' | 'channel' | 'silent';
export type RoutineDeliveryChannel =
  | 'local_log'
  | 'imessage'
  | 'telegram'
  | 'discord'
  | 'slack'
  | 'matrix'
  | 'webhook'
  | 'email';
export type RoutineLifecycleStatus =
  | 'active'
  | 'paused'
  | 'outside_window'
  | 'cooldown'
  | 'disabled'
  | 'expired';
export type RoutineEventSource = {
  id: string;
  label: string;
  category: string;
  eventTypes: string[];
  filterHints: string[];
};
export type RoutineControlsPatch = {
  enabled?: boolean;
  pausedUntil?: number | null;
  expiresAt?: number | null;
  maxRuns?: number | null;
  activeHours?: string;
  activeDays?: string;
  cooldownS?: number | null;
  eventSource?: string;
  eventFilter?: string;
};
export type RoutineDeliveryOptions = {
  botId?: string;
  deliverTo?: RoutineDeliverTo;
  deliveryChannel?: RoutineDeliveryChannel | string;
  deliveryRecipient?: string;
  triggerType?: RoutineTriggerType;
  eventSource?: string;
  eventFilter?: string;
  activeHours?: string;
  activeDays?: string;
  cooldownS?: number | null;
  pausedUntil?: number | null;
  expiresAt?: number | null;
  maxRuns?: number | null;
};
export type Routine = {
  botId?: string;
  id: string;
  name: string;
  enabled: boolean;
  triggerType?: RoutineTriggerType | string;
  cronExpr?: string;
  eventSource?: string;
  eventFilter?: string;
  hasWebhookToken?: boolean;
  deliverTo?: RoutineDeliverTo | string;
  deliveryChannel?: RoutineDeliveryChannel | string;
  deliveryRecipient?: string;
  pausedUntil?: number | null;
  expiresAt?: number | null;
  maxRuns?: number | null;
  runCount?: number;
  activeHours?: string;
  activeDays?: string;
  cooldownS?: number | null;
  lifecycleStatus?: RoutineLifecycleStatus | string;
};
export type RoutineCreatedResult = {
  routine: Routine;
  /** One-time webhook secret returned on webhook routine creation or token rotation. */
  webhookToken?: string;
};
export type RoutineEventMatch = {
  routineId: string;
  botId: string;
  name: string;
  eventSource: string;
  eventFilter: string;
};
export type RoutineEventActivationInput = {
  eventSource: string;
  eventType?: string;
  payload?: Record<string, unknown>;
  dryRun?: boolean;
};
export type RoutineEventActivationResult = {
  eventSource: string;
  eventType: string;
  dryRun: boolean;
  matchedCount: number;
  triggeredCount: number;
  matched: RoutineEventMatch[];
  errors: Array<{ routineId: string; name: string; error: string }>;
};
export type RoutineHealthState = 'ok' | 'degraded' | 'failing' | 'stopped';
export type RoutineHealth = {
  state: RoutineHealthState;
  consecutiveFailures: number;
  lastSuccessAt: number | null;
  lastFailureAt: number | null;
  openIncidents: number;
};
export type RoutineRunEntry = {
  jobId: string;
  runId: string | null;
  fireSeq: number;
  status: string;
  trigger: string;
  runKind: string;
  dueAt: number | null;
  startedAt: number | null;
  completedAt: number | null;
  durationS: number | null;
  summary: string;
  caughtUp: boolean;
  missedSlots: number;
};
export type RoutineIncident = {
  incidentId: string;
  routineKey: string;
  state: 'open' | 'resolved' | 'closed';
  failureType: string;
  error: string;
  firstSeenAt: number;
  lastSeenAt: number;
  occurrences: number;
  lastJobId: string;
  resolvedAt: number | null;
  closedAt: number | null;
  resolution: string;
};
export type RoutineCatchUpItem = {
  jobId: string;
  routineKey: string;
  dueAt: number | null;
  policy: string;
  missedSlots: number;
  notBefore: number | null;
};
export type RoutineCatchUpStatus = {
  overdue: RoutineCatchUpItem[];
  planned: RoutineCatchUpItem[];
};
export type RoutineRunsReport = {
  routineKey: string;
  health: RoutineHealth;
  runs: RoutineRunEntry[];
  incidents: RoutineIncident[];
};
export type ApprovalChoice='manual'|'smart'|'off';
export type VersionTarget='client'|'backend';
export type TrayNotice={id:string;title:string;body:string;unread:boolean};
export interface FooterAPI {
  notifications():Promise<TrayNotice[]>;
  markRead(ids:string[]):Promise<void>;
  dismiss(id:string):Promise<void>;
  signIn():Promise<string>;
  projects():Promise<{name:string;path:string}[]>;
  change(sid:string|null,path:string):Promise<string>;
  reveal(path:string):Promise<void>;
  approval(mode:ApprovalChoice):Promise<void>;
  updates(target:VersionTarget):Promise<{latest:string;notes:string;available:boolean}>;
  apply(target:VersionTarget,version:string):Promise<void>;
}
export interface DestinationsAPI {
  read(id: string, params?: Record<string, unknown>): Promise<Record<string, unknown>>;
  action(id: string, action: string, input?: Record<string, unknown>): Promise<Record<string, unknown>>;
}

export type NavigationAgent = {
  id: string;
  name: string;
  callsign?: string;
  role?: string;
  kind?: 'agent' | 'runner';
};

export type PoolAdvisory = {
  provider_id: string;
  label: string;
  status: 'exhausted' | 'low' | 'balanced' | 'underutilized' | 'unverified' | 'disconnected' | string;
  remaining_percent: number | null;
  resets_at: number | null;
  requests_24h: number;
  tokens_24h: number;
  recommendation: string;
};
export type GrokSignInStatus = {
  status: string;
  connected?: boolean;
  user_code?: string;
  verification_uri?: string;
  verification_uri_complete?: string;
  expires_at?: number;
  error?: string;
};
export type PlanSummary = {
  connections: {
    provider_id:string; label:string; billing_kind?:string; status:string; qualified:boolean;
    model_id:string; suspended:boolean; quota_remaining_pct?:number|null; quota_reset_at:number|null;
    estimate_source?:string;
  }[];
  pool_advisories?: PoolAdvisory[];
  sign_in:string;
  grok_sign_in?: GrokSignInStatus;
}
export type GuidedLesson = {id:string; title:string; summary:string; prompt:string; permissions:string[]};
export type WorkProfile = {id:string; name:string; instructions:string; version:number; template:boolean};
export type ProfileChange = {action:'create'; name:string; instructions:string} |
  {action:'edit'; id:string; version:number; name:string; instructions:string} |
  {action:'delete'; id:string; version:number};
export type ProfileList = {profiles:WorkProfile[]; changed?:string};

export interface Gateway {
  workProfiles?(change?:ProfileChange):Promise<ProfileList>;
  mediaPolicy?(): Promise<{policy:{camera_enabled:boolean;microphone_enabled:boolean}}>;
  setMediaPolicy?(patch:Record<string,boolean>): Promise<{policy:{camera_enabled:boolean;microphone_enabled:boolean}}>;
  pairChatPhone?(): Promise<{device:{device_id:string;pair_token:string}}>;
  chatPhones?(): Promise<{devices:{device_id:string;name:string;revoked:boolean;expired:boolean}[]}>;
  revokeChatPhone?(id:string): Promise<Record<string,unknown>>;
  planSummary?(): Promise<PlanSummary>;
  planLogin?(): Promise<{url:string}>;
  planLogout?(): Promise<{remote_revoked:boolean}>;
  grokLogin?(): Promise<GrokSignInStatus>;
  grokLogout?(): Promise<{ok:boolean;status:string}>;
  planVerify?(): Promise<{ok:boolean}>;
  planUsage?(): Promise<{by_provider:{provider_id:string;requests:number;tokens_in:number;tokens_out:number}[];active_reservations:number}>;
  guidedLessons?(): Promise<{lessons:GuidedLesson[]}>;
  saveOwnerName?(name:string): Promise<Record<string,unknown>>;
  setupReadiness?(): Promise<{ready:boolean;missing:string[]}>;
  destinations?: DestinationsAPI;
  settings?: {
    read(tab: string): Promise<Record<string, unknown>>;
    save(tab: string, patch: Record<string, unknown>): Promise<Record<string, unknown>>;
    action(tab: string, action: string, input?: Record<string, unknown>): Promise<Record<string, unknown>>;
  };
  navigation?:{
    status():Promise<{inbox?:number;routineAlert?:boolean}>;
    agentIdentity?(id:string,identity?:Record<string,string>):Promise<Record<string,string>>;
    createAgent(name:string,identity?:Record<string,string>):Promise<{id:string;name:string}>;
    createGroup(title:string,agentIds:string[],locks?:Record<string,string>,mode?:string):Promise<SessionSummary>;
    listGroups?():Promise<Array<{sessionId:string;title:string;updatedAt:number;memberCount:number;groupId?:string;conversationMode?:string;roomPaused?:boolean}>>;
    agents():Promise<NavigationAgent[]>;
    chat(agentId:string,title?:string):Promise<SessionSummary>;
    openPersistent?(agentId:string):Promise<SessionSummary>;
  };
  groups?: {
    getSettings(groupId: string): Promise<{ group: Record<string, unknown>; settings: GroupRoomSettings }>;
    updateSettings(groupId: string, patch: Record<string, unknown>): Promise<{ group: Record<string, unknown>; settings: GroupRoomSettings }>;
    listPresets(): Promise<{ modes: string[]; speaker_selections: string[]; global_defaults: GroupRoomSettings; presets: GroupPresetEntry[] }>;
    savePreset(input: { name?: string; description?: string; settings: Record<string, unknown>; set_global_defaults?: boolean }): Promise<Record<string, unknown>>;
    addMember(groupId: string, member: { member_id: string; display_name: string }): Promise<Record<string, unknown>>;
    removeMember(groupId: string, memberId: string): Promise<Record<string, unknown>>;
    stop(groupId: string, keepActive?: boolean): Promise<Record<string, unknown>>;
    pause(groupId: string): Promise<{ settings: GroupRoomSettings }>;
    resume(groupId: string): Promise<{ settings: GroupRoomSettings }>;
    toggleReaction(groupId: string, input: { message_id?: string; session_message_id?: string; emoji: string; actor_id?: string; actor_name?: string }): Promise<{ reactions: MessageReactionEntry[] }>;
  };
  sidebarTabs?: { list():Promise<string[]>; set(id:string,added:boolean):Promise<void> };
  pinChat?:(id:string,pinned:boolean)=>Promise<void>;
  footer?:FooterAPI;
  worldview?: WorldviewAPI;
  composer?: {
    selectModel?(sid:string|null,provider:string,id:string):Promise<RoutingInfo>;
    modelOptions?(provider:string,id:string,patch:ModelOptions):Promise<void>;
    followDefault?(sid:string|null):Promise<RoutingInfo>;
    microphoneEnabled?(): Promise<boolean>;
    transcribe(clip:Blob,signal:AbortSignal):Promise<string>;
    speak?(text:string,opts?:{voice?:string;format?:'pcm'|'wav'|'mp3';signal?:AbortSignal}):Promise<{pcm?:string;rate?:number;data_url?:string;provider?:string}>;
    openSpeakStream?():WebSocket;
    steer(sid:string,prompt:string):Promise<void>;
  };
  workspace?: {
    defaultCwd?():Promise<string>;
    defaultBranch?():Promise<string>;
    list(path:string,showIgnored?:boolean):Promise<{name:string;path:string;directory:boolean}[]>;
    read(path:string):Promise<string>;
    diagnostics?(path:string):Promise<{ok:boolean;language:string;checker:string;errorCount:number;warningCount:number;diagnostics:{line:number;col:number;severity:string;message:string;source:string}[]}>;
    diff(sid:string):Promise<string>;
    terminal(sid:string,cols:number,rows:number):Promise<WebSocket>;
  };
  listRoutines?(): Promise<Routine[]>;
  /** G4 curated event listener source catalog (GET /v1/routines/event-sources). */
  listRoutineEventSources?(): Promise<RoutineEventSource[]>;
  enableRoutine?(id: string, enabled: boolean): Promise<void>;
  /** G4 temporarily pause a routine (POST /v1/routines/{id}/pause). */
  pauseRoutine?(id: string, options?: { durationS?: number; pausedUntil?: number }): Promise<Routine>;
  /** G4 resume a paused or expired routine (POST /v1/routines/{id}/resume). */
  resumeRoutine?(id: string, options?: { clearExpiry?: boolean }): Promise<Routine>;
  /** G4 update flexible timing windows, expiry, or event listener controls (PATCH /v1/routines/{id}). */
  updateRoutineControls?(id: string, patch: RoutineControlsPatch): Promise<Routine>;
  createRoutine?(name: string, instruction: string, cron: string, delivery?: RoutineDeliveryOptions): Promise<RoutineCreatedResult>;
  /** H15 rotate a webhook routine's secret token (POST /v1/routines/{id}/webhook/rotate). */
  rotateRoutineWebhookToken?(id: string): Promise<RoutineCreatedResult>;
  /** H15 preview or trigger enabled event-triggered routines (POST /v1/events/activate). */
  activateEventRoutines?(input: RoutineEventActivationInput): Promise<RoutineEventActivationResult>;
  /** H10 routine run history, missed-run gaps, incidents and health (GET /v1/sessions/{main}/jobs/{id}/runs). */
  getRoutineRuns?(jobId: string, limit?: number): Promise<RoutineRunsReport>;
  /** H10 routine incidents (GET /v1/sessions/{main}/routine-incidents). */
  listRoutineIncidents?(state?: 'open' | 'resolved' | 'closed' | 'all', limit?: number): Promise<RoutineIncident[]>;
  /** H10 acknowledge/close an open routine incident (POST /v1/sessions/{main}/routine-incidents/{id}/close). */
  closeRoutineIncident?(incidentId: string, note?: string): Promise<RoutineIncident>;
  /** H10 preview overdue and planned staggered catch-up runs (GET /v1/sessions/{main}/routine-catch-up). */
  getRoutineCatchUp?(): Promise<RoutineCatchUpStatus>;
  /** H10 plan staggered catch-up for overdue recurring routines (POST /v1/sessions/{main}/routine-catch-up). */
  planRoutineCatchUp?(): Promise<{ count: number }>;
  /** G15 outbound channel drafts awaiting review (GET /v1/channels/drafts). */
  listChannelDrafts?(status?: string, limit?: number): Promise<ChannelDraft[]>;
  /** G15 edit recipient and/or body of a queued outbound draft (PATCH /v1/channels/messages/{id}). */
  updateChannelDraft?(messageId: string, patch: { recipient?: string; body?: string }): Promise<ChannelDraft>;
  /** G15 approve and send a queued outbound draft (POST /v1/channels/messages/{id}/approve). */
  approveChannelDraft?(messageId: string, retry?: boolean): Promise<ChannelDraft>;
  /** G15 discard a queued outbound draft without sending (POST /v1/channels/messages/{id}/discard). */
  discardChannelDraft?(messageId: string, reason?: string): Promise<ChannelDraft>;
  /** H42 list persistent permission rules (GET /v1/permissions/rules). */
  listPermissionRules?(): Promise<PermissionRule[]>;
  /** H42 create a persistent allow/block permission rule (POST /v1/permissions/rules). */
  createPermissionRule?(input: { pattern?: string; toolName?: string; label?: string; effect?: PermissionRuleEffect }): Promise<PermissionRule>;
  /** H42 edit an existing permission rule's pattern, label, or effect (PATCH /v1/permissions/rules/{id}). */
  updatePermissionRule?(ruleId: string, patch: { pattern?: string; label?: string; effect?: PermissionRuleEffect }): Promise<PermissionRule>;
  /** H42 delete a persistent permission rule (DELETE /v1/permissions/rules/{id}). */
  deletePermissionRule?(ruleId: string): Promise<void>;
  /** H42 mine repeated past approvals into candidate permission rules (GET /v1/permissions/rules/suggestions). */
  listPermissionRuleSuggestions?(minCount?: number): Promise<PermissionRuleSuggestion[]>;
  /** G2 list bounded subagent runs (GET /v1/autonomy/subagents). */
  listSubagents?(): Promise<SubagentRun[]>;
  /** G2 check one subagent's safe detail and controls (GET /v1/autonomy/subagents/{agent_id}). */
  getSubagent?(agentId: string): Promise<SubagentRun>;
  /** G2 steer or message a running subagent (POST /v1/autonomy/subagents/{agent_id}/message). */
  messageSubagent?(agentId: string, message: string, kind?: 'steer' | 'instruction' | 'abort'): Promise<SubagentMessageResult>;
  /** G2 stop a running subagent (POST /v1/autonomy/subagents/{agent_id}/stop). */
  stopSubagent?(agentId: string, reason?: string): Promise<SubagentStopResult>;
  /** G2 resume a finished or stopped subagent with a follow-up prompt (POST /v1/autonomy/subagents/{agent_id}/resume). */
  resumeSubagent?(agentId: string, prompt: string): Promise<SubagentResumeResult>;
  /** List task board ledger items with optional G7 filters (GET /v1/autonomy/board). */
  listTaskBoard?(filter?: TaskBoardFilter): Promise<TaskBoardItem[]>;
  /** Look up a single task board item by durable task_key (GET /v1/autonomy/board/items/by-key/{task_key}). */
  getTaskByKey?(taskKey: string): Promise<TaskBoardItem | null>;
  /** Create a task board item (POST /v1/autonomy/board/items). */
  createTaskBoardItem?(input: TaskBoardCreateInput): Promise<TaskBoardItem>;
  /** Move/transition a task board item (POST /v1/autonomy/board/items/{id}/move). */
  moveTaskBoardItem?(itemId: string, action: TaskBoardMoveAction, opts?: { text?: string; minutes?: number }): Promise<TaskBoardItem>;
  /** Attach a message or session link to a task board item (POST /v1/autonomy/board/items/{id}/links). */
  linkTaskBoardMessage?(itemId: string, link: TaskMessageLink): Promise<TaskBoardItem>;
  /** H7: list durable comments on a task board item. */
  listTaskBoardComments?(itemId: string, limit?: number): Promise<TaskBoardComment[]>;
  /** H7: post a comment on a task board item. */
  addTaskBoardComment?(itemId: string, input: TaskBoardCommentCreateInput): Promise<TaskBoardComment>;
  /** H7: list attachments on a task board item. */
  listTaskBoardAttachments?(itemId: string, limit?: number): Promise<TaskBoardAttachment[]>;
  /** H7: add an attachment to a task board item. */
  addTaskBoardAttachment?(itemId: string, input: TaskBoardAttachmentCreateInput): Promise<TaskBoardAttachment>;
  /** H7: delete an attachment from a task board item. */
  deleteTaskBoardAttachment?(itemId: string, attachmentId: string): Promise<{ deleted: boolean; attachmentId: string }>;
  /** H7: list task board activity events (for one item or the whole board). */
  listTaskBoardEvents?(opts?: { itemId?: string; eventType?: string; limit?: number }): Promise<TaskBoardEvent[]>;
  /** H7: list task board notifications and unread count. */
  listTaskBoardNotifications?(opts?: { recipient?: string; unreadOnly?: boolean; limit?: number }): Promise<TaskBoardNotificationsResult>;
  /** H7: mark one task board notification as read. */
  ackTaskBoardNotification?(notificationId: string): Promise<TaskBoardNotification>;
  /** H7: mark all task board notifications (optionally for one recipient) as read. */
  ackAllTaskBoardNotifications?(recipient?: string): Promise<number>;
  /** H5: list review records (board-wide or for one task item). */
  listTaskBoardReviews?(opts?: { itemId?: string; status?: TaskBoardReviewStatus; reviewer?: string; limit?: number }): Promise<TaskBoardReviewsResult>;
  /** H5: request review on a task board item (moves to for_review). */
  requestTaskBoardReview?(itemId: string, input?: TaskBoardReviewRequestInput): Promise<TaskBoardReviewRequestResult>;
  /** H5: approve a task board review (moves to done and unlocks dependents). */
  approveTaskBoardReview?(itemId: string, input?: TaskBoardReviewDecisionInput): Promise<TaskBoardReviewDecisionResult>;
  /** H5: request changes on a task board review (requires feedback). */
  requestTaskBoardChanges?(itemId: string, input: TaskBoardReviewDecisionInput): Promise<TaskBoardReviewDecisionResult>;
  /** G11 list live pages / canvases (GET /v1/pages). */
  listPages?(botId?: string, limit?: number): Promise<LivePage[]>;
  listLearningKnowledge?(): Promise<Array<{ id: string; kind: 'learning' | 'wiki'; title: string; summary: string; tags: string[]; updatedAt: number }>>;
  /** G11 fetch one live page by slug or pageId (GET /v1/pages/{slug}). */
  getPage?(slug: string): Promise<LivePage>;
  /** G11 create or update a live page / canvas (POST /v1/pages). */
  savePage?(input: LivePageInput): Promise<LivePage>;
  /** G11 delete a live page / canvas (DELETE /v1/pages/{slug}). */
  deletePage?(slug: string): Promise<void>;
  /** G11 list revision history for a live page (GET /v1/pages/{slug}/revisions). */
  getPageRevisions?(slug: string): Promise<LivePageRevision[]>;
  /** G11 URL for sandboxed render of a live page (GET /v1/pages/{slug}/render). */
  pageRenderUrl?(slug: string): string;
  /** H43 fetch channel pairing policies, pending DM codes, and approved senders (GET /v1/channels/pairing). */
  getChannelPairing?(channel?: string): Promise<ChannelPairingOverview>;
  /** H43 set per-channel authorization policy (PUT /v1/channels/pairing/policy). */
  setChannelPairingPolicy?(channel: string, policy: ChannelPairingPolicy): Promise<ChannelPairingPolicyUpdate>;
  /** H43 issue or refresh a DM pairing code for a sender (POST /v1/channels/pairing/request). */
  requestChannelPairing?(input: { channel: string; senderId: string; displayName?: string; ttlSeconds?: number }): Promise<ChannelPairingRequest>;
  /** H43 approve a pending DM pairing code (POST /v1/channels/pairing/approve). */
  approveChannelPairing?(code: string, label?: string): Promise<{ request: ChannelPairingRequest; approved: ChannelApprovedSender }>;
  /** H43 deny a pending DM pairing code (POST /v1/channels/pairing/deny). */
  denyChannelPairing?(code: string): Promise<ChannelPairingRequest>;
  /** H43 manually add an approved sender for a channel (POST /v1/channels/pairing/approved). */
  addApprovedChannelSender?(input: { channel: string; senderId: string; label?: string }): Promise<ChannelApprovedSender>;
  /** H43 revoke an approved sender for a channel (DELETE /v1/channels/pairing/approved/{channel}/{sender_id}). */
  revokeApprovedChannelSender?(channel: string, senderId: string): Promise<{ channel: string; senderId: string }>;
  listMcpServers?(): Promise<McpServersOverview>;
  searchMcpCatalog?(query?: string, category?: string): Promise<McpCatalogPreset[]>;
  installMcpCatalogPreset?(input: McpCatalogInstallInput): Promise<McpServer[]>;
  patchMcpServer?(name: string, patch: McpServerPatchInput): Promise<McpServer[]>;
  deleteMcpServer?(name: string): Promise<McpServer[]>;
  reloadMcpServers?(): Promise<McpServer[]>;
  startMcpOAuth?(input: McpOAuthStartInput): Promise<McpOAuthStartResult>;
  getMcpOAuthStatus?(flowId?: string): Promise<McpOAuthStatusResult>;
  completeMcpOAuth?(input: McpOAuthCompleteInput): Promise<McpOAuthCompleteResult>;
  refreshMcpOAuth?(name: string): Promise<McpOAuthRefreshResult>;
  clearMcpOAuth?(name: string): Promise<McpOAuthClearResult>;
  listMcpServerTools?(name: string): Promise<McpServerToolsResult>;
  patchMcpServerPolicy?(name: string, patch: McpToolPolicyPatchInput): Promise<McpToolPolicyPatchResult>;

  connect(): Promise<void>;
  close(): void;
  openSession(sessionId: string): Promise<HistoryMessage[]>;
  send(sessionId: string, prompt: string, images?: string[], inputId?: string): Promise<string>; // returns requestId
  stop(sessionId: string): Promise<void>;
  respond(requestId: string, decision: RequestDecision, value?: string, selectedIds?: string[]): Promise<void>;
  listSessions(opts?: SessionListOptions): Promise<SessionSummary[]>;
  createSession(title?: string): Promise<SessionSummary>;
  renameSession(sessionId: string, title: string): Promise<void>;
  deleteSession(sessionId: string): Promise<void>;
  /**
   * Archive the primary persistent chat and receive its replacement
   * (POST /v1/sessions/{id}/archive-home with {}). History stays archived.
   * Callers must not create a session when this rejects.
   */
  archiveHomeSession?(sessionId: string): Promise<SessionSummary>;
  /** Branch a chat (POST /v1/sessions/{id}/fork). The Gateway names it by lineage and dedupes retries by idempotencyKey. */
  branchSession?(sessionId: string, opts?: { messageId?: number; idempotencyKey?: string }): Promise<SessionSummary>;
  /** Download a chat transcript (GET /v1/sessions/{id}/export), redacted by the Gateway. */
  exportSession?(sessionId: string, format?: SessionExportFormat, only?: 'user-prompts'): Promise<SessionExportFile>;
  /** Full-text search across chat messages (GET /v1/chat/search), best match first. */
  searchChats?(query: string, opts?: { sessionId?: string; limit?: number }): Promise<ChatSearchHit[]>;
  /** A chat's parent chain and branches (GET /v1/sessions/{id}/lineage). */
  sessionLineage?(sessionId: string): Promise<SessionLineage>;
  /** P2-1 fetch workspace diff and shadow checkpoints for a session (GET /v1/sessions/{id}/diff). */
  getSessionDiff?(sessionId: string, checkpointId?: string): Promise<SessionDiffInfo>;
  /** P2-1 rewind a session's workspace checkpoint and/or trim messages after a message id (POST /v1/sessions/{id}/rewind). */
  rewindSession?(sessionId: string, opts?: { checkpointId?: string; messageId?: number }): Promise<SessionRewindResult>;
  /** P2-1 run on-demand context compaction for a session (POST /v1/sessions/{id}/compress). */
  compressSession?(sessionId: string): Promise<SessionCompressResult>;
  /** Pillar 4: inspect every rule, skill, memory block, and attached file injected into a session. */
  getSessionContext?(sessionId: string): Promise<SessionContextSnapshot>;
  /** Pillar 4: toggle or update per-session disabled context IDs and attached files. */
  updateSessionContext?(sessionId: string, patch: { disabledIds?: string[]; attachedFiles?: string[] }): Promise<SessionContextSnapshot>;
  listModels(refresh?:boolean): Promise<ModelInfo[]>;
  getRouting(sessionId?: string | null): Promise<RoutingInfo>;
  setRouting(patch: Record<string, unknown>): Promise<RoutingInfo>;
  health(): Promise<{ ok: boolean; version: string; model: string; machineName?: string; autonomyMode?: string; sandbox?: string; unreadNotifications?:number; workspaceCwd?:string; approvalMode?:string; statusMetrics?:Record<string,string>; accountName?:string }>;
  systemMonitor(): Promise<SystemSnapshot | null>;
  /** Current global emergency stop state (`GET /v1/system/estop`). */
  getEstop?(): Promise<EstopStatus | null>;
  /** Engage or release global emergency stop (`POST /v1/system/estop`). */
  setEstop?(active: boolean, reason?: string): Promise<EstopStatus>;
  /** H14: list stored OpenAI-compatible responses (GET /v1/responses). */
  listOpenAIResponses?(opts?: { sessionId?: string; limit?: number }): Promise<OpenAIResponseRecord[]>;
  /** H14: fetch one stored OpenAI-compatible response (GET /v1/responses/{response_id}). */
  getOpenAIResponse?(responseId: string): Promise<OpenAIResponseRecord>;
  /** H14: create a non-streaming OpenAI-compatible response (POST /v1/responses). */
  createOpenAIResponse?(input: OpenAIResponseCreateInput): Promise<OpenAIResponseRecord>;
  /** H14: delete one stored OpenAI-compatible response (DELETE /v1/responses/{response_id}). */
  deleteOpenAIResponse?(responseId: string): Promise<{ id: string; deleted: boolean }>;
  /** H14: list top-level runs (GET /v1/runs). */
  listRuns?(opts?: { sessionId?: string; status?: string; limit?: number }): Promise<GatewayRunRecord[]>;
  /** H14: fetch one top-level run (GET /v1/runs/{run_id}). */
  getRun?(runId: string): Promise<GatewayRunRecord>;
  /** H14: submit a top-level run (POST /v1/runs). */
  submitRun?(input: GatewayRunSubmitInput): Promise<GatewayRunRecord>;
  /** H14: cancel a queued or active top-level run (POST /v1/runs/{run_id}/cancel). */
  cancelRun?(runId: string): Promise<GatewayRunCancelResult>;
  /** G13: inspect Web Push VAPID status, subscription counts, and recent deliveries/wakes (GET /v1/push/status). */
  getWebPushStatus?(): Promise<WebPushStatusSnapshot>;
  /** G13: fetch the current EC P-256 VAPID public key (GET /v1/push/vapid-public-key). */
  getWebPushVapidKey?(): Promise<WebPushVapidKey>;
  /** G13: rotate the VAPID keypair (POST /v1/push/vapid-rotate). */
  rotateWebPushVapidKeys?(subject?: string): Promise<WebPushVapidKey>;
  /** G13: list registered Web Push subscriptions (GET /v1/push/subscriptions). */
  listWebPushSubscriptions?(): Promise<WebPushSubscription[]>;
  /** G13: register or update a Web Push subscription (POST /v1/push/subscriptions). */
  upsertWebPushSubscription?(input: WebPushSubscriptionCreateInput): Promise<WebPushSubscription>;
  /** G13: update a Web Push subscription's label, categories, or enabled state (PATCH /v1/push/subscriptions/{id}). */
  updateWebPushSubscription?(subscriptionId: string, patch: WebPushSubscriptionPatchInput): Promise<WebPushSubscription>;
  /** G13: delete a Web Push subscription (DELETE /v1/push/subscriptions/{id}). */
  deleteWebPushSubscription?(subscriptionId: string): Promise<{ subscription_id: string; deleted: boolean }>;
  /** G13: send a Web Push notification (or dry-run) (POST /v1/push/send). */
  sendWebPushNotification?(input: WebPushSendInput): Promise<WebPushSendResult>;
  /** G13: list recent Web Push delivery attempts (GET /v1/push/deliveries). */
  listWebPushDeliveries?(opts?: { limit?: number }): Promise<WebPushDelivery[]>;
  /** G13: submit an inbound wake event (POST /v1/wakes/inbound). */
  createInboundWake?(input: InboundWakeCreateInput): Promise<InboundWakeCreateResult>;
  /** G13: list recent inbound wakes (GET /v1/wakes/inbound). */
  listInboundWakes?(opts?: { source?: string; status?: string; limit?: number }): Promise<InboundWakeRecord[]>;
  /** G13: fetch one inbound wake (GET /v1/wakes/inbound/{wake_id}). */
  getInboundWake?(wakeId: string): Promise<InboundWakeRecord>;
  /** G13: delete one inbound wake (DELETE /v1/wakes/inbound/{wake_id}). */
  deleteInboundWake?(wakeId: string): Promise<{ wake_id: string; deleted: boolean }>;
  /** H23: list configured LAN peer links and summary (GET /v1/peers). */
  listPeers?(): Promise<PeerLinkListResult>;
  /** H23: fetch one LAN peer link (GET /v1/peers/{peer_id}). */
  getPeer?(peerId: string): Promise<PeerLinkRecord>;
  /** H23: create a LAN peer link and return its one-time inbound bearer token (POST /v1/peers). */
  createPeer?(input: PeerLinkCreateInput): Promise<PeerLinkCreateResult>;
  /** H23: update a LAN peer link (PATCH /v1/peers/{peer_id}). */
  updatePeer?(peerId: string, patch: PeerLinkPatchInput): Promise<PeerLinkRecord>;
  /** H23: delete a LAN peer link (DELETE /v1/peers/{peer_id}). */
  deletePeer?(peerId: string): Promise<{ peer_id: string; deleted: boolean }>;
  /** H23: rotate a peer's inbound bearer token (POST /v1/peers/{peer_id}/rotate-token). */
  rotatePeerToken?(peerId: string): Promise<PeerLinkCreateResult>;
  /** H23: health-ping a LAN peer gateway (POST /v1/peers/{peer_id}/ping). */
  pingPeer?(peerId: string): Promise<PeerLinkPingResult>;
  /** H23: send an authenticated bot-to-bot message to a LAN peer (POST /v1/peers/{peer_id}/message). */
  sendPeerMessage?(peerId: string, input: PeerMessageInput): Promise<PeerMessageResult>;
  /** H23: list recent peer message exchanges (GET /v1/peers/exchanges or /v1/peers/{peer_id}/exchanges). */
  listPeerExchanges?(opts?: { peer_id?: string; direction?: 'inbound' | 'outbound'; limit?: number }): Promise<PeerExchangeRecord[]>;
  /** G1/H22: list specialist bots with presence and DM preview (GET /v1/bots). */
  specialistWorkspace?(id:string, patch?:Partial<Pick<SpecialistWorkspace,'memory'|'skills'>>): Promise<SpecialistWorkspace>;
  listBots?(opts?: { includeDisabled?: boolean }): Promise<BotProfileRecord[]>;
  /** G1/H22: create or update a specialist bot profile (POST /v1/bots). */
  upsertBot?(input: BotUpsertInput): Promise<BotProfileRecord>;
  /** G1/H22: delete a custom specialist bot (DELETE /v1/bots/{bot_id}). */
  deleteBot?(botId: string): Promise<{ bot_id: string; deleted: boolean }>;
  /** G1/H22: fetch 1-on-1 DM thread and live assignments for a bot (GET /v1/bots/{bot_id}/messages). */
  getBotMessages?(botId: string, opts?: { limit?: number }): Promise<BotDmThreadResult>;
  /** G1/H22: send a 1-on-1 direct message to a specialist bot (POST /v1/bots/{bot_id}/chat). */
  sendBotDm?(botId: string, input: BotDmSendInput): Promise<BotDmSendResult>;
  /** G1/H22: list direct bot-to-bot exchanges between two bots (GET /v1/bots/{bot_id}/exchanges/{peer_id}). */
  listAgentHistory?(botId: string): Promise<BotExchangeRecord[]>;
  listBotExchanges?(botId: string, peerId: string, opts?: { limit?: number }): Promise<BotPairExchangesResult>;
  /** G1/H22: send a direct bot-to-bot message (POST /v1/bots/message). */
  sendBotMessage?(input: BotExchangeSendInput): Promise<BotExchangeSendResult>;
  /** G9: list local credential vault entries and summary (GET /v1/vault/entries). */
  listVaultEntries?(opts?: { kind?: VaultEntryKind; site_domain?: string; q?: string; tag?: string }): Promise<VaultEntriesResult>;
  /** G9: fetch one credential vault entry metadata record (GET /v1/vault/entries/{entry_id}). */
  getVaultEntry?(entryId: string): Promise<VaultEntryRecord>;
  /** G9: create a credential vault entry (POST /v1/vault/entries). */
  createVaultEntry?(input: VaultEntryCreateInput): Promise<VaultEntryRecord>;
  /** G9: update credential vault entry metadata or rotate secrets (PATCH /v1/vault/entries/{entry_id}). */
  updateVaultEntry?(entryId: string, patch: VaultEntryPatchInput): Promise<VaultEntryRecord>;
  /** G9: delete a credential vault entry and its secrets (DELETE /v1/vault/entries/{entry_id}). */
  deleteVaultEntry?(entryId: string): Promise<{ entry_id: string; deleted: boolean }>;
  /** G9: list masked secret requests and summary (GET /v1/vault/requests). */
  listVaultRequests?(opts?: { status?: VaultRequestStatus; limit?: number }): Promise<VaultRequestsResult>;
  /** G9: fetch one masked secret request (GET /v1/vault/requests/{request_id}). */
  getVaultRequest?(requestId: string): Promise<VaultRequestRecord>;
  /** G9: create a masked secret request (POST /v1/vault/requests). */
  createVaultRequest?(input: VaultRequestCreateInput): Promise<VaultRequestRecord>;
  /** G9: fulfill a pending masked secret request (POST /v1/vault/requests/{request_id}/fulfill). */
  fulfillVaultRequest?(requestId: string, input: VaultRequestFulfillInput): Promise<VaultRequestFulfillResult>;
  /** G9: deny a pending masked secret request (POST /v1/vault/requests/{request_id}/deny). */
  denyVaultRequest?(requestId: string, note?: string): Promise<VaultRequestRecord>;
  /** G9: list recent vault audit events (GET /v1/vault/audit). */
  listVaultAudit?(opts?: { limit?: number }): Promise<VaultAuditEvent[]>;
  /** Slice 4: plan an objective DAG (preview in plan/chat mode, enqueue in agent mode) (POST /v1/autonomy/objectives/plan). */
  planObjective?(input: ObjectivePlanInput): Promise<ObjectivePlanResult>;
  /** Slice 4: list single status roll-ups for objectives (GET /v1/autonomy/objectives). */
  listObjectives?(opts?: { limit?: number }): Promise<ObjectiveRollup[]>;
  /** Slice 4: fetch one objective's single status roll-up (GET /v1/autonomy/objectives/{objective_id}/rollup). */
  getObjectiveRollup?(objectiveId: string): Promise<ObjectiveRollup>;
  /** Slice 4: re-evaluate waiting objective steps against permission-tier gate (POST /v1/autonomy/objectives/{objective_id}/advance). */
  advanceObjectiveGate?(objectiveId: string, opts?: { cleared_tiers?: PermissionTier[] }): Promise<ObjectiveAdvanceResult>;
  /** List executable work plans proposed for owner review or running on TaskBoard (GET /v1/autonomy/board/plans). */
  listWorkPlans?(): Promise<WorkPlanProposal[]>;
  /** Approve/run, dismiss, pause, or cancel a work plan (POST /v1/autonomy/board/plans/{plan_id}). */
  moveWorkPlan?(planId: string, move: 'run' | 'dismiss' | 'pause' | 'cancel'): Promise<WorkPlanProposal | null>;
  /** List canonical slash commands & skills from the Gateway SSOT (GET /v1/commands). */
  listSlashCommands?(): Promise<SlashCommandSpec[]>;
  /** Inspect effective interactive mode ('agent' | 'plan' | 'chat') for a session (GET /v1/sessions/{session_id}/mode). */
  getSessionMode?(sessionId: string): Promise<SessionModeInfo>;
  /** Switch per-session interactive mode ('agent' | 'plan' | 'chat' | 'default') (POST /v1/sessions/{session_id}/mode). */
  setSessionMode?(sessionId: string, mode: SessionInteractiveMode | 'default'): Promise<SessionModeInfo>;
  /** List discovered skills for inline `/<skill>` autocomplete (GET /v1/skills). */
  listSkillCommands?(): Promise<SlashSkillEntry[]>;
  /** G10/H28: inspect local Chromium worker status without spawning Chromium (GET /v1/browser/status). */
  getBrowserStatus?(): Promise<BrowserStatusResult>;
  /** G10/H28: inspect local Chromium worker + session supervision status (GET /v1/sessions/{session_id}/browser/status). */
  getSessionBrowserStatus?(sessionId: string): Promise<BrowserStatusResult>;
  /** G10/H28: mint an owner-local exact-URL browser grant on a dedicated tab (POST /v1/sessions/{session_id}/browser/grant). */
  grantSupervisedBrowser?(sessionId: string, input: BrowserGrantInput): Promise<BrowserGrantRecord>;
  /** G10/H28: execute one supervised browser action on a granted tab (POST /v1/sessions/{session_id}/browser/action). */
  executeSupervisedBrowserAction?(sessionId: string, input: BrowserActionInput): Promise<BrowserActionResult>;
  /** G10/H28: revoke one active browser grant and close its dedicated tab (POST /v1/sessions/{session_id}/browser/revoke). */
  revokeSupervisedBrowserGrant?(sessionId: string, pageId: string): Promise<BrowserRevokeResult>;
  /** G10/H28: visibly stop a session's supervised browser, latching it off and closing its tabs (POST /v1/sessions/{session_id}/browser/stop). */
  stopSupervisedBrowser?(sessionId: string): Promise<BrowserStopResult>;
  /** P1-2/M4: inspect idle-restart drain status, delivery ledger stats, and runtime lock owner (GET /v1/system/reliability). */
  getReliabilityStatus?(): Promise<GatewayReliabilityStatus>;
  /** P1-2/M4: initiate a graceful idle-restart drain (POST /v1/system/restart/drain). */
  requestRestartDrain?(input?: RestartDrainInput): Promise<RestartDrainResult>;
  /** P1-2/M4: cancel an active or timed-out idle-restart drain (POST /v1/system/restart/cancel). */
  cancelRestartDrain?(): Promise<RestartCancelResult>;
  /** P1-2/M4: list delivery ledger obligations and summary stats (GET /v1/system/delivery-ledger). */
  listDeliveryLedger?(query?: DeliveryLedgerQuery): Promise<DeliveryLedgerListResult>;
  /** P1-2/M4: recover crashed in-flight delivery obligations back to pending (POST /v1/system/delivery-ledger/recover). */
  recoverDeliveryLedger?(owner?: string): Promise<DeliveryLedgerRecoverResult>;
  /** P1-6: list worktree pool leases and per-state summary counts (GET /v1/system/worktrees). */
  listWorktrees?(query?: WorktreeListQuery): Promise<WorktreeListResult>;
  /** Create and acquire a new isolated Git worktree lease for a repo/session (POST /v1/system/worktrees). */
  acquireWorktree?(input: { repo: string; name?: string; base_ref?: string; session_id?: string }): Promise<WorktreeLease>;
  /** Inspect Git branch and dirty files for a repo path (GET /v1/git/status). */
  getGitStatus?(repo?: string): Promise<{ ok: boolean; repo: string; branch: string; dirty_count: number; files: Array<{ status: string; path: string }> }>;
  /** List local Git branches for a repo path (GET /v1/git/branches). */
  listGitBranches?(repo?: string): Promise<{ ok: boolean; repo: string; branches: Array<{ current: boolean; name: string; sha: string; subject: string }> }>;
  /** Switch the active Git branch in a repo checkout (POST /v1/git/branch/switch). */
  switchGitBranch?(repo: string, branch: string): Promise<{ ok: boolean; branch: string; output?: string; error?: string }>;
  /** P1-6: inspect a single worktree lease and optional working-tree diff (GET /v1/system/worktrees/{lease_id}). */
  getWorktree?(leaseId: string, query?: WorktreeDetailQuery): Promise<WorktreeDetailResult>;
  /** P1-6: create a crash-safe synthetic snapshot commit for a worktree lease (POST /v1/system/worktrees/{lease_id}/snapshot). */
  snapshotWorktree?(leaseId: string, message?: string): Promise<WorktreeSnapshotResult>;
  /** P1-6: restore a snapshotted worktree lease back into an active worktree (POST /v1/system/worktrees/{lease_id}/restore). */
  restoreWorktree?(leaseId: string, ownerRun?: string): Promise<WorktreeRestoreResult>;
  /** P1-6: merge a worktree lease back using cherry-pick, apply-patch, or rebase (POST /v1/system/worktrees/{lease_id}/merge-back). */
  mergeBackWorktree?(leaseId: string, input?: WorktreeMergeInput): Promise<WorktreeMergeResponse>;
  /** P1-6: release a worktree lease, optionally discarding changes or deleting its branch (POST /v1/system/worktrees/{lease_id}/release). */
  releaseWorktree?(leaseId: string, input?: WorktreeReleaseInput): Promise<WorktreeReleaseResponse>;
  /** P1-6: garbage-collect idle or excess worktree leases (POST /v1/system/worktrees/gc). */
  gcWorktrees?(input?: WorktreeGcInput): Promise<WorktreeGcResult>;
  listSubagentResumes?(query?: SubagentResumeListQuery): Promise<SubagentResumeListResult>;
  getSubagentResume?(assignmentId: string, query?: SubagentResumeDetailQuery): Promise<SubagentResumeDetailResult>;
  setSubagentResumeSpec?(assignmentId: string, input: SubagentResumeSpecInput): Promise<SubagentResumeSpecResult>;
  checkpointSubagent?(assignmentId: string, input: SubagentCheckpointInput): Promise<SubagentResumeSpecResult>;
  stopSubagentResume?(assignmentId: string, input?: SubagentResumeStopInput): Promise<SubagentResumeStopResult>;
  continueSubagent?(assignmentId: string, input?: SubagentContinueInput): Promise<SubagentContinueResult>;
  validateSubagentOutput?(assignmentId: string, input: SubagentValidateInput): Promise<SubagentValidateResult>;
  runSubagentAutoResume?(dispatch?: boolean): Promise<SubagentAutoResumeResult>;
  /** P1-4 / M7: list discovered SQLite databases and atomic backup snapshots (GET /v1/system/backups). */
  listBackups?(query?: SystemBackupListQuery): Promise<SystemBackupListResult>;
  /** P1-4 / M7: inspect a single SQLite backup manifest (GET /v1/system/backups/{backup_id}). */
  getBackup?(backupId: string): Promise<SystemBackupDetailResult>;
  /** P1-4 / M7: create an online WAL-safe atomic SQLite backup snapshot (POST /v1/system/backups). */
  createBackup?(input?: SystemBackupCreateInput): Promise<SystemBackupDetailResult>;
  /** P1-4 / M7: verify SHA-256 digests and SQLite integrity_check (POST /v1/system/backups/{backup_id}/verify). */
  verifyBackup?(backupId: string, full?: boolean): Promise<SystemBackupVerifyResult>;
  /** P1-4 / M7: restore a verified SQLite backup with explicit confirmation (POST /v1/system/backups/{backup_id}/restore). */
  restoreBackup?(backupId: string, input: SystemBackupRestoreInput): Promise<SystemBackupRestoreResult>;
  /** P1-4 / M7: prune older SQLite backup snapshots (POST /v1/system/backups/prune). */
  pruneBackups?(input?: SystemBackupPruneInput): Promise<SystemBackupPruneResult>;
  /** 3rd-party Paperclip agent adapters (GET /v1/adapters). */
  listAdapters?(): Promise<Record<string, unknown>>;
  /** Probe a 3rd-party agent adapter (POST /v1/adapters/{adapter_type}/probe). */
  probeAdapter?(adapterType: string): Promise<Record<string, unknown>>;
  /** Import a JSON agent profile (POST /v1/profiles/import). */
  importAgentProfile?(payload: Record<string, unknown>): Promise<Record<string, unknown>>;
  /** Local oMLX server status (GET /v1/local-models/status). */
  getLocalModelsStatus?(): Promise<Record<string, unknown>>;
  /** Local Apple Silicon hardware profile (GET /v1/local-models/hardware). */
  getLocalModelsHardware?(): Promise<Record<string, unknown>>;
  /** Local oMLX model catalog (GET /v1/local-models/catalog). */
  getLocalModelsCatalog?(): Promise<Record<string, unknown>>;
  /** Unload a resident model from oMLX (POST /v1/local-models/eject). */
  ejectLocalModel?(modelId: string): Promise<Record<string, unknown>>;
  /** Connected providers & credential health (GET /v1/providers/status). */
  getProvidersStatus?(): Promise<Record<string, unknown>>;
  /** P2-3: inspect Day-1 onboarding completion & setup signals (GET /v1/onboarding/status). */
  getOnboardingStatus?(): Promise<OnboardingStatus>;
  /** P2-3: mark Day-1 onboarding complete and optionally apply setup updates (POST /v1/onboarding/complete). */
  completeOnboarding?(input?: OnboardingCompleteInput): Promise<OnboardingStatus>;
  /** Inspect the agent's persisted identity & editable persona fields (GET /v1/identity). */
  getIdentity?(): Promise<AgentIdentityResponse>;
  /** Update the agent's editable persona fields (PUT /v1/identity); applies on next chat turn. */
  updateIdentity?(patch: AgentIdentityPatch): Promise<AgentIdentityResponse>;
  /** Reset mission, style, and custom instructions to defaults (POST /v1/identity/reset). */
  resetIdentityPersona?(): Promise<AgentIdentityResponse>;
  /** P2-6: list/filter unified memory records across facts, learning, user, and wiki (GET /v1/memory/records). */
  listMemoryRecords?(query?: MemoryRecordListQuery): Promise<MemoryRecordListResult>;
  /** P2-6: inspect a single unified memory record (GET /v1/memory/records/{record_id}). */
  getMemoryRecord?(recordId: string): Promise<MemoryRecord | null>;
  /** P2-6: explain provenance and source excerpt for a memory record (GET /v1/memory/records/{record_id}/why). */
  explainMemoryRecord?(recordId: string): Promise<MemoryExplanation>;
  /** P2-6: update a memory record's text, scope, project_id, or reason (PATCH /v1/memory/records/{record_id}). */
  updateMemoryRecord?(recordId: string, input: MemoryRecordUpdateInput): Promise<MemoryRecord>;
  /** P2-6: forget a memory record (DELETE /v1/memory/records/{record_id}). */
  forgetMemoryRecord?(recordId: string, opts?: MemoryForgetOptions): Promise<MemoryForgetResult>;
  /** P2-6: record memory citations for a turn (POST /v1/memory/citations). */
  recordMemoryCitations?(input: MemoryCitationInput): Promise<MemoryCitationResult>;
  /** P2-6: read per-project memory scope mode (GET /v1/projects/{project_id}/memory-scope). */
  getProjectMemoryScope?(projectId: string): Promise<ProjectMemoryScope>;
  /** P2-6: set per-project memory scope mode (PUT /v1/projects/{project_id}/memory-scope). */
  setProjectMemoryScope?(projectId: string, mode: ProjectMemoryScopeMode): Promise<ProjectMemoryScope>;
  /** Current execution mode and local JEV Auto-review policy (`GET /v1/execution-mode`). */
  getExecutionMode?(): Promise<ExecutionModeState>;
  /** Update execution mode and/or local JEV Auto-review policy (`PUT /v1/execution-mode`). */
  updateExecutionMode?(input: ExecutionModeUpdateInput): Promise<ExecutionModeState>;
  /** Recent resolved owner approvals and Auto-review decisions (`GET /v1/approvals/history`). */
  getApprovalHistory?(opts?: { limit?: number; status?: 'approved' | 'denied' }): Promise<ApprovalHistoryResult>;
  /** Usage & monitoring insights (`GET /v1/monitoring/insights`). */
  getMonitoringInsights?(opts?: { days?: number; agentId?: string }): Promise<MonitoringInsights>;
  /** List all toggleable Jaeger modules, senses, hardware interfaces, and capabilities (GET /v1/system/modules). */
  getSystemModules?(): Promise<SystemModulesSnapshot>;
  /** Toggle a single Jaeger module on or off (POST /v1/system/modules/{module_id}). */
  setSystemModule?(moduleId: string, enabled: boolean): Promise<SystemModulesSnapshot>;
  /** Apply a named module preset (POST /v1/system/modules). */
  applyModulePreset?(presetId: string): Promise<SystemModulesSnapshot>;
  /** Installed gateway plugins (GET /v1/plugins). */
  listPlugins?(): Promise<InstalledPluginsResult>;
  /** Curated starter plugin catalog (GET /v1/plugins/catalog). */
  listPluginCatalog?(opts?: { query?: string; category?: string }): Promise<CatalogPluginEntry[]>;
  /** Install a plugin from the curated catalog (POST /v1/plugins/install). */
  installPlugin?(pluginId: string): Promise<InstalledPlugin>;
  /** Uninstall an installed plugin (DELETE /v1/plugins/{plugin_id}). */
  uninstallPlugin?(pluginId: string): Promise<{ uninstalled: boolean; pluginId: string }>;
  /** Enable or disable an installed plugin (PUT /v1/plugins/{plugin_id}). */
  setPluginEnabled?(pluginId: string, enabled: boolean): Promise<InstalledPlugin>;
  /** Reload an enabled plugin (POST /v1/plugins/{plugin_id}/reload). */
  reloadPlugin?(pluginId: string): Promise<InstalledPlugin>;
  /** Update non-secret settings for an installed plugin (PUT /v1/plugins/{plugin_id}/settings). */
  updatePluginSettings?(pluginId: string, values: Record<string, unknown>): Promise<InstalledPlugin>;
  /** Dispatch a test plugin hook (POST /v1/plugins/hooks/{hook_name}/test). */
  testPluginHook?(hookName: string, payload?: Record<string, unknown>): Promise<PluginHookTestResult>;
  /** Dry-run local JEV Auto-review without mutating audit history (`POST /v1/approvals/auto-review/test`). */
  testAutoReview?(input: AutoReviewTestInput): Promise<AutoReviewTestResult>;
  /** Approvals waiting for the user (`GET /v1/approvals`). */
  /** Control Plane: configured providers and reachability (GET /v1/models/providers). */
  getModelProviders?(): Promise<Record<string, unknown>>;
  /** Control Plane: providers cooling down (GET /v1/models/rests). */
  getModelRests?(): Promise<Record<string, unknown>>;
  /** Control Plane: usage ledger and provider telemetry (GET /v1/models/telemetry). */
  getModelTelemetry?(windowDays?: number): Promise<Record<string, unknown>>;
  /** Control Plane: business team and budget summary (GET /v1/business/team). */
  getBusinessTeam?(): Promise<Record<string, unknown>>;
  /** Control Plane: 24h cloud spend, budget caps and governor previews (GET /v1/system/efficiency). */
  getSystemEfficiency?(): Promise<Record<string, unknown>>;
  /** List authorized remote SSH/LAN hosts (GET /v1/remote/hosts). */
  listRemoteHosts?(): Promise<RemoteHostRecord[]>;
  /** Mail Steward add-on: privacy-safe status snapshot and visible run state (GET /v1/addons/mail-steward/status). */
  getMailStewardStatus?(): Promise<MailStewardStatusSnapshot>;
  /** Mail Steward add-on: full owner settings (GET /v1/addons/mail-steward/settings). */
  getMailStewardSettings?(): Promise<MailStewardSettings>;
  /** Mail Steward add-on: server-validated partial or full settings save (PUT /v1/addons/mail-steward/settings). */
  updateMailStewardSettings?(patch: MailStewardSettingsPatch): Promise<MailStewardMutationResult>;
  /** Mail Steward add-on: disable worker while preserving saved configuration (POST /v1/addons/mail-steward/disable). */
  disableMailSteward?(): Promise<MailStewardMutationResult>;
  /** Mail Steward add-on: trigger one bounded run (POST /v1/addons/mail-steward/run). */
  runMailSteward?(): Promise<MailStewardRunResult>;
  /** Mail Steward add-on: privacy-redacted activity ledger (GET /v1/addons/mail-steward/ledger). */
  listMailStewardLedger?(limit?: number): Promise<MailStewardLedgerResult>;
  /** Mail Steward add-on: discover connected Apple Mail accounts from Jaeger (GET /v1/addons/mail-steward/accounts/discover). */
  discoverMailStewardAccounts?(): Promise<MailStewardDiscoveryResult>;
  pendingApprovals(): Promise<number>;
  onBackgroundEvent?(handler: (sid: string, event: GatewayEvent) => void): () => void;
  onEvent(handler: (event: GatewayEvent) => void): () => void;
}

/** Options for `createGateway`. Only `url` is part of the fixed contract; the rest tune tests. */
export type GatewayOptions = {
  /** Origin of the gateway, e.g. `http://127.0.0.1:33418`. Default: the page origin, or `http://127.0.0.1:33418` outside a browser. */
  url?: string;
  /** Reconnect with growing delays after a drop. Default: true. */
  reconnect?: boolean;
  /** Delays between reconnect attempts; the last value repeats. Default: 250ms doubling to 8s. */
  reconnectDelaysMs?: number[];
  /** Time a JSON-RPC call may wait for its reply. Default: 15000ms. */
  requestTimeoutMs?: number;
  /** Optional owner bearer token for owner-local bearer-gated routes (e.g. Mail Steward). */
  authToken?: string;
  /** Optional native WKWebView AF_UNIX proxy for Mail Steward routes (no bearer token in JS). */
  mailStewardNativeProxy?: MailStewardNativeProxy;
};

/** A JSON-RPC error object returned by the gateway, carried on `Error`. */
export class GatewayRpcError extends Error {
  readonly code: number | string | undefined;
  readonly fieldPath: string | undefined;
  constructor(message: string, code?: number | string, fieldPath?: string) {
    super(message);
    this.name = 'GatewayRpcError';
    this.code = code;
    this.fieldPath = fieldPath;
  }
}

// ---------------------------------------------------------------------------
// Wire shapes (gateway names). Kept loose: the gateway validates its own contract.
// ---------------------------------------------------------------------------

/** A frame pushed by the gateway with `method: "event"` (`canonical_ws_events.session_event`). */
export type WireEvent = {
  event: string;
  seq: number;
  session_id?: string;
  authority_epoch?: number;
  execution_generation?: number;
  timestamp_ms?: number;
  payload: Record<string, unknown>;
};

/** `StoredMessageRecord` from `session.resume` (`contracts/canonical.py`). */
export type StoredMessage = {
  id: number;
  role: string;
  content: string;
  created_at: number;
  request_id?: string | null;
  metadata?: Record<string, unknown>;
};

/** `PendingPromptEntry` (`contracts/server_requests.py`): an approval or a clarification. */
export type PendingPrompt = {
  kind: 'approval' | 'clarify';
  prompt_id: string;
  session_id: string;
  execution_generation: number;
  created_at?: number;
  approval?: { tool_name?: string; summary?: string; command?: string | null; arguments?: Record<string, unknown>; choices?: RequestApprovalChoice[] } | null;
  clarify?: { question?: string; options?: unknown[]; multi_select?: boolean; allow_freeform?: boolean } | null;
};

/** `SessionSnapshotResult` from `session.create` / `session.resume`. */
export type SessionSnapshot = {
  handle: {
    session_id: string;
    revision?: number;
    execution_generation?: number;
    execution_state?: string;
    title?: string;
    model?: string | null;
  };
  latest_seq: number;
  messages: StoredMessage[];
  queued?: unknown[];
  open_requests?: PendingPrompt[];
};

/** `PromptAdmissionResult` from `prompt.submit`. */
export type PromptAdmission = {
  admitted: boolean;
  session_id: string;
  input_id: string;
  request_id: string;
  execution_generation: number;
  queued?: boolean;
  queue_position?: number;
  replayed?: boolean;
  refusal_reason?: string | null;
};

/** `PromptControlResult` from `prompt.stop`. */
export type PromptControl = { ok: boolean; session_id: string; execution_generation: number; detail?: string };

/** `RequestRespondResult` from `request.respond`. */
export type RequestRespondResult = { ok: boolean; prompt_id: string; status: string };

type JsonRecord = Record<string, unknown>;

function record(value: unknown): JsonRecord {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as JsonRecord) : {};
}

function str(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : typeof value === 'number' && Number.isFinite(value) ? String(value) : fallback;
}

function num(value: unknown, fallback = 0): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : typeof value === 'string' && value.trim() && Number.isFinite(Number(value)) ? Number(value) : fallback;
}

/** Narrow an unknown JSON-RPC result into a `WireEvent`; returns null for anything else. */
export function asWireEvent(params: unknown): WireEvent | null {
  const p = record(params);
  if (typeof p.event !== 'string' || typeof p.seq !== 'number') return null;
  return {
    event: p.event,
    seq: p.seq,
    session_id: typeof p.session_id === 'string' ? p.session_id : undefined,
    authority_epoch: num(p.authority_epoch, 0) || undefined,
    execution_generation: num(p.execution_generation, 0) || undefined,
    timestamp_ms: num(p.timestamp_ms, 0) || undefined,
    payload: record(p.payload),
  };
}

export function asStoredMessage(value: unknown): StoredMessage {
  const m = record(value);
  const metadata = record(m.metadata);
  return {
    id: num(m.id, 0),
    role: str(m.role, 'assistant'),
    content: str(m.content),
    created_at: num(m.created_at, 0),
    request_id: typeof m.request_id === 'string' ? m.request_id : null,
    metadata,
  };
}

export function asPendingPrompt(value: unknown): PendingPrompt | null {
  const p = record(value);
  if (typeof p.prompt_id !== 'string' || !p.prompt_id) return null;
  return {
    kind: p.kind === 'clarify' ? 'clarify' : 'approval',
    prompt_id: p.prompt_id,
    session_id: str(p.session_id),
    execution_generation: num(p.execution_generation, 1),
    created_at: num(p.created_at, 0),
    approval: p.approval ? (record(p.approval) as PendingPrompt['approval']) : null,
    clarify: p.clarify ? (record(p.clarify) as PendingPrompt['clarify']) : null,
  };
}

export function asSessionSnapshot(value: unknown): SessionSnapshot {
  const s = record(value);
  const handle = record(s.handle);
  return {
    handle: {
      session_id: str(handle.session_id),
      revision: num(handle.revision, 0) || undefined,
      execution_generation: num(handle.execution_generation, 0) || undefined,
      execution_state: typeof handle.execution_state === 'string' ? handle.execution_state : undefined,
      title: str(handle.title),
      model: typeof handle.model === 'string' ? handle.model : null,
    },
    latest_seq: num(s.latest_seq, 0),
    messages: Array.isArray(s.messages) ? s.messages.map(asStoredMessage) : [],
    queued: Array.isArray(s.queued) ? s.queued : undefined,
    open_requests: Array.isArray(s.open_requests) ? s.open_requests.map(asPendingPrompt).filter((p): p is PendingPrompt => p !== null) : undefined,
  };
}

export function asPromptAdmission(value: unknown): PromptAdmission {
  const a = record(value);
  return {
    admitted: a.admitted === true,
    session_id: str(a.session_id),
    input_id: str(a.input_id),
    request_id: str(a.request_id),
    execution_generation: num(a.execution_generation, 0),
    queued: a.queued === true,
    queue_position: num(a.queue_position, 0),
    replayed: a.replayed === true,
    refusal_reason: typeof a.refusal_reason === 'string' ? a.refusal_reason : null,
  };
}

export function asPromptControl(value: unknown): PromptControl {
  const p = record(value);
  return {
    ok: p.ok === true,
    session_id: str(p.session_id),
    execution_generation: num(p.execution_generation, 0),
    detail: str(p.detail) || undefined,
  };
}

export function asRequestRespondResult(value: unknown): RequestRespondResult {
  const r = record(value);
  return { ok: r.ok === true, prompt_id: str(r.prompt_id), status: str(r.status) };
}

/** Machine and gateway load as reported by `/v1/system/monitor`; null when not reported. */
export type SystemSnapshot = { cpuPct: number | null; gpuPct: number | null; ramPct: number | null; swapGb: number | null; pressure: string | null; cores: number | null };

/** Global emergency stop state as reported by `/v1/system/estop`. */
export type EstopStatus = { active: boolean; dispatchPaused: boolean; reason: string };

/** G15 outbound channel draft queued for owner review (GET /v1/channels/drafts). */
export type ChannelDraft = {
  messageId: string;
  channel: string;
  recipient: string;
  body: string;
  status: string;
  dryRun: boolean;
  approved: boolean;
  receipt: Record<string, unknown>;
  createdAt: number;
};

/** H42 persistent permission rule effect (allow or block). */
export type PermissionRuleEffect = 'allow' | 'block';

/** H42 persistent owner permission rule (GET/POST/PATCH /v1/permissions/rules). */
export type PermissionRule = {
  ruleId: string;
  toolName: string;
  pattern: string;
  effect: PermissionRuleEffect;
  label: string;
  createdAt: number;
  updatedAt: number | null;
};

/** H42 candidate rule mined from repeated past approvals (GET /v1/permissions/rules/suggestions). */
export type PermissionRuleSuggestion = {
  toolName: string;
  pattern: string;
  label: string;
  effect: PermissionRuleEffect;
  approvedCount: number;
  lastApprovedAt: number;
  samplePrompts: string[];
};


export type SubagentProgressEvent = {
  event: string;
  tool?: string;
  ok?: boolean;
};

export type SubagentRun = {
  agentId: string;
  role: string;
  title: string;
  status: string;
  steps: number;
  startedAt: number | null;
  finishedAt: number | null;
  controlRevision: number;
  controlState: string;
  deliveryIncomplete: boolean;
  progress: SubagentProgressEvent[];
  project?: string;
  readOnly?: boolean;
  selectedModel?: string;
  originSession?: string;
  resumedFrom?: string;
  directSession?: string;
  goalId?: string;
  resultReady?: boolean;
  canStop?: boolean;
  canResume?: boolean;
};

export type SubagentMessageResult = {
  ok: boolean;
  delivered: boolean;
  agentId: string;
  kind?: string;
};

export type SubagentStopResult = {
  ok: boolean;
  stopped: boolean;
  agentId: string;
  status?: string;
};

export type SubagentResumeResult = {
  ok: boolean;
  resumed: boolean;
  agentId: string;
  resumedFrom: string;
  role?: string;
  status?: string;
};
/** G11 live page / canvas format (markdown or sandboxed html). */
export type LivePageFormat = 'markdown' | 'html';

/** G11 live page / canvas record (GET /v1/pages, GET /v1/pages/{slug}, POST /v1/pages). */
export type LivePage = {
  pageId: string;
  slug: string;
  title: string;
  botId: string;
  format: LivePageFormat;
  content: string;
  summary: string;
  version: number;
  pinned: boolean;
  createdAt: number;
  updatedAt: number;
};

/** G11 payload to create or update a live page (POST /v1/pages). */
export type LivePageInput = {
  title: string;
  content: string;
  slug?: string;
  botId?: string;
  format?: LivePageFormat;
  summary?: string;
  pinned?: boolean;
};

/** G11 live page revision summary (GET /v1/pages/{slug}/revisions). */
export type LivePageRevision = {
  version: number;
  updatedBy: string;
  createdAt: number;
  bytes: number;
};

/** H43 per-channel sender authorization policy. */
export type ChannelPairingPolicy = 'open' | 'pairing' | 'allowlist';

/** H43 DM pairing request lifecycle status. */
export type ChannelPairingStatus = 'pending' | 'approved' | 'denied' | 'expired';

/** H43 pending or resolved DM pairing request (GET /v1/channels/pairing). */
export type ChannelPairingRequest = {
  code: string;
  channel: string;
  senderId: string;
  displayName: string;
  createdAt: number;
  expiresAt: number;
  status: ChannelPairingStatus;
};

/** H43 approved channel sender entry (GET /v1/channels/pairing). */
export type ChannelApprovedSender = {
  channel: string;
  senderId: string;
  label: string;
  approvedAt: number;
  approvedVia: string;
};

/** H43 channel pairing overview payload (GET /v1/channels/pairing). */
export type ChannelPairingOverview = {
  policies: Record<string, ChannelPairingPolicy>;
  supportedPolicies: ChannelPairingPolicy[];
  pending: ChannelPairingRequest[];
  approved: ChannelApprovedSender[];
  pendingCount: number;
  approvedCount: number;
};

/** H43 response when updating a channel policy (PUT /v1/channels/pairing/policy). */
export type ChannelPairingPolicyUpdate = {
  channel: string;
  policy: ChannelPairingPolicy;
  updatedAt: number;
};

export type McpAuthState =
  | 'disabled'
  | 'pending'
  | 'connected'
  | 'needs_auth'
  | 'failed'
  | 'unknown';

export type McpToolPermission = 'allow' | 'ask' | 'block';

export type McpToolPolicy = {
  include: string[];
  exclude: string[];
  readOnly: string[];
  maxTools: number;
  gated: boolean;
};

export type McpOAuthPublicToken = {
  serverName: string;
  mcpUrl: string;
  issuer: string;
  clientId: string;
  hasAccessToken: boolean;
  hasRefreshToken: boolean;
  scope: string;
  expiresAt: number;
  expiresInS: number | null;
  expired: boolean;
  updatedAt: number;
};

export type McpOAuthFlow = {
  flowId: string;
  serverName: string;
  mcpUrl: string;
  authorizationUrl: string;
  redirectUri: string;
  scope: string;
  status: string;
  error: string;
  createdAt: number;
};

export type McpServer = {
  name: string;
  transport: string;
  connected: boolean;
  enabled: boolean;
  authState: McpAuthState;
  toolsCount: number;
  error: string;
  lastCheckedAt: number;
  url?: string;
  accountLabel: string;
  instructions: string;
  presetId: string;
  oauth?: McpOAuthPublicToken;
  toolPolicy?: McpToolPolicy;
};

export type McpServerTool = {
  name: string;
  agentName: string;
  description: string;
  permission: McpToolPermission;
  readOnly: boolean;
  blocked: boolean;
};

export type McpServerToolsResult = {
  server: string;
  policy: McpToolPolicy;
  tools: McpServerTool[];
};

export type McpOAuthStartInput = {
  name: string;
  url?: string;
  scope?: string;
  openBrowser?: boolean;
};

export type McpOAuthStartResult = {
  ok: boolean;
  browserOpened: boolean;
  flow: McpOAuthFlow;
};

export type McpOAuthStatusResult = {
  ok: boolean;
  flow: McpOAuthFlow | null;
  flows: McpOAuthFlow[];
  tokens: Record<string, McpOAuthPublicToken>;
  servers: McpServer[];
};

export type McpOAuthCompleteInput = {
  flowId?: string;
  callbackUrl: string;
};

export type McpOAuthCompleteResult = {
  ok: boolean;
  message: string;
  error: string;
  flow: McpOAuthFlow | null;
  tokens: Record<string, McpOAuthPublicToken>;
  servers: McpServer[];
};

export type McpOAuthRefreshResult = {
  ok: boolean;
  oauth: McpOAuthPublicToken | null;
  servers: McpServer[];
};

export type McpOAuthClearResult = {
  ok: boolean;
  name: string;
  cleared: boolean;
  tokens: Record<string, McpOAuthPublicToken>;
  servers: McpServer[];
};

export type McpToolPolicyPatchInput = {
  permissions?: Record<string, McpToolPermission>;
  include?: string[];
  exclude?: string[];
  readOnly?: string[];
  maxTools?: number;
  gated?: boolean;
  connect?: boolean;
};

export type McpToolPolicyPatchResult = {
  ok: boolean;
  server: string;
  policy: McpToolPolicy;
  tools: McpServerTool[];
  servers: McpServer[];
};

export type McpCatalogPreset = {
  presetId: string;
  name: string;
  title: string;
  description: string;
  transport: string;
  defaultUrl: string;
  defaultCommand: string;
  defaultArgs: string[];
  requiresToken: boolean;
  tokenLabel: string;
  category: string;
  instructions: string;
  tags: string[];
  supportsMultiAccount: boolean;
};

export type McpServersOverview = {
  servers: McpServer[];
  presets: McpCatalogPreset[];
  count: number;
};

export type McpCatalogInstallInput = {
  presetId: string;
  accountLabel?: string;
  instructions?: string;
  url?: string;
  token?: string;
  name?: string;
  connect?: boolean;
};

export type McpServerPatchInput = {
  instructions?: string;
  accountLabel?: string;
  enabled?: boolean;
  connect?: boolean;
};


/** G7 canonical Grok Bot ledger status mapped from board item state. */
export type TaskLedgerStatus = 'queued' | 'in_progress' | 'for_review' | 'done' | 'canceled';

/** G7 message or chat session link attached to a task board item. */
export type TaskMessageLink = {
  sessionId?: string;
  messageId?: string;
  channel?: string;
  label?: string;
  url?: string;
};

/** G7 task board item with canonical ledger status, durable task_key, and message links. */
export type TaskBoardItem = {
  itemId: string;
  title: string;
  brief: string;
  state: string;
  ledgerStatus: TaskLedgerStatus;
  humanStatus: string;
  needs: string[];
  forBot: string;
  holder: string;
  holderSince: number;
  attempts: number;
  question: string;
  laterAt: number | null;
  laterNote: string;
  result: string;
  priority: number;
  labels: Record<string, string>;
  goalId: string;
  taskKey: string;
  messageLinks: TaskMessageLink[];
  createdBy: string;
  createdAt: number;
  updatedAt: number;
};

export type TaskBoardFilter = {
  ledgerStatus?: TaskLedgerStatus;
  state?: string;
  goalId?: string;
  taskKey?: string;
};

export type TaskBoardCreateInput = {
  title: string;
  brief?: string;
  forBot?: string;
  priority?: number;
  taskKey?: string;
  goalId?: string;
  labels?: Record<string, string>;
  messageLinks?: TaskMessageLink[];
};

export type TaskBoardMoveAction =
  | 'take'
  | 'done'
  | 'failed'
  | 'ask'
  | 'answer'
  | 'later'
  | 'wake'
  | 'submit_review'
  | 'request_changes'
  | 'release'
  | 'cancel'
  | 'reopen';

/** H7 comment kind on a task board item. */
export type TaskBoardCommentKind = 'comment' | 'review' | 'status' | 'system';

/** H7 durable comment attached to a task board item. */
export type TaskBoardComment = {
  commentId: string;
  itemId: string;
  author: string;
  body: string;
  kind: TaskBoardCommentKind;
  createdAt: number;
};

export type TaskBoardCommentCreateInput = {
  body: string;
  author?: string;
  kind?: TaskBoardCommentKind;
};

/** H7 durable attachment metadata on a task board item. */
export type TaskBoardAttachment = {
  attachmentId: string;
  itemId: string;
  name: string;
  mimeType: string;
  url: string;
  path: string;
  sizeBytes: number;
  note: string;
  addedBy: string;
  createdAt: number;
};

export type TaskBoardAttachmentCreateInput = {
  name: string;
  url?: string;
  path?: string;
  mimeType?: string;
  sizeBytes?: number;
  note?: string;
  addedBy?: string;
};

/** H7 durable activity event recorded for a task board item. */
export type TaskBoardEvent = {
  eventId: string;
  itemId: string;
  eventType: string;
  actor: string;
  summary: string;
  payload: Record<string, unknown>;
  createdAt: number;
};

/** H7 notification item generated by task board events. */
export type TaskBoardNotification = {
  notificationId: string;
  itemId: string;
  eventId: string;
  recipient: string;
  eventType: string;
  title: string;
  body: string;
  read: boolean;
  readAt: number | null;
  createdAt: number;
};

export type TaskBoardNotificationsResult = {
  notifications: TaskBoardNotification[];
  unreadCount: number;
};

/** H5 review status for a task board review record. */
export type TaskBoardReviewStatus = 'pending' | 'approved' | 'changes_requested' | 'superseded';

/** H5 review checklist item. */
export type TaskBoardReviewChecklistItem = {
  label: string;
  passed: boolean;
};

/** H5 durable review record attached to a task board item. */
export type TaskBoardReview = {
  reviewId: string;
  itemId: string;
  status: TaskBoardReviewStatus;
  requestedBy: string;
  reviewer: string;
  summary: string;
  checklist: TaskBoardReviewChecklistItem[];
  feedback: string;
  decidedBy: string;
  createdAt: number;
  decidedAt: number | null;
  itemTitle?: string;
  itemState?: string;
  itemLedgerStatus?: TaskLedgerStatus;
  itemTaskKey?: string;
};

export type TaskBoardReviewsResult = {
  reviews: TaskBoardReview[];
  pendingCount: number;
  itemId?: string;
};

export type TaskBoardReviewRequestInput = {
  reviewer?: string;
  requestedBy?: string;
  summary?: string;
  checklist?: (string | TaskBoardReviewChecklistItem)[];
};

export type TaskBoardReviewDecisionInput = {
  feedback?: string;
  decidedBy?: string;
  reviewId?: string;
  targetState?: string;
};

export type TaskBoardReviewRequestResult = {
  review: TaskBoardReview;
  item: TaskBoardItem;
};

export type TaskBoardReviewDecisionResult = {
  review: TaskBoardReview;
  item: TaskBoardItem;
  unlocked: string[];
};

/** G14/H40 unattended approval policy when no owner UI is actively listening. */
export type UnattendedApprovalPolicy = 'ask' | 'auto_review' | 'deny';

/** G14/H40 local JEV Auto-review and unattended policy configuration. */
export type AutoReviewConfig = {
  enabled: boolean;
  minConfidence: number;
  taintedConfidence: number;
  unattendedPolicy: UnattendedApprovalPolicy;
  deciderId: string;
};

export type AutoReviewConfigPatch = Partial<AutoReviewConfig>;

export type ExecutionModeOption = {
  id: string;
  label: string;
  description: string;
};

/** G14/H40 response shape from GET /v1/execution-mode and PUT /v1/execution-mode. */
export type ExecutionModeState = {
  autonomyMode: string;
  elevated: boolean;
  sandbox: string;
  profile: string;
  autoReview: AutoReviewConfig;
  modes: ExecutionModeOption[];
};

export type ExecutionModeUpdateInput = {
  autonomyMode?: string;
  elevated?: boolean;
  autoReview?: AutoReviewConfigPatch;
};

/** Resolved owner approval entry returned by GET /v1/approvals/history. */
export type ResolvedApprovalRecord = {
  approvalId: string;
  sessionId: string;
  toolName: string;
  status: string;
  reason: string;
  argumentsPreview: string;
  createdAt: number;
  resolvedAt: number | null;
};

/** Local JEV Auto-review / unattended decision entry returned by GET /v1/approvals/history and dry-run tests. */
export type AutoReviewDecisionRecord = {
  reviewId: string;
  toolName: string;
  argumentsPreview: string;
  approved: boolean;
  reason: string;
  mode: string;
  tainted: boolean;
  unattended: boolean;
  sessionId: string;
  botId: string;
  dryRun: boolean;
  timestamp: number;
};

export type ApprovalHistoryResult = {
  approvals: ResolvedApprovalRecord[];
  autoReviewDecisions: AutoReviewDecisionRecord[];
};

export type AutoReviewTestInput = {
  toolName: string;
  arguments?: Record<string, unknown>;
  ownerPrompt?: string;
  tier?: string;
  tainted?: boolean;
  unattended?: boolean;
  botId?: string;
};

export type AutoReviewTestResult = {
  approved: boolean;
  reason: string;
  decision: AutoReviewDecisionRecord | null;
};

export type MonitoringInsightsTotals = {
  total_sessions: number;
  total_api_calls: number;
  total_input: number;
  total_output: number;
  total_cached: number;
  total_tokens: number;
  estimated_cost_usd: number;
  error_count: number;
  rate_limited_count: number;
  avg_latency_ms: number;
};

export type MonitoringInsightsDailyRow = {
  day: string;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  api_calls: number;
  estimated_cost_usd: number;
  error_count: number;
};

export type MonitoringInsightsModelRow = {
  model: string;
  provider?: string;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  api_calls: number;
  estimated_cost_usd: number;
  error_count: number;
  avg_latency_ms: number;
};

export type MonitoringInsightsSkillRow = {
  skill: string;
  total_count: number;
};

export type MonitoringInsightsToolRow = {
  tool: string;
  total_count: number;
};

export type MonitoringInsightsActivity = {
  active_days: number;
  sessions_per_day: number;
  peak_day: string | null;
  peak_tokens: number;
  top_model: string | null;
  top_tool: string | null;
};

export type MonitoringInsights = {
  available: boolean;
  period_days: number;
  agent_id: string;
  totals: MonitoringInsightsTotals;
  daily: MonitoringInsightsDailyRow[];
  by_model: MonitoringInsightsModelRow[];
  skills: { top_skills: MonitoringInsightsSkillRow[] };
  tools: { top_tools: MonitoringInsightsToolRow[] };
  activity: MonitoringInsightsActivity;
};

export type PluginSettingFieldType = 'boolean' | 'number' | 'enum' | 'json' | 'string';

export type PluginSettingField = {
  key: string;
  type: PluginSettingFieldType;
  label: string;
  description: string;
  default?: unknown;
  value?: unknown;
  choices?: string[];
};

export type InstalledPlugin = {
  id: string;
  key: string;
  name: string;
  title: string;
  version: string;
  description: string;
  author: string;
  category: string;
  tags: string[];
  entry: string | null;
  source: string;
  installed: boolean;
  enabled: boolean;
  loaded: boolean;
  healthy: boolean | null;
  error: string;
  hooks: string[];
  tools: string[];
  config: Record<string, unknown>;
  settings_schema: PluginSettingField[];
  installed_at: string;
  updated_at: string;
};

export type InstalledPluginsResult = {
  plugins: InstalledPlugin[];
  pluginsDir: string;
};

export type SystemModuleEntry = {
  id: string;
  kind: 'input' | 'interface' | 'capability' | string;
  label: string;
  description: string;
  enabled: boolean;
  requires_hardware: boolean;
  tier: number;
  available?: boolean;
  running?: boolean;
  reason?: string;
};

export type SystemModulePreset = {
  id: string;
  label: string;
  description: string;
};

export type SystemModulesSnapshot = {
  preset: string;
  updated_at: number;
  presets: SystemModulePreset[];
  modules: SystemModuleEntry[];
};

export type CatalogPluginEntry = {
  id: string;
  name: string;
  version: string;
  description: string;
  author: string;
  category: string;
  tags: string[];
  hooks: string[];
  tools: string[];
  installed: boolean;
  enabled: boolean;
  featured: boolean;
};

export type PluginHookTestResult = {
  hook: string;
  results: Array<{ plugin_id: string; result: unknown }>;
  errors: Array<{ plugin_id: string; error: string }>;
};

export type OpenAIResponseUsage = {
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
};

export type OpenAIResponseRecord = {
  id: string;
  object: string;
  created_at: number;
  status: string;
  model: string;
  session_id: string;
  previous_response_id: string | null;
  output_text: string;
  usage: OpenAIResponseUsage;
  error: { code: string; message: string } | null;
  metadata: Record<string, unknown>;
};

export type OpenAIResponseCreateInput = {
  input: string;
  model?: string;
  instructions?: string;
  session_id?: string;
  previous_response_id?: string;
  store?: boolean;
  metadata?: Record<string, unknown>;
};

export type GatewayRunRecord = {
  run_id: string;
  request_id: string;
  session_id: string;
  status: string;
  prompt: string;
  created_at: number | null;
  started_at: number | null;
  completed_at: number | null;
  error: string;
  result: Record<string, unknown>;
};

export type GatewayRunSubmitInput = {
  prompt?: string;
  input?: string;
  instructions?: string;
  session_id?: string;
  wait?: boolean;
  multitask_strategy?: 'enqueue' | 'interrupt' | 'reject';
  request_id?: string;
};

export type GatewayRunCancelResult = {
  ok: boolean;
  run_id: string;
  session_id: string;
  cancelled: boolean;
  scope: string;
  status: string;
};


export type WebPushVapidKey = {
  public_key: string;
  subject: string;
  created_at: number;
};

export type WebPushSubscription = {
  subscription_id: string;
  endpoint_origin: string;
  device_label: string;
  user_agent: string;
  categories: string[];
  enabled: boolean;
  has_keys: boolean;
  created_at: number;
  updated_at: number;
  last_sent_at: number | null;
  last_error: string;
  failure_count: number;
};

export type WebPushSubscriptionCreateInput = {
  endpoint: string;
  keys: {
    p256dh: string;
    auth: string;
  };
  device_label?: string;
  user_agent?: string;
  categories?: string[];
  enabled?: boolean;
};

export type WebPushSubscriptionPatchInput = {
  device_label?: string;
  categories?: string[];
  enabled?: boolean;
};

export type WebPushDelivery = {
  delivery_id: string;
  subscription_id: string;
  category: string;
  title: string;
  body: string;
  status: string;
  http_status: number | null;
  error: string;
  created_at: number;
};

export type WebPushSendInput = {
  title: string;
  body?: string;
  category?: string;
  url?: string;
  tag?: string;
  urgency?: 'very-low' | 'low' | 'normal' | 'high';
  ttl_seconds?: number;
  subscription_id?: string;
  dry_run?: boolean;
  data?: Record<string, unknown>;
};

export type WebPushSendResult = {
  targeted: number;
  sent: number;
  failed: number;
  expired: number;
  dry_run: boolean;
  deliveries: Array<{
    delivery_id: string;
    subscription_id: string;
    status: string;
    http_status: number | null;
    error: string;
  }>;
};

export type InboundWakeRecord = {
  wake_id: string;
  source: string;
  title: string;
  body: string;
  priority: string;
  session_id: string | null;
  run_id: string | null;
  metadata: Record<string, unknown>;
  status: string;
  push_sent_count: number;
  created_at: number;
};

export type InboundWakeCreateInput = {
  source?: string;
  title: string;
  body?: string;
  priority?: 'low' | 'normal' | 'high' | 'urgent';
  session_id?: string;
  metadata?: Record<string, unknown>;
  trigger_run?: boolean;
  notify_push?: boolean;
  dry_run?: boolean;
};

export type InboundWakeCreateResult = {
  wake: InboundWakeRecord;
  push: WebPushSendResult | null;
};

export type WebPushStatusSnapshot = {
  vapid_public_key: string;
  subject: string;
  vapid_created_at: number;
  subscription_count: number;
  enabled_count: number;
  supported_categories: string[];
  recent_deliveries: WebPushDelivery[];
  recent_wakes: InboundWakeRecord[];
};

/** H23: configured LAN peer link record (secrets never returned). */
export interface PeerLinkRecord {
  peer_id: string;
  name: string;
  base_url: string;
  remote_bot_id: string;
  local_bot_id: string;
  scope: string;
  has_outbound_token: boolean;
  has_inbound_token: boolean;
  enabled: boolean;
  status: string;
  last_seen_at: number | null;
  last_error: string | null;
  last_latency_ms: number | null;
  notes: string;
  created_at: number;
  updated_at: number;
}

export interface PeerLinkSummary {
  total: number;
  enabled: number;
  online: number;
}

export interface PeerLinkListResult {
  peers: PeerLinkRecord[];
  summary: PeerLinkSummary;
}

export interface PeerLinkCreateInput {
  name: string;
  base_url: string;
  remote_bot_id?: string;
  local_bot_id?: string;
  scope?: string;
  outbound_token?: string;
  enabled?: boolean;
  notes?: string;
  peer_id?: string;
}

export interface PeerLinkCreateResult {
  peer: PeerLinkRecord;
  inbound_token_once: string;
}

export interface PeerLinkPatchInput {
  name?: string;
  base_url?: string;
  remote_bot_id?: string;
  local_bot_id?: string;
  scope?: string;
  outbound_token?: string;
  enabled?: boolean;
  notes?: string;
}

export interface PeerLinkPingResult {
  ok: boolean;
  reachable: boolean;
  http_status: number | null;
  latency_ms: number | null;
  error: string | null;
  peer: PeerLinkRecord;
}

export interface PeerExchangeRecord {
  exchange_id: string;
  peer_id: string;
  direction: string;
  from_bot: string;
  to_bot: string;
  content: string;
  reply_content: string | null;
  session_id: string | null;
  run_id: string | null;
  status: string;
  error: string | null;
  metadata: Record<string, unknown>;
  created_at: number;
}

export interface PeerMessageInput {
  content: string;
  from_bot?: string;
  to_bot?: string;
  dispatch?: boolean;
  metadata?: Record<string, unknown>;
}

export interface PeerMessageResult {
  ok: boolean;
  exchange: PeerExchangeRecord;
  peer: PeerLinkRecord | null;
}

export interface BotPendingQuestion {
  assignment_id: string;
  title: string;
  question: string;
  updated_at: number;
}

export type SpecialistWorkspace = {bot_id:string; memory:string; skills:string[]; directory:string; files:string[]};
export interface BotProfileRecord {
  bot_id: string;
  name: string;
  role: string;
  specialty: string;
  instructions: string;
  model_override: string;
  backend: string;
  acp_agent: string;
  use_worktree: boolean;
  enabled: boolean;
  approval_level: string;
  is_chief: boolean;
  color: string;
  specialties: string[];
  presence: string;
  status_line: string;
  running_agent_id: string;
  pending_questions: BotPendingQuestion[];
  waiting_count: number;
  message_count: number;
  last_message: string;
  last_activity_at: number;
  kind?: 'agent' | 'runner';
  aliases?: string[];
}

export interface BotUpsertInput {
  bot_id?: string;
  name: string;
  specialty?: string;
  instructions?: string;
  model_override?: string;
  backend?: string;
  acp_agent?: string;
  use_worktree?: boolean;
  enabled?: boolean;
  approval_level?: string;
  is_chief?: boolean;
}

export interface BotDmMessage {
  id: number | string;
  role: string;
  content: string;
  created_at: number;
  metadata: Record<string, unknown>;
}

export interface BotDmThreadResult {
  bot: {
    bot_id: string;
    name: string;
    role: string;
    color: string;
    specialties: string[];
  };
  session_id: string;
  messages: BotDmMessage[];
  assignments: Record<string, unknown>[];
  running: Record<string, unknown> | null;
}

export interface BotDmSendInput {
  message: string;
  mode?: 'work' | 'consult';
  title?: string;
  assignment_id?: string;
  rework?: boolean;
}

export interface BotDmSendResult {
  ok: boolean;
  bot_id: string;
  session_id: string;
  message_id: number | null;
  action: string;
  assignment_id?: string;
}

export interface BotExchangeRecord {
  reply_text?: string;
  updated_at?: number;
  exchange_id: string;
  source_bot_id: string;
  target_bot_id: string;
  text: string;
  created_at: number;
  hops: number;
  hop_chain: string[];
  status: string;
}

export interface BotPairExchangesResult {
  exchanges: BotExchangeRecord[];
  count: number;
}

export interface BotExchangeSendInput {
  source_bot_id?: string;
  target_bot_id: string;
  text: string;
  dispatch?: boolean;
  wait?: boolean;
}

export interface BotExchangeSendResult {
  ok: boolean;
  exchange: BotExchangeRecord | null;
  raw: Record<string, unknown>;
}
/** Authorized remote host from GET /v1/remote/hosts (public fields only). */
export type RemoteHostRecord = {
  alias: string;
  hostname: string;
  user: string;
  port: number;
  enabled: boolean;
  notes: string;
  status?: string;
  online?: boolean;
  latencyMs?: number | null;
  lastSeenAt?: number | null;
};

export type VaultEntryKind = 'login' | 'api_key' | 'token' | 'note' | 'custom';
export type VaultRequestStatus = 'pending' | 'fulfilled' | 'denied' | 'expired';

export interface VaultSummary {
  backend: string;
  total_entries: number;
  by_kind: Record<string, number>;
  pending_requests: number;
}

export interface VaultEntryRecord {
  entry_id: string;
  label: string;
  kind: VaultEntryKind;
  site_domain: string;
  username: string;
  field_names: string[];
  masked_fields: Record<string, string>;
  has_secret: boolean;
  tags: string[];
  notes: string;
  backend: string;
  created_at: number;
  updated_at: number;
  last_used_at: number | null;
}

export interface VaultEntriesResult {
  entries: VaultEntryRecord[];
  summary: VaultSummary;
}

export interface VaultEntryCreateInput {
  label: string;
  secrets: Record<string, string>;
  kind?: VaultEntryKind;
  site_domain?: string;
  username?: string;
  tags?: string[];
  notes?: string;
  entry_id?: string;
}

export interface VaultEntryPatchInput {
  label?: string;
  kind?: VaultEntryKind;
  secrets?: Record<string, string>;
  site_domain?: string;
  username?: string;
  tags?: string[];
  notes?: string;
}

export interface VaultRequestRecord {
  request_id: string;
  label: string;
  kind: VaultEntryKind;
  site_domain: string;
  reason: string;
  requested_by: string;
  session_id: string;
  fields: string[];
  status: VaultRequestStatus;
  entry_id: string | null;
  created_at: number;
  updated_at: number;
  expires_at: number;
  resolved_at: number | null;
  resolution_note: string;
}

export interface VaultRequestsResult {
  requests: VaultRequestRecord[];
  summary: VaultSummary;
}

export interface VaultRequestCreateInput {
  label: string;
  kind?: VaultEntryKind;
  site_domain?: string;
  reason?: string;
  requested_by?: string;
  session_id?: string;
  fields?: string[];
  expires_in_seconds?: number;
}

export interface VaultRequestFulfillInput {
  secrets: Record<string, string>;
  username?: string;
  label?: string;
  tags?: string[];
  notes?: string;
}

export interface VaultRequestFulfillResult {
  request: VaultRequestRecord;
  entry: VaultEntryRecord;
}

export interface VaultAuditEvent {
  id: number;
  event_type: string;
  entry_id: string | null;
  request_id: string | null;
  actor: string;
  detail: string;
  created_at: number;
}


export type PermissionTier =
  | 'read_only'
  | 'local_safe'
  | 'workspace_write'
  | 'external_write'
  | 'actuation'
  | 'privileged';

export type GateDecisionKind = 'auto_execute' | 'require_approval' | 'simulate_only';

export type ObjectiveMode = 'plan' | 'agent' | 'chat' | 'build';

export type ObjectiveRollupStatus =
  | 'empty'
  | 'running'
  | 'waiting_approval'
  | 'completed'
  | 'failed'
  | 'cancelled';

export interface ObjectiveStepInput {
  key?: string;
  title: string;
  brief?: string;
  needs?: string[];
  tier?: PermissionTier;
  for_bot?: string;
  priority?: number;
  is_hardware?: boolean;
  action?: string;
}

export interface ObjectiveStepRecord {
  key: string;
  title: string;
  brief: string;
  needs: string[];
  tier: PermissionTier;
  for_bot: string;
  priority: number;
  is_hardware: boolean;
  action: string;
}

export interface ObjectiveGateDecision {
  step_key: string;
  tier: PermissionTier;
  decision: GateDecisionKind;
  simulation_only: boolean;
  reason: string;
}

export interface ObjectiveDryRunReport {
  summary: string;
  risk_level: string;
  reversible: boolean;
  steps_count: number;
  raw: Record<string, unknown>;
}

export interface ObjectivePlanRecord {
  objective_id: string;
  title: string;
  objective: string;
  cleared_tiers: PermissionTier[];
  created_at: number;
  steps: ObjectiveStepRecord[];
  decisions: ObjectiveGateDecision[];
  dry_run: ObjectiveDryRunReport;
}

export interface ObjectivePlanInput {
  objective: string;
  title?: string;
  objective_id?: string;
  mode?: ObjectiveMode;
  cleared_tiers?: PermissionTier[];
  steps?: ObjectiveStepInput[];
}

export interface ObjectiveRollupCounts {
  total: number;
  done: number;
  simulated: number;
  working: number;
  ready: number;
  waiting: number;
  needs_approval: number;
  for_review: number;
  failed: number;
  cancelled: number;
}

export interface ObjectiveRollupJob {
  item_id: string;
  step_key: string;
  title: string;
  state: string;
  ledger_status: string;
  permission_tier: PermissionTier;
  gate_decision: GateDecisionKind;
  simulation_only: boolean;
  needs: string[];
  question: string;
  result: string;
}

export interface ObjectiveRollup {
  objective_id: string;
  title: string;
  status: ObjectiveRollupStatus;
  all_settled: boolean;
  updated_at: number;
  counts: ObjectiveRollupCounts;
  summary: string;
  jobs: ObjectiveRollupJob[];
}

export interface ObjectivePlanResult {
  mode: string;
  enqueued: boolean;
  objective_id: string;
  plan: ObjectivePlanRecord;
  items: TaskBoardItem[];
  rollup: ObjectiveRollup | null;
}

export interface ObjectiveAdvanceResult {
  mutated_count: number;
  rollup: ObjectiveRollup;
}

export type BrowserActionName = 'select' | 'pause' | 'resume' | 'back' | 'forward' | 'reload' | 'resize' | 'open' | 'observe' | 'scroll' | 'screenshot' | 'click' | 'type';
export type BrowserScrollDirection = 'up' | 'down';

export interface BrowserWorkerStatus {
  mode: string;
  running: boolean;
  port: number | null;
  pid?: number | null;
  raw?: Record<string, unknown>;
}

export interface BrowserGrantRecord {
  selected?: boolean;
  paused?: boolean;
  session_id?: string;
  url: string;
  origin: string;
  page_id: string;
  interactive: boolean;
  expires_in_s: number;
}

export interface BrowserSessionStatus {
  session_id: string;
  stopped: boolean;
  in_flight: number;
  total_grants_used: number;
  max_total_grants: number;
  max_active_grants: number;
  grant_ttl_s: number;
  active_grants: BrowserGrantRecord[];
}

export interface BrowserStatusResult {
  local_only: boolean;
  worker: BrowserWorkerStatus;
  session?: BrowserSessionStatus;
}

export interface BrowserGrantInput {
  url: string;
  interactive?: boolean;
}

export interface BrowserActionInput {
  action: BrowserActionName;
  page_id?: string;
  direction?: BrowserScrollDirection | '390x844' | '540x720' | '720x540' | '1280x800' | '1440x900';
  selector?: string;
  element?: number;
  text?: string;
}

export interface BrowserSnapshotHeading {
  level: string;
  text: string;
}

export interface BrowserActionResult {
  page_id?: string;
  viewport?: { width: number; height: number };
  elements?: Array<{ index: number; tag: string; text: string }>;
  ok: boolean;
  action?: string;
  url?: string;
  origin?: string;
  title?: string;
  text?: string;
  headings?: BrowserSnapshotHeading[];
  mime?: string;
  png_base64?: string;
  bytes?: number;
  untrusted?: boolean;
  note?: string;
}

export interface BrowserRevokeResult {
  session_id: string;
  page_id: string;
  origin: string;
  closed: boolean;
}

export interface BrowserStopResult {
  session_id: string;
  stopped: boolean;
  closed_pages: string[];
}

// ── P1-2 / M4: Gateway reliability (idle restart, runtime lock, delivery ledger) ──

export type IdleRestartState = 'running' | 'draining' | 'drained' | 'timed_out' | string;

export type IdleRestartActiveMap = Record<string, string[]>;

export interface IdleRestartStatus {
  state: IdleRestartState;
  accepting_work: boolean;
  reason: string | null;
  active: IdleRestartActiveMap;
  active_counts: Record<string, number>;
  active_total: number;
}

export interface RuntimeLockOwner {
  pid: number;
  hostname: string;
  instance_id: string;
  state_dir: string;
  started_at: number;
}

export type DeliveryObligationStatus = 'pending' | 'in_flight' | 'delivered' | 'dead_letter';

export interface DeliveryLedgerStats {
  pending: number;
  in_flight: number;
  delivered: number;
  dead_letter: number;
  total: number;
}

export interface DeliveryObligationRecord {
  obligation_id: string;
  channel: string;
  target: string;
  direction: string;
  dedupe_key: string;
  payload: Record<string, unknown>;
  status: DeliveryObligationStatus | string;
  attempt_count: number;
  max_attempts: number;
  retry_not_before: number;
  last_error: string | null;
  claimed_by: string | null;
  created_at: number;
  updated_at: number;
  delivered_at: number | null;
}

export interface GatewayReliabilityStatus {
  idle_restart: IdleRestartStatus;
  delivery_ledger: DeliveryLedgerStats;
  runtime_lock: RuntimeLockOwner | null;
}

export interface RestartDrainInput {
  reason?: string;
  drain_timeout_seconds?: number;
}

export interface RestartDrainResult {
  ok: boolean;
  drained: boolean;
  timed_out: boolean;
  reason: string;
  elapsed_seconds: number;
  remaining: IdleRestartActiveMap;
  status: IdleRestartStatus;
}

export interface RestartCancelResult {
  cancelled: boolean;
  status: IdleRestartStatus;
}

export interface DeliveryLedgerQuery {
  status?: DeliveryObligationStatus;
  channel?: string;
  limit?: number;
}

export interface DeliveryLedgerListResult {
  stats: DeliveryLedgerStats;
  obligations: DeliveryObligationRecord[];
}

export interface DeliveryLedgerRecoverResult {
  recovered: number;
  stats: DeliveryLedgerStats;
}

export type WorktreeLeaseState = 'active' | 'idle' | 'snapshotted' | 'released';
export type WorktreeMergeStrategy = 'cherry-pick' | 'apply-patch' | 'rebase';

export interface WorktreeLease {
  lease_id: string;
  repo: string;
  path: string;
  branch: string;
  base_sha: string;
  owner_run: string;
  created_at: number;
  heartbeat_at: number;
  state: WorktreeLeaseState | string;
  snapshot_ref: string | null;
  metadata: Record<string, unknown>;
}

export interface WorktreeCounts {
  active: number;
  idle: number;
  snapshotted: number;
  released: number;
  [state: string]: number;
}

export interface WorktreeListQuery {
  state?: WorktreeLeaseState;
  repo?: string;
  limit?: number;
}

export interface WorktreeListResult {
  base_dir: string;
  db_path: string;
  total: number;
  counts: WorktreeCounts;
  leases: WorktreeLease[];
}

export interface WorktreeDetailQuery {
  include_diff?: boolean;
  max_chars?: number;
}

export interface WorktreeDetailResult {
  lease: WorktreeLease;
  diff?: string;
}

export interface WorktreeSnapshotResult {
  lease_id: string;
  snapshot_ref: string;
  lease: WorktreeLease | null;
}

export interface WorktreeRestoreResult {
  lease: WorktreeLease;
}

export interface WorktreeMergeInput {
  strategy?: WorktreeMergeStrategy;
  target_ref?: string;
}

export interface WorktreeMergeResult {
  ok: boolean;
  strategy: WorktreeMergeStrategy | string;
  applied_commits: string[];
  conflicts: string[];
  patch_preview: string;
  error: string;
}

export interface WorktreeMergeResponse {
  ok: boolean;
  result: WorktreeMergeResult;
  lease: WorktreeLease | null;
}

export interface WorktreeReleaseInput {
  discard?: boolean;
  delete_branch?: boolean;
}

export interface WorktreeReleaseOutcome {
  lease_id: string;
  removed: boolean;
  preserved: boolean;
  snapshot_ref: string | null;
  branch: string;
  branch_deleted: boolean;
  reason: string;
}

export interface WorktreeReleaseResponse {
  outcome: WorktreeReleaseOutcome;
  lease: WorktreeLease | null;
}

export interface WorktreeGcInput {
  idle_days?: number;
  keep_max?: number;
}

export interface WorktreeGcResult {
  removed_ids: string[];
  removed_count: number;
}

export interface SubagentResumeAssignment {
  assignment_id: string;
  root_id: string;
  parent_id: string;
  depth: number;
  origin: string;
  requester: string;
  assignee: string;
  title: string;
  brief: string;
  mode: string;
  status: string;
  outcome: string;
  outcome_detail: string;
  result: string;
  executions: number;
  continuations: number;
  restarts: number;
  last_error_text: string;
  agent_id: string;
  created_at: number;
  updated_at: number;
  started_at: number | null;
  finished_at: number | null;
}

export interface SubagentContinuationEntry {
  at: number | null;
  requester: string;
  from_status: string;
  instruction: string;
}

export interface SubagentResumeSpec {
  output_schema: Record<string, unknown> | null;
  max_schema_retries: number;
  schema_retries: number;
  keeps_worktree: boolean;
  worktree_path: string;
  worktree_lease_id: string;
  auto_resume_enabled: boolean;
  max_auto_resumes: number;
  checkpoint_step: number;
  checkpoint_summary: string;
  checkpoint_artifacts: string[];
  checkpoint_updated_at: number | null;
  last_stop_reason: string;
  last_validation_errors: string[];
  parsed_output: unknown;
  continuation_history: SubagentContinuationEntry[];
}

export interface SubagentResumeItem {
  assignment: SubagentResumeAssignment;
  resume_spec: SubagentResumeSpec;
  continuable: boolean;
}

export interface SubagentResumeCounts {
  by_status: Record<string, number>;
  resumable: number;
  with_schema: number;
  with_worktree: number;
  auto_resume_enabled: number;
}

export interface SubagentResumeListQuery {
  status?: string;
  resumable_only?: boolean;
  with_schema?: boolean;
  with_worktree?: boolean;
  limit?: number;
}

export interface SubagentResumeListResult {
  total: number;
  counts: SubagentResumeCounts;
  items: SubagentResumeItem[];
}

export interface SubagentResumeDetailQuery {
  include_brief?: boolean;
  include_events?: boolean;
}

export interface SubagentResumeEvent {
  id?: number;
  event_type: string;
  detail: string;
  created_at: number | null;
}

export interface SubagentResumeDetailResult {
  assignment: SubagentResumeAssignment;
  resume_spec: SubagentResumeSpec;
  continuable: boolean;
  brief?: string;
  events?: SubagentResumeEvent[];
}

export interface SubagentResumeSpecInput {
  output_schema?: Record<string, unknown> | null;
  max_schema_retries?: number;
  keeps_worktree?: boolean;
  worktree_path?: string;
  worktree_lease_id?: string;
  auto_resume_enabled?: boolean;
  max_auto_resumes?: number;
}

export interface SubagentResumeSpecResult {
  assignment_id: string;
  resume_spec: SubagentResumeSpec;
}

export interface SubagentCheckpointInput {
  step: number;
  summary?: string;
  artifacts?: string[];
  evidence?: Record<string, unknown>;
}

export interface SubagentResumeStopInput {
  reason?: string;
  keeps_worktree?: boolean;
  pause?: boolean;
}

export interface SubagentResumeStopResult {
  assignment_id: string;
  status: string;
  keeps_worktree: boolean;
  worktree_path: string;
  worktree_lease_id: string;
}

export interface SubagentContinueInput {
  instruction?: string;
  reset_schema_retries?: boolean;
  requester?: string;
  dispatch?: boolean;
}

export interface SubagentContinueResult {
  ok: boolean;
  assignment_id: string;
  status: string;
  continuations?: number;
  keeps_worktree?: boolean;
  worktree_path?: string;
  worktree_lease_id?: string;
  brief?: string;
  dispatched?: boolean;
  dispatch_error?: string;
  error?: string;
}

export interface SubagentValidateInput {
  result_text: string;
  verdict?: string;
  evidence?: Record<string, unknown>;
}

export interface SubagentValidateResult {
  ok: boolean;
  status: string;
  valid: boolean;
  retrying: boolean;
  attempt?: number;
  max_retries?: number;
  retry_message?: string;
  parsed_output?: unknown;
  raw_json?: string;
  errors: string[];
}

export interface SubagentAutoResumeDispatchError {
  assignment_id: string;
  error: string;
}

export interface SubagentAutoResumeResult {
  reconciled: Record<string, unknown>;
  resumed: string[];
  deferred_manual: string[];
  skipped_outward: string[];
  dispatch_errors: SubagentAutoResumeDispatchError[];
}

// ---- P1-4 / M7: Atomic SQLite backups, verification, prune & safe restore ----

export interface SystemBackupDiscoveredDb {
  rel_path: string;
  size_bytes: number;
}

export interface SystemBackupDbEntry {
  rel_path: string;
  size_bytes: number;
  sha256: string;
  integrity_ok: boolean;
  integrity_detail: string;
  journal_mode: string;
  table_count: number;
}

export interface SystemBackupManifest {
  schema_version: number;
  backup_id: string;
  created_at: string;
  label: string;
  source_dir: string;
  total_bytes: number;
  verified: boolean;
  databases: SystemBackupDbEntry[];
}

export interface SystemBackupListQuery {
  limit?: number;
}

export interface SystemBackupListResult {
  state_dir: string;
  backup_root: string;
  discovered_databases: SystemBackupDiscoveredDb[];
  total: number;
  total_bytes: number;
  backups: SystemBackupManifest[];
}

export interface SystemBackupDetailResult {
  backup: SystemBackupManifest;
}

export interface SystemBackupCreateInput {
  label?: string;
  verify?: boolean;
  include_paths?: string[];
}

export interface SystemBackupVerifyReport {
  backup_id: string;
  backup_dir: string;
  ok: boolean;
  checked_count: number;
  errors: string[];
  entries: SystemBackupDbEntry[];
}

export interface SystemBackupVerifyResult {
  valid: boolean;
  verification: SystemBackupVerifyReport;
}

export interface SystemBackupRestoreInput {
  confirm: boolean;
  create_safety_backup?: boolean;
  verify_first?: boolean;
}

export interface SystemBackupRestoreReport {
  backup_id: string;
  target_dir: string;
  restored_paths: string[];
  safety_backup_id: string | null;
  verified: boolean;
}

export interface SystemBackupRestoreResult {
  restore: SystemBackupRestoreReport;
}

export interface SystemBackupPruneInput {
  keep_last?: number;
  keep_labels?: string[];
}

export interface SystemBackupPruneReport {
  kept_ids: string[];
  removed_ids: string[];
  freed_bytes: number;
}

export interface SystemBackupPruneResult {
  prune: SystemBackupPruneReport;
}

export interface OnboardingStatus {
  completed: boolean;
  completed_at: number | null;
  identity: Record<string, unknown>;
  identity_customized: boolean;
  model_routing: {
    primary?: string;
    background?: string;
    vision?: string;
    fallback?: string;
    [key: string]: unknown;
  };
  starter_skills_count: number;
  channels_configured: string[];
  active_goals_count: number;
  droid_available: boolean;
  living_avatar_configured: boolean;
  autonomy_enabled: boolean;
  next_steps: string[];
}

export interface OnboardingCompleteInput {
  owner_name?: string;
  ai_name?: string;
  personality?: string;
  mission?: string;
  custom_instructions?: string;
  voice_id?: string;
  primary_model?: string;
  background_model?: string;
  vision_model?: string;
  fallback_model?: string;
  first_goal?: string;
  first_goal_domain?: string;
  first_goal_priority?: number;
  autonomy_enabled?: boolean;
}

export interface AgentIdentityProfile {
  ai_name: string;
  owner_name: string;
  mission: string;
  personality: string;
  custom_instructions: string;
  start_mode?: string;
  updated_at?: number;
}

export interface AgentIdentityPatch {
  ai_name?: string;
  owner_name?: string;
  mission?: string;
  personality?: string;
  custom_instructions?: string;
}

export interface AgentIdentityResponse {
  identity: AgentIdentityProfile;
  compiled_prompt: string;
}

/** P2-6: unified memory record store kind. */
export type MemoryRecordKind = 'fact' | 'learning' | 'user' | 'wiki';

/** P2-6: memory record visibility scope. */
export type MemoryRecordScope = 'global' | 'project';

/** P2-6: per-project memory isolation mode. */
export type ProjectMemoryScopeMode = 'default' | 'project_only' | 'off';

/** P2-6: unified memory record returned by /v1/memory/records*. */
export interface MemoryRecord {
  id: string;
  kind: MemoryRecordKind;
  key: string;
  text: string;
  scope: MemoryRecordScope;
  project_id: string | null;
  source_session_id: string | null;
  source_turn_id: string | null;
  created_at: number;
  updated_at: number;
  reason: string | null;
  category: string | null;
  tags: string[];
}

export interface MemoryRecordListQuery {
  scope?: MemoryRecordScope | '';
  project_id?: string;
  kind?: MemoryRecordKind | '';
  q?: string;
  limit?: number;
  respect_project_mode?: boolean;
}

export interface MemoryRecordListResult {
  records: MemoryRecord[];
  count: number;
}

export interface MemoryExplanation {
  record: MemoryRecord;
  reason: string;
  source_session_id: string | null;
  source_turn_id: string | null;
  source_excerpt: string | null;
  origin_store: string;
  recall_count: number;
  parent_ids: string[];
}

export interface MemoryRecordUpdateInput {
  text?: string;
  scope?: MemoryRecordScope;
  project_id?: string | null;
  reason?: string;
  session_id?: string;
  turn_id?: string;
}

export interface MemoryForgetOptions {
  cascade?: boolean;
  session_id?: string;
  turn_id?: string;
}

export interface MemoryForgetResult {
  removed: string[];
  count: number;
  cascade: boolean;
}

export interface MemoryCitationInput {
  records: string[];
  turn_id?: string;
  session_id?: string;
}

export interface MemoryCitationResult {
  records: string[];
  turn_id: string | null;
  session_id: string | null;
}

export interface ProjectMemoryScope {
  project_id: string;
  mode: ProjectMemoryScopeMode;
  updated_at: number | null;
}

export interface WorkPlanStepProposal {
  key: string;
  title: string;
  forBot?: string;
  brief?: string;
}

export interface WorkPlanProposal {
  id: string;
  title: string;
  reason?: string;
  state: 'suggested' | 'running' | 'done' | 'failed' | 'dismissed' | 'cancelled' | string;
  sessionId?: string;
  items: WorkPlanStepProposal[];
  itemIds?: string[];
  createdAt?: number;
}

export interface SlashSkillEntry {
  name: string;
  description?: string;
  source?: string;
}
