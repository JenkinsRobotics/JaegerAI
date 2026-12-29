// Pure helpers for the chats column: the filter menu's age buckets, the search filter and the
// labels the agent card shows. Nothing here touches React or the DOM, so they are tested directly.

export type AgeBucket = 'all' | 'today' | 'yesterday' | 'older';

/** The filter menu's choices, in the order the menu lists them. */
export const AGE_BUCKETS: ReadonlyArray<{ id: AgeBucket; label: string }> = [
  { id: 'all', label: 'All' },
  { id: 'today', label: 'Today' },
  { id: 'yesterday', label: 'Yesterday' },
  { id: 'older', label: 'Older' },
];

export const AGE_BUCKET_LABELS: Readonly<Record<AgeBucket, string>> = Object.fromEntries(
  AGE_BUCKETS.map((b) => [b.id, b.label]),
) as Record<AgeBucket, string>;

const DAY = 24 * 60 * 60 * 1000;

function startOfDay(t: number): number {
  const d = new Date(t);
  d.setHours(0, 0, 0, 0);
  return d.getTime();
}

/** The local calendar day a timestamp falls on, in days since the epoch (so DST days still count once). */
function dayIndex(t: number): number {
  return Math.round((startOfDay(t) - startOfDay(0)) / DAY);
}

/** Which of Today / Yesterday / Older a conversation's update time falls in, by local calendar day. */
export function ageBucket(updatedAt: number, now: number = Date.now()): Exclude<AgeBucket, 'all'> {
  const diff = dayIndex(now) - dayIndex(updatedAt);
  if (diff <= 0) return 'today'; // a clock-skewed future time is still today's
  if (diff === 1) return 'yesterday';
  return 'older';
}

export type RailFilter = { bucket: AgeBucket; query: string };

export const NO_FILTER: RailFilter = { bucket: 'all', query: '' };

/**
 * Keep the conversations that pass the age bucket and the title search. The search is a
 * case-insensitive substring of the title (an untitled conversation matches "untitled").
 */
export function filterSessions<T extends { title: string; updatedAt: number }>(sessions: T[], filter: RailFilter, now: number = Date.now()): T[] {
  const query = filter.query.trim().toLowerCase();
  return sessions.filter((s) => {
    if (filter.bucket !== 'all' && ageBucket(s.updatedAt, now) !== filter.bucket) return false;
    if (!query) return true;
    return (s.title || 'Untitled').toLowerCase().includes(query);
  });
}

/** True when a filter is doing something, so the column can say why the list is short. */
export function isFiltering(filter: RailFilter): boolean {
  return filter.bucket !== 'all' || filter.query.trim() !== '';
}

/** The chat count line under an agent's name: "9 chats", "1 chat", "No chats". */
export function chatCountLabel(count: number): string {
  if (count === 0) return 'No chats';
  return count === 1 ? '1 chat' : `${count} chats`;
}

/** The three-letter tag the New chat row shows for an agent ("Jaeger" → "JAE"). */
export function agentTag(name: string): string {
  const word = name.trim() || 'Jaeger';
  return word.slice(0, 3).toUpperCase();
}

/** "Connected" while the gateway socket is open; "Offline" in every other state. */
export function machineLabel(connection: string): 'Connected' | 'Offline' {
  return connection === 'open' ? 'Connected' : 'Offline';
}

export type SessionRunBucket = 'needs_input' | 'running' | 'idle';
export type SessionBucketFilter = 'all' | SessionRunBucket;

const NEEDS_INPUT_STATUSES = new Set([
  'needs_input',
  'waiting_input',
  'waiting_approval',
  'pending_approval',
  'action_required',
  'clarify',
  'blocked',
]);

const RUNNING_STATUSES = new Set([
  'running',
  'streaming',
  'thinking',
  'executing',
  'tool_use',
  'busy',
  'working',
  'canceling',
  'subagents_running',
]);

/**
 * Classifies a conversation into Antigravity-style priority buckets:
 * Needs Input (approval/clarification) > Running (active turn/subagents) > Idle.
 */
export function classifySessionRunBucket(
  session: { sessionId: string; status?: string },
  sets?: {
    needsInputIds?: ReadonlySet<string>;
    runningIds?: ReadonlySet<string>;
  },
): SessionRunBucket {
  const normalized = String(session.status || '').trim().toLowerCase();
  if (sets?.needsInputIds?.has(session.sessionId) || NEEDS_INPUT_STATUSES.has(normalized)) {
    return 'needs_input';
  }
  if (sets?.runningIds?.has(session.sessionId) || RUNNING_STATUSES.has(normalized)) {
    return 'running';
  }
  return 'idle';
}

