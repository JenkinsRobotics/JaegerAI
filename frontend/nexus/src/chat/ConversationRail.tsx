import { SessionChooser } from './SessionChooser.tsx';
import { sessionPulse } from './sessionPulse.ts';
import './sessionPulse.css';
// The chats column: a compact "Chats" header with filter and search buttons, a New chat row,
// a top "Pinned" section (explicitly pinned agents and group chats),
// a top-level "Group chats" section, and an "Agents" section holding the host machine and
// unpinned agents with live presence and expandable session lists.
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { createPortal } from 'react-dom';
import { Bot, Check, CheckCheck, ChevronDown, ChevronRight, Ellipsis, EyeOff, FolderPlus, GitBranch, History, ListFilter, Monitor, MoreVertical, Pencil, Pin, Plus, Search, SquareArrowOutUpRight, Trash2, Upload, Users, X, Archive } from 'lucide-react';
import { RailFrame, NewChat, SessionButton } from './ChatSurface.tsx';
import { relativeTime } from './format.ts';
import {
  AGE_BUCKETS,
  chatCountLabel,
  isHistoricalGroup,
  filterSessions,
  groupPastSessionsAntigravity,
  groupSessionsByAgent,
  isCanonicalBotSessionId,
  isFiltering,
  NO_FILTER,
  partitionIdleByAge,
  partitionPersistentHome,
  partitionSessionsByRunState,
  type AgeBucket,
  type SessionBucketFilter,
} from './rail-helpers.ts';
import { AgentSessionGroups } from './AgentSessionGroups.tsx';
import { AgentBlobAvatar, GroupClusterAvatar } from './AgentBlobAvatar.tsx';
import { GroupCreator } from './RoomModels.tsx';
import type { ChatSearchHit, NavigationAgent, SessionSummary } from '../gateway/index.ts';
import { excerptParts, groupHits, type ChatSearchGroup } from './search-helpers.ts';
import type { ConnectionState } from './state.ts';
import './rail.css';
import './group-entry.css';

type RailSession = SessionSummary & {
  worktree?: string | null;
  agentId?: string | null;
  isDispatcher?: boolean;
};

type GroupSessionRow = {
  sessionId: string;
  title: string;
  updatedAt: number;
  memberCount?: number;
};

const GROUP_PINS_STORAGE_KEY = 'jaeger.group.pins.v1';

function agentTitle(agent: NavigationAgent): string {
  return (agent.callsign && agent.callsign.trim()) || agent.name;
}

function agentPickerLabel(agent: NavigationAgent): string {
  const primary = agentTitle(agent);
  const role = agent.role?.trim();
  return role && role.toLowerCase() !== primary.toLowerCase() ? `${primary} · ${role}` : primary;
}

export type ConversationRailProps = {
  sessions: SessionSummary[];
  selectedId: string | null;
  loaded: boolean;
  onNew: () => void;
  api?: import('../gateway/index.ts').Gateway['navigation'];
  onDirect?: (id:string,title:string)=>Promise<void>;
  loadRoomModels?: import('../gateway/index.ts').Gateway['listModels'];
  onStart?: (agents: string[], title?: string, locks?: Record<string,string>, mode?: string) => Promise<void>;
  onOpenPersistent?: (agentId: string) => Promise<void>;
  onDetails?: () => void;
  onSelect: (sessionId: string) => void;
  onRename: (sessionId: string, title: string) => void;
  onDelete: (sessionId: string) => void;
  onPin?: (sessionId: string, pinned: boolean) => void;
  onBranch?: (sessionId: string) => void;
  /** Archive the primary persistent chat. Resolves with the replacement session, or null when nothing was created. */
  onArchiveHome?: (sessionId: string) => Promise<SessionSummary | null>;
  /** Lazy-load auto-archived/archived conversations (`GET /v1/sessions?archived=only`). */
  onLoadArchived?: () => Promise<SessionSummary[]>;
  /** Full-text message search across chats (GET /v1/chat/search); null means unavailable. */
  onSearchMessages?: (query: string) => Promise<ChatSearchHit[] | null>;
  /** Session IDs waiting on owner approval or clarification (Antigravity Needs Input bucket). */
  needsInputSessionIds?: ReadonlySet<string>;
  /** Session IDs with a genuinely active run/turn (never faked for idle selections). */
  runningSessionIds?: ReadonlySet<string>;
  /** Agent IDs currently running (derived from active subagents + running sessions). */
  activeAgentIds?: ReadonlySet<string>;
  /** Host machine display name from gateway health; falls back to "Local machine". */
  machineName?: string;
  /** Hours before idle sessions tuck under Older (N). 0 = never hide. Defaults to 24. */
  idleHideHours?: number;
  /** The gateway socket's state: "Connected" while it is open, "Offline" otherwise. Defaults to "open" when not supplied. */
  connection?: ConnectionState;
  /** The primary agent the column lists; defaults to "Jaeger". */
  agentName?: string;
};

