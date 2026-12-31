// Thin host for Workstream D's ChatRoster.
// Preserves ConversationRailProps, RailFrame (.nx-rail), message search, separate New thread / New group chat,
// and uses role="group" on filter chips.
import { useEffect, useMemo, useRef, useState } from 'react';
import { ListFilter, Plus, Search, Users, X } from 'lucide-react';
import { RailFrame, NewChat } from './ChatSurface.tsx';
import {
  AGE_BUCKETS,
  filterSessions,
  isFiltering,
  NO_FILTER,
} from './rail-helpers.ts';
import { NewSessionSheet, type SheetAgentOption } from './NewSessionSheet.tsx';
import type { ChatSearchHit, NavigationAgent, SessionSummary } from '../gateway/index.ts';
import type { RosterSessionSummary } from '../gateway/rosterTypes.ts';
import { excerptParts, groupHits, type ChatSearchGroup } from './search-helpers.ts';
import type { ConnectionState } from './state.ts';
import { ChatRoster } from './roster/ChatRoster.tsx';
import './rail.css';
import './group-entry.css';

function agentTitle(agent: NavigationAgent): string {
  return (agent.callsign && agent.callsign.trim()) || agent.name;
}

export type ConversationRailProps = {
  sessions: SessionSummary[];
  selectedId: string | null;
  loaded: boolean;
  onNew: () => void;
  api?: import('../gateway/index.ts').Gateway['navigation'];
  onDirect?: (id: string, title: string) => Promise<void>;
  loadRoomModels?: import('../gateway/index.ts').Gateway['listModels'];
  onStart?: (agents: string[], title?: string, locks?: Record<string, string>, mode?: string) => Promise<void>;
  onOpenPersistent?: (agentId: string) => Promise<void>;
  onDetails?: () => void;
  onSelect: (sessionId: string) => void;
  onRename: (sessionId: string, title: string) => void;
  onDelete: (sessionId: string) => void;
  onPin?: (sessionId: string, pinned: boolean) => void;
  onBranch?: (sessionId: string) => void;
  onArchiveHome?: (sessionId: string) => Promise<SessionSummary | null>;
  onLoadArchived?: () => Promise<SessionSummary[]>;
  onSearchMessages?: (query: string) => Promise<ChatSearchHit[] | null>;
  needsInputSessionIds?: ReadonlySet<string>;
  runningSessionIds?: ReadonlySet<string>;
  activeAgentIds?: ReadonlySet<string>;
  machineName?: string;
  idleHideHours?: number;
  connection?: ConnectionState;
  agentName?: string;
};

