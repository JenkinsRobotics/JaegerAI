import { ModelSelect } from '../../ui/ModelSelect.tsx';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { BotDmMessage, BotProfileRecord, Gateway } from '../../gateway/types.ts';
import {
  createTeammate,
  listTeammates,
  patchTeammate,
  retireTeammate,
  type TeammateRecord,
} from '../../gateway/agentsManageClient.ts';
import { useLiveWorkFeed } from '../../work/useLiveWorkFeed.ts';
import { ViewEmptyState, ViewErrorState, ViewLoadingState } from '../../ui/ViewState.tsx';
import { IdentityEditor } from '../native-identity.tsx';
import { AgentCharacterPicker } from '../AgentCharacterPicker.tsx';
import { AgentHistory } from '../AgentHistory.tsx';
import { AgentMemoryTab } from '../AgentMemoryTab.tsx';
import { TeamPanel } from '../specialist.tsx';
import { TeammatePermissions } from './TeammatePermissions.tsx';
import {
  deriveTeammateStatus,
  type TeammateFilter,
  type TeammateStatus,
} from './agentsManageModel.ts';

export type { TeammateFilter, TeammateStatus };
type DetailTabId = 'identity' | 'settings' | 'permissions' | 'history' | 'memory' | 'activity' | 'tasks' | 'skills' | 'files' | 'routines' | 'connections';

const DETAILS: readonly { id: DetailTabId; label: string }[] = [
  { id: 'identity', label: 'Identity' },
  { id: 'settings', label: 'Settings' },
  { id: 'permissions', label: 'Permissions' },
  { id: 'history', label: 'History' },
  { id: 'memory', label: 'Memory' },
  { id: 'tasks', label: 'Tasks' },
  { id: 'skills', label: 'Skills' },
  { id: 'files', label: 'Files' },
  { id: 'routines', label: 'Routines' },
  { id: 'connections', label: 'Connections' },
];

export interface TeammateManagerProps {
  control?: 'access' | 'memory';
  intent?: { id: string; serial: number };
  gateway: Gateway;
  go: (dest: string, sessionId?: string) => void;
  refreshSignal?: number;
}

