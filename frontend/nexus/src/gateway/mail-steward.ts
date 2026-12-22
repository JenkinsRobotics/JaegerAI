// Typed contract and response normalizers for the Jaeger-owned Mail Steward add-on
// (`/v1/addons/mail-steward/*` in `packages/jaeger-gateway/src/jaeger_gateway/routes_mail_steward.py`).

export type MailStewardExecutionMode = 'read_only' | 'execute';
export type MailStewardActionType = 'file' | 'trash' | 'hold';
export type MailStewardAccountSelectionMode = 'all_connected' | 'explicit';

export interface MailStewardLiveGates {
  live_tcc_verified: boolean;
  live_mail_verified: boolean;
  pilot_approved: boolean;
  live_filing_allowed: boolean;
  blocking_reasons: string[];
}

export interface MailStewardAccountConfig {
  account_id: string;
  enabled: boolean;
  allowed_source_mailboxes: string[];
  allowed_filing_destinations: string[];
  normal_trash_mailbox: string | null;
  account_uid?: string;
  account_identity?: string;
}

export interface MailStewardDiscoveredAccount {
  account_id: string;
  account_uid: string;
  account_identity: string;
  enabled: boolean;
  excluded: boolean;
  mailboxes: string[];
  detected_source_mailboxes: string[];
  detected_trash_mailbox: string | null;
}

export interface MailStewardDiscoveryResult {
  ok: boolean;
  available: boolean;
  accounts: MailStewardDiscoveredAccount[];
  error: string | null;
  account_selection_mode: MailStewardAccountSelectionMode;
  excluded_accounts: string[];
}

export interface MailStewardRule {
  rule_id: string;
  account_id: string;
  category: string;
  action: MailStewardActionType;
  destination_mailbox: string | null;
  enabled: boolean;
  allowed_source_mailboxes: string[];
  sender_addresses: string[];
  sender_domains: string[];
  list_ids: string[];
  required_headers: [string, string][];
  subject_prefixes: string[];
}

export interface MailStewardSettings {
  enabled: boolean;
  execution_mode: MailStewardExecutionMode;
  cadence_seconds: number;
  max_messages_per_run: number;
  max_actions_per_run: number;
  filing_opt_in: boolean;
  marketing_trash_opt_in: boolean;
  vip_plist_path: string;
  account_selection_mode: MailStewardAccountSelectionMode;
  excluded_accounts: string[];
  unsubscribe_policy?: string;
  accounts: Record<string, MailStewardAccountConfig>;
  rules: MailStewardRule[];
  live_gates: MailStewardLiveGates;
}

export type MailStewardSettingsPatch = Partial<Omit<MailStewardSettings, 'live_gates'>>;

export interface MailStewardSafeSettingsSummary {
  enabled: boolean;
  execution_mode: MailStewardExecutionMode;
  cadence_seconds: number;
  max_messages_per_run: number;
  max_actions_per_run: number;
  filing_opt_in: boolean;
  marketing_trash_opt_in: boolean;
  account_selection_mode?: MailStewardAccountSelectionMode;
  excluded_account_count?: number;
  unsubscribe_policy?: string;
  account_count: number;
  rule_count: number;
  live_gates: MailStewardLiveGates;
}

export interface MailStewardRunSummary {
  evaluated: number;
  planned_read_only: number;
  held: number;
  held_prior_unknown: number;
  verified_moved: number;
  unknown: number;
  aborted: number;
}

export interface MailStewardRunState {
  running: boolean;
  enabled: boolean;
  execution_mode: MailStewardExecutionMode;
  run_count: number;
  last_run_at: string | null;
  last_run_status: string;
  last_error: string | null;
  last_summary: MailStewardRunSummary;
  vip_available: boolean;
  unresolved_unknown_count: number;
  live_gates: MailStewardLiveGates;
}

export interface MailStewardStatusSnapshot {
  settings: MailStewardSafeSettingsSummary;
  state: MailStewardRunState;
}

export interface MailStewardMutationResult {
  settings: MailStewardSettings;
  state: MailStewardRunState;
}

export interface MailStewardRunResult {
  ok: boolean;
  skipped?: boolean;
  reason?: string;
  mode?: MailStewardExecutionMode;
  status?: string;
  error?: string;
  summary?: MailStewardRunSummary;
  state: MailStewardRunState;
}

export interface MailStewardLedgerRecord {
  timestamp_utc: string;
  message_ref: string;
  origin_account: string;
  target_account: string;
  status: string;
  reason: string;
  rule_id: string;
  phase: string;
  source_count_after: number | null;
  destination_count_after: number | null;
}

export interface MailStewardLedgerResult {
  records: MailStewardLedgerRecord[];
  total_count: number;
  unresolved_unknown_count: number;
}

type Json = Record<string, unknown>;

