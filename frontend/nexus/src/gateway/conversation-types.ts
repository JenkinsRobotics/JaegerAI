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

export type WorkerPair = {model:string; provider:string; effort?:string; calls:number; tokens:number};
export type RoutingInfo = { worker_pair?:WorkerPair; primary: string; fallback: string; primaryPinned: boolean; [k: string]: unknown };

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
  | { type: 'avatar.action'; sessionId: string; seq: number; payload: Record<string, unknown> }
  | { type: 'connection'; state: 'connecting' | 'open' | 'closed' }
  | { type: 'history'; messages: HistoryMessage[]; continuing?: boolean }
  | { type: 'message.delta'; channel: 'answer' | 'reasoning'; delta: string; requestId: string }
  | { type: 'tool.delta'; callId?: string; tool?: string; step?: number; delta: string; requestId?: string }
  | { type: 'tool.start' | 'tool.complete'; requestId?: string; callId: string; tool: string; args?: unknown; output?: string; error?: string; durationMs?: number; senderId?: string; senderName?: string }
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
  | { type: 'error'; message: string; requestId?: string; retryable?: boolean };
