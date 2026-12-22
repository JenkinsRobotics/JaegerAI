// Pure view-model and form validation/serialization for Automated Email Management (Mail Steward).
// Keeps all state derivation and validation testable outside React DOM.

import type {
  MailStewardAccountConfig,
  MailStewardAccountSelectionMode,
  MailStewardActionType,
  MailStewardDiscoveredAccount,
  MailStewardDiscoveryResult,
  MailStewardExecutionMode,
  MailStewardRule,
  MailStewardRunState,
  MailStewardSettings,
  MailStewardSettingsPatch,
  MailStewardStatusSnapshot,
} from '../gateway/types.ts';

export const MAIL_STEWARD_BOUNDS = {
  minCadenceSeconds: 60,
  maxCadenceSeconds: 86_400,
  minMessagesPerRun: 1,
  maxMessagesPerRun: 100,
  minActionsPerRun: 0,
  maxActionsPerRun: 20,
} as const;

export const UNSUPPORTED_CONTROLS = {
  unsubscribe: {
    label: 'Verified Unsubscribe',
    currentValue: 'Disabled (Off)',
    disabled: true,
    reason: 'Safe verified unsubscribe policy is not yet supported by the Mail Steward gateway service. Jaeger never clicks body links or contacts unknown senders.',
    followUp: 'Slice B/C: verified List-Unsubscribe adapter + server-validated unsubscribe_policy field.',
  },
  localModelBudget: {
    label: 'Local Model & Inference Budget',
    currentValue: 'Gateway default (unavailable)',
    disabled: true,
    reason: 'Per-add-on local model and inference budget controls are not yet exposed by the Mail Steward gateway service (/v1/addons/mail-steward/settings).',
    followUp: 'Slice B: bind Mail Steward model selection and budget caps to jaeger_orchestration.ResourceGovernor.',
  },
} as const;

export const OWNER_AUTH_UNAVAILABLE_REASON =
  'Owner-local bearer token authentication is required for Mail Steward routes. Open Automated Email Management inside the native macOS Jaeger app connected to the installed local Gateway (tokens are never invented or read from URLs or localStorage in arbitrary browser sessions).';

export function isOwnerAuthError(err: unknown): boolean {
  const status = typeof err === 'object' && err !== null && 'status' in err
    ? (err as { status?: unknown }).status
    : undefined;
  if (status === 401 || status === 403) return true;
  const msg = err instanceof Error ? err.message : typeof err === 'string' ? err : '';
  return /bearer token|owner-local authenticated|owner-local loopback/i.test(msg);
}

export function formatMailStewardError(err: unknown, fallback: string): string {
  const raw = err instanceof Error && err.message.trim()
    ? err.message.trim()
    : typeof err === 'string' && err.trim()
      ? err.trim()
      : fallback;
  if (isOwnerAuthError(err) || isOwnerAuthError(raw)) {
    return `${raw}. ${OWNER_AUTH_UNAVAILABLE_REASON}`;
  }
  return raw;
}

export function formatDiscoveryError(errorCodeOrMessage: string | null | undefined): string {
  const raw = (errorCodeOrMessage ?? '').trim();
  if (!raw) return 'Apple Mail account discovery is currently unavailable from Jaeger.';
  if (raw === 'live_tcc_unverified') {
    return 'Apple Mail discovery unavailable (live_tcc_unverified): live TCC / Apple Mail Automation verification under Jaeger has not been completed.';
  }
  if (/permission|not authorized|1743|tcc|denied/i.test(raw)) {
    return `Apple Mail permission denied or unavailable: ${raw}`;
  }
  return `Apple Mail account discovery failed: ${raw}`;
}

export interface MarketAddonViewState {
  available: boolean;
  loading: boolean;
  enabled: boolean;
  showConfigure: boolean;
  toggleLabel: 'Enable' | 'Disable';
  statusLabel: string;
  runStateLabel: string;
  error: string;
}