function isRecord(v: unknown): v is Json {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

function text(v: unknown, fallback = ''): string {
  return typeof v === 'string' ? v : fallback;
}

function intOr(v: unknown, fallback = 0): number {
  return typeof v === 'number' && Number.isFinite(v) ? Math.trunc(v) : fallback;
}

function intOrNull(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? Math.trunc(v) : null;
}

function strList(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((item): item is string => typeof item === 'string') : [];
}

function toMode(v: unknown): MailStewardExecutionMode {
  return v === 'execute' ? 'execute' : 'read_only';
}

function toAction(v: unknown): MailStewardActionType {
  return v === 'file' || v === 'trash' ? v : 'hold';
}

function toSelectionMode(v: unknown): MailStewardAccountSelectionMode {
  return v === 'explicit' ? 'explicit' : 'all_connected';
}

export function toMailStewardLiveGates(raw: unknown): MailStewardLiveGates {
  const r = isRecord(raw) ? raw : {};
  return {
    live_tcc_verified: r.live_tcc_verified === true,
    live_mail_verified: r.live_mail_verified === true,
    pilot_approved: r.pilot_approved === true,
    live_filing_allowed: r.live_filing_allowed === true,
    blocking_reasons: strList(r.blocking_reasons),
  };
}

export function toMailStewardRunSummary(raw: unknown): MailStewardRunSummary {
  const r = isRecord(raw) ? raw : {};
  return {
    evaluated: intOr(r.evaluated),
    planned_read_only: intOr(r.planned_read_only),
    held: intOr(r.held),
    held_prior_unknown: intOr(r.held_prior_unknown),
    verified_moved: intOr(r.verified_moved),
    unknown: intOr(r.unknown),
    aborted: intOr(r.aborted),
  };
}

export function toMailStewardRunState(raw: unknown): MailStewardRunState {
  const r = isRecord(raw) ? raw : {};
  return {
    running: r.running === true,
    enabled: r.enabled === true,
    execution_mode: toMode(r.execution_mode),
    run_count: intOr(r.run_count),
    last_run_at: typeof r.last_run_at === 'string' && r.last_run_at ? r.last_run_at : null,
    last_run_status: text(r.last_run_status, 'idle'),
    last_error: typeof r.last_error === 'string' && r.last_error ? r.last_error : null,
    last_summary: toMailStewardRunSummary(r.last_summary),
    vip_available: r.vip_available === true,
    unresolved_unknown_count: intOr(r.unresolved_unknown_count),
    live_gates: toMailStewardLiveGates(r.live_gates),
  };
}

function toAccountConfig(key: string, raw: unknown): MailStewardAccountConfig {
  const r = isRecord(raw) ? raw : {};
  const trash = typeof r.normal_trash_mailbox === 'string' && r.normal_trash_mailbox.trim()
    ? r.normal_trash_mailbox.trim()
    : null;
  const accountUid = typeof r.account_uid === 'string' && r.account_uid.trim()
    ? r.account_uid.trim()
    : undefined;
  const accountIdentity = typeof r.account_identity === 'string' && r.account_identity.trim()
    ? r.account_identity.trim()
    : undefined;
  return {
    account_id: text(r.account_id, key),
    enabled: r.enabled === true,
    allowed_source_mailboxes: strList(r.allowed_source_mailboxes),
    allowed_filing_destinations: strList(r.allowed_filing_destinations),
    normal_trash_mailbox: trash,
    ...(accountUid ? { account_uid: accountUid } : {}),
    ...(accountIdentity ? { account_identity: accountIdentity } : {}),
  };
}

function toDiscoveredAccount(raw: unknown): MailStewardDiscoveredAccount | null {
  if (!isRecord(raw)) return null;
  const accountId = text(raw.account_id).trim();
  const accountUid = text(raw.account_uid).trim();
  if (!accountId || !accountUid) return null;
  const trash = typeof raw.detected_trash_mailbox === 'string' && raw.detected_trash_mailbox.trim()
    ? raw.detected_trash_mailbox.trim()
    : null;
  return {
    account_id: accountId,
    account_uid: accountUid,
    account_identity: text(raw.account_identity).trim(),
    enabled: raw.enabled !== false,
    excluded: raw.excluded === true,
    mailboxes: strList(raw.mailboxes),
    detected_source_mailboxes: strList(raw.detected_source_mailboxes),
    detected_trash_mailbox: trash,
  };
}

export function toMailStewardDiscoveryResult(raw: unknown): MailStewardDiscoveryResult {
  const r = isRecord(raw) ? raw : {};
  const accounts = Array.isArray(r.accounts)
    ? r.accounts.map(toDiscoveredAccount).filter((item): item is MailStewardDiscoveredAccount => item !== null)
    : [];
  const error = typeof r.error === 'string' && r.error.trim() ? r.error.trim() : null;
  return {
    ok: r.ok === true,
    available: r.available === true,
    accounts,
    error,
    account_selection_mode: toSelectionMode(r.account_selection_mode),
    excluded_accounts: strList(r.excluded_accounts),
  };
}

function toRule(raw: unknown): MailStewardRule | null {
  if (!isRecord(raw)) return null;
  const ruleId = text(raw.rule_id);
  const accountId = text(raw.account_id);
  if (!ruleId || !accountId) return null;
  const requiredHeaders: [string, string][] = Array.isArray(raw.required_headers)
    ? raw.required_headers
      .filter((pair): pair is [string, string] =>
        Array.isArray(pair) && pair.length === 2 && typeof pair[0] === 'string' && typeof pair[1] === 'string')
      .map((pair) => [pair[0], pair[1]])
    : [];
  return {
    rule_id: ruleId,
    account_id: accountId,
    category: text(raw.category),
    action: toAction(raw.action),
    destination_mailbox: typeof raw.destination_mailbox === 'string' && raw.destination_mailbox.trim()
      ? raw.destination_mailbox.trim()
      : null,
    enabled: raw.enabled === true,
    allowed_source_mailboxes: strList(raw.allowed_source_mailboxes),
    sender_addresses: strList(raw.sender_addresses),
    sender_domains: strList(raw.sender_domains),
    list_ids: strList(raw.list_ids),
    required_headers: requiredHeaders,
    subject_prefixes: strList(raw.subject_prefixes),
  };
}

export function toMailStewardSettings(raw: unknown): MailStewardSettings {
  const r = isRecord(raw) ? raw : {};
  const rawAccounts = isRecord(r.accounts) ? r.accounts : {};
  const accounts: Record<string, MailStewardAccountConfig> = {};
  for (const [key, val] of Object.entries(rawAccounts)) {
    const parsed = toAccountConfig(key, val);
    accounts[parsed.account_id] = parsed;
  }
  const rules = Array.isArray(r.rules)
    ? r.rules.map(toRule).filter((item): item is MailStewardRule => item !== null)
    : [];
  return {
    enabled: r.enabled === true,
    execution_mode: toMode(r.execution_mode),
    cadence_seconds: intOr(r.cadence_seconds, 300),
    max_messages_per_run: intOr(r.max_messages_per_run, 25),
    max_actions_per_run: intOr(r.max_actions_per_run, 0),
    filing_opt_in: r.filing_opt_in === true,
    marketing_trash_opt_in: r.marketing_trash_opt_in === true,
    vip_plist_path: text(r.vip_plist_path),
    account_selection_mode: toSelectionMode(r.account_selection_mode),
    excluded_accounts: strList(r.excluded_accounts),
    ...(typeof r.unsubscribe_policy === 'string' && r.unsubscribe_policy ? { unsubscribe_policy: r.unsubscribe_policy } : {}),
    accounts,
    rules,
    live_gates: toMailStewardLiveGates(r.live_gates),
  };
}

export function toMailStewardStatusSnapshot(raw: unknown): MailStewardStatusSnapshot {
  const r = isRecord(raw) ? raw : {};
  const s = isRecord(r.settings) ? r.settings : {};
  return {
    settings: {
      enabled: s.enabled === true,
      execution_mode: toMode(s.execution_mode),
      cadence_seconds: intOr(s.cadence_seconds, 300),
      max_messages_per_run: intOr(s.max_messages_per_run, 25),
      max_actions_per_run: intOr(s.max_actions_per_run, 0),
      filing_opt_in: s.filing_opt_in === true,
      marketing_trash_opt_in: s.marketing_trash_opt_in === true,
      account_selection_mode: toSelectionMode(s.account_selection_mode),
      excluded_account_count: intOr(s.excluded_account_count),
      ...(typeof s.unsubscribe_policy === 'string' && s.unsubscribe_policy ? { unsubscribe_policy: s.unsubscribe_policy } : {}),
      account_count: intOr(s.account_count),
      rule_count: intOr(s.rule_count),
      live_gates: toMailStewardLiveGates(s.live_gates),
    },
    state: toMailStewardRunState(r.state),
  };
}

export function toMailStewardLedgerResult(raw: unknown): MailStewardLedgerResult {
  const r = isRecord(raw) ? raw : {};
  const records: MailStewardLedgerRecord[] = Array.isArray(r.records)
    ? r.records.filter(isRecord).map((row) => ({
      timestamp_utc: text(row.timestamp_utc),
      message_ref: text(row.message_ref),
      origin_account: text(row.origin_account),
      target_account: text(row.target_account),
      status: text(row.status),
      reason: text(row.reason),
      rule_id: text(row.rule_id),
      phase: text(row.phase),
      source_count_after: intOrNull(row.source_count_after),
      destination_count_after: intOrNull(row.destination_count_after),
    }))
    : [];
  return {
    records,
    total_count: intOr(r.total_count, records.length),
    unresolved_unknown_count: intOr(r.unresolved_unknown_count),
  };
}