export function partitionSessionsByRunState<T extends { sessionId: string; status?: string }>(
  sessions: T[],
  sets?: {
    needsInputIds?: ReadonlySet<string>;
    runningIds?: ReadonlySet<string>;
  },
): { needsInput: T[]; running: T[]; idle: T[] } {
  const needsInput: T[] = [];
  const running: T[] = [];
  const idle: T[] = [];
  for (const s of sessions) {
    const bucket = classifySessionRunBucket(s, sets);
    if (bucket === 'needs_input') needsInput.push(s);
    else if (bucket === 'running') running.push(s);
    else idle.push(s);
  }
  return { needsInput, running, idle };
}

/**
 * Partitions idle sessions into `recent` (shown inline) and `older` (tucked under an Older disclosure).
 * When `idleHideHours <= 0`, every session stays in `recent`.
 * Pinned sessions, dispatcher sessions, and the currently selected session always remain in `recent`.
 */
export function partitionIdleByAge<
  T extends { sessionId: string; updatedAt: number; pinned?: boolean; isDispatcher?: boolean },
>(
  idleSessions: T[],
  idleHideHours: number,
  selectedId: string | null,
  now: number = Date.now(),
): { recent: T[]; older: T[] } {
  if (!Number.isFinite(idleHideHours) || idleHideHours <= 0) {
    return { recent: [...idleSessions], older: [] };
  }
  const maxAgeMs = idleHideHours * 3600_000;
  const recent: T[] = [];
  const older: T[] = [];
  for (const s of idleSessions) {
    if (
      s.pinned === true ||
      s.isDispatcher === true ||
      (selectedId !== null && s.sessionId === selectedId) ||
      now - s.updatedAt <= maxAgeMs
    ) {
      recent.push(s);
    } else {
      older.push(s);
    }
  }
  return { recent, older };
}

/**
 * Groups direct sessions by normalized `agentId` (trimmed, lowercased).
 * Sessions with missing or blank `agentId` default to `primaryAgentId` (or `'jaeger'`).
 */
export function groupSessionsByAgent<T extends { sessionId: string; agentId?: string | null }>(
  directSessions: T[],
  primaryAgentId?: string,
): Map<string, T[]> {
  const fallback = (primaryAgentId || 'jaeger').trim().toLowerCase() || 'jaeger';
  const grouped = new Map<string, T[]>();
  for (const s of directSessions) {
    const raw = typeof s.agentId === 'string' ? s.agentId.trim().toLowerCase() : '';
    const key = raw || fallback;
    const list = grouped.get(key);
    if (list) list.push(s);
    else grouped.set(key, [s]);
  }
  return grouped;
}

/**
 * Separates an agent's canonical persistent home session (`isDispatcher`/`isDispatch`/`isHome`/
 * `sess_phone_home_<agent>`) from its child conversations so Nexus WebUI matches Hermes iOS
 * (where the agent card opens the persistent home chat and the expanded list shows child chats).
 */
/** Returns true when sessionId is the canonical F-018 bot thread for agentId (including recreated epoch suffix). */
export function isCanonicalBotSessionId(sessionId: string, agentId: string): boolean {
  const normalized = agentId.trim().toLowerCase();
  if (!normalized || !sessionId) return false;
  const exact = `sess_bot_${normalized}`;
  if (sessionId === exact) return true;
  if (!sessionId.startsWith(`${exact}_`)) return false;
  const suffix = sessionId.slice(exact.length + 1);
  return /^\d+$/.test(suffix);
}

/** Returns true when sessionId is the legacy phone home thread for agentId. */
export function isLegacyPhoneHomeSessionId(sessionId: string, agentId: string): boolean {
  const normalized = agentId.trim().toLowerCase();
  if (!normalized || !sessionId) return false;
  return sessionId === `sess_phone_home_${normalized}`;
}

/**
 * Separates an agent's canonical persistent home session from its child conversations.
 * For specialists (F-018): prefers canonical `sess_bot_<agent>` (including recreated epoch suffix)
 * while keeping legacy `sess_phone_home_<agent>` readable/linked via `legacyHome`.
 */
export function partitionPersistentHome<
  T extends {
    sessionId: string;
    isDispatcher?: boolean;
    isDispatch?: boolean;
    isHome?: boolean;
    canonicalSessionId?: string;
    legacySessionId?: string;
  },