export function deriveMarketAddonState(
  snapshot: MailStewardStatusSnapshot | null,
  loading: boolean,
  error: string,
): MarketAddonViewState {
  if (loading && !snapshot) {
    return {
      available: false,
      loading: true,
      enabled: false,
      showConfigure: false,
      toggleLabel: 'Enable',
      statusLabel: 'Checking gateway status…',
      runStateLabel: '',
      error: '',
    };
  }
  if (!snapshot) {
    return {
      available: false,
      loading: false,
      enabled: false,
      showConfigure: false,
      toggleLabel: 'Enable',
      statusLabel: 'Unavailable on this gateway',
      runStateLabel: '',
      error: error || 'Mail Steward add-on service unavailable.',
    };
  }
  const enabled = snapshot.settings.enabled === true;
  const modeLabel = snapshot.settings.execution_mode === 'execute' ? 'Execute' : 'Preview (Read-only)';
  const statusLabel = enabled
    ? `Enabled · ${modeLabel}`
    : 'Disabled · Saved configuration preserved';
  const runStateLabel = formatRunStateBrief(snapshot.state);
  return {
    available: true,
    loading,
    enabled,
    showConfigure: enabled,
    toggleLabel: enabled ? 'Disable' : 'Enable',
    statusLabel,
    runStateLabel,
    error,
  };
}

export function formatRunStateBrief(state: MailStewardRunState): string {
  if (state.running) return 'Worker running…';
  const base = `Runs: ${state.run_count} · Last status: ${state.last_run_status}`;
  if (state.last_error) return `${base} (${state.last_error})`;
  return base;
}

export interface AccountSelectionViewState {
  clientName: 'Apple Mail';
  selectionMode: MailStewardAccountSelectionMode;
  discoveryAvailable: boolean;
  discoveryReason: string;
  defaultScopeLabel: string;
  discoveredAccounts: MailStewardDiscoveredAccount[];
  accounts: MailStewardAccountConfig[];
  excludedAccounts: string[];
  includedCount: number;
  excludedCount: number;
}

export function deriveAccountSelectionState(
  settings: MailStewardSettings,
  discovery: MailStewardDiscoveryResult | null = null,
  discoveryError = '',
): AccountSelectionViewState {
  const selectionMode = settings.account_selection_mode ?? 'all_connected';
  const excludedSet = new Set(settings.excluded_accounts ?? []);
  const discoveryAvailable = discovery?.available === true;
  const discoveredAccounts = discoveryAvailable
    ? [...discovery.accounts].sort((a, b) => a.account_id.localeCompare(b.account_id))
    : [];

  const mergedById = new Map<string, MailStewardAccountConfig>();
  for (const disc of discoveredAccounts) {
    const saved = settings.accounts[disc.account_id];
    const excluded = excludedSet.has(disc.account_id);
    mergedById.set(disc.account_id, {
      account_id: disc.account_id,
      account_uid: disc.account_uid,
      ...(disc.account_identity ? { account_identity: disc.account_identity } : {}),
      enabled: !excluded,
      allowed_source_mailboxes:
        saved && saved.allowed_source_mailboxes.length > 0
          ? saved.allowed_source_mailboxes
          : disc.detected_source_mailboxes.length > 0
            ? disc.detected_source_mailboxes
            : ['INBOX'],
      allowed_filing_destinations: saved ? saved.allowed_filing_destinations : [],
      normal_trash_mailbox: saved?.normal_trash_mailbox ?? disc.detected_trash_mailbox ?? null,
    });
  }
  for (const saved of Object.values(settings.accounts)) {
    if (!mergedById.has(saved.account_id)) {
      const excluded = excludedSet.has(saved.account_id) || !saved.enabled;
      mergedById.set(saved.account_id, { ...saved, enabled: !excluded });
    }
  }

  const accounts = [...mergedById.values()].sort((a, b) => a.account_id.localeCompare(b.account_id));
  const includedCount = accounts.filter((a) => a.enabled).length;
  const excludedCount = accounts.length - includedCount;

  const discoveryReason = discoveryError.trim()
    ? discoveryError.trim()
    : discoveryAvailable
      ? discoveredAccounts.length === 0
        ? 'Jaeger queried Apple Mail and found 0 connected accounts.'
        : `Discovered ${discoveredAccounts.length} connected Apple Mail account${discoveredAccounts.length === 1 ? '' : 's'} from Jaeger.`
      : discovery
        ? formatDiscoveryError(discovery.error)
        : 'Apple Mail account discovery has not completed yet. Showing only accounts saved in gateway settings; no accounts are fabricated.';

  const defaultScopeLabel = selectionMode === 'all_connected'
    ? 'All connected Apple Mail accounts selected by default, with per-account exclusions.'
    : 'Explicitly selected Apple Mail accounts only.';

  return {
    clientName: 'Apple Mail',
    selectionMode,
    discoveryAvailable,
    discoveryReason,
    defaultScopeLabel,
    discoveredAccounts,
    accounts,
    excludedAccounts: [...excludedSet].sort(),
    includedCount,
    excludedCount,
  };
}

