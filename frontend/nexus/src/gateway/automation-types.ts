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
