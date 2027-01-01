import type { BrowserActionInput, BrowserActionResult, BrowserGrantInput, BrowserGrantRecord, BrowserRevokeResult, BrowserStatusResult, BrowserStopResult } from './browser-contract.ts';
export type * from './browser-contract.ts';
// The one contract between Nexus and the Jaeger gateway. Every screen imports the gateway from
// `src/gateway`; nothing else may open a socket or call the backend.
//
// Two wire shapes live behind this file and are translated inside the package:
//  - JSON-RPC 2.0 over the WebSocket at `/v1/rpc/ws` (`jaeger-gateway-v1`, see
//    `packages/jaeger-gateway/src/jaeger_gateway/contracts/{base,canonical,events}.py`).
//  - Plain HTTP JSON routes (`routes_sessions.py`, `routes_models.py`, `routes_system_admin.py`).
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
import type {
  HistoryMessage, SessionSummary, SessionListOptions, SessionExportFormat,
  SessionExportFile, ChatSearchHit, SessionLineage, SessionDiffInfo,
  SessionRewindResult, SessionCompressResult, SessionContextSnapshot, ModelOptions,
  ModelInfo, RoutingInfo, RequestDecision, SessionInteractiveMode,
  SessionModeInfo, SlashCommandSpec, GroupRoomSettings, MessageReactionEntry,
  GroupPresetEntry, GatewayEvent,
} from './conversation-types.ts';
import type {
  RoutineEventSource, RoutineControlsPatch, RoutineDeliveryOptions, Routine,
  RoutineCreatedResult, RoutineEventActivationInput, RoutineEventActivationResult, RoutineIncident,
  RoutineCatchUpStatus, RoutineRunsReport, FooterAPI, DestinationsAPI,
  NavigationAgent, GrokSignInStatus, PlanSummary, GuidedLesson,
  ProfileChange, ProfileList,
} from './automation-types.ts';
import type {
  SystemSnapshot, EstopStatus, ChannelDraft, PermissionRuleEffect,
  PermissionRule, PermissionRuleSuggestion, SubagentRun, SubagentMessageResult,
  SubagentStopResult, SubagentResumeResult, LivePage, LivePageInput,
  LivePageRevision, ChannelPairingPolicy, ChannelPairingRequest, ChannelApprovedSender,
  ChannelPairingOverview, ChannelPairingPolicyUpdate, McpServer, McpServerToolsResult,
  McpOAuthStartInput, McpOAuthStartResult, McpOAuthStatusResult, McpOAuthCompleteInput,
  McpOAuthCompleteResult, McpOAuthRefreshResult, McpOAuthClearResult, McpToolPolicyPatchInput,
  McpToolPolicyPatchResult, McpCatalogPreset, McpServersOverview, McpCatalogInstallInput,
  McpServerPatchInput,
} from './services-types.ts';
import type {
  TaskMessageLink, TaskBoardItem, TaskBoardFilter, TaskBoardCreateInput,
  TaskBoardMoveAction, TaskBoardComment, TaskBoardCommentCreateInput, TaskBoardAttachment,
  TaskBoardAttachmentCreateInput, TaskBoardEvent, TaskBoardNotification, TaskBoardNotificationsResult,
  TaskBoardReviewStatus, TaskBoardReviewsResult, TaskBoardReviewRequestInput, TaskBoardReviewDecisionInput,
  TaskBoardReviewRequestResult, TaskBoardReviewDecisionResult, ExecutionModeState, ExecutionModeUpdateInput,
  ApprovalHistoryResult, AutoReviewTestInput, AutoReviewTestResult, MonitoringInsights,
} from './tasks-types.ts';
import type {
  InstalledPlugin, InstalledPluginsResult, SystemModulesSnapshot, CatalogPluginEntry,
  PluginHookTestResult, OpenAIResponseRecord, OpenAIResponseCreateInput, GatewayRunRecord,
  GatewayRunSubmitInput, GatewayRunCancelResult, WebPushVapidKey, WebPushSubscription,
  WebPushSubscriptionCreateInput, WebPushSubscriptionPatchInput, WebPushDelivery, WebPushSendInput,
  WebPushSendResult, InboundWakeRecord, InboundWakeCreateInput, InboundWakeCreateResult,
  WebPushStatusSnapshot,
} from './extensions-types.ts';
import type {
  PeerLinkRecord, PeerLinkListResult, PeerLinkCreateInput, PeerLinkCreateResult,
  PeerLinkPatchInput, PeerLinkPingResult, PeerExchangeRecord, PeerMessageInput,
  PeerMessageResult, SpecialistWorkspace, BotProfileRecord, BotUpsertInput,
  BotDmThreadResult, BotDmSendInput, BotDmSendResult, BotExchangeRecord,
  BotPairExchangesResult, BotExchangeSendInput, BotExchangeSendResult, RemoteHostRecord,
  VaultEntryKind, VaultRequestStatus, VaultEntryRecord, VaultEntriesResult,
  VaultEntryCreateInput, VaultEntryPatchInput, VaultRequestRecord, VaultRequestsResult,
  VaultRequestCreateInput, VaultRequestFulfillInput, VaultRequestFulfillResult, VaultAuditEvent,
} from './peers-types.ts';
import type {
  PermissionTier, ObjectivePlanInput, ObjectiveRollup, ObjectivePlanResult,
  ObjectiveAdvanceResult, GatewayReliabilityStatus, RestartDrainInput, RestartDrainResult,
  RestartCancelResult, DeliveryLedgerQuery, DeliveryLedgerListResult, DeliveryLedgerRecoverResult,
} from './policy-types.ts';
import type {
  WorktreeLease, WorktreeListQuery, WorktreeListResult, WorktreeDetailQuery,
  WorktreeDetailResult, WorktreeSnapshotResult, WorktreeRestoreResult, WorktreeMergeInput,
  WorktreeMergeResponse, WorktreeReleaseInput, WorktreeReleaseResponse, WorktreeGcInput,
  WorktreeGcResult, SubagentResumeListQuery, SubagentResumeListResult, SubagentResumeDetailQuery,
  SubagentResumeDetailResult, SubagentResumeSpecInput, SubagentResumeSpecResult, SubagentCheckpointInput,
  SubagentResumeStopInput, SubagentResumeStopResult, SubagentContinueInput, SubagentContinueResult,
  SubagentValidateInput, SubagentValidateResult, SubagentAutoResumeResult,
} from './worktrees-types.ts';
import type {
  SystemBackupListQuery, SystemBackupListResult, SystemBackupDetailResult, SystemBackupCreateInput,
  SystemBackupVerifyResult, SystemBackupRestoreInput, SystemBackupRestoreResult, SystemBackupPruneInput,
  SystemBackupPruneResult, OnboardingStatus, OnboardingCompleteInput, AgentIdentityPatch,
  AgentIdentityResponse, ProjectMemoryScopeMode, MemoryRecord, MemoryRecordListQuery,
  MemoryRecordListResult, MemoryExplanation, MemoryRecordUpdateInput, MemoryForgetOptions,
  MemoryForgetResult, MemoryCitationInput, MemoryCitationResult, ProjectMemoryScope,
  WorkPlanProposal, SlashSkillEntry,
} from './system-types.ts';