export interface ExecutionModeControlState {
  currentMode: MailStewardExecutionMode;
  canExecute: boolean;
  blockingReasons: string[];
}

export function deriveExecutionModeControl(settings: MailStewardSettings): ExecutionModeControlState {
  const gates = settings.live_gates;
  return {
    currentMode: settings.execution_mode,
    canExecute: gates.live_filing_allowed === true,
    blockingReasons: [...gates.blocking_reasons],
  };
}

export interface AccountDraft {
  accountId: string;
  accountUid: string;
  accountIdentity: string;
  discovered: boolean;
  excluded: boolean;
  enabled: boolean;
  allowedSourceMailboxes: string;
  allowedFilingDestinations: string;
  normalTrashMailbox: string;
  detectedMailboxes: string[];
}

export interface RuleDraft {
  ruleId: string;
  accountId: string;
  category: string;
  action: MailStewardActionType;
  destinationMailbox: string;
  enabled: boolean;
  allowedSourceMailboxes: string;
  senderDomains: string;
  senderAddresses: string;
  listIds: string;
  subjectPrefixes: string;
  requiredHeaders: [string, string][];
}

export interface MailStewardSettingsDraft {
  enabled: boolean;
  executionMode: MailStewardExecutionMode;
  accountSelectionMode: MailStewardAccountSelectionMode;
  excludedAccounts: string[];
  cadenceSeconds: string;
  maxMessagesPerRun: string;
  maxActionsPerRun: string;
  filingOptIn: boolean;
  marketingTrashOptIn: boolean;
  vipPlistPath: string;
  accounts: AccountDraft[];
  rules: RuleDraft[];
}

export function formatCsvList(values: readonly string[]): string {
  return values.join(', ');
}

export function parseCsvList(raw: string): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const part of raw.split(',')) {
    const cleaned = part.trim();
    if (cleaned && !seen.has(cleaned)) {
      seen.add(cleaned);
      out.push(cleaned);
    }
  }
  return out;
}

