import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, RefreshCw, Square, X } from 'lucide-react';
import type { Gateway, GatewayRunRecord, SubagentRun } from '../gateway/index.ts';
import type { ChatController } from './controller.ts';
import type { ChatState } from './state.ts';
import { useLiveWorkFeed } from '../work/useLiveWorkFeed.ts';
import {
  buildTaskRoster,
  countTaskRoster,
  filterTaskRoster,
  formatTaskDuration,
  groupTaskRoster,
  readReadTaskIds,
  saveReadTaskIds,
  taskKindLabel,
  taskStateLabel,
  workerStage,
  type TaskCard,
  type TaskRosterBucket,
} from './task-roster-model.ts';
import { WorkerTrace } from './WorkerTrace.tsx';
import './task-roster.css';

export type TaskRosterProps = {
  state: ChatState;
  controller: ChatController;
  gateway: Gateway;
  offline: boolean;
  onClose: () => void;
};

export function TaskRoster({ state, controller, gateway, offline, onClose }: TaskRosterProps) {
  const [subagents, setSubagents] = useState<SubagentRun[]>([]);
  const [runs, setRuns] = useState<GatewayRunRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [bucket, setBucket] = useState<'all' | TaskRosterBucket>('all');
  const [scope, setScope] = useState<'session' | 'all'>('session');
  const [query, setQuery] = useState('');
  const [busyId, setBusyId] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [inputOpen, setInputOpen] = useState<Record<string, 'message' | 'resume' | null>>({});
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [readIds, setReadIds] = useState<Set<string>>(() => readReadTaskIds());
  const { snapshot: liveWork } = useLiveWorkFeed();

  const revision = useRef(0);
  const refresh = useCallback(async () => {
    if (offline) return;
    const ticket = ++revision.current;
    setLoading(true);
    setError('');
    try {
      const [subsRes, runsRes] = await Promise.all([
        gateway.listSubagents ? gateway.listSubagents() : Promise.resolve([]),
        gateway.listRuns ? gateway.listRuns({ limit: 40 }) : Promise.resolve([]),
      ]);
      if (ticket !== revision.current) return;
      setSubagents(subsRes);
      setRuns(runsRes);
    } catch (e) {
      if (ticket === revision.current) setError(e instanceof Error ? e.message : 'Could not load background tasks.');
    } finally {
      if (ticket === revision.current) setLoading(false);
    }
  }, [gateway, offline]);

  // Worker snapshots include per-step updates that do not change the work cursor.
  useEffect(() => {
    void refresh();
  }, [refresh, offline, liveWork?.cursor]);

  useEffect(() => {
    if (offline || !subagents.some(s => s.status === 'running' || ['queued','running'].includes(s.review || ''))) return;
    const timer = setTimeout(() => { if (!document.hidden) void refresh(); }, 2500);
    return () => clearTimeout(timer);
  }, [refresh, offline, subagents]);

  const allCards = useMemo(() => buildTaskRoster({ state, subagents, runs, readIds }), [state, subagents, runs, readIds]);
  const scoped = useMemo(() => filterTaskRoster(allCards, { bucket: 'all', scope, query }, state.sessionId),
    [allCards, scope, query, state.sessionId]);
  const counts = useMemo(() => countTaskRoster(scoped), [scoped]);
  const visibleCards = useMemo(() => filterTaskRoster(allCards, { bucket, scope, query }, state.sessionId), [allCards, bucket, scope, query, state.sessionId]);
  const groups = useMemo(() => groupTaskRoster(visibleCards), [visibleCards]);
  const activeSubagents = useMemo(() => visibleCards.filter((c) => c.kind === 'subagent' && c.canStop && c.agentId), [visibleCards]);

  const markRead = (ids: string[]) => {
    if (ids.length === 0) return;
    setReadIds((prev) => {
      const next = new Set(prev);
      for (const id of ids) next.add(id);
      return saveReadTaskIds(next);
    });
  };

  const stopWorker = async (card: TaskCard) => {
    if (!card.worker || !gateway.messageSubagent) throw new Error('Refresh to stop this worker.');
    await gateway.messageSubagent(card.worker.agentId, '', 'abort', card.worker);
  };

  const handleStopAllSubagents = async () => {
    if (!gateway.messageSubagent || activeSubagents.length === 0) return;
    setBusyId('stop-all');
    setNotice('');
    setError('');
    try {
      const results = await Promise.allSettled(activeSubagents.map(stopWorker));
      const failures = results.filter(r => r.status === 'rejected').length;
      await refresh();
      setNotice('Stop requested for ' + (results.length - failures) + ' of ' + results.length + ' workers.');
      if (failures) setError('Some workers changed. Review the latest activity.');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to stop subagents.');
    } finally {
      setBusyId(null);
    }
  };

  const handleCardAction = async (card: TaskCard, action: 'stop' | 'cancel' | 'approve' | 'deny') => {
    setBusyId(card.id);
    setNotice('');
    setError('');
    try {
      if (action === 'approve' && card.requestId) {
        await controller.respond(card.requestId, 'approve');
        setNotice('Approval sent.');
      } else if (action === 'deny' && card.requestId) {
        await controller.respond(card.requestId, 'deny');
        setNotice('Request denied.');
      } else if (action === 'stop' && card.kind === 'turn') {
        await controller.stop();
        setNotice('Stop requested for current turn.');
      } else if (action === 'stop' && card.kind === 'subagent' && card.agentId && gateway.messageSubagent) {
        await stopWorker(card);
        setNotice('Stop requested for ' + card.title + '.');
        await refresh();
      } else if (action === 'cancel' && card.kind === 'run' && card.runId && gateway.cancelRun) {
        await gateway.cancelRun(card.runId);
        setNotice('Cancelled ' + card.title + '.');
        await refresh();
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Action failed.');
    } finally {
      setBusyId(null);
    }
  };

  const handleSubagentTextSubmit = async (card: TaskCard, mode: 'message' | 'resume') => {
    const text = (drafts[card.id] || '').trim();
    if (!text || !card.agentId) return;
    setBusyId(card.id);
    setNotice('');
    setError('');
    try {
      if (mode === 'message' && gateway.messageSubagent) {
        await gateway.messageSubagent(card.agentId, text, 'steer', card.worker);
        setNotice('Sent message to ' + card.title + '.');
      } else if (mode === 'resume' && gateway.resumeSubagent) {
        await gateway.resumeSubagent(card.agentId, text);
        setNotice('Resumed ' + card.title + '.');
      }
      setDrafts((prev) => ({ ...prev, [card.id]: '' }));
      setInputOpen((prev) => ({ ...prev, [card.id]: null }));
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not update subagent.');
    } finally {
      setBusyId(null);
    }
  };

  const renderCard = (card: TaskCard) => {
    const isBusy = busyId === card.id || busyId === 'stop-all';
    const isExpanded = Boolean(expanded[card.id]);
    const openMode = inputOpen[card.id] ?? null;
    const duration = formatTaskDuration(card.startedAt, card.endedAt);
    const metaLine = [
      card.subtitle,
      card.progressText,
      typeof card.steps === 'number' ? card.steps + ' step' + (card.steps === 1 ? '' : 's') : null,
      card.model,
    ].filter(Boolean).join(' · ');

    return (
      <article key={card.id} className="nx-task-card" data-kind={card.kind} data-state={card.state} data-needs-you={card.needsYou || undefined}>
        <div className="nx-task-card-top">
          <div className="nx-task-badges">
            <span className="nx-task-badge">{taskKindLabel(card.kind)}</span>
            <span className="nx-task-badge" data-state={card.state}>{card.worker ? workerStage(card.worker) : taskStateLabel(card.state)}</span>
            {card.readOnly && <span className="nx-task-badge">Read-only</span>}
            {card.unread && <span className="nx-task-unread-dot" title="Unread" aria-label="Unread" />}
          </div>
          {duration && <span className="nx-task-meta">{duration}</span>}
        </div>
        <h4 className="nx-task-title">{card.title}</h4>
        {metaLine && <div className="nx-task-meta">{metaLine}</div>}
        {card.error && <div className="nx-task-error">{card.error}</div>}
        <div className="nx-task-actions">
          {card.kind === 'approval' && card.state === 'waiting_approval' && card.requestId && (
            <>
              <button type="button" className="nx-roster-btn nx-roster-btn-primary" disabled={isBusy || offline} onClick={() => void handleCardAction(card, 'approve')}>Approve</button>
              <button type="button" className="nx-roster-btn nx-roster-btn-danger" disabled={isBusy || offline} onClick={() => void handleCardAction(card, 'deny')}>Deny</button>
            </>
          )}
          {card.kind === 'approval' && card.state === 'waiting_input' && (
            <button type="button" className="nx-roster-btn" onClick={onClose}>Answer in chat</button>
          )}
          {card.canStop && (card.kind === 'turn' || (card.kind === 'subagent' && gateway.messageSubagent)) && (
            <button type="button" className="nx-roster-btn nx-roster-btn-danger" disabled={isBusy || offline} onClick={() => void handleCardAction(card, 'stop')}>
              <Square size={11} aria-hidden="true" /> Stop
            </button>
          )}
          {card.canCancel && card.kind === 'run' && gateway.cancelRun && (
            <button type="button" className="nx-roster-btn nx-roster-btn-danger" disabled={isBusy || offline} onClick={() => void handleCardAction(card, 'cancel')}>Cancel</button>
          )}
          {card.kind === 'subagent' && card.canMessage && gateway.messageSubagent && (
            <button type="button" className="nx-roster-btn" disabled={isBusy || offline} onClick={() => setInputOpen((p) => ({ ...p, [card.id]: openMode === 'message' ? null : 'message' }))}>Steer</button>
          )}
          {card.kind === 'subagent' && card.canResume && gateway.resumeSubagent && (
            <button type="button" className="nx-roster-btn" disabled={isBusy || offline} onClick={() => setInputOpen((p) => ({ ...p, [card.id]: openMode === 'resume' ? null : 'resume' }))}>Resume</button>
          )}
          {card.directSession && card.directSession !== state.sessionId && (
            <button type="button" className="nx-roster-btn" disabled={Boolean(state.pending)} onClick={() => { void controller.selectSession(card.directSession!); onClose(); }}>Open session</button>
          )}
          {card.kind === 'subagent' && (
            <button type="button" className="nx-roster-btn" aria-expanded={isExpanded} onClick={() => setExpanded((p) => ({ ...p, [card.id]: !isExpanded }))}>
              {isExpanded ? <ChevronDown size={12} aria-hidden="true" /> : <ChevronRight size={12} aria-hidden="true" />} Details
            </button>
          )}
          {card.unread && <button type="button" className="nx-roster-btn" onClick={() => markRead([card.id])}>Mark read</button>}
        </div>
        {openMode && (
          <form className="nx-task-inline-form" onSubmit={(e) => { e.preventDefault(); void handleSubagentTextSubmit(card, openMode); }}>
            <input type="text" className="nx-roster-input" placeholder={openMode === 'message' ? 'Steer this subagent…' : 'Prompt to resume subagent…'} value={drafts[card.id] || ''} onChange={(e) => setDrafts((p) => ({ ...p, [card.id]: e.target.value }))} disabled={isBusy || offline} autoFocus />
            <button type="submit" className="nx-roster-btn" disabled={isBusy || offline || !(drafts[card.id] || '').trim()}>Send</button>
          </form>
        )}
        {isExpanded && card.worker && <WorkerTrace run={card.worker} gateway={gateway} />}
      </article>
    );
  };

  const renderSection = (title: string, items: TaskCard[]) => {
    if (items.length === 0) return null;
    return (
      <section className="nx-roster-section" aria-label={title}>
        <div className="nx-roster-section-head"><span>{title}</span><span>{items.length}</span></div>
        {items.map(renderCard)}
      </section>
    );
  };

  return (
    <div className="nx-roster-backdrop" onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="nx-roster-drawer" role="dialog" aria-modal="true" aria-label="Background task roster">
        <header className="nx-roster-head">
          <div className="nx-roster-title-group">
            <h3 className="nx-roster-title">Background tasks</h3>
            <span className="nx-task-badge">{counts.total}</span>
          </div>
          <div className="nx-roster-head-actions">
            {activeSubagents.length > 0 && gateway.messageSubagent && (
              <button type="button" className="nx-roster-btn nx-roster-btn-danger" disabled={busyId === 'stop-all' || offline} onClick={() => void handleStopAllSubagents()}>
                Stop {scope === 'session' ? 'in this chat' : 'across chats'} ({activeSubagents.length})
              </button>
            )}
            {counts.unread > 0 && (
              <button type="button" className="nx-roster-btn" onClick={() => markRead(scoped.filter((c) => c.unread).map((c) => c.id))}>Mark all read</button>
            )}
            <button type="button" className="nx-roster-btn" aria-label="Refresh background tasks" disabled={loading || offline} onClick={() => void refresh()}>
              <RefreshCw size={12} aria-hidden="true" />
            </button>
            <button type="button" className="nx-roster-btn" aria-label="Close background tasks" onClick={onClose}>
              <X size={14} aria-hidden="true" />
            </button>
          </div>
        </header>
        <div className="nx-roster-toolbar">
          <div className="nx-roster-pills" role="group" aria-label="Filter by task state">
            <button type="button" className="nx-roster-pill" aria-pressed={bucket === 'all'} onClick={() => setBucket('all')}>All ({counts.total})</button>
            <button type="button" className="nx-roster-pill" aria-pressed={bucket === 'needs_you'} onClick={() => setBucket('needs_you')}>Needs you ({counts.needsYou})</button>
            <button type="button" className="nx-roster-pill" aria-pressed={bucket === 'active'} onClick={() => setBucket('active')}>Active ({counts.active})</button>
            <button type="button" className="nx-roster-pill" aria-pressed={bucket === 'done'} onClick={() => setBucket('done')}>Done ({counts.done})</button>
          </div>
          <div className="nx-roster-search-row">
            <input type="search" className="nx-roster-input" aria-label="Filter background tasks" placeholder="Filter tasks, subagents, or runs…" value={query} onChange={(e) => setQuery(e.target.value)} />
            {state.sessionId && (
              <button type="button" className="nx-roster-btn" aria-pressed={scope === 'session'} onClick={() => setScope((s) => (s === 'all' ? 'session' : 'all'))}>
                {scope === 'session' ? 'This chat' : 'All chats'}
              </button>
            )}
          </div>
        </div>
        <div className="nx-roster-body">
          {offline && <p className="nx-roster-notice">Offline — showing local chat state only.</p>}
          {error && <p className="nx-roster-notice nx-roster-notice-error" role="alert">{error}</p>}
          {notice && <p className="nx-roster-notice" role="status">{notice}</p>}
          {visibleCards.length === 0 ? (
            <p className="nx-roster-notice">{loading ? 'Loading background tasks…' : 'No background tasks match the current filter.'}</p>
          ) : (
            <>
              {renderSection('Needs you', groups.needsYou)}
              {renderSection('Active', groups.active)}
              {renderSection('Done', groups.done)}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