export function ConversationRail({
  api,
  onDirect,
  onStart,
  onOpenPersistent,
  sessions,
  needsInputSessionIds,
  runningSessionIds,
  idleHideHours = 24,
  selectedId,
  loaded,
  onNew,
  onSelect,
  onPin,
  onLoadArchived,
  onSearchMessages,
  connection = 'open',
  agentName: configuredName = 'Ares',
}: ConversationRailProps) {
  const agentName = configuredName === 'Jaeger' ? 'Ares' : configuredName;
  const searchRef = useRef(onSearchMessages);
  searchRef.current = onSearchMessages;

  const [agents, setAgents] = useState<NavigationAgent[]>([]);
  const [filter, setFilter] = useState(NO_FILTER);
  const [filterOpen, setFilterOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [sheetState, setSheetState] = useState<{ open: boolean; mode: 'direct' | 'group' }>({ open: false, mode: 'direct' });
  const [busy, setBusy] = useState(false);
  const [hits, setHits] = useState<{ query: string; groups: ChatSearchGroup[] | null } | null>(null);
  const filterRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!api) return;
    let cancelled = false;
    void api.agents().then((rows) => {
      if (!cancelled && Array.isArray(rows)) setAgents(rows);
    }).catch(() => { /* degrade gracefully */ });
    return () => { cancelled = true; };
  }, [api]);

  useEffect(() => {
    if (!filterOpen) return;
    const onDown = (e: PointerEvent) => {
      if (!filterRef.current?.contains(e.target as Node)) setFilterOpen(false);
    };
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        setFilterOpen(false);
      }
    };
    window.addEventListener('pointerdown', onDown, true);
    window.addEventListener('keydown', onKey, true);
    return () => {
      window.removeEventListener('pointerdown', onDown, true);
      window.removeEventListener('keydown', onKey, true);
    };
  }, [filterOpen]);

  const messageQuery = searchOpen && onSearchMessages ? filter.query.trim() : '';
  useEffect(() => {
    if (messageQuery.length < 2) {
      setHits(null);
      return;
    }
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void searchRef.current?.(messageQuery).then((rows) => {
        if (!cancelled) setHits({ query: messageQuery, groups: rows ? groupHits(rows) : null });
      }).catch(() => {
        if (!cancelled) setHits({ query: messageQuery, groups: null });
      });
    }, 180);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [messageQuery]);

  const closeSearch = () => {
    setSearchOpen(false);
    setFilter((f) => ({ ...f, query: '' }));
    setHits(null);
  };

  useEffect(() => {
    const onCoverAction = (e: Event) => {
      const action = (e as CustomEvent<{ action?: string }>).detail?.action;
      if (action === 'filter') {
        setFilterOpen((v) => !v);
      } else if (action === 'search') {
        setSearchOpen((v) => {
          if (v) {
            setFilter((f) => ({ ...f, query: '' }));
            setHits(null);
            return false;
          }
          return true;
        });
      } else if (action === 'new-chat') {
        setSheetState({ open: true, mode: 'direct' });
      } else if (action === 'new-group' && onStart) {
        setSheetState({ open: true, mode: 'group' });
      }
    };
    window.addEventListener('jaeger:cover-rail-action', onCoverAction);
    return () => window.removeEventListener('jaeger:cover-rail-action', onCoverAction);
  }, [onStart]);

  const filteredSessions = useMemo(() => {
    if (!loaded) return [] as RosterSessionSummary[];
    return filterSessions(sessions as RosterSessionSummary[], filter) as RosterSessionSummary[];
  }, [loaded, sessions, filter]);

  const sheetAgents = useMemo<SheetAgentOption[]>(() => {
    const list: SheetAgentOption[] = [
      { id: 'jaeger', name: agentName, subtitle: 'Lead · Jaeger', isLead: true },
    ];
    const seen = new Set<string>(['jaeger', 'ares', agentName.toLowerCase()]);
    for (const a of agents) {
      if (a.kind === 'runner') continue;
      const norm = a.id.trim().toLowerCase();
      if (!norm || seen.has(norm)) continue;
      seen.add(norm);
      const title = agentTitle(a);
      list.push({
        id: a.id,
        name: title,
        subtitle: a.role?.trim() && a.role.trim().toLowerCase() !== title.toLowerCase() ? a.role.trim() : 'Jaeger',
      });
    }
    return list;
  }, [agents, agentName]);

  const handleSelectDirect = async (agent: SheetAgentOption) => {
    setBusy(true);
    try {
      setSheetState((s) => ({ ...s, open: false }));
      if (agent.isLead || agent.id === 'jaeger') {
        onNew();
      } else if (onDirect) {
        await onDirect(agent.id, agent.name);
      } else if (onOpenPersistent) {
        await onOpenPersistent(agent.id);
      }
      window.dispatchEvent(new CustomEvent('jaeger:close-cover-tree'));
    } finally {
      setBusy(false);
    }
  };

  const handleCreateGroup = async (ids: string[], title: string) => {
    if (!onStart) return;
    setBusy(true);
    try {
      await onStart(ids, title, undefined, 'natural');
      setSheetState((s) => ({ ...s, open: false }));
      window.dispatchEvent(new CustomEvent('jaeger:close-cover-tree'));
    } finally {
      setBusy(false);
    }
  };

  const actions = (
    <>
      <button
        type="button"
        className="nx-rail-icon-button"
        aria-label="Filter conversations"
        aria-expanded={filterOpen}
        onClick={() => setFilterOpen((v) => !v)}
      >
        <ListFilter size={15} aria-hidden="true" />
      </button>
      <button
        type="button"
        className="nx-rail-icon-button"
        aria-label="Search conversations"
        aria-expanded={searchOpen}
        onClick={() => (searchOpen ? closeSearch() : setSearchOpen(true))}
      >
        <Search size={15} aria-hidden="true" />
      </button>
    </>
  );

  return (
    <RailFrame actions={actions}>
      {filterOpen ? (
        <div ref={filterRef} className="nx-rail-filter-pop" role="group" aria-label="Filter conversations by age">
          {AGE_BUCKETS.map((b) => (
            <button
              key={b.id}
              type="button"
              className={'jg-roster-chip' + (filter.bucket === b.id ? ' jg-roster-chip--active' : '')}
              aria-pressed={filter.bucket === b.id}
              onClick={() => setFilter((f) => ({ ...f, bucket: b.id }))}
            >
              {b.label}
            </button>
          ))}
          {isFiltering(filter) ? (
            <button type="button" className="jg-roster-chip" onClick={() => setFilter(NO_FILTER)}>
              Clear
            </button>
          ) : null}
        </div>
      ) : null}

      {searchOpen ? (
        <label className="nx-rail-search">
          <Search size={13} aria-hidden="true" />
          <input
            type="search"
            value={filter.query}
            placeholder="Search chats…"
            aria-label="Search chats"
            autoFocus
            onChange={(e) => setFilter((f) => ({ ...f, query: e.target.value }))}
          />
          <button type="button" className="nx-rail-icon-button" aria-label="Close search" onClick={closeSearch}>
            <X size={14} aria-hidden="true" />
          </button>
        </label>
      ) : null}

      {messageQuery.length >= 2 ? (
        <section className="nx-rail-hits" aria-label="Messages matching the search" aria-live="polite">
          <h2>Messages</h2>
          {!hits || hits.query !== messageQuery ? (
            <p>Searching…</p>
          ) : hits.groups === null ? (
            <p>Message search unavailable.</p>
          ) : !hits.groups.length ? (
            <p>No messages match.</p>
          ) : (
            hits.groups.map((g) => (
              <button
                key={g.sessionId}
                type="button"
                className="nx-rail-hit"
                aria-current={g.sessionId === selectedId ? 'true' : undefined}
                onClick={() => {
                  onSelect(g.sessionId);
                  closeSearch();
                }}
              >
                <strong>{g.title}</strong>
                {g.hits.map((h) => (
                  <span key={h.messageId} className="nx-rail-hit-excerpt">
                    {excerptParts(h.excerpt).map((part, i) =>
                      part.hit ? <mark key={i}>{part.text}</mark> : <span key={i}>{part.text}</span>,
                    )}
                  </span>
                ))}
              </button>
            ))
          )}
        </section>
      ) : null}

      <div className="nx-chat-rail-list nx-rail-list" aria-label="Conversation list">
        <div className="jg-roster-chips jg-rail-create-bar" role="group" aria-label="Create conversation">
          <NewChat disabled={busy} onNew={() => setSheetState({ open: true, mode: 'direct' })} />
          {onStart ? (
            <button
              type="button"
              className="jg-roster-chip"
              aria-expanded={sheetState.open && sheetState.mode === 'group'}
              disabled={busy}
              onClick={() => setSheetState({ open: true, mode: 'group' })}
            >
              <Users size={12} aria-hidden="true" />
              <Plus size={11} aria-hidden="true" />
              <span>New group chat</span>
            </button>
          ) : null}
        </div>

        <NewSessionSheet
          open={sheetState.open}
          initialMode={sheetState.mode}
          agents={sheetAgents}
          busy={busy}
          canCreateGroup={Boolean(onStart)}
          onClose={() => setSheetState((s) => ({ ...s, open: false }))}
          onSelectDirect={handleSelectDirect}
          onCreateGroup={handleCreateGroup}
        />

        <ChatRoster
          sessions={filteredSessions}
          agents={agents}
          selectedId={selectedId}
          primaryName={agentName}
          connected={connection === 'open'}
          idleHideHours={idleHideHours}
          runningSessionIds={runningSessionIds}
          needsInputSessionIds={needsInputSessionIds}
          onSelect={onSelect}
          onOpenPersistent={onOpenPersistent}
          onPin={onPin}
          onLoadArchived={onLoadArchived ? () => onLoadArchived() as Promise<RosterSessionSummary[]> : undefined}
          onNewGroup={onStart ? () => setSheetState({ open: true, mode: 'group' }) : undefined}
        />
      </div>
    </RailFrame>
  );
}