export function buildSettingsDraft(
  settings: MailStewardSettings,
  discovery: MailStewardDiscoveryResult | null = null,
): MailStewardSettingsDraft {
  const accountSelectionMode = settings.account_selection_mode ?? 'all_connected';
  const excludedSet = new Set(settings.excluded_accounts ?? []);
  const discoveredById = new Map<string, MailStewardDiscoveredAccount>();
  if (discovery?.available) {
    for (const acc of discovery.accounts) {
      discoveredById.set(acc.account_id, acc);
    }
  }

  const accountsById = new Map<string, AccountDraft>();

  for (const disc of [...discoveredById.values()].sort((a, b) => a.account_id.localeCompare(b.account_id))) {
    const saved = settings.accounts[disc.account_id];
    const excluded = excludedSet.has(disc.account_id);
    const sources = saved && saved.allowed_source_mailboxes.length > 0
      ? saved.allowed_source_mailboxes
      : disc.detected_source_mailboxes.length > 0
        ? disc.detected_source_mailboxes
        : ['INBOX'];
    accountsById.set(disc.account_id, {
      accountId: disc.account_id,
      accountUid: disc.account_uid,
      accountIdentity: disc.account_identity || saved?.account_identity || '',
      discovered: true,
      excluded,
      enabled: !excluded,
      allowedSourceMailboxes: formatCsvList(sources),
      allowedFilingDestinations: formatCsvList(saved?.allowed_filing_destinations ?? []),
      normalTrashMailbox: saved?.normal_trash_mailbox ?? disc.detected_trash_mailbox ?? '',
      detectedMailboxes: [...disc.mailboxes],
    });
  }

  for (const saved of Object.values(settings.accounts).sort((a, b) => a.account_id.localeCompare(b.account_id))) {
    if (accountsById.has(saved.account_id)) continue;
    const excluded = excludedSet.has(saved.account_id) || !saved.enabled;
    if (excluded) excludedSet.add(saved.account_id);
    accountsById.set(saved.account_id, {
      accountId: saved.account_id,
      accountUid: saved.account_uid ?? '',
      accountIdentity: saved.account_identity ?? '',
      discovered: false,
      excluded,
      enabled: !excluded,
      allowedSourceMailboxes: formatCsvList(
        saved.allowed_source_mailboxes.length > 0 ? saved.allowed_source_mailboxes : ['INBOX'],
      ),
      allowedFilingDestinations: formatCsvList(saved.allowed_filing_destinations),
      normalTrashMailbox: saved.normal_trash_mailbox ?? '',
      detectedMailboxes: [],
    });
  }

  const accounts = [...accountsById.values()].sort((a, b) => a.accountId.localeCompare(b.accountId));
  const rules: RuleDraft[] = settings.rules.map((r) => ({
    ruleId: r.rule_id,
    accountId: r.account_id,
    category: r.category,
    action: r.action,
    destinationMailbox: r.destination_mailbox ?? '',
    enabled: r.enabled,
    allowedSourceMailboxes: formatCsvList(r.allowed_source_mailboxes),
    senderDomains: formatCsvList(r.sender_domains),
    senderAddresses: formatCsvList(r.sender_addresses),
    listIds: formatCsvList(r.list_ids),
    subjectPrefixes: formatCsvList(r.subject_prefixes),
    requiredHeaders: r.required_headers.map(([k, v]) => [k, v]),
  }));

  return {
    enabled: settings.enabled,
    executionMode: settings.execution_mode,
    accountSelectionMode,
    excludedAccounts: [...excludedSet].sort(),
    cadenceSeconds: String(settings.cadence_seconds),
    maxMessagesPerRun: String(settings.max_messages_per_run),
    maxActionsPerRun: String(settings.max_actions_per_run),
    filingOptIn: settings.filing_opt_in,
    marketingTrashOptIn: settings.marketing_trash_opt_in,
    vipPlistPath: settings.vip_plist_path,
    accounts,
    rules,
  };
}

export function toggleAccountSelection(
  draft: MailStewardSettingsDraft,
  accountId: string,
  included: boolean,
): MailStewardSettingsDraft {
  const excludedSet = new Set(draft.excludedAccounts);
  if (included) {
    excludedSet.delete(accountId);
  } else {
    excludedSet.add(accountId);
  }
  const accounts = draft.accounts.map((acc) =>
    acc.accountId === accountId
      ? { ...acc, excluded: !included, enabled: included }
      : acc,
  );
  return {
    ...draft,
    excludedAccounts: [...excludedSet].sort(),
    accounts,
  };
}

function parseBoundedInt(raw: string, low: number, high: number, label: string): number | string {
  const trimmed = raw.trim();
  if (!/^-?\d+$/.test(trimmed)) return `${label} must be an integer between ${low} and ${high}.`;
  const val = Number(trimmed);
  if (!Number.isSafeInteger(val) || val < low || val > high) {
    return `${label} must be between ${low} and ${high}.`;
  }
  return val;
}

