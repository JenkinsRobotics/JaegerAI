// Workstream D: Chat roster view (Team layout).
// Layout top-to-bottom: Lead (pinned on top) -> Active (auto, needs-you > running > recent, hidden when empty, project-filterable)
// -> Group chats -> Team (collapsed by default, Workers nested under parent Teammate) -> Archived and hidden footer.
// Collapsible section persistence adapted from AetherStudio/core/ui/src/CollapsibleSidebar.tsx
// (Apache-2.0, Copyright Jonathan Jenkins and Jenkins Robotics).
import { useCallback, useEffect, useMemo, useState } from 'react';
import { ChevronDown, Eye, Plus, Users } from 'lucide-react';
import type { NavigationAgent, SubagentRun } from '../../gateway/types.ts';
import type { AssignmentSummary, RosterSessionSummary } from '../../gateway/rosterTypes.ts';
import {
  archiveSession,
  listAssignments,
  pinSession,
  retireSession,
  unarchiveSession,
} from '../../gateway/rosterClient.ts';
import { useLiveWorkFeed } from '../../work/useLiveWorkFeed.ts';
import { WorkerDrilldown, type WorkerDrilldownTarget } from '../../work/WorkerDrilldown.tsx';
import { AgentBlobAvatar, GroupClusterAvatar } from '../AgentBlobAvatar.tsx';
import {
  buildChatRoster,
  footerCount,
  ROSTER_SECTION_LABELS,
  type RosterActiveItem,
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

const TEAM_STORAGE_KEY = 'jaeger-roster-section-team';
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
  const [archivedLoaded, setArchivedLoaded] = useState(false);
  const [projectFilter, setProjectFilter] = useState<string | null>(null);
  const [attentionOpen, setAttentionOpen] = useState(false);
  const [teamOpen, setTeamOpen] = useState(() => readBoolPref(TEAM_STORAGE_KEY, false));
  const [footerOpen, setFooterOpen] = useState(() => readBoolPref(FOOTER_STORAGE_KEY, false));
  const [expandedAgents, setExpandedAgents] = useState<Record<string, boolean>>({});
  const [pinnedGroups, setPinnedGroups] = useState<Set<string>>(() => readIdSet(GROUP_PINS_KEY));
  const [pinnedAgents, setPinnedAgents] = useState<Set<string>>(() => readIdSet(AGENT_PINS_KEY));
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

  const toggleTeam = () => {
    const next = !teamOpen;
    setTeamOpen(next);
    saveBoolPref(TEAM_STORAGE_KEY, next);
  };

  const toggleFooter = () => {
    const next = !footerOpen;
    setFooterOpen(next);
    saveBoolPref(FOOTER_STORAGE_KEY, next);
    if (next && !archivedLoaded && onLoadArchived) {
      setArchivedLoaded(true);
      void onLoadArchived().then((rows) => {
        setArchivedExtra(rows.map((r) => ({ ...r, archived: true, lifecycle: 'archived' })));
      }).catch(() => { /* degrade gracefully */ });
    }
  };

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
      } else if (target.kind === 'teammate' && target.agentId) {
        setPinnedAgents((prev) => {
          const next = new Set(prev);
          if (nextPinned) next.add(target.agentId!);
          else next.delete(target.agentId!);
          saveIdSet(AGENT_PINS_KEY, next);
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
    const subParts = [agent.role, agent.workers.length > 0 ? (agent.workers.length + ' worker' + (agent.workers.length === 1 ? '' : 's')) : null].filter(Boolean);
    return (
      <div key={agent.id} className="jg-roster-agent-block">
        <RosterRow
          title={agent.name}
          subtitle={subParts.join(' · ') || null}
          status={agent.live.status}
          statusLabel={agent.live.label}
          failed={agent.live.failed}
          pinned={agent.pinned}
          selected={agent.selected}
          expandable={agent.expandable}
          expanded={isExpanded}
          leading={<AgentBlobAvatar agentId={agent.id} name={agent.name} isPrimary={agent.isLead} size={22} />}
          onSelect={() => openAgentChat(agent)}
          onToggleExpand={() => setExpandedAgents((prev) => ({ ...prev, [agent.id]: !isExpanded }))}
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
        {isExpanded &&
          agent.threads.map((t: RosterThread) => (
            <RosterRow
              key={'thread:' + t.sessionId}
              title={t.title}
              subtitle={t.projectId}
              status={t.status}
              statusLabel={t.status === 'waiting_on_you' ? 'Waiting on you' : t.status === 'working' ? 'Working' : 'Idle'}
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
    );
  };

  const renderActiveRow = (item: RosterActiveItem) => (
    <RosterRow
      key={item.key}
      title={item.title}
      subtitle={[item.agentName, item.projectId].filter(Boolean).join(' · ') || null}
      status={item.status}
      statusLabel={item.failed ? 'Failed' : item.status === 'waiting_on_you' ? 'Waiting on you' : item.status === 'working' ? 'Working' : 'Recent'}
      failed={item.failed}
      pinned={item.pinned}
      selected={Boolean(item.sessionId && item.sessionId === selectedId)}
      onSelect={() => {
        if (item.sessionId) onSelect(item.sessionId);
        else {
          setDrilldown({
            title: item.title,
            assignmentId: item.assignmentId,
            runId: item.runId,
            agentId: item.agentId,
            failureReason: item.failureReason,
          });
        }
      }}
      onOpenMenu={openMenuAt({
        kind: 'active',
        id: item.key,
        label: item.title,
        sessionId: item.sessionId,
        assignmentId: item.assignmentId,
        runId: item.runId,
        agentId: item.agentId,
        pinned: item.pinned,
      })}
    />
  );

  const renderGroupRow = (g: RosterGroup) => (
    <RosterRow
      key={'group:' + g.sessionId}
      title={g.title}
      subtitle={g.memberCount > 0 ? (g.memberCount + ' members') : null}
      status={g.live.status}
      statusLabel={g.live.label}
      pinned={g.pinned}
      selected={g.sessionId === selectedId}
      leading={<GroupClusterAvatar memberCount={g.memberCount} size={22} />}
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

  const totalFooter = footerCount(roster.footer);
  const showFooter = totalFooter > 0 || Boolean(onLoadArchived);

  return (
    <div className="jg-roster" aria-label="Chat roster">
      {notice ? <p className="jg-roster-notice" role="status">{notice}</p> : null}

      {/* 1. Lead (dispatcher) pinned on top */}
      <section className="jg-roster-section" aria-label={ROSTER_SECTION_LABELS.lead}>
        <div className="jg-roster-list" role="listbox" aria-label={ROSTER_SECTION_LABELS.lead}>
          {renderAgentBlock(roster.lead)}
        </div>
      </section>

      {/* 2. Active (automatic, ordered needs-you > running > recent, hidden when empty, project-filterable) */}
      {(roster.active.length > 0 || attentionOpen) ? (
        <section className="jg-roster-section" aria-label={ROSTER_SECTION_LABELS.active}>
          <div className="jg-roster-section-head">
            <span className="jg-roster-section-toggle">
              <span>{ROSTER_SECTION_LABELS.active}</span>
              <span className="jg-roster-count">{roster.active.length}</span>
            </span>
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
          </div>
          {roster.projects.length > 0 ? (
            <div className="jg-roster-chips" role="group" aria-label="Filter active items by project">
              <button
                type="button"
                className={'jg-roster-chip' + (!projectFilter ? ' jg-roster-chip--active' : '')}
                aria-pressed={!projectFilter}
                onClick={() => setProjectFilter(null)}
              >
                All
              </button>
              {roster.projects.map((p) => {
                const shortLabel = p.replace(/\/+$/, '').split('/').pop() || p;
                return (
                  <button
                    key={p}
                    type="button"
                    className={'jg-roster-chip' + (projectFilter === p ? ' jg-roster-chip--active' : '')}
                    aria-pressed={projectFilter === p}
                    title={p}
                    onClick={() => setProjectFilter(projectFilter === p ? null : p)}
                  >
                    {shortLabel}
                  </button>
                );
              })}
            </div>
          ) : null}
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
          ) : (
            <div className="jg-roster-list" role="listbox" aria-label={ROSTER_SECTION_LABELS.active}>
              {roster.active.map(renderActiveRow)}
            </div>
          )}
        </section>
      ) : null}

      {/* 3. Group chats (visible at top level, with separate New group chat action) */}
      {(roster.groups.length > 0 || onNewGroup) ? (
        <section className="jg-roster-section" aria-label={ROSTER_SECTION_LABELS.groups}>
          <div className="jg-roster-section-head">
            <span className="jg-roster-section-toggle">
              <Users size={12} aria-hidden="true" />
              <span>{ROSTER_SECTION_LABELS.groups}</span>
              {roster.groups.length > 0 ? <span className="jg-roster-count">{roster.groups.length}</span> : null}
            </span>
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
          {roster.groups.length > 0 ? (
            <div className="jg-roster-list" role="listbox" aria-label={ROSTER_SECTION_LABELS.groups}>
              {roster.groups.map(renderGroupRow)}
            </div>
          ) : null}
        </section>
      ) : null}

      {/* 4. Team (collapsed by default, with Workers nested under each Teammate) */}
      {roster.team.length > 0 ? (
        <section className="jg-roster-section" aria-label={ROSTER_SECTION_LABELS.team}>
          <div className="jg-roster-section-head">
            <button
              type="button"
              className="jg-roster-section-toggle"
              aria-expanded={teamOpen}
              onClick={toggleTeam}
            >
              <ChevronDown
                size={12}
                className={'jg-roster-caret' + (teamOpen ? '' : ' jg-roster-caret--folded')}
                aria-hidden="true"
              />
              <span>{ROSTER_SECTION_LABELS.team}</span>
              <span className="jg-roster-count">{roster.team.length}</span>
            </button>
          </div>
          {teamOpen ? (
            <div className="jg-roster-list" role="listbox" aria-label={ROSTER_SECTION_LABELS.team}>
              {roster.team.map(renderAgentBlock)}
            </div>
          ) : null}
        </section>
      ) : null}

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
                  title={t.title}
                  subtitle=""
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
                  })}
                />
              ))}
              {roster.footer.ended.map((t) => (
                <RosterRow
                  key={'ended:' + t.sessionId}
                  title={t.title}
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
                  title={t.title}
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
              {totalFooter === 0 ? (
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