>(
  sessions: T[],
  agentId: string,
  isPrimary: boolean,
  activity?: Parameters<typeof classifySessionRunBucket>[1],
): { persistent: T | undefined; legacyHome: T | undefined; children: T[] } {
  const normalized = agentId.trim().toLowerCase();
  const isPrimaryDispatch = (s: T): boolean =>
    Boolean(s.isDispatcher || s.isDispatch || s.sessionId === 'sess_jaeger_chat');
  const isCanonicalPeer = (s: T): boolean =>
    isCanonicalBotSessionId(s.sessionId, normalized);
  const isLegacyPeer = (s: T): boolean =>
    isLegacyPhoneHomeSessionId(s.sessionId, normalized);
  const isAnyHome = (s: T): boolean =>
    isPrimary
      ? Boolean(isPrimaryDispatch(s) || s.isHome || s.sessionId.startsWith('sess_phone_home_'))
      : Boolean(isCanonicalPeer(s) || isLegacyPeer(s) || s.isHome);

  let persistent: T | undefined;
  let legacyHome: T | undefined;
  const children: T[] = [];
  for (const s of sessions) {
    if (isAnyHome(s)) {
      if (isPrimary) {
        if (!persistent || (isPrimaryDispatch(s) && !isPrimaryDispatch(persistent))) {
          persistent = s;
        }
      } else {
        if (isLegacyPeer(s)) {
          if (!legacyHome) legacyHome = s;
          if (!persistent) persistent = s;
        } else if (isCanonicalPeer(s)) {
          if (persistent && isLegacyPeer(persistent)) legacyHome = persistent;
          persistent = s;
        } else if (!persistent || isLegacyPeer(persistent)) {
          if (persistent && isLegacyPeer(persistent)) legacyHome = persistent;
          persistent = s;
        }
      }
    } else {
      children.push(s);
    }
  }
  if (legacyHome && persistent && legacyHome.sessionId === persistent.sessionId) {
    legacyHome = undefined;
  }
  // Idle homes already have a shortcut. Active homes also need a status row.
  if (persistent && activity && classifySessionRunBucket(persistent, activity) !== 'idle') {
    children.unshift(persistent);
  }
  return { persistent, legacyHome, children };
}

export type AntigravitySessionGroups<T> = {
  running: T[];
  needsApproval: T[];
  recent: T[];
  idle: T[];
};

/**
 * Groups an agent's past/child sessions into Antigravity-style buckets:
 * Running, Needs approval, Recent, and Idle.
 */
export function groupPastSessionsAntigravity<
  T extends { sessionId: string; updatedAt: number; status?: string; pinned?: boolean; isDispatcher?: boolean },
>(
  sessions: readonly T[],
  opts: {
    runningIds?: ReadonlySet<string>;
    needsApprovalIds?: ReadonlySet<string>;
    idleHideHours: number;
    selectedId: string | null;
    now?: number;
    filtering?: boolean;
  },
): AntigravitySessionGroups<T> {
  const { needsInput, running, idle: nonActive } = partitionSessionsByRunState([...sessions], {
    needsInputIds: opts.needsApprovalIds,
    runningIds: opts.runningIds,
  });
  if (opts.filtering) {
    return {
      running,
      needsApproval: needsInput,
      recent: nonActive,
      idle: [],
    };
  }
  const { recent, older } = partitionIdleByAge(
    nonActive,
    opts.idleHideHours,
    opts.selectedId,
    opts.now ?? Date.now(),
  );
  return {
    running,
    needsApproval: needsInput,
    recent,
    idle: older,
  };
}

const WORKTREE_CHIP_MAX = 22;

/**
 * Formats an optional worktree name or filesystem path into a compact badge label.
 * Strips directory prefixes, trims whitespace, returns `null` if empty, and truncates to <= 22 chars with `…`.
 */
export function formatWorktreeChip(worktree?: string | null): string | null {
  if (typeof worktree !== 'string') return null;
  const trimmed = worktree.trim();
  if (!trimmed) return null;
  const segments = trimmed.split(/[/\\]+/).map((s) => s.trim()).filter(Boolean);
  if (segments.length === 0) return null;
  const label = segments[segments.length - 1];
  if (label.length <= WORKTREE_CHIP_MAX) return label;
  return `${label.slice(0, WORKTREE_CHIP_MAX - 1)}…`;
}

// Activity belongs to the originating session, not whichever chat is open now.
export function railActivity(
  runs: readonly { session_id: string; status: string }[],
  agents: readonly { originSession?: string; directSession?: string; status: string }[],
  current: string | null, pending: boolean, turn: string | null, request: boolean,
) {
  const runningSessionIds = new Set<string>();
  const needsInputSessionIds = new Set<string>();
  function add(sessionId: string | undefined, status: string) {
    if (!sessionId) return;
    const kind = classifySessionRunBucket({ sessionId, status });
    if (kind === 'needs_input') needsInputSessionIds.add(sessionId);
    if (kind === 'running') runningSessionIds.add(sessionId);
  }
  for (const run of runs) add(run.session_id, run.status);
  for (const agent of agents) add(agent.originSession || agent.directSession, agent.status);
  if (current) {
    add(current, turn || 'idle');
    if (request) needsInputSessionIds.add(current);
    if (pending) runningSessionIds.add(current);
  }
  for (const id of needsInputSessionIds) runningSessionIds.delete(id);
  return { runningSessionIds, needsInputSessionIds };
}

export function isHistoricalGroup(group: { title: string; memberCount?: number }, pinned: boolean) {
  return !pinned && group.title === 'Everybody' &&
    (group.memberCount == null || group.memberCount === 6);
}