export function validateMailStewardDraft(draft: MailStewardSettingsDraft): string | null {
  const cadence = parseBoundedInt(
    draft.cadenceSeconds,
    MAIL_STEWARD_BOUNDS.minCadenceSeconds,
    MAIL_STEWARD_BOUNDS.maxCadenceSeconds,
    'Cadence (seconds)',
  );
  if (typeof cadence === 'string') return cadence;

  const maxMsgs = parseBoundedInt(
    draft.maxMessagesPerRun,
    MAIL_STEWARD_BOUNDS.minMessagesPerRun,
    MAIL_STEWARD_BOUNDS.maxMessagesPerRun,
    'Max messages per run',
  );
  if (typeof maxMsgs === 'string') return maxMsgs;

  const maxActs = parseBoundedInt(
    draft.maxActionsPerRun,
    MAIL_STEWARD_BOUNDS.minActionsPerRun,
    MAIL_STEWARD_BOUNDS.maxActionsPerRun,
    'Max actions per run',
  );
  if (typeof maxActs === 'string') return maxActs;

  const accountIds = new Set<string>();
  for (const acc of draft.accounts) {
    const id = acc.accountId.trim();
    if (!id) return 'Every account must have a non-empty account ID.';
    if (accountIds.has(id)) return `Duplicate account ID: ${id}.`;
    accountIds.add(id);
    if (parseCsvList(acc.allowedSourceMailboxes).length === 0) {
      return `Account "${id}" must specify at least one allowed source mailbox (e.g. INBOX).`;
    }
  }

  const ruleIds = new Set<string>();
  for (const rule of draft.rules) {
    const rid = rule.ruleId.trim();
    const aid = rule.accountId.trim();
    if (!rid) return 'Every rule must have a non-empty rule ID.';
    if (ruleIds.has(rid)) return `Duplicate rule ID: ${rid}.`;
    ruleIds.add(rid);
    if (!aid || !accountIds.has(aid)) {
      return `Rule "${rid}" must reference a discovered or configured account.`;
    }
    if (parseCsvList(rule.allowedSourceMailboxes).length === 0) {
      return `Rule "${rid}" must specify at least one allowed source mailbox (e.g. INBOX).`;
    }
  }

  return null;
}

export function draftToSettingsPatch(draft: MailStewardSettingsDraft): MailStewardSettingsPatch {
  const excludedSet = new Set(draft.excludedAccounts.map((id) => id.trim()).filter(Boolean));
  const accounts: Record<string, MailStewardAccountConfig> = {};
  for (const acc of draft.accounts) {
    const id = acc.accountId.trim();
    const sources = parseCsvList(acc.allowedSourceMailboxes);
    const excluded = acc.excluded || excludedSet.has(id);
    if (excluded) excludedSet.add(id);
    else excludedSet.delete(id);
    const uid = acc.accountUid.trim();
    const identity = acc.accountIdentity.trim();
    accounts[id] = {
      account_id: id,
      enabled: !excluded,
      allowed_source_mailboxes: sources.length > 0 ? sources : ['INBOX'],
      allowed_filing_destinations: parseCsvList(acc.allowedFilingDestinations),
      normal_trash_mailbox: acc.normalTrashMailbox.trim() || null,
      ...(uid ? { account_uid: uid } : {}),
      ...(identity && /^[0-9a-f]{64}$/i.test(identity) ? { account_identity: identity.toLowerCase() } : {}),
    };
  }

  const rules: MailStewardRule[] = draft.rules.map((r) => {
    const sources = parseCsvList(r.allowedSourceMailboxes);
    return {
      rule_id: r.ruleId.trim(),
      account_id: r.accountId.trim(),
      category: r.category.trim(),
      action: r.action,
      destination_mailbox: r.destinationMailbox.trim() || null,
      enabled: r.enabled,
      allowed_source_mailboxes: sources.length > 0 ? sources : ['INBOX'],
      sender_addresses: parseCsvList(r.senderAddresses),
      sender_domains: parseCsvList(r.senderDomains),
      list_ids: parseCsvList(r.listIds),
      required_headers: r.requiredHeaders,
      subject_prefixes: parseCsvList(r.subjectPrefixes),
    };
  });

  return {
    enabled: draft.enabled,
    execution_mode: draft.executionMode,
    account_selection_mode: draft.accountSelectionMode,
    excluded_accounts: [...excludedSet].sort(),
    cadence_seconds: Number(draft.cadenceSeconds.trim()),
    max_messages_per_run: Number(draft.maxMessagesPerRun.trim()),
    max_actions_per_run: Number(draft.maxActionsPerRun.trim()),
    filing_opt_in: draft.filingOptIn,
    marketing_trash_opt_in: draft.marketingTrashOptIn,
    vip_plist_path: draft.vipPlistPath.trim(),
    accounts,
    rules,
  };
}
