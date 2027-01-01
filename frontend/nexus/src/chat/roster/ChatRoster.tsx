// One inbox; role controls permissions, never position.
// Collapsible section persistence adapted from AetherStudio/core/ui/src/CollapsibleSidebar.tsx
// (Apache-2.0, Copyright Jonathan Jenkins and Jenkins Robotics).
import { useCallback, useEffect, useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, Eye, Plus } from 'lucide-react';
import type { NavigationAgent, SubagentRun } from '../../gateway/types.ts';
import type { AssignmentSummary, RosterSessionSummary } from '../../gateway/rosterTypes.ts';
import {
  archiveSession,
  onArchiveChange,
  listAssignments,
  pinSession,
  retireSession,
  unarchiveSession,
} from '../../gateway/rosterClient.ts';
import { useLiveWorkFeed } from '../../work/useLiveWorkFeed.ts';
import { WorkerDrilldown, type WorkerDrilldownTarget } from '../../work/WorkerDrilldown.tsx';
import { AgentBlobAvatar, GroupClusterAvatar } from '../AgentBlobAvatar.tsx';
import {
  buildChatRoster, PRIMARY_AGENT_ID,
  footerCount,
  ROSTER_SECTION_LABELS,
  type RosterAgent,
  type RosterGroup,
  type RosterThread,
  type RosterWorker,
} from './roster-model.ts';
import {
  buildRosterAttention,
  RosterAttention,
  type AttentionEntry,
} from './RosterAttention.tsx';
import {
  RosterContextMenu,
  type RosterContextActionId,
  type RosterContextTarget,
} from './RosterContextMenu.tsx';
import { RosterRow } from './RosterRow.tsx';
import './roster.css';

const INBOX_PINS_KEY = 'jaeger.agent.pins.v2';
const FOOTER_STORAGE_KEY = 'jaeger-roster-section-footer';
const GROUP_PINS_KEY = 'jaeger.group.pins.v1';
const AGENT_PINS_KEY = 'jaeger.agent.pins.v1';

function readBoolPref(key: string, fallback: boolean): boolean {
  try {
    const v = localStorage.getItem(key);
    if (v === 'expanded') return true;
    if (v === 'collapsed') return false;
  } catch { /* device preference only */ }
  return fallback;
}

function saveBoolPref(key: string, expanded: boolean): void {
  try {
    localStorage.setItem(key, expanded ? 'expanded' : 'collapsed');
  } catch { /* device preference only */ }
}

function readIdSet(key: string): Set<string> {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw) as unknown;
    if (Array.isArray(parsed)) return new Set(parsed.filter((x): x is string => typeof x === 'string'));
    if (parsed && typeof parsed === 'object') {
      return new Set(Object.entries(parsed as Record<string, unknown>).filter(([, v]) => Boolean(v)).map(([k]) => k));
    }
  } catch { /* ignore */ }
  return new Set();
}

function saveIdSet(key: string, set: ReadonlySet<string>): void {
  try {
    localStorage.setItem(key, JSON.stringify(Array.from(set)));
  } catch { /* ignore */ }
}

export interface ChatRosterProps {
  sessions: readonly RosterSessionSummary[];
  agents: readonly NavigationAgent[];
  workers?: readonly SubagentRun[];
  selectedId: string | null;
  primaryName?: string;
  connected?: boolean;
  idleHideHours?: number;
  runningSessionIds?: ReadonlySet<string>;
  needsInputSessionIds?: ReadonlySet<string>;
  onSelect: (sessionId: string) => void;
  onOpenPersistent?: (agentId: string) => Promise<void>;
  onPin?: (sessionId: string, pinned: boolean) => void;
  onLoadArchived?: () => Promise<RosterSessionSummary[]>;
  onNewGroup?: () => void;
}

