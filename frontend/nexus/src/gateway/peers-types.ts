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