export * from './conversation-types.ts';
export * from './automation-types.ts';
export * from './wire-types.ts';
export * from './services-types.ts';
export * from './tasks-types.ts';
export * from './extensions-types.ts';
export * from './peers-types.ts';
export * from './policy-types.ts';
export * from './worktrees-types.ts';
export * from './system-types.ts';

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
    selectModel?(sid:string|null,provider:string,id:string,effort?:string,pair?:import('./conversation-types.ts').WorkerPair|null):Promise<RoutingInfo>;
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
  messageSubagent?(agentId: string, message: string, kind?: 'steer' | 'instruction' | 'abort', run?: SubagentRun): Promise<SubagentMessageResult>;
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
  createSessionClient?(): Gateway;
  connect(): Promise<void>;
  close(): void;
  openSession(sessionId: string): Promise<HistoryMessage[]>;
  send(sessionId: string, prompt: string, images?: string[], inputId?: string): Promise<string>; // returns requestId
  stop(sessionId: string): Promise<void>;
  respond(requestId: string, decision: RequestDecision, value?: string, selectedIds?: string[]): Promise<void>;
  restoreDirectTabs?(ids: string[]): Promise<SessionSummary[]>;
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
  checkChatModel?(candidate:string):Promise<boolean>;
  listModels(refresh?:boolean): Promise<ModelInfo[]>;
  onModelsRefreshed?(handler: (models: ModelInfo[]) => void): () => void;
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
  getGitStatus?(repo?: string): Promise<{ ok: boolean; is_git_repo?: boolean; repo: string; branch: string; dirty_count: number; files: Array<{ status: string; path: string }> }>;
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