export function ChatRoster({
  sessions,
  agents,
  workers,
  selectedId,
  primaryName = 'Ares',
  connected = true,
  idleHideHours = 24,
  runningSessionIds,
  needsInputSessionIds,
  onSelect,
  onOpenPersistent,
  onPin,
  onLoadArchived,
  onNewGroup,
}: ChatRosterProps) {
  const { snapshot: liveWork } = useLiveWorkFeed();
  const [assignments, setAssignments] = useState<AssignmentSummary[] | null>(null);
  const [archivedExtra, setArchivedExtra] = useState<RosterSessionSummary[]>([]);
  const [archiveRevision, setArchiveRevision] = useState(0);
  const [archiveStatus, setArchiveStatus] = useState('');
  const [projectFilter, setProjectFilter] = useState<string | null>(null);
  const [attentionOpen, setAttentionOpen] = useState(false);
  const [footerOpen, setFooterOpen] = useState(() => readBoolPref(FOOTER_STORAGE_KEY, false));
  const [expandedAgents, setExpandedAgents] = useState<Record<string, boolean>>({});
  const [pinnedGroups, setPinnedGroups] = useState<Set<string>>(() => readIdSet(GROUP_PINS_KEY));
  const [pinnedAgents, setPinnedAgents] = useState<Set<string>>(() => {
    // Carry the old top pin forward once, but respect an explicitly empty list.
    try {
      if (localStorage.getItem(INBOX_PINS_KEY) !== null) return readIdSet(INBOX_PINS_KEY);
    } catch { return new Set<string>(); }
    return readIdSet(AGENT_PINS_KEY).add(PRIMARY_AGENT_ID);
  });
  const [menu, setMenu] = useState<{ target: RosterContextTarget; x: number; y: number } | null>(null);
  const [drilldown, setDrilldown] = useState<WorkerDrilldownTarget | null>(null);
  const [notice, setNotice] = useState('');

  // One initial snapshot of C's assignments; live updates arrive via work.* SSE (liveWork.cursor), zero polling.
  useEffect(() => {
    let cancelled = false;
    void listAssignments(projectFilter ? { projectId: projectFilter } : undefined).then((rows) => {
      if (!cancelled) setAssignments(rows);
    });
    return () => { cancelled = true; };
  }, [projectFilter]);

  const allSessions = useMemo(() => {
    if (archivedExtra.length === 0) return sessions;
    const seen = new Set(sessions.map((s) => s.sessionId));
    return [...sessions, ...archivedExtra.filter((a) => !seen.has(a.sessionId))];
  }, [sessions, archivedExtra]);

  const roster = useMemo(
    () =>
      buildChatRoster({
        sessions: allSessions,
        agents,
        workers,
        assignments,
        liveWork,
        runningIds: runningSessionIds,
        needsInputIds: needsInputSessionIds,
        pinnedAgentIds: pinnedAgents,
        pinnedGroupIds: pinnedGroups,
        primaryName,
        selectedId,
        projectFilter,
        connected,
        idleHideHours,
      }),
    [
      allSessions,
      agents,
      workers,
      assignments,
      liveWork,
      runningSessionIds,
      needsInputSessionIds,
      pinnedAgents,
      pinnedGroups,
      primaryName,
      selectedId,
      projectFilter,
      connected,
      idleHideHours,
    ],
  );

  const attentionModel = useMemo(
    () => buildRosterAttention({ assignments, liveWork, sessions: allSessions, projectFilter }),
    [assignments, liveWork, allSessions, projectFilter],
  );

  const toggleFooter = () => {
    const next = !footerOpen;
    setFooterOpen(next);
    saveBoolPref(FOOTER_STORAGE_KEY, next);
  };

  useEffect(() => onArchiveChange(() => setArchiveRevision(value => value + 1)), []);
  useEffect(() => {
    if (!footerOpen || !onLoadArchived) {
      setArchivedExtra([]);
      return;
    }
    let cancelled = false;
    setArchiveStatus('Loading archived chats…');
    void onLoadArchived().then(rows => {
      if (cancelled) return;
      setArchivedExtra(rows.map(r => ({ ...r, archived: true, lifecycle: 'archived' })));
      setArchiveStatus('');
    }).catch(() => {
      if (!cancelled) setArchiveStatus('Could not load archived chats. Reopen to retry.');
    });
    return () => { cancelled = true; };
  }, [footerOpen, onLoadArchived, archiveRevision]);

  const openAgentChat = useCallback(
    (agent: RosterAgent) => {
      if (agent.home) {
        onSelect(agent.home.sessionId);
      } else if (onOpenPersistent) {
        void onOpenPersistent(agent.id);
      }
    },
    [onSelect, onOpenPersistent],
  );

  const openMenuAt = (target: RosterContextTarget) => (x: number, y: number) => {
    setMenu({ target, x, y });
  };

  const handleAction = async (action: RosterContextActionId, target: RosterContextTarget) => {
    setNotice('');
    if (action === 'open_chat') {
      if (target.sessionId) onSelect(target.sessionId);
      else if (target.agentId && onOpenPersistent) void onOpenPersistent(target.agentId);
      return;
    }
    if (action === 'see_work') {
      setDrilldown({
        title: target.label,
        assignmentId: target.assignmentId,
        runId: target.runId,
        agentId: target.agentId,
      });
      return;
    }
    if (action === 'pin') {
      const nextPinned = !target.pinned;
      if (target.kind === 'group' && target.sessionId) {
        setPinnedGroups((prev) => {
          const next = new Set(prev);
          if (nextPinned) next.add(target.sessionId!);
          else next.delete(target.sessionId!);
          saveIdSet(GROUP_PINS_KEY, next);
          return next;
        });
      } else if ((target.kind === 'teammate' || target.kind === 'lead') && target.agentId) {
        setPinnedAgents((prev) => {
          const next = new Set(prev);
          if (nextPinned) next.add(target.agentId!);
          else next.delete(target.agentId!);
          saveIdSet(INBOX_PINS_KEY, next);
          return next;
        });
      }
      if (target.sessionId) {
        if (onPin) onPin(target.sessionId, nextPinned);
        else void pinSession(target.sessionId, nextPinned);
      }
      return;
    }
    if (action === 'retire' && target.sessionId) {
      const res = await retireSession(target.sessionId);
      setNotice(res.ok ? 'Conversation retired.' : res.unavailable ? 'Retire route not live yet.' : res.error);
      return;
    }
    if (action === 'archive' && target.sessionId) {
      const res = target.archived
        ? await unarchiveSession(target.sessionId)
        : await archiveSession(target.sessionId);
      setNotice(
        res.ok
          ? (target.archived ? 'Conversation unarchived.' : 'Conversation archived.')
          : res.unavailable
            ? 'Archive route not live yet.'
            : res.error,
      );
    }
  };

  const renderWorkerRow = (w: RosterWorker) => (
    <RosterRow
      key={'worker:' + w.runId}
      title={w.title}
      subtitle={w.stepLabel || w.rolePreset}
      status={w.status}
      statusLabel={w.failed ? 'Failed' : w.status === 'waiting_on_you' ? 'Waiting on you' : w.status === 'working' ? 'Working' : 'Idle'}
      failed={w.failed}
      nested
      selected={Boolean(w.directSession && w.directSession === selectedId)}
      onSelect={() => {
        if (w.directSession) onSelect(w.directSession);
        else {
          setDrilldown({
            title: w.title,
            assignmentId: w.assignmentId,
            runId: w.runId,
            agentId: w.parentAgentId,
            failureReason: w.failureReason,
          });
        }
      }}
      onOpenMenu={openMenuAt({
        kind: 'worker',
        id: w.runId,
        label: w.title,
        sessionId: w.directSession ?? w.originSession,
        assignmentId: w.assignmentId,
        runId: w.runId,
        agentId: w.parentAgentId,
        pinned: false,
      })}
    />
  );

  const renderAgentBlock = (agent: RosterAgent) => {
    const isExpanded = Boolean(expandedAgents[agent.id]) || agent.workers.length > 0;
    const extraCount = agent.threads.length;
    const subParts = [agent.workers.length > 0 ? (agent.workers.length + ' worker' + (agent.workers.length === 1 ? '' : 's')) : null].filter(Boolean);
    return (
      <div key={agent.id} className="jg-roster-agent-block">
        <RosterRow
          title={agent.name}
          updatedAt={agent.live.since ?? agent.home?.updatedAt ?? undefined}
          subtitle={subParts.join(' · ') || null}
          status={agent.live.status}
          statusLabel={agent.live.label}
          failed={agent.live.failed}
          pinned={false}
          selected={agent.selected && !agent.threads.some((t) => t.sessionId === selectedId)}
          leading={<AgentBlobAvatar agentId={agent.id} name={agent.name} isPrimary={agent.isLead} size={30} />}
          onSelect={() => openAgentChat(agent)}
          onOpenMenu={openMenuAt({
            kind: agent.isLead ? 'lead' : 'teammate',
            id: agent.id,
            label: agent.name,
            sessionId: agent.home?.sessionId ?? null,
            assignmentId: agent.assignments[0]?.assignmentId ?? null,
            runId: agent.workers[0]?.runId ?? null,
            agentId: agent.id,
            pinned: agent.pinned,
          })}
        />
        {isExpanded && agent.workers.map(renderWorkerRow)}
        {extraCount > 0 ? (
          <div className="jg-roster-branch">
            <button
              type="button"
              className="jg-roster-more-sessions"
              aria-expanded={isExpanded}
              onClick={() => setExpandedAgents((prev) => ({ ...prev, [agent.id]: !isExpanded }))}
            >
              <span className="jg-roster-branch-elbow" aria-hidden="true" />
              <span className="jg-roster-more-label">
                {extraCount} more {extraCount === 1 ? 'session' : 'sessions'}
              </span>
              <ChevronRight
                size={13}
                className={'jg-roster-more-chevron' + (isExpanded ? ' jg-roster-more-chevron--open' : '')}
                aria-hidden="true"
              />
            </button>
            {isExpanded &&
              agent.threads.map((t: RosterThread) => (
                <RosterRow
                  key={'thread:' + t.sessionId}
                  title={t.title}
                  updatedAt={t.updatedAt}
                  subtitle={t.projectId ? (t.projectId.replace(/\/+$/, '').split('/').pop() || t.projectId) : null}
                  status={t.status}
                  statusLabel={t.status === 'waiting_on_you' ? 'Waiting on you' : t.status === 'working' ? 'Working' : ''}
                  pinned={t.pinned}
                  nested
                  selected={t.sessionId === selectedId}
                  onSelect={() => onSelect(t.sessionId)}
                  onOpenMenu={openMenuAt({
                    kind: 'thread',
                    id: t.sessionId,
                    label: t.title,
                    sessionId: t.sessionId,
                    assignmentId: null,
                    runId: null,
                    agentId: t.agentId,
                    pinned: t.pinned,
                  })}
                />
              ))}
          </div>
        ) : null}
      </div>
    );
  };

  const renderGroupRow = (g: RosterGroup) => (
    <RosterRow
      key={'group:' + g.sessionId}
      title={g.title}
      updatedAt={g.updatedAt}
      subtitle={g.memberCount > 0 ? (g.memberCount + ' agents') : null}
      status={g.live.status}
      statusLabel={g.live.label}
      pinned={g.pinned}
      selected={g.sessionId === selectedId}
      leading={<GroupClusterAvatar memberCount={g.memberCount} size={30} />}
      onSelect={() => onSelect(g.sessionId)}
      onOpenMenu={openMenuAt({
        kind: 'group',
        id: g.sessionId,
        label: g.title,
        sessionId: g.sessionId,
        assignmentId: null,
        runId: null,
        agentId: null,
        pinned: g.pinned,
      })}
    />
  );

  const [groupsOpen, setGroupsOpen] = useState(true);
  const [agentsOpen, setAgentsOpen] = useState(true);
  const allAgents = useMemo(() => [roster.lead, ...roster.team], [roster.lead, roster.team]);
  const hasAttention = roster.active.some((item) => item.priority === 'needs_you' || item.priority === 'running');
  const totalFooter = footerCount(roster.footer);
  const showFooter = totalFooter > 0 || Boolean(onLoadArchived);

  return (
    <div className="jg-roster" aria-label="Chat roster">
      {notice ? <p className="jg-roster-notice" role="status">{notice}</p> : null}

      {/* 1. Group chats (Hermes-style collapsible section on top) */}
      {roster.groups.length > 0 ? (
        <section className="jg-roster-section" aria-label="Group chats">
          <div className="jg-roster-section-head">
            <button
              type="button"
              className="jg-roster-section-toggle jg-roster-section-toggle--hermes"
              aria-expanded={groupsOpen}
              onClick={() => setGroupsOpen((v) => !v)}
            >
              <span>Group chats</span>
              <ChevronDown
                size={13}
                className={'jg-roster-caret' + (groupsOpen ? '' : ' jg-roster-caret--folded')}
                aria-hidden="true"
              />
            </button>
            {onNewGroup ? (
              <button
                type="button"
                className="jg-roster-icon-btn jg-roster-group-add"
                aria-label="New group chat"
                title="New group chat"
                onClick={onNewGroup}
              >
                <Plus size={13} aria-hidden="true" />
              </button>
            ) : null}
          </div>
          {groupsOpen ? (
            <div className="jg-roster-list" role="listbox" aria-label="Group chats">
              {roster.groups.map(renderGroupRow)}
            </div>
          ) : null}
        </section>
      ) : null}

      {/* 2. Agents (Hermes-style unified roster: Ares + Alpha + nested "N more sessions >") */}
      <section className="jg-roster-section" aria-label="Agents">
        <div className="jg-roster-section-head">
          <button
            type="button"
            className="jg-roster-section-toggle jg-roster-section-toggle--hermes"
            aria-expanded={agentsOpen}
            onClick={() => setAgentsOpen((v) => !v)}
          >
            <span>Agents</span>
            <ChevronDown
              size={13}
              className={'jg-roster-caret' + (agentsOpen ? '' : ' jg-roster-caret--folded')}
              aria-hidden="true"
            />
          </button>
          {hasAttention ? (
            <button
              type="button"
              className="jg-roster-icon-btn"
              aria-expanded={attentionOpen}
              aria-label="Toggle Active and attention view"
              title="Active and attention view"
              onClick={() => setAttentionOpen((v) => !v)}
            >
              <Eye size={13} aria-hidden="true" />
            </button>
          ) : null}
        </div>
        {attentionOpen ? (
          <RosterAttention
            model={attentionModel}
            onSelectSession={onSelect}
            onSelectProject={setProjectFilter}
            onSeeWork={(entry: AttentionEntry) =>
              setDrilldown({
                title: entry.title,
                assignmentId: entry.assignmentId,
                runId: entry.runId,
                agentId: entry.agentId,
                failureReason: entry.failureReason,
              })
            }
            onClose={() => setAttentionOpen(false)}
          />
        ) : agentsOpen ? (
          <div className="jg-roster-list jg-conversations" role="listbox" aria-label="Agents">
            {allAgents.map(renderAgentBlock)}
          </div>
        ) : null}
      </section>

      {/* 5. Archived and hidden footer */}
      {showFooter ? (
        <section className="jg-roster-section jg-roster-footer" aria-label={ROSTER_SECTION_LABELS.footer}>
          <div className="jg-roster-section-head">
            <button
              type="button"
              className="jg-roster-section-toggle"
              aria-expanded={footerOpen}
              onClick={toggleFooter}
            >
              <ChevronDown
                size={12}
                className={'jg-roster-caret' + (footerOpen ? '' : ' jg-roster-caret--folded')}
                aria-hidden="true"
              />
              <span>{ROSTER_SECTION_LABELS.footer}</span>
              {totalFooter > 0 ? <span className="jg-roster-count">{totalFooter}</span> : null}
            </button>
          </div>
          {footerOpen ? (
            <div className="jg-roster-list" role="listbox" aria-label={ROSTER_SECTION_LABELS.footer}>
              {roster.footer.archived.map((t) => (
                <RosterRow
                  key={'arch:' + t.sessionId}
                  title={t.title} updatedAt={t.updatedAt}
                  subtitle="Archived"
                  status="idle"
                  statusLabel="Archived"
                  selected={t.sessionId === selectedId}
                  onSelect={() => onSelect(t.sessionId)}
                  onOpenMenu={openMenuAt({
                    kind: 'thread',
                    id: t.sessionId,
                    label: t.title,
                    sessionId: t.sessionId,
                    assignmentId: null,
                    runId: null,
                    agentId: t.agentId,
                    pinned: false,
                    archived: true,
                    canPin: false,
                    canRetire: false,
                  })}
                />
              ))}
              {roster.footer.ended.map((t) => (
                <RosterRow
                  key={'ended:' + t.sessionId}
                  title={t.title} updatedAt={t.updatedAt}
                  subtitle=""
                  status="idle"
                  statusLabel={t.lifecycle === 'retired' ? 'Retired' : 'Ended'}
                  selected={t.sessionId === selectedId}
                  onSelect={() => onSelect(t.sessionId)}
                  onOpenMenu={openMenuAt({
                    kind: 'thread',
                    id: t.sessionId,
                    label: t.title,
                    sessionId: t.sessionId,
                    assignmentId: null,
                    runId: null,
                    agentId: t.agentId,
                    pinned: false,
                  })}
                />
              ))}
              {roster.footer.olderThreads.map((t) => (
                <RosterRow
                  key={'older:' + t.sessionId}
                  title={t.title} updatedAt={t.updatedAt}
                  subtitle="Older"
                  status="idle"
                  statusLabel="Idle"
                  selected={t.sessionId === selectedId}
                  onSelect={() => onSelect(t.sessionId)}
                  onOpenMenu={openMenuAt({
                    kind: 'thread',
                    id: t.sessionId,
                    label: t.title,
                    sessionId: t.sessionId,
                    assignmentId: null,
                    runId: null,
                    agentId: t.agentId,
                    pinned: t.pinned,
                  })}
                />
              ))}
              {roster.footer.historicalGroups.map(renderGroupRow)}
              {archiveStatus ? <p className="jg-roster-empty" role="status">{archiveStatus}</p> : null}
              {!archiveStatus && totalFooter === 0 ? (
                <p className="jg-roster-empty" role="status">No archived or hidden chats.</p>
              ) : null}
            </div>
          ) : null}
        </section>
      ) : null}

      {drilldown ? <WorkerDrilldown target={drilldown} onClose={() => setDrilldown(null)} /> : null}
      {menu ? (
        <RosterContextMenu
          target={menu.target}
          x={menu.x}
          y={menu.y}
          onAction={(a, t) => void handleAction(a, t)}
          onClose={() => setMenu(null)}
        />
      ) : null}
    </div>
  );
}
