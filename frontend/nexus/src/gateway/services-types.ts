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
  activity?: string;
  parentRequest?: string;
  planner?: string;
  review?: string;
  report?: string;
  calls?: number;
  controlRevision: number;
  controlState: string;
  deliveryIncomplete: boolean;
  progress: SubagentProgressEvent[];
  project?: string;
  readOnly?: boolean;
  selectedModel?: string;
  servedModel?: string;
  reviewReason?: string;
  verification?: string;
  contract?: string;
  tokens?: number;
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