export function ConversationRail({
  api,
  onStart, onDirect, loadRoomModels,
  onOpenPersistent,
  onDetails,
  sessions,
  needsInputSessionIds,
  runningSessionIds,
  activeAgentIds,
  machineName,
  idleHideHours = 24,
  selectedId,
  loaded,
  onNew,
  onSelect,
  onRename,
  onDelete,
  onPin,
  onBranch,
  onArchiveHome,
  onLoadArchived,
  onSearchMessages,
  connection = 'open',
  agentName: configuredName = 'Ares',
}: ConversationRailProps) {
  const hostLabel = (machineName && machineName.trim()) || 'Local machine';
  const primaryAgentId = 'jaeger';
  const agentName = configuredName === 'Jaeger' ? 'Ares' : configuredName;

  // The latest callback, so an inline prop does not restart the debounced search on every render.
  const searchMessages = useRef(onSearchMessages);
  searchMessages.current = onSearchMessages;
  const [hits, setHits] = useState<{ query: string; groups: ChatSearchGroup[] | null } | null>(null);
  const [panel, pick] = useState<'choose' | 'group' | 'create' | 'device' | 'agent' | null>(null);
  const [deviceOpen, expand] = useState(true);
  const [groupsOpen, setGroupsOpen] = useState(() =>
    sessions.some((s) => s.isGroup || s.sessionId.startsWith('group')),
  );
  const [groupsToggled, setGroupsToggled] = useState(false);
  const [agents, setAgents] = useState<NavigationAgent[]>([]);
  const [identityEpoch, setIdentityEpoch] = useState(0);
  const [archivePrompt, setArchivePrompt] = useState<{ sessionId: string; trigger: HTMLButtonElement | null } | null>(null);
  const [archiveError, setArchiveError] = useState('');
  const [archiving, setArchiving] = useState(false);
  const archiveCancelRef = useRef<HTMLButtonElement>(null);
  const archiveConfirmRef = useRef<HTMLButtonElement>(null);
  const [notice, report] = useState('');
  const [busy, working] = useState(false);

  useEffect(() => {
    let live = true;
    api?.agents().then((rows) => { if (live && Array.isArray(rows)) setAgents(rows); }).catch(() => {});
    return () => { live = false; };
  }, [api, identityEpoch]);

  useEffect(() => {
    const refresh = () => setIdentityEpoch((epoch: number) => epoch + 1);
    window.addEventListener('nexus-identities-refresh', refresh);
    return () => window.removeEventListener('nexus-identities-refresh', refresh);
  }, []);

  useEffect(() => {
    if (!archivePrompt) return;
    archiveCancelRef.current?.focus();
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') {
        if (archiving) return;
        event.preventDefault();
        event.stopPropagation();
        const trigger = archivePrompt.trigger;
        setArchivePrompt(null);
        setArchiveError('');
        trigger?.focus();
        return;
      }
      if (event.key !== 'Tab') return;
      const first = archiveCancelRef.current;
      const last = archiveConfirmRef.current;
      if (!first || !last) return;
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', onKey, true);
    return () => document.removeEventListener('keydown', onKey, true);
  }, [archivePrompt, archiving]);

  useEffect(() => {
    let live = true;
    report('');
    if (panel === 'choose' || panel === 'group') {
      api?.agents()
        .then((rows) => {
          if (live) {
            setAgents(rows);
            if (panel === 'group' && !rows.some(a=>a.kind!=='runner'&&a.id!==primaryAgentId)) report('Group chat needs at least two agents.');
          }
        })
        .catch(() => { if (live) report('Agent directory not connected.'); });
    }
    return () => { live = false; };
  }, [api, panel]);

  async function submit(ids: string[], title?: string, locks?: Record<string,string>, mode?: string) {
    if (busy) return;
    working(true);
    try {
      if (panel === 'create' && api && title) {
        const agent = await api.createAgent(title);
        setAgents((old) => [...old, agent]);
        report('Created ' + agent.name);
      } else if (onStart) {
        await onStart(ids, title, locks, mode);
        pick(null);
      }
    } catch {
      report('Jaeger did not confirm this action.');
    } finally {
      working(false);
    }
  }

  const [renaming, setRenaming] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [confirming, setConfirming] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [filter, setFilter] = useState(NO_FILTER);
  const [filterOpen, setFilterOpen] = useState(false);

  // Close the filter menu on Escape (capture phase, so the chat root does not also treat it as "stop the reply") or on a press outside.
  const filterRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!filterOpen) return;
    const onKey = (e: globalThis.KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); setFilterOpen(false); } };
    const onDown = (e: PointerEvent) => { if (!filterRef.current?.contains(e.target as Node)) setFilterOpen(false); };
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('pointerdown', onDown);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      document.removeEventListener('pointerdown', onDown);
    };
  }, [filterOpen]);

  const [searchOpen, setSearchOpen] = useState(false);
  const [agentsOpen, setAgentsOpen] = useState(true);
  const [agentOpen, setAgentOpen] = useState(true);
  const [peerOpenMap, setPeerOpenMap] = useState<Record<string, boolean>>({});
  const [peerOlderOpen, setPeerOlderOpen] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (!selectedId) return;
    const sel = sessions.find((s) => s.sessionId === selectedId);
    if (!sel) return;
    const aid = (sel.agentId || '').trim();
    if (!aid || aid === 'jaeger' || aid === 'default') {
      setAgentOpen(true);
    } else {
      setPeerOpenMap((prev) => (prev[aid] ? prev : { ...prev, [aid]: true }));
    }
  }, [selectedId, sessions]);
  const [olderOpen, setOlderOpen] = useState(false);
  const [showAllSessions, setShowAllSessions] = useState(false);
  const [statusFilter, setStatusFilter] = useState<SessionBucketFilter>('all');
  const [archivedOpen, setArchivedOpen] = useState(false);
  const [archivedSessions, setArchivedSessions] = useState<RailSession[] | null>(null);

  useEffect(() => {
    if (!archivedOpen || !onLoadArchived) return;
    let live = true;
    void onLoadArchived()
      .then((rows) => { if (live) setArchivedSessions(rows as RailSession[]); })
      .catch(() => { if (live) setArchivedSessions([]); });
    return () => { live = false; };
  }, [archivedOpen, onLoadArchived, sessions]);

  // Persisted group chat pins
  const [pinnedGroups, setPinnedGroups] = useState<Record<string, boolean>>(() => {
    try {
      const raw = typeof window !== 'undefined' ? window.localStorage.getItem(GROUP_PINS_STORAGE_KEY) : null;
      if (!raw) return {};
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === 'object' ? parsed : {};
    } catch {
      return {};
    }
  });

  const toggleGroupPin = (sessionId: string) => {
    setPinnedGroups((prev) => {
      const next = { ...prev, [sessionId]: !prev[sessionId] };
      if (!next[sessionId]) delete next[sessionId];
      try { window.localStorage.setItem(GROUP_PINS_STORAGE_KEY, JSON.stringify(next)); } catch {}
      return next;
    });
  };

  // Agent Context Menu state & persisted preferences (pin, order, hidden)
  const [agentMenuPos, setAgentMenuPos] = useState<{
    agentId: string;
    agentName: string;
    top: number;
    left: number;
    index: number;
    total: number;
    trigger?: HTMLButtonElement | null;
  } | null>(null);

  const [agentPrefs, setAgentPrefs] = useState<Record<string, { pinned?: boolean; hidden?: boolean; order?: number }>>(() => {
    try {
      const raw = typeof window !== 'undefined' ? window.localStorage.getItem('jaeger.agent.menu.v1') : null;
      return raw ? JSON.parse(raw) : {};
    } catch {
      return {};
    }
  });
  const agentMenuRef = useRef<HTMLDivElement>(null);

  const updateAgentPref = (id: string, patch: Partial<{ pinned: boolean; hidden: boolean; order: number }>) => {
    setAgentPrefs((prev) => {
      const next = { ...prev, [id]: { ...prev[id], ...patch } };
      try { window.localStorage.setItem('jaeger.agent.menu.v1', JSON.stringify(next)); } catch {}
      return next;
    });
  };

  useEffect(() => {
    if (!agentMenuPos) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        const trig = agentMenuPos.trigger;
        setAgentMenuPos(null);
        trig?.focus();
      } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        const items = Array.from(agentMenuRef.current?.querySelectorAll<HTMLButtonElement>('button.nx-agent-ctx-item:not(:disabled)') ?? []);
        if (!items.length) return;
        e.preventDefault();
        const cur = items.indexOf(document.activeElement as HTMLButtonElement);
        const nextIdx = e.key === 'ArrowDown' ? (cur + 1) % items.length : (cur - 1 + items.length) % items.length;
        items[nextIdx]?.focus();
      }
    };
    const onDown = (e: PointerEvent) => { if (!agentMenuRef.current?.contains(e.target as Node)) { setAgentMenuPos(null); } };
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('pointerdown', onDown);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      document.removeEventListener('pointerdown', onDown);
    };
  }, [agentMenuPos]);

  const openAgentCtxMenu = (
    e: React.MouseEvent<HTMLButtonElement>,
    agentId: string,
    name: string,
    index: number,
    total: number,
  ) => {
    e.stopPropagation();
    if (agentMenuPos?.agentId === agentId) {
      setAgentMenuPos(null);
      return;
    }
    const r = e.currentTarget.getBoundingClientRect();
    const estH = 510;
    const top = Math.max(10, Math.min(window.innerHeight - estH - 10, r.bottom + 6));
    const left = Math.max(10, Math.min(window.innerWidth - 260, r.left - 180));
    setAgentMenuPos({ agentId, agentName: name, top, left, index, total, trigger: e.currentTarget });
  };

  const input = useRef<HTMLInputElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const machine = connection === 'open' ? 'Connected' : 'Offline';

  const typedSessions = sessions as RailSession[];
  const directSessions = useMemo(
    () => typedSessions.filter((s) => !s.isGroup && !s.sessionId.startsWith('group')),
    [typedSessions],
  );
  const visible = useMemo(() => {
    if (!loaded) return [];
    const list = filterSessions(directSessions, filter);
    // Keep pinned sessions cleanly grouped at the top (preserving relative order within pinned/unpinned).
    return [...list].sort((a, b) => Number(Boolean(b.pinned)) - Number(Boolean(a.pinned)));
  }, [loaded, directSessions, filter]);

  useEffect(() => {
    if (renaming) input.current?.focus();
  }, [renaming]);

  useEffect(() => {
    if (!confirming) return;
    const onEsc = (e: globalThis.KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); setConfirming(null); } };
    const t = setTimeout(() => setConfirming(null), 6000); // the question goes away on its own
    document.addEventListener('keydown', onEsc, true);
    return () => { clearTimeout(t); document.removeEventListener('keydown', onEsc, true); };
  }, [confirming]);

  useEffect(() => {
    if (searchOpen) search.current?.focus();
  }, [searchOpen]);

  const messageQuery = searchOpen && onSearchMessages ? filter.query.trim() : '';
  useEffect(() => {
    if (messageQuery.length < 2) { setHits(null); return; }
    let live = true;
    const timer = setTimeout(() => {
      const run = searchMessages.current;
      if (!run) return;
      void run(messageQuery).then((rows) => { if (live) setHits({ query: messageQuery, groups: rows ? groupHits(rows) : null }); });
    }, 250);
    return () => { live = false; clearTimeout(timer); };
  }, [messageQuery]);

  const startRename = (s: RailSession) => {
    setConfirming(null);
    setDraft(s.title);
    setRenaming(s.sessionId);
  };
  const commitRename = () => {
    if (renaming && draft.trim()) onRename(renaming, draft);
    setRenaming(null);
    setDraft('');
  };
  const onRenameKey = (e: KeyboardEvent<HTMLInputElement>) => {
    e.stopPropagation(); // Escape closes the rename instead of stopping a reply
    if (e.key === 'Enter') commitRename();
    if (e.key === 'Escape') { setRenaming(null); setDraft(''); }
  };
  const onSearchKey = (e: KeyboardEvent<HTMLInputElement>) => {
    e.stopPropagation(); // typing a title must not fire the chat shortcuts; Escape closes the search
    if (e.key === 'Escape') closeSearch();
  };

  const newChat = async () => {
    setCreating(true);
    await onNew();
    setCreating(false);
  };

  const closeArchivePrompt = () => {
    if (archiving) return;
    const trigger = archivePrompt?.trigger ?? null;
    setArchivePrompt(null);
    setArchiveError('');
    trigger?.focus();
  };

  const confirmArchive = async () => {
    if (!archivePrompt || !onArchiveHome || archiving) return;
    setArchiving(true);
    setArchiveError('');
    try {
      const next = await onArchiveHome(archivePrompt.sessionId);
      if (next?.sessionId) {
        const trigger = archivePrompt.trigger;
        setArchivePrompt(null);
        trigger?.focus();
      } else {
        setArchiveError('Jaeger did not archive this chat. History is unchanged and no new chat was created.');
      }
    } catch {
      setArchiveError('Jaeger did not archive this chat. History is unchanged and no new chat was created.');
    } finally {
      setArchiving(false);
    }
  };

  const closeSearch = () => {
    setSearchOpen(false);
    setFilter((f) => ({ ...f, query: '' }));
  };
  const toggleSearch = () => {
    if (searchOpen) closeSearch();
    else { setFilterOpen(false); setSearchOpen(true); }
  };

  useEffect(() => {
    const onCoverAction = (e: Event) => {
      const action = (e as CustomEvent<{ action?: string }>).detail?.action;
      if (action === 'search') {
        setSearchOpen((prev) => {
          if (prev) setFilter((f) => ({ ...f, query: '' }));
          else setFilterOpen(false);
          return !prev;
        });
      } else if (action === 'filter') {
        setFilterOpen((o) => !o);
      } else if (action === 'new-chat') {
        void onNew();
      }
    };
    window.addEventListener('jaeger:cover-rail-action', onCoverAction);
    return () => window.removeEventListener('jaeger:cover-rail-action', onCoverAction);
  }, [onNew]);
  const pickBucket = (id: AgeBucket) => {
    setFilter((f) => ({ ...f, bucket: id }));
    setFilterOpen(false);
  };

  const [remoteGroups, setRemoteGroups] = useState<Array<{ sessionId: string; title: string; updatedAt: number; memberCount: number }>>([]);
  useEffect(() => {
    let active = true;
    api?.listGroups?.()
      .then((rows) => {
        if (active && Array.isArray(rows)) setRemoteGroups(rows);
      })
      .catch(() => {});
    return () => { active = false; };
  }, [api, sessions.length, connection]);

  const filtering = isFiltering(filter) || statusFilter !== 'all';
  const teamAgents = useMemo(() => agents.filter((a) => a.kind !== 'runner'), [agents]);
  const rawOtherAgents = teamAgents.filter(
    (a) =>
      a.id.toLowerCase() !== primaryAgentId &&
      a.name.toLowerCase() !== agentName.toLowerCase() &&
      a.callsign?.toLowerCase() !== agentName.toLowerCase(),
  );
  const hiddenPeerAgents = rawOtherAgents.filter((a) => Boolean(agentPrefs[a.id]?.hidden));
  const visibleOtherAgents = useMemo(() => {
    const shown = rawOtherAgents.filter((a) => !agentPrefs[a.id]?.hidden);
    return [...shown].sort((a, b) => {
      const pa = Number(Boolean(agentPrefs[a.id]?.pinned));
      const pb = Number(Boolean(agentPrefs[b.id]?.pinned));
      if (pa !== pb) return pb - pa;
      const oa = agentPrefs[a.id]?.order ?? Number.MAX_SAFE_INTEGER;
      const ob = agentPrefs[b.id]?.order ?? Number.MAX_SAFE_INTEGER;
      if (oa !== ob) return oa - ob;
      return agentTitle(a).localeCompare(agentTitle(b));
    });
  }, [rawOtherAgents, agentPrefs]);

  const pinnedPeerAgents = useMemo(
    () => visibleOtherAgents.filter((a) => Boolean(agentPrefs[a.id]?.pinned)),
    [visibleOtherAgents, agentPrefs],
  );
  const unpinnedPeerAgents = useMemo(
    () => visibleOtherAgents.filter((a) => !agentPrefs[a.id]?.pinned),
    [visibleOtherAgents, agentPrefs],
  );

  // Group direct sessions by normalized agentId
  const allDirectByAgent = useMemo(
    () => groupSessionsByAgent(directSessions, primaryAgentId),
    [directSessions, primaryAgentId],
  );
  const visibleByAgent = useMemo(
    () => groupSessionsByAgent(visible, primaryAgentId),
    [visible, primaryAgentId],
  );
  const visiblePeerIdSet = useMemo(
    () => new Set(visibleOtherAgents.map((a) => a.id.trim().toLowerCase())),
    [visibleOtherAgents],
  );

  // Primary Dispatcher sessions: everything assigned to primaryAgentId plus any session not claimed by a visible peer agent
  const primaryDirectAll = useMemo(() => {
    const list: RailSession[] = [];
    for (const [key, rows] of allDirectByAgent.entries()) {
      if (key === primaryAgentId || !visiblePeerIdSet.has(key)) {
        list.push(...rows);
      }
    }
    return list;
  }, [allDirectByAgent, visiblePeerIdSet, primaryAgentId]);

  const primaryPersistent = useMemo(
    () => partitionPersistentHome(primaryDirectAll, primaryAgentId, true).persistent,
    [primaryDirectAll, primaryAgentId],
  );

  const primaryVisible = useMemo(() => {
    const list: RailSession[] = [];
    for (const [key, rows] of visibleByAgent.entries()) {
      if (key === primaryAgentId || !visiblePeerIdSet.has(key)) {
        list.push(...rows);
      }
    }
    return list;
  }, [visibleByAgent, visiblePeerIdSet, primaryAgentId]);

  const primaryIsActive = useMemo(() => {
    if (activeAgentIds?.has(primaryAgentId) || activeAgentIds?.has(agentName.toLowerCase())) return true;
    return primaryDirectAll.some(
      (s) => runningSessionIds?.has(s.sessionId) || needsInputSessionIds?.has(s.sessionId),
    );
  }, [activeAgentIds, agentName, primaryAgentId, primaryDirectAll, runningSessionIds, needsInputSessionIds]);

  const reorderPeerAgent = (agentId: string, delta: -1 | 1) => {
    const ids = visibleOtherAgents.map((a) => a.id);
    const idx = ids.indexOf(agentId);
    const target = idx + delta;
    if (idx < 0 || target < 0 || target >= ids.length) return;
    const nextIds = [...ids];
    [nextIds[idx], nextIds[target]] = [nextIds[target], nextIds[idx]];
    setAgentPrefs((prev) => {
      const next = { ...prev };
      nextIds.forEach((id, i) => { next[id] = { ...next[id], order: i }; });
      try { window.localStorage.setItem('jaeger.agent.menu.v1', JSON.stringify(next)); } catch {}
      return next;
    });
  };

  const groupCandidateAgents = useMemo(() => {
    const hasPrimary = teamAgents.some((a) => a.id.toLowerCase() === primaryAgentId || a.name.toLowerCase() === agentName.toLowerCase() || a.callsign?.toLowerCase() === agentName.toLowerCase());
    return hasPrimary ? teamAgents : [{ id: primaryAgentId, name: agentName }, ...teamAgents];
  }, [teamAgents, agentName, primaryAgentId]);

  const sessionGroups = useMemo(
    () => (loaded ? filterSessions(typedSessions.filter((s) => s.isGroup || s.sessionId.startsWith('group')), filter) : []),
    [loaded, typedSessions, filter],
  );
  const groupSessions = useMemo<GroupSessionRow[]>(() => {
    const byId = new Map<string, GroupSessionRow>();
    for (const s of sessionGroups) byId.set(s.sessionId, s);
    for (const rg of remoteGroups) {
      byId.set(rg.sessionId, { ...rg, ...byId.get(rg.sessionId), memberCount: rg.memberCount });
    }
    return [...byId.values()].sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));
  }, [sessionGroups, remoteGroups]);

  // Preserve former team history without presenting it as a live group.
  const activity = { runningIds: runningSessionIds, needsInputIds: needsInputSessionIds };
  const olderGroups = groupSessions.filter((g) => isHistoricalGroup(g, Boolean(pinnedGroups[g.sessionId])));
  const pinnedGroupSessions = useMemo(
    () => groupSessions.filter((g) => Boolean(pinnedGroups[g.sessionId])),
    [groupSessions, pinnedGroups],
  );
  const unpinnedGroupSessions = groupSessions.filter((g) => !pinnedGroups[g.sessionId] && !olderGroups.includes(g));
  const effectiveGroupsOpen = groupsToggled ? groupsOpen : unpinnedGroupSessions.length > 0;

  const orbGradients = [
    'linear-gradient(135deg, #8585ff, #2323f0)',
    'linear-gradient(135deg, #facc15, #eab308)',
    'linear-gradient(135deg, #a855f7, #4f46e5)',
    'linear-gradient(135deg, #22c55e, #059669)',
    'linear-gradient(135deg, #38bdf8, #2563eb)',
    'linear-gradient(135deg, #f97316, #dc2626)',
  ];

  const renderSessionRow = (s: RailSession, stateKind: 'needs_input' | 'running' | 'idle') => {
    const active = s.sessionId === selectedId;
    if (renaming === s.sessionId) {
      return (
        <div key={s.sessionId} className="nx-chat-rail-item nx-chat-rail-item-active nx-chat-rail-item-editing">
          <input ref={input} className="nx-chat-rename" value={draft} onChange={(e) => setDraft(e.target.value)} onBlur={commitRename} onKeyDown={onRenameKey} aria-label="Conversation title" />
          <button type="button" className="nx-chat-icon-button" title="Save" aria-label="Save title" onMouseDown={(e) => e.preventDefault()} onClick={commitRename}><Check size={14} /></button>
          <button type="button" className="nx-chat-icon-button" title="Cancel" aria-label="Cancel rename" onMouseDown={(e) => e.preventDefault()} onClick={() => { setRenaming(null); setDraft(''); }}><X size={14} /></button>
        </div>
      );
    }
    return (
      <div key={s.sessionId} className={`nx-chat-rail-item nx-rail-row${active ? ' nx-chat-rail-item-active' : ''}`} data-run-state={stateKind} data-confirming={confirming === s.sessionId || undefined} role="option" aria-selected={active}>
        <SessionButton
          session={s}
          needsInput={stateKind === 'needs_input'}
          running={stateKind === 'running'}
          onSelect={() => { setConfirming(null); onSelect(s.sessionId); }}
        />
        {confirming === s.sessionId ? (
          <span className="nx-chat-rail-confirm" role="group" aria-label="Delete this conversation?">
            <button type="button" className="nx-chat-icon-button nx-chat-icon-danger" title="Yes, delete" aria-label="Yes, delete" onClick={() => { setConfirming(null); onDelete(s.sessionId); }}><Check size={14} /></button>
            <button type="button" className="nx-chat-icon-button" title="Keep it" aria-label="Keep it" onClick={() => setConfirming(null)}><X size={14} /></button>
            <span className="nx-chat-rail-confirm-text">Delete?</span>
          </span>
        ) : (
          <span className="nx-chat-rail-actions">
            {onPin ? (
              <button type="button" className="nx-chat-icon-button" data-pinned={s.pinned || undefined} title={s.pinned ? 'Unpin chat' : 'Pin chat'} aria-label={s.pinned ? 'Unpin conversation' : 'Pin conversation'} aria-pressed={Boolean(s.pinned)} onClick={(e) => { e.stopPropagation(); onPin(s.sessionId, !s.pinned); }}>
                <Pin size={13} />
              </button>
            ) : null}
            {onBranch ? (
              <button type="button" className="nx-chat-icon-button" title="Branch chat" aria-label="Branch conversation" onClick={(e) => { e.stopPropagation(); onBranch(s.sessionId); }}>
                <GitBranch size={13} />
              </button>
            ) : null}
            <button type="button" className="nx-chat-icon-button" title="Rename" aria-label="Rename conversation" onClick={(e) => { e.stopPropagation(); startRename(s); }}><Pencil size={13} /></button>
            <button type="button" className="nx-chat-icon-button nx-chat-icon-danger" title="Delete" aria-label="Delete conversation" onClick={(e) => { e.stopPropagation(); setConfirming(s.sessionId); }}><Trash2 size={13} /></button>
          </span>
        )}
      </div>
    );
  };

  const renderGroupRow = (g: GroupSessionRow) => {
    const isPinned = Boolean(pinnedGroups[g.sessionId]);
    return (
      <div key={g.sessionId} className={`nx-rail-group-row${g.sessionId === selectedId ? ' active' : ''}`}>
        <button type="button" className="nx-rail-group-select" onClick={() => onSelect(g.sessionId)}>
          <GroupClusterAvatar memberCount={g.memberCount || 2} size={32} />
          <span className="nx-rail-group-meta">
            <span className="nx-rail-group-name">
              {isPinned ? <Pin size={11} className="nx-chat-rail-pin-badge" aria-label="Pinned group" /> : null}
              {g.title}
            </span>
            <span className="nx-rail-group-sub">
              <span>{g.memberCount ? `${g.memberCount} ${g.memberCount === 1 ? 'agent' : 'agents'}` : 'Group chat'}</span>
            </span>
          </span>
          <span className="nx-chat-rail-time">{relativeTime(g.updatedAt)}</span>
        </button>
        <button
          type="button"
          className="nx-rail-icon-button nx-rail-group-pin"
          data-pinned={isPinned || undefined}
          title={isPinned ? 'Unpin group chat' : 'Pin group chat'}
          aria-label={isPinned ? `Unpin ${g.title}` : `Pin ${g.title}`}
          aria-pressed={isPinned}
          onClick={(e) => { e.stopPropagation(); toggleGroupPin(g.sessionId); }}
        >
          <Pin size={12} />
        </button>
      </div>
    );
  };

  const renderPeerAgentCard = (agent: NavigationAgent, idx: number, total: number) => {
    const displayName = agentTitle(agent);
    const fullLabel = agentPickerLabel(agent);
    const normalizedId = agent.id.trim().toLowerCase();
    const isExpanded = Boolean(peerOpenMap[agent.id]);
    const agentAllSessions = allDirectByAgent.get(normalizedId) ?? [];
    const agentVisibleSessions = visibleByAgent.get(normalizedId) ?? [];
    const { persistent: peerPersistent, legacyHome: peerLegacyHome, children: peerChildAll } = partitionPersistentHome(
      agentAllSessions, normalizedId, false, activity,
    );
    const peerChildVisible = isFiltering(filter)
      ? agentVisibleSessions
      : partitionPersistentHome(agentVisibleSessions, normalizedId, false, activity).children;
    const isAgentActive = Boolean(
      activeAgentIds?.has(agent.id) ||
      activeAgentIds?.has(normalizedId) ||
      agentAllSessions.some((s) => runningSessionIds?.has(s.sessionId) || needsInputSessionIds?.has(s.sessionId)),
    );
    const peerPulse = sessionPulse(agentAllSessions, activity, connection === 'open', isAgentActive);
    const subParts = [peerPulse.label, agent.role?.trim().toLowerCase() === displayName.toLowerCase() ? null : agent.role?.trim(), chatCountLabel(peerChildAll.length)].filter(Boolean);
    const peerGroups = groupPastSessionsAntigravity(peerChildVisible, {
      runningIds: runningSessionIds,
      needsApprovalIds: needsInputSessionIds,
      idleHideHours,
      selectedId,
      filtering: isFiltering(filter),
    });
    const isPeerOlderOpen = Boolean(peerOlderOpen[agent.id]);
    const linkedLegacy =
      peerLegacyHome ??
      (peerPersistent?.legacySessionId && peerPersistent.legacySessionId !== peerPersistent.sessionId
        ? { sessionId: peerPersistent.legacySessionId }
        : null);

    const isPeerPersistentSelected = Boolean(
      selectedId && (
        (peerPersistent && selectedId === peerPersistent.sessionId) ||
        isCanonicalBotSessionId(selectedId, normalizedId) ||
        selectedId === `sess_phone_home_${normalizedId}`
      ),
    );

    const openOrStartPeer = () => {
      if (onOpenPersistent) {
        void onOpenPersistent(agent.id);
        return;
      }
      const target = peerPersistent ?? peerChildAll[0];
      if (target) onSelect(target.sessionId);
      else void submit([agent.id]);
    };

    return (
      <div key={agent.id} className="nx-rail-agent nx-rail-agent-peer" data-open={isExpanded || undefined}>
        <div data-pulse={peerPulse.tone} className="nx-rail-agent-head" data-selected={isPeerPersistentSelected ? 'true' : undefined}>
          <AgentBlobAvatar agentId={agent.id} name={displayName} size={32} />
          <button
            type="button"
            className="nx-rail-agent-text"
            onClick={openOrStartPeer}
            title={`Open ${fullLabel} persistent chat`}
          >
            <span className="nx-rail-agent-name">
              {agentPrefs[agent.id]?.pinned ? <Pin size={11} className="nx-chat-rail-pin-badge" aria-label="Pinned agent" /> : null}
              <span>{displayName}</span>
            </span>
            <span className="nx-rail-agent-sub" data-offline={connection === 'open' ? undefined : true}>
              <i className="nx-agent-live-dot" aria-hidden="true" />
              <span>{subParts.join(' · ')}</span>
            </span>
          </button>
          <span className="nx-rail-hover-tools">
            <button
              type="button"
              className="nx-rail-icon-button nx-rail-agent-action"
              title={`${fullLabel} actions`}
              aria-label={`More actions for ${displayName}`}
              aria-haspopup="menu"
              aria-expanded={agentMenuPos?.agentId === agent.id}
              onClick={(e) => openAgentCtxMenu(e, agent.id, displayName, idx, total)}
            >
              <MoreVertical size={14} />
            </button>
          </span>
          <button
            type="button"
            className="nx-rail-icon-button nx-rail-agent-caret"
            aria-label={isExpanded ? `Collapse: ${displayName}` : `Expand: ${displayName}`}
            aria-expanded={isExpanded}
            onClick={() => setPeerOpenMap((m) => ({ ...m, [agent.id]: !m[agent.id] }))}
          >
            <ChevronDown size={14} className="nx-rail-chevron" data-folded={!isExpanded ? '' : undefined} />
          </button>
        </div>
        {isExpanded ? (
          <div className="nx-rail-agent-sessions" role="listbox" aria-label={`Chats with ${displayName}`}>
            {peerChildAll.length === 0 && !linkedLegacy ? (
              <div className="nx-chat-rail-empty">No conversations yet.</div>
            ) : peerChildVisible.length === 0 && !linkedLegacy ? (
              <div className="nx-chat-rail-empty">No chats match this filter.</div>
            ) : (
              <AgentSessionGroups
                agentLabel={displayName}
                groups={peerGroups}
                idleExpanded={isPeerOlderOpen}
                onToggleIdle={() => setPeerOlderOpen((m) => ({ ...m, [agent.id]: !m[agent.id] }))}
                renderRow={(s, st) => renderSessionRow(s, st)}
                legacyHome={linkedLegacy}
                selectedId={selectedId}
                onSelectLegacy={onSelect}
              />
            )}
          </div>
        ) : null}
      </div>
    );
  };

  const primaryPinned = Boolean(agentPrefs[primaryAgentId]?.pinned);
  const agentCount = 1 + rawOtherAgents.length;
  const hasPinnedAgents = primaryPinned || pinnedPeerAgents.length > 0;
  const primaryCard = (() => {
              // The header is the idle home shortcut. Surface its actual row during work.
              const primaryPulse = sessionPulse(primaryDirectAll, activity, connection === 'open', primaryIsActive);
              const primaryChildAll = partitionPersistentHome(primaryDirectAll, primaryAgentId, true, activity).children;
              const primaryChildVisible = isFiltering(filter) ? primaryVisible :
                partitionPersistentHome(primaryVisible, primaryAgentId, true, activity).children;
              const isPrimaryPersistentSelected = Boolean(
                selectedId && (
                  (primaryPersistent && selectedId === primaryPersistent.sessionId) ||
                  selectedId === 'sess_jaeger_chat'
                ),
              );
              const openPrimaryPersistent = () => {
                if (onOpenPersistent) {
                  void onOpenPersistent(primaryAgentId);
                  return;
                }
                const target = primaryPersistent ?? primaryChildAll[0];
                if (target) onSelect(target.sessionId);
                else void newChat();
              };
              return (
            <div className="nx-rail-agent" data-open={agentOpen || undefined}>
              <div data-pulse={primaryPulse.tone} className="nx-rail-agent-head nx-rail-agent-head-primary" data-selected={isPrimaryPersistentSelected ? 'true' : undefined}>
                <AgentBlobAvatar agentId={primaryAgentId} name={agentName} isPrimary size={32} />
                <button type="button" className="nx-rail-agent-text" title={`Open ${agentName} persistent chat`} aria-label={`Open ${agentName} persistent chat`} onClick={openPrimaryPersistent}>
                  <span className="nx-rail-agent-name">
                    {primaryPinned && <Pin size={11} className="nx-chat-rail-pin-badge" aria-label="Pinned agent" />}
                    <span>{agentName}</span>
                  </span>
                  <span className="nx-rail-agent-sub" data-offline={connection === 'open' ? undefined : true}>
                    <i className="nx-agent-live-dot" aria-hidden="true" />
                    <span>{primaryPulse.label} · {chatCountLabel(primaryChildAll.length)}</span>
                  </span>
                </button>
                <span className="nx-rail-hover-tools">
                  <button type="button" className="nx-rail-icon-button nx-rail-agent-action" title={`${agentName} actions`} aria-label={`More actions for ${agentName}`} aria-haspopup="menu" aria-expanded={agentMenuPos?.agentId === primaryAgentId} onClick={(e) => openAgentCtxMenu(e, primaryAgentId, agentName, 0, 1 + visibleOtherAgents.length)}>
                    <MoreVertical size={14} />
                  </button>
                </span>
                <button type="button" className="nx-rail-icon-button nx-rail-agent-caret" aria-label={agentOpen ? `Collapse: ${agentName}` : `Expand: ${agentName}`} aria-expanded={agentOpen} onClick={() => setAgentOpen((o) => !o)}>
                  <ChevronDown size={14} className="nx-rail-chevron" data-folded={!agentOpen ? '' : undefined} />
                </button>
              </div>
              {agentOpen ? (
                <div className="nx-rail-agent-sessions" role="listbox" aria-label={`Chats with ${agentName}`}>
                  {!loaded ? <div className="nx-chat-rail-empty">Loading conversations…</div> : null}
                  {loaded && primaryChildAll.length === 0 ? <div className="nx-chat-rail-empty">No conversations yet.</div> : null}
                  {loaded && primaryChildAll.length > 0 && primaryChildVisible.length === 0 ? <div className="nx-chat-rail-empty">No chats match this filter.</div> : null}
                  {(() => {
                    const { needsInput: needsInputList, running: runningList, idle: idleList } = partitionSessionsByRunState(primaryChildVisible, {
                      needsInputIds: needsInputSessionIds,
                      runningIds: runningSessionIds,
                    });
                    const { recent: recentIdle, older: olderIdle } =
                      isFiltering(filter) || statusFilter === 'idle'
                        ? { recent: idleList, older: [] as RailSession[] }
                        : partitionIdleByAge(idleList, idleHideHours, selectedId);

                    const idlePreviewCap = Math.max(0, 25 - needsInputList.length - runningList.length);
                    const shownIdle =
                      showAllSessions || isFiltering(filter) || statusFilter === 'idle'
                        ? recentIdle
                        : recentIdle.slice(0, idlePreviewCap);
                    const hiddenIdleCount = recentIdle.length - shownIdle.length;

                    const showNeedsInput = statusFilter === 'all' || statusFilter === 'needs_input';
                    const showRunning = statusFilter === 'all' || statusFilter === 'running';
                    const showIdle = statusFilter === 'all' || statusFilter === 'idle';
                    const showStatusChips = needsInputList.length > 0 || runningList.length > 0 || statusFilter !== 'all';
                    const olderCount = olderIdle.length + olderGroups.length;
                    const showFooterToggles = statusFilter === 'all' && (olderCount > 0 || Boolean(onLoadArchived));

                    return (
                      <>
                        {showStatusChips ? (
                          <div className="nx-rail-state-chips" role="tablist" aria-label="Filter sessions by run state">
                            <button type="button" role="tab" aria-selected={statusFilter === 'all'} className="nx-rail-state-chip" onClick={() => setStatusFilter('all')}>
                              All <span>{primaryChildVisible.length}</span>
                            </button>
                            <button type="button" role="tab" aria-selected={statusFilter === 'needs_input'} className="nx-rail-state-chip" data-tone="warn" onClick={() => setStatusFilter(statusFilter === 'needs_input' ? 'all' : 'needs_input')}>
                              Input <span>{needsInputList.length}</span>
                            </button>
                            <button type="button" role="tab" aria-selected={statusFilter === 'running'} className="nx-rail-state-chip" data-tone="active" onClick={() => setStatusFilter(statusFilter === 'running' ? 'all' : 'running')}>
                              Running <span>{runningList.length}</span>
                            </button>
                            <button type="button" role="tab" aria-selected={statusFilter === 'idle'} className="nx-rail-state-chip" onClick={() => setStatusFilter(statusFilter === 'idle' ? 'all' : 'idle')}>
                              Idle <span>{idleList.length}</span>
                            </button>
                          </div>
                        ) : null}
                        {showNeedsInput && (needsInputList.length > 0 || statusFilter === 'needs_input') ? (
                          <>
                            <div className="nx-rail-group-caption" data-state="needs_input">
                              <span>Needs attention · {needsInputList.length}</span>
                            </div>
                            {needsInputList.length > 0
                              ? needsInputList.map((s) => renderSessionRow(s, 'needs_input'))
                              : <div className="nx-chat-rail-empty">No sessions waiting for input.</div>}
                          </>
                        ) : null}
                        {showRunning && (runningList.length > 0 || statusFilter === 'running') ? (
                          <>
                            <div className="nx-rail-group-caption" data-state="running">
                              <span>Running · {runningList.length}</span>
                              <button type="button" className="nx-rail-group-filter" aria-label={statusFilter === 'running' ? 'Show all sessions' : 'Show running sessions only'} aria-pressed={statusFilter === 'running'} title={statusFilter === 'running' ? 'Show all states' : 'Filter Running only'} onClick={() => setStatusFilter((v) => (v === 'running' ? 'all' : 'running'))}>
                                <ListFilter size={12} />
                              </button>
                            </div>
                            {runningList.length > 0
                              ? runningList.map((s) => renderSessionRow(s, 'running'))
                              : <div className="nx-chat-rail-empty">No running sessions right now.</div>}
                          </>
                        ) : null}
                        {showIdle && shownIdle.length > 0 ? (
                          <>
                            <div className="nx-rail-group-caption" data-state="idle">
                              <span>Recent · {recentIdle.length}</span>
                              {runningList.length === 0 && needsInputList.length === 0 ? (
                                <button type="button" className="nx-rail-group-filter" aria-label="Show running sessions only" aria-pressed={false} title="Filter Running only" onClick={() => setStatusFilter('running')}>
                                  <ListFilter size={12} />
                                </button>
                              ) : null}
                            </div>
                            {shownIdle.map((s) => renderSessionRow(s, 'idle'))}
                          </>
                        ) : null}
                        {statusFilter === 'all' && !isFiltering(filter) && hiddenIdleCount > 0 ? (
                          <button type="button" className="nx-rail-show-more" onClick={() => setShowAllSessions(true)}>
                            Show {hiddenIdleCount} more
                          </button>
                        ) : null}
                        {statusFilter === 'all' && !isFiltering(filter) && showAllSessions && recentIdle.length > idlePreviewCap ? (
                          <button type="button" className="nx-rail-show-more" onClick={() => setShowAllSessions(false)}>
                            Show fewer chats
                          </button>
                        ) : null}
                        {showFooterToggles ? (
                          <div className="nx-rail-footer-toggles">
                            {olderCount > 0 ? (
                              <button type="button" className="nx-rail-older-toggle" aria-expanded={olderOpen} onClick={() => setOlderOpen((v) => !v)}>
                                <ChevronRight size={12} className="nx-rail-chevron" data-folded={!olderOpen ? '' : undefined} />
                                <span>Older ({olderCount})</span>
                              </button>
                            ) : null}
                            {onLoadArchived ? (
                              <button type="button" className="nx-rail-older-toggle" aria-expanded={archivedOpen} onClick={() => setArchivedOpen((v) => !v)}>
                                <ChevronRight size={12} className="nx-rail-chevron" data-folded={!archivedOpen ? '' : undefined} />
                                <span>{archivedOpen ? 'Hide archived' : 'Archived'}</span>
                              </button>
                            ) : null}
                          </div>
                        ) : null}
                        {statusFilter === 'all' && olderOpen && olderCount > 0 ? (
                          <>
                            <div className="nx-rail-group-caption"><span>Older · {olderCount}</span></div>
                            {olderIdle.map((s) => renderSessionRow(s, 'idle'))}
                            {olderGroups.map(renderGroupRow)}
                          </>
                        ) : null}
                        {statusFilter === 'all' && onLoadArchived && archivedOpen ? (
                          <>
                            <div className="nx-rail-group-caption"><span>Archived</span></div>
                            {archivedSessions === null ? (
                              <div className="nx-chat-rail-empty">Loading archived chats…</div>
                            ) : filterSessions(archivedSessions, filter).length === 0 ? (
                              <div className="nx-chat-rail-empty">No archived chats.</div>
                            ) : (
                              filterSessions(archivedSessions, filter).map((s) => renderSessionRow(s, 'idle'))
                            )}
                          </>
                        ) : null}
                      </>
                    );
                  })()}
                </div>
              ) : null}
            </div>
              );
            })();

  return (
    <RailFrame actions={<>
      <button type="button" className="nx-rail-icon-button" aria-label="Show all chats" title="Show all chats" onClick={() => { setFilter(NO_FILTER); setStatusFilter('all'); if (searchOpen) closeSearch(); }}>
        <CheckCheck size={16} />
      </button>
      <button type="button" className="nx-rail-icon-button" aria-label="Filter chats" title="Filter chats" aria-haspopup="menu" aria-expanded={filterOpen} onClick={() => { setFilterOpen((o) => !o); }}>
        <ListFilter size={16} />
      </button>
      <button type="button" className="nx-rail-icon-button" aria-label="Search chats" title="Search chats" aria-pressed={searchOpen} onClick={toggleSearch}>
        <Search size={16} />
      </button>
      {filterOpen ? (
        <div ref={filterRef} className="nx-rail-menu" role="menu" aria-label="Filter chats by age">
          {AGE_BUCKETS.map((b) => (
            <button key={b.id} type="button" role="menuitemradio" aria-checked={filter.bucket === b.id} className="nx-rail-menu-item" onClick={() => pickBucket(b.id)}>
              {b.label}
              {filter.bucket === b.id ? <Check size={13} /> : null}
            </button>
          ))}
        </div>
      ) : null}
    </>}>
      {searchOpen ? (
        <label className="nx-rail-search">
          <Search size={16} />
          <input ref={search} type="search" placeholder="Search chats" value={filter.query} onChange={(e) => setFilter((f) => ({ ...f, query: e.target.value }))} onKeyDown={onSearchKey} aria-label="Search chats" />
          <button type="button" className="nx-rail-icon-button" aria-label="Close search" onClick={closeSearch}><X size={14} /></button>
        </label>
      ) : null}
      {messageQuery.length >= 2 ? (
        <section className="nx-rail-hits" aria-label="Messages matching the search" aria-live="polite">
          <h2>Messages</h2>
          {!hits || hits.query !== messageQuery ? <p>Searching…</p>
            : hits.groups === null ? <p>Message search unavailable.</p>
            : !hits.groups.length ? <p>No messages match.</p>
            : hits.groups.map((g) => (
              <button key={g.sessionId} type="button" className="nx-rail-hit" aria-current={g.sessionId === selectedId ? 'true' : undefined}
                onClick={() => { onSelect(g.sessionId); closeSearch(); }}>
                <strong>{g.title}</strong>
                {g.hits.map((h) => (
                  <span key={h.messageId} className="nx-rail-hit-excerpt">
                    {excerptParts(h.excerpt).map((part, i) => (part.hit ? <mark key={i}>{part.text}</mark> : <span key={i}>{part.text}</span>))}
                  </span>
                ))}
              </button>
            ))}
        </section>
      ) : null}
      <div className="nx-chat-rail-list nx-rail-list" aria-label="Conversation list">
        <NewChat expanded={panel === 'choose' || panel === 'group'} disabled={creating || busy}
          onNew={() => pick(panel === 'choose' || panel === 'group' ? null : 'choose')} />
        {panel && (
          <div className="nx-agent-actions" onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); pick(null); } }}>
            <button aria-label="Close actions" style={{ float: 'right' }} onClick={() => pick(null)}>×</button>
            {panel === 'choose' && (
              <>
                <button type="button" disabled={busy || creating} onClick={() => pick('group')}><Users size={16} /> New group chat</button>
                <button type="button" disabled={busy || creating} onClick={() => { pick(null); void newChat(); }}>{agentName}</button>
                {visibleOtherAgents.map(agent => <button type="button" key={agent.id} disabled={busy || creating} onClick={() => void submit([agent.id])}>{agentPickerLabel(agent)}</button>)}
                <details><summary>Named sessions and folders</summary>
              <SessionChooser sessions={sessions} agents={[
                {id:primaryAgentId,label:agentName},
                ...visibleOtherAgents.map(a=>({id:a.id,label:agentPickerLabel(a)})),
              ]} start={async(id,title)=>{
                if(!onDirect) throw Error('No direct chat');
                await onDirect(id,title); pick(null);
              }} open={id=>{pick(null);onSelect(id);}} />
                </details>
              </>
            )}
            {panel === 'device' && (
              <>
                <strong>{hostLabel} · {machine}</strong>
                <button onClick={() => pick('create')}>New agent</button>
              </>
            )}
            {panel === 'agent' && (
              <>
                <button onClick={() => { pick(null); onDetails?.(); }}>Agent details</button>
              </>
            )}
            {panel === 'group' && <GroupCreator busy={busy} submit={submit} load={loadRoomModels}
              agents={groupCandidateAgents.map(a => ({id:a.id, name:agentPickerLabel(a)}))} />}
            {panel === 'create' && (
              <form onSubmit={e => {
                e.preventDefault();
                const name = String(new FormData(e.currentTarget).get('name') || '').trim();
                if (name) void submit([], name);
              }}>
                <strong>New agent</strong>
                <input required name="name" placeholder="Name" aria-label="Name" />
                <button disabled={busy}>Create</button>
              </form>
            )}
            {notice && <small role="status">{notice}</small>}
          </div>
        )}

        {(hasPinnedAgents || pinnedGroupSessions.length > 0) ? (
        <section className="nx-rail-section nx-rail-pinned" aria-label="Pinned">
          <div className="nx-rail-section-header">
            <span className="nx-rail-section-label">Pinned</span>
            {hasPinnedAgents && <span className="nx-rail-machine-name" title={hostLabel}>{hostLabel}</span>}
          </div>
          <div className="nx-rail-pinned-body">
            {primaryPinned && primaryCard}
            {pinnedPeerAgents.map((agent, idx) => renderPeerAgentCard(agent, idx, visibleOtherAgents.length))}
            {pinnedGroupSessions.length > 0 ? (
              <div className="nx-rail-group-list">
                {pinnedGroupSessions.map(renderGroupRow)}
              </div>
            ) : null}
          </div>
        </section>
        ) : null}

        {/* Top-level Group chats section cleanly OUTSIDE Agents */}
        {unpinnedGroupSessions.length > 0 ? (
        <section className="nx-rail-section nx-rail-groups" aria-label="Group chats">
          <div className="nx-rail-section-header">
            <button
              type="button"
              className="nx-rail-section-title"
              aria-expanded={effectiveGroupsOpen}
              onClick={() => {
                setGroupsToggled(true);
                setGroupsOpen(!effectiveGroupsOpen);
              }}
            >
              <span className="nx-rail-section-label">Group chats</span>
              <ChevronDown size={14} className="nx-rail-chevron" />
            </button>
          </div>
          {effectiveGroupsOpen && unpinnedGroupSessions.length > 0 ? (
            <div className="nx-rail-group-list">
              {unpinnedGroupSessions.map(renderGroupRow)}
            </div>
          ) : null}
        </section>
        ) : null}

        {/* Living Agent Team under Agents -> host machine */}
        <section className="nx-rail-section" aria-label="Agents">
          <div className="nx-rail-section-header">
            <button type="button" className="nx-rail-section-title" aria-expanded={agentsOpen} onClick={() => setAgentsOpen((o) => !o)}>
              <span className="nx-rail-section-label">Agents</span>
            </button>
            <span className="nx-rail-count" aria-label={`${agentCount} ${agentCount === 1 ? 'agent' : 'agents'}`}>{agentCount}</span>
          </div>
          {agentsOpen ? (
            <div className="nx-rail-section-body">
              <div className="nx-rail-machine">
                <div className="nx-rail-machine-head" data-tone={connection === 'open' ? 'online' : 'offline'}>
                  <button
                    type="button"
                    className="nx-rail-machine-row"
                    aria-description={machine}
                    aria-expanded={deviceOpen}
                    aria-label={deviceOpen ? `Collapse agents for ${hostLabel}` : `Expand agents for ${hostLabel}`}
                    onClick={() => expand(!deviceOpen)}
                  >
                    <i className="nx-rail-dot" />
                    <span className="nx-rail-machine-name">{hostLabel}</span>
                  </button>
                  {machine === 'Offline' && (
                    <button
                      type="button"
                      aria-label={`Device details and actions: ${hostLabel}`}
                      onClick={() => pick('device')}
                      className="nx-rail-machine-status"
                      data-machine={machine}
                    >
                      <span className="nx-rail-status-value">{machine}</span>
                    </button>
                  )}
                  <span className="nx-rail-hover-tools">
                    <button type="button" className="nx-rail-icon-button nx-rail-inline-plus" title="New agent" aria-label={`New agent: ${hostLabel}`} onClick={() => pick('create')}><Plus size={14} /></button>
                    <button type="button" className="nx-rail-icon-button nx-rail-inline-plus" title="Device actions" aria-label={`More device actions: ${hostLabel}`} onClick={() => pick(panel === 'device' ? null : 'device')}><Ellipsis size={14} /></button>
                  </span>
                  <button type="button" className="nx-rail-icon-button nx-rail-inline-plus" aria-label={deviceOpen ? 'Collapse device' : 'Expand device'} aria-expanded={deviceOpen} onClick={() => expand(!deviceOpen)}>
                    <ChevronDown size={14} className="nx-rail-chevron" />
                  </button>
                </div>
                <div className="nx-rail-agents" style={deviceOpen ? undefined : { display: 'none' }}>
                  {!primaryPinned && primaryCard}
                  {primaryPinned && unpinnedPeerAgents.length === 0 ? (
                    <div className="nx-chat-rail-empty">
                      {hiddenPeerAgents.length ? 'Visible agents are pinned above.' : 'All agents are pinned above.'}
                    </div>
                  ) : (
                    unpinnedPeerAgents.map((agent, idx) =>
                      renderPeerAgentCard(agent, idx + pinnedPeerAgents.length, visibleOtherAgents.length),
                    )
                  )}
                  {hiddenPeerAgents.length > 0 ? (
                    <button
                      type="button"
                      className="nx-rail-show-more nx-rail-restore-hidden"
                      onClick={() => {
                        setAgentPrefs((prev) => {
                          const next = { ...prev };
                          for (const a of hiddenPeerAgents) {
                            next[a.id] = { ...next[a.id], hidden: false };
                          }
                          try { window.localStorage.setItem('jaeger.agent.menu.v1', JSON.stringify(next)); } catch {}
                          return next;
                        });
                      }}
                    >
                      Show {hiddenPeerAgents.length} hidden {hiddenPeerAgents.length === 1 ? 'agent' : 'agents'}
                    </button>
                  ) : null}
                </div>
              </div>
            </div>
          ) : null}
        </section>

        {agentMenuPos && typeof document !== 'undefined' ? createPortal((() => {
          const isPrimary = agentMenuPos.agentId === primaryAgentId;
          const pref = agentPrefs[agentMenuPos.agentId] || {};
          const recentSession = isPrimary
            ? primaryDirectAll[0]
            : (allDirectByAgent.get(agentMenuPos.agentId.trim().toLowerCase())?.[0]);
          const close = () => {
            const trig = agentMenuPos.trigger;
            setAgentMenuPos(null);
            trig?.focus();
          };
          return (
            <div ref={agentMenuRef} className="nx-agent-ctx-menu" role="menu" aria-label={`${agentMenuPos.agentName} actions`} style={{ top: agentMenuPos.top, left: agentMenuPos.left }}>
              <button type="button" className="nx-agent-ctx-item" role="menuitem" disabled={!isPrimary || !onDetails} title={isPrimary ? 'Open agent profile and details' : 'Manage peer agents from the Agents page'} onClick={() => { close(); onDetails?.(); }}><Bot size={14} />View and manage agent</button>
              <button type="button" className="nx-agent-ctx-item" role="menuitem" disabled title="Projects are planned for 0.1.0"><FolderPlus size={14} />New project<span className="nx-agent-ctx-right">0.1.0</span></button>
              <button type="button" className="nx-agent-ctx-item" role="menuitem" onClick={() => { close(); window.open(window.location.href, '_blank', 'noopener'); }}><SquareArrowOutUpRight size={14} />New window</button>
              <button type="button" className="nx-agent-ctx-item" role="menuitem" disabled title="Agent profile export is not yet available on this gateway"><Upload size={14} />Export agent…<span className="nx-agent-ctx-right">Soon</span></button>
              <div className="nx-agent-ctx-sep" />
              <button type="button" className="nx-agent-ctx-item" role="menuitem" onClick={() => { close(); if (isPrimary) void newChat(); else void submit([agentMenuPos.agentId]); }}><SquareArrowOutUpRight size={14} />Open in new tab</button>
              <button type="button" className="nx-agent-ctx-item" role="menuitem" disabled={!recentSession} title={recentSession ? `Resume ${recentSession.title}` : 'No recent sessions for this agent'} onClick={() => { close(); if (recentSession) onSelect(recentSession.sessionId); }}><History size={14} />Open recent session</button>
              {isPrimary ? (
                <button
                  type="button"
                  className="nx-agent-ctx-item"
                  role="menuitem"
                  data-archive-home="trigger"
                  disabled={!onArchiveHome || !primaryPersistent}
                  title={primaryPersistent ? 'Keep this chat in Archive and open a new primary chat. History is preserved.' : 'No primary chat to archive'}
                  onClick={() => {
                    if (!onArchiveHome || !primaryPersistent) return;
                    const trigger = agentMenuPos.trigger ?? null;
                    close();
                    setArchiveError('');
                    setArchivePrompt({ sessionId: primaryPersistent.sessionId, trigger });
                  }}
                >
                  <Archive size={14} /> Archive and start fresh
                </button>
              ) : null}
              <button type="button" className="nx-agent-ctx-item" role="menuitem" title={pref.pinned ? 'Unpin this agent' : 'Pin this agent'} onClick={() => { updateAgentPref(agentMenuPos.agentId, { pinned: !pref.pinned }); close(); }}><Pin size={14} />{pref.pinned ? 'Unpin from top' : 'Pin to top'}</button>
              <button type="button" className="nx-agent-ctx-item" role="menuitem" disabled={!isPrimary || !onDetails} title={isPrimary ? 'Edit primary agent profile' : 'Edit peer agents from the Agents page'} onClick={() => { close(); onDetails?.(); }}><Pencil size={14} />Edit…</button>
              <button type="button" className="nx-agent-ctx-item" role="menuitem" onClick={() => { close(); pick('group'); }}><Users size={14} />Manage groups…</button>
              <button type="button" className="nx-agent-ctx-item" role="menuitem" disabled title="Custom agent sections are planned for 0.1.0">
                <FolderPlus size={14} />Move to section
                <span className="nx-agent-ctx-right">0.1.0<ChevronRight size={13} /></span>
              </button>
              <div className="nx-agent-ctx-sep" />
              <button type="button" className="nx-agent-ctx-item" role="menuitem" disabled title="Live agent screen streaming is planned for 0.1.0"><Monitor size={14} />Open Screen<span className="nx-agent-ctx-right">0.1.0</span></button>
              <button type="button" className="nx-agent-ctx-item" role="menuitemcheckbox" aria-checked={false} disabled title="Auto-open Screen requires live agent screens (0.1.0)">
                <span>Auto-open Screen</span>
                <span className="nx-agent-ctx-right">0.1.0</span>
              </button>
              <button type="button" className="nx-agent-ctx-item" role="menuitemcheckbox" aria-checked={false} disabled title="Per-agent push notifications are configured in Settings">
                <span>Activity notifications</span>
                <span className="nx-agent-ctx-right">Settings</span>
              </button>
              <div className="nx-agent-ctx-sep" />
              <button type="button" className="nx-agent-ctx-item" role="menuitem" disabled={isPrimary || agentMenuPos.index <= 0} onClick={() => { reorderPeerAgent(agentMenuPos.agentId, -1); close(); }}>Move up</button>
              <button type="button" className="nx-agent-ctx-item" role="menuitem" disabled={isPrimary || agentMenuPos.index >= agentMenuPos.total - 1} onClick={() => { reorderPeerAgent(agentMenuPos.agentId, 1); close(); }}>Move down</button>
              <div className="nx-agent-ctx-sep" />
              <button type="button" className="nx-agent-ctx-item" role="menuitem" disabled={isPrimary} title={isPrimary ? 'The primary agent cannot be hidden' : 'Hide from chat list (restorable below)'} onClick={() => { updateAgentPref(agentMenuPos.agentId, { hidden: true }); close(); }}><EyeOff size={14} />Hide from chat list</button>
            </div>
          );
        })(), document.body) : null}

        {archivePrompt && typeof document !== 'undefined' ? createPortal(
          <div className="nx-archive-home-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) closeArchivePrompt(); }}>
            <div
              className="nx-archive-home-dialog"
              role="dialog"
              aria-modal="true"
              aria-labelledby="nx-archive-home-title"
              aria-describedby="nx-archive-home-desc"
              data-archive-home-dialog="true"
            >
              <h2 id="nx-archive-home-title">Archive and start fresh</h2>
              <p id="nx-archive-home-desc">This keeps the current Jaeger chat in Archive. History is preserved and nothing is deleted. A new primary chat opens only after the archive is confirmed.</p>
              {archiveError ? <p className="nx-archive-home-error" role="alert">{archiveError}</p> : null}
              <div className="nx-archive-home-actions">
                <button ref={archiveCancelRef} type="button" onClick={closeArchivePrompt} disabled={archiving}>Cancel</button>
                <button ref={archiveConfirmRef} type="button" data-archive-home="confirm" onClick={() => void confirmArchive()} disabled={archiving || !onArchiveHome}>
                  {archiving ? 'Archiving…' : 'Archive and start fresh'}
                </button>
              </div>
            </div>
          </div>,
          document.body,
        ) : null}

        {filtering ? (
          <button type="button" className="nx-rail-clear" onClick={() => { setFilter(NO_FILTER); setStatusFilter('all'); if (!searchOpen) closeSearch(); }}>
            <X size={12} /> Clear {statusFilter !== 'all' && !isFiltering(filter) ? `${statusFilter.replace('_', ' ')} filter` : filter.bucket !== 'all' ? AGE_BUCKETS.find((b) => b.id === filter.bucket)?.label : 'search'}{filter.bucket !== 'all' && filter.query.trim() ? ' and search' : ''}
          </button>
        ) : null}
      </div>
    </RailFrame>
  );
}