function formatTs(ts: number): string {
  if (!ts) return '';
  const d = new Date(ts > 1e12 ? ts : ts * 1000);
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

export function TeammateManager({ gateway, go, control, intent, refreshSignal = 0 }: TeammateManagerProps) {
  const [teammates, setTeammates] = useState<TeammateRecord[]>([]);
  const [botStatusMap, setBotStatusMap] = useState<Map<string, BotProfileRecord>>(new Map());
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [query, setQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<TeammateFilter>('all');
  const [selectedId, setSelectedId] = useState('');
  const [detailTab, setDetailTab] = useState<DetailTabId>('identity');
  const [dmMessages, setDmMessages] = useState<BotDmMessage[]>([]);
  const [dmLoading, setDmLoading] = useState(false);

  // Single Create Teammate flow state
  const [showCreate, setShowCreate] = useState(false);
  useEffect(() => {
    setShowCreate(intent?.id === 'new');
    if (control) setDetailTab(control === 'access' ? 'permissions' : 'memory');
    else if (intent?.id && intent.id !== 'new') { setDetailTab('identity'); selectTeammate(intent.id); }
  }, [intent, control]);
  const [newName, setNewName] = useState('');
  const [newRole, setNewRole] = useState('');
  const [newInstructions, setNewInstructions] = useState('');
  const [models, setModels] = useState<Awaited<ReturnType<Gateway['listModels']>>>([]);
  useEffect(() => {
    let live = true;
    gateway.listModels().then(rows => { if(live)setModels(rows); }).catch(() => { if(live)setModels([]); });
    return () => { live=false; };
  }, [gateway]);
  const [newModel, setNewModel] = useState('');
  const [busy, setBusy] = useState(false);

  // Settings edit draft
  const [editName, setEditName] = useState('');
  const [editRole, setEditRole] = useState('');
  const [editInstructions, setEditInstructions] = useState('');
  const [editModel, setEditModel] = useState('');
  const [confirmRetire, setConfirmRetire] = useState(false);

  const detailRef = useRef<HTMLElement>(null);
  const { snapshot: liveWork } = useLiveWorkFeed();

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [tmList, botsList] = await Promise.all([
        listTeammates({ includeRunners: true }),
        gateway.listBots ? gateway.listBots({ includeDisabled: true }).catch(() => [] as BotProfileRecord[]) : Promise.resolve([] as BotProfileRecord[]),
      ]);
      setTeammates(tmList);
      setBotStatusMap(new Map(botsList.map((b) => [b.bot_id.toLowerCase(), b])));
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not load Teammates.');
    } finally {
      setLoading(false);
    }
  }, [gateway]);

  useEffect(() => {
    void load();
  }, [load, refreshSignal]);

  const getStatus = useCallback(
    (tm: TeammateRecord) => deriveTeammateStatus(tm, botStatusMap, liveWork),
    [botStatusMap, liveWork],
  );

  const primaryTeammates = useMemo(() => teammates.filter((t) => t.kind !== 'runner'), [teammates]);
  const runnerTeammates = useMemo(() => teammates.filter((t) => t.kind === 'runner'), [teammates]);

  const counts = useMemo(() => {
    let working = 0;
    let waiting_on_you = 0;
    let idle = 0;
    for (const tm of primaryTeammates) {
      const s = getStatus(tm).status;
      if (s === 'working') working += 1;
      else if (s === 'waiting_on_you') waiting_on_you += 1;
      else idle += 1;
    }
    return { all: primaryTeammates.length, working, waiting_on_you, idle };
  }, [primaryTeammates, getStatus]);

  const visibleTeammates = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return primaryTeammates.filter((tm) => {
      if (statusFilter !== 'all' && getStatus(tm).status !== statusFilter) return false;
      if (!needle) return true;
      return `${tm.name} ${tm.callsign} ${tm.role} ${tm.specialty}`.toLowerCase().includes(needle);
    });
  }, [primaryTeammates, query, statusFilter, getStatus]);

  const selected = useMemo(
    () => teammates.find((t) => t.teammate_id === selectedId) || null,
    [teammates, selectedId],
  );

  useEffect(() => {
    if (!selected) return;
    setEditName(selected.name);
    setEditRole(selected.role || selected.specialty);
    setEditInstructions(selected.instructions);
    setEditModel(selected.model_override);
    setConfirmRetire(false);
  }, [selected]);

  useEffect(() => {
    if (!selected || detailTab !== 'history' || !gateway.getBotMessages) return;
    let active = true;
    setDmLoading(true);
    gateway
      .getBotMessages(selected.teammate_id)
      .then((res) => {
        if (active) setDmMessages(Array.isArray(res?.messages) ? res.messages : []);
      })
      .catch(() => {
        if (active) setDmMessages([]);
      })
      .finally(() => {
        if (active) setDmLoading(false);
      });
    return () => {
      active = false;
    };
  }, [selected, detailTab, gateway]);

  function selectTeammate(id: string) {
    setSelectedId(id);
    setNotice('');
    setError('');
    // On compact/Duo viewports, scroll detail into view and move keyboard focus to it.
    requestAnimationFrame(() => {
      const el = detailRef.current;
      if (el) {
        if (typeof el.scrollIntoView === 'function') {
          el.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        }
        el.focus({ preventScroll: true });
      }
    });
  }

  async function handleOpenChat(tm: TeammateRecord) {
    setBusy(true);
    setError('');
    try {
      const nav = gateway.navigation;
      if (nav?.chat) {
        const sess = await nav.chat(tm.teammate_id);
        if (sess?.sessionId) {
          go('chat', sess.sessionId);
          return;
        }
      }
      go('chat', `sess_bot_${tm.teammate_id}`);
    } catch {
      setError(`Could not open chat with ${tm.name}.`);
    } finally {
      setBusy(false);
    }
  }

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    if (!newName.trim() || busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const created = await createTeammate({
        name: newName.trim(),
        role: newRole.trim() || undefined,
        instructions: newInstructions.trim() || undefined,
        model: newModel.trim() || undefined,
      });
      setTeammates((prev) => [...prev.filter((t) => t.teammate_id !== created.teammate_id), created]);
      setShowCreate(false);
      setNewName('');
      setNewRole('');
      setNewInstructions('');
      setNewModel('');
      setNotice(`Created Teammate "${created.name}".`);
      selectTeammate(created.teammate_id);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not create Teammate.');
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveSettings(e: React.FormEvent) {
    e.preventDefault();
    if (!selected || !editName.trim() || busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const updated = await patchTeammate(selected.teammate_id, {
        name: editName.trim(),
        role: editRole.trim(),
        instructions: editInstructions.trim(),
        model: editModel.trim(),
      });
      setTeammates((prev) => prev.map((t) => (t.teammate_id === updated.teammate_id ? updated : t)));
      if (updated.model_override !== editModel.trim()) throw Error('Model change unconfirmed. Refresh to check.');
      setNotice('Teammate settings saved.');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not save settings.');
    } finally {
      setBusy(false);
    }
  }

  async function handleRetire() {
    if (!selected || busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await retireTeammate(selected.teammate_id);
      setTeammates((prev) => prev.filter((t) => t.teammate_id !== selected.teammate_id));
      setSelectedId('');
      setConfirmRetire(false);
      setNotice(`Retired Teammate "${selected.name}". Direct chat history and memory remain preserved.`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not retire Teammate.');
    } finally {
      setBusy(false);
    }
  }

  const selectedBotRecord: BotProfileRecord | undefined = selected
    ? botStatusMap.get(selected.teammate_id.toLowerCase()) || {
        bot_id: selected.teammate_id,
        name: selected.name,
        role: selected.role,
        specialty: selected.specialty,
        instructions: selected.instructions,
        model_override: selected.model_override,
        backend: selected.backend,
        acp_agent: selected.acp_agent,
        use_worktree: selected.use_worktree,
        enabled: selected.enabled,
        approval_level: selected.approval_level,
        is_chief: selected.level === 'lead',
        color: '',
        specialties: [],
        presence: 'idle',
        status_line: selected.role,
        running_agent_id: '',
        pending_questions: [],
        waiting_count: 0,
        message_count: 0,
        last_message: '',
        last_activity_at: 0,
        aliases: selected.aliases,
      }
    : undefined;

  return (
    <div className="jg-agents-form">
      <div className="jg-agents-summary" aria-label="Teammate summary">
        <div className="jg-agents-stat">
          <span className="jg-agents-stat-value">{counts.all}</span>
          <span className="jg-agents-stat-label">Teammates</span>
        </div>
        <div className="jg-agents-stat">
          <span className="jg-agents-stat-value">{counts.working}</span>
          <span className="jg-agents-stat-label">Working</span>
        </div>
        <div className="jg-agents-stat">
          <span className="jg-agents-stat-value">{counts.waiting_on_you}</span>
          <span className="jg-agents-stat-label">Waiting on you</span>
        </div>
        <div className="jg-agents-stat">
          <span className="jg-agents-stat-value">{counts.idle}</span>
          <span className="jg-agents-stat-label">Idle</span>
        </div>
      </div>

      <div className="jg-agents-toolbar">
        <div className="jg-agents-chips" role="group" aria-label="Filter teammates by status">
          {(['all', 'working', 'waiting_on_you', 'idle'] as const).map((key) => {
            const label =
              key === 'all'
                ? 'All'
                : key === 'working'
                  ? 'Working'
                  : key === 'waiting_on_you'
                    ? 'Waiting on you'
                    : 'Idle';
            return (
              <button
                key={key}
                type="button"
                className="jg-agents-chip"
                aria-pressed={statusFilter === key}
                onClick={() => setStatusFilter(key)}
              >
                <span>{label}</span>
                <span>{counts[key]}</span>
              </button>
            );
          })}
        </div>

        <div className="jg-agents-actions">
          <input
            type="search"
            className="jg-agents-search"
            aria-label="Search teammates"
            placeholder="Search teammates…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <button
            type="button"
            className="jg-agents-btn jg-agents-btn-primary"
            onClick={() => setShowCreate((prev) => !prev)}
          >
            {showCreate ? 'Close form' : 'Create Teammate'}
          </button>
        </div>
      </div>

      {showCreate ? (
        <section className="jg-agents-detail" aria-label="Create Teammate">
          <h3>Create Teammate</h3>
          <form className="jg-agents-form" onSubmit={(e) => void handleCreate(e)}>
            <label>
              Name
              <input
                type="text"
                required
                maxLength={80}
                placeholder="e.g. Ares"
                value={newName}
                disabled={busy}
                onChange={(e) => setNewName(e.target.value)}
              />
            </label>
            <label>
              Role
              <input
                type="text"
                maxLength={120}
                placeholder="e.g. Systems engineer"
                value={newRole}
                disabled={busy}
                onChange={(e) => setNewRole(e.target.value)}
              />
            </label>
            <label>
              Instructions
              <textarea
                rows={3}
                placeholder="Working style and responsibilities…"
                value={newInstructions}
                disabled={busy}
                onChange={(e) => setNewInstructions(e.target.value)}
              />
            </label>
            <label>
              Model
              <ModelSelect label="New teammate model" models={models} value={newModel} disabled={busy}
                change={setNewModel} inherit="Use gateway default" />
            </label>
            <div className="jg-agents-actions">
              <button type="submit" className="jg-agents-btn jg-agents-btn-primary" disabled={busy || !newName.trim()}>
                {busy ? 'Creating…' : 'Create Teammate'}
              </button>
              <button type="button" className="jg-agents-btn" disabled={busy} onClick={() => setShowCreate(false)}>
                Cancel
              </button>
            </div>
          </form>
        </section>
      ) : null}

      {notice ? <p role="status">{notice}</p> : null}
      {error ? <ViewErrorState compact title="Teammates" message={error} onRetry={() => void load()} /> : null}
      {loading ? <ViewLoadingState compact title="Loading Teammates…" /> : null}

      <div className="jg-agents-split">
        <div className="jg-agents-list" data-testid="teammates-list">
          {!loading && visibleTeammates.length === 0 ? (
            <ViewEmptyState
              compact
              title="No Teammates match"
              description="Create a Teammate or clear your search filter."
            />
          ) : (
            visibleTeammates.map((tm) => {
              const info = getStatus(tm);
              const statusLabel =
                info.status === 'waiting_on_you'
                  ? 'Waiting on you'
                  : info.status === 'working'
                    ? 'Working'
                    : info.status === 'stalled'
                      ? 'Stalled'
                      : 'Idle';
              return (
                <button
                  key={tm.teammate_id}
                  type="button"
                  className="jg-teammate-card"
                  data-selected={selectedId === tm.teammate_id ? 'true' : 'false'}
                  onClick={() => selectTeammate(tm.teammate_id)}
                >
                  <div className="jg-teammate-card-top">
                    <span className="jg-teammate-name">{tm.callsign || tm.name}</span>
                    <span className="jg-status-badge" data-status={info.status}>
                      {statusLabel}
                    </span>
                  </div>
                  <div className="jg-teammate-role">{tm.role || tm.specialty || 'Teammate'}</div>
                  {info.waitingText ? <div className="jg-teammate-waiting">{info.waitingText}</div> : null}
                  {info.lastMessage ? <div className="jg-teammate-preview">{info.lastMessage}</div> : null}
                </button>
              );
            })
          )}
        </div>

        <section
          ref={detailRef}
          tabIndex={-1}
          className="jg-agents-detail"
          aria-label="Teammate detail"
          data-testid="teammate-detail"
        >
          {!selected ? (
            <ViewEmptyState
              compact
              title="Select a Teammate"
              description="Choose a Teammate to configure identity, permissions, memory, and history."
            />
          ) : (
            <>
              <div className="jg-agents-detail-head">
                <div>
                  <h2>{selected.callsign || selected.name}</h2>
                  <p className="jg-agents-subtitle">{selected.role || selected.specialty}</p>
                </div>
                <div className="jg-agents-actions">
                  <button
                    type="button"
                    className="jg-agents-btn jg-agents-btn-primary"
                    disabled={busy}
                    onClick={() => void handleOpenChat(selected)}
                  >
                    Open chat
                  </button>
                  {selected.level !== 'lead' ? (
                    confirmRetire ? (
                      <>
                        <button
                          type="button"
                          className="jg-agents-btn jg-agents-btn-danger"
                          disabled={busy}
                          onClick={() => void handleRetire()}
                        >
                          Confirm retire
                        </button>
                        <button
                          type="button"
                          className="jg-agents-btn"
                          disabled={busy}
                          onClick={() => setConfirmRetire(false)}
                        >
                          Cancel
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        className="jg-agents-btn jg-agents-btn-danger"
                        disabled={busy}
                        onClick={() => setConfirmRetire(true)}
                      >
                        Retire
                      </button>
                    )
                  ) : null}
                </div>
              </div>

              <select aria-label="Teammate detail" value={detailTab}
                onChange={e => setDetailTab(e.target.value as DetailTabId)}>
                {DETAILS.map(detail => <option key={detail.id} value={detail.id}>{detail.label}</option>)}
              </select>

              {detailTab === 'identity' ? (
                <>
                  <AgentCharacterPicker onOpenHome={() => go('home')} />
                  {gateway.navigation?.agentIdentity ? (
                    <IdentityEditor key={selected.teammate_id} id={selected.teammate_id} request={gateway.navigation.agentIdentity} />
                  ) : null}
                </>
              ) : detailTab === 'settings' ? (
                <form className="jg-agents-form" onSubmit={(e) => void handleSaveSettings(e)}>
                  <label>
                    Name
                    <input value={editName} disabled={busy} onChange={(e) => setEditName(e.target.value)} required />
                  </label>
                  <label>
                    Role
                    <input value={editRole} disabled={busy} onChange={(e) => setEditRole(e.target.value)} />
                  </label>
                  <label>
                    Instructions
                    <textarea rows={4} value={editInstructions} disabled={busy} onChange={(e) => setEditInstructions(e.target.value)} />
                  </label>
                  <label>
                    Model
                    <ModelSelect label="Teammate model" models={models} value={editModel} disabled={busy}
                      change={setEditModel} inherit="Use gateway default" />
                  </label>
                  <div className="jg-agents-actions">
                    <button type="submit" className="jg-agents-btn jg-agents-btn-primary" disabled={busy}>
                      {busy ? 'Saving…' : 'Save settings'}
                    </button>
                  </div>
                </form>
              ) : detailTab === 'permissions' ? (
                <TeammatePermissions
                  teammate={selected}
                  onUpdated={(updated) =>
                    setTeammates((prev) => prev.map((t) => (t.teammate_id === updated.teammate_id ? updated : t)))
                  }
                />
              ) : detailTab === 'history' ? (
                <AgentHistory
                  gateway={gateway}
                  id={selected.teammate_id}
                  name={selected.name}
                  messages={dmMessages}
                  loading={dmLoading}
                  formatTs={formatTs}
                />
              ) : detailTab === 'memory' ? (
                <AgentMemoryTab agentId={selected.teammate_id} agentName={selected.name} />
              ) : selectedBotRecord ? (
                <TeamPanel
                  gateway={gateway}
                  go={go}
                  bot={selectedBotRecord}
                  view={
                    detailTab === 'tasks'
                      ? 'Tasks'
                      : detailTab === 'skills'
                        ? 'Skills'
                        : detailTab === 'files'
                          ? 'Files'
                          : detailTab === 'routines'
                            ? 'Routines'
                            : 'Connections'
                  }
                />
              ) : null}
            </>
          )}
        </section>
      </div>

      {runnerTeammates.length > 0 ? (
        <details className="jg-agents-secondary">
          <summary>Execution runners ({runnerTeammates.length})</summary>
          <div className="jg-agents-list" style={{ marginTop: 10 }}>
            {runnerTeammates.map((r) => (
              <div key={r.teammate_id} className="jg-adapter-row">
                <div>
                  <strong>{r.name}</strong>
                  <div className="jg-agents-subtitle">{r.role || r.backend}</div>
                </div>
                <button type="button" className="jg-agents-btn" onClick={() => selectTeammate(r.teammate_id)}>
                  Configure
                </button>
              </div>
            ))}
          </div>
        </details>
      ) : null}
    </div>
  );
}
