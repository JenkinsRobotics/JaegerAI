import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  Bot,
  CheckCircle2,
  Clock,
  Cpu,
  MapPin,
  Maximize2,
  MessageSquare,
  Pause,
  Play,
  Plus,
  ScrollText,
  Send,
  Settings2,
  Square,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import './live-office.css';
import { OfficeScene } from './office/OfficeScene';
import { OfficeMotionEditor, useOfficeCustomization } from './office/OfficeCustomization';
import {
  useSceneDesks,
  useOfficeMotion,
  type Activity as SceneActivity,
  type MotionMode,
} from './office/useSceneDesks';
import { LABELS, type ActorMotion } from './office/behavior';
import { makeFloor, orderFor, selectHandoff, type OfficePresence, type TablePosition } from './office/floor';
import { renderStyleOf, type RenderStyle } from './office/illustration';
import { officeActorKey } from './office/floorActors';
import { hasObservatoryOfficer, OFFICE_THEMES, officeThemeOf, type OfficeTheme } from './office/theme';

type QueuePreview = {
  itemId: string;
  title: string;
  state: string;
  humanStatus: string;
};

type RecentOutput = {
  title: string;
  summary: string;
  status: string;
  at: number;
  verification?: string;
  verifiedFiles?: string[];
};

type RosterDesk = {
  id: string;
  botId: string;
  name: string;
  role: string;
  zone: 'command' | 'engineering' | 'research' | 'studio';
  state: 'working' | 'check_back' | 'needs_you' | 'up_next' | 'idle' | 'estop';
  statusLabel: string;
  currentTask: string;
  agentId: string;
  boardItemId: string;
  question: string;
  laterNote: string;
  steps: number;
  startedAt: number;
  model: string;
  upNext: QueuePreview[];
  recentOutputs: RecentOutput[];
};

type ActivityItem = {
  id: string;
  timestamp: number;
  agentName: string;
  kind: string;
  summary: string;
};

type OfficePayload = {
  officePresence?: OfficePresence;
  activePresetId?: string | null;
  agents?: SceneActivity[];
  rosterDesks?: RosterDesk[];
  activityFeed?: ActivityItem[];
  activeSubagents?: number;
  pendingApprovals?: number;
  estopActive?: boolean;
  autonomyEnabled?: boolean;
  minecraftConnected?: boolean;
  minecraftSummary?: string;
  droidAwake?: boolean;
  updatedAt?: number;
};

type SysMonSnapshot = {
  current?: {
    cpu_pct?: number;
    gpu_utilization_pct?: number;
    ram_used_pct?: number;
    ram_used_gb?: number;
    ram_total_gb?: number;
    swap_used_gb?: number;
    pressure_level?: string;
  };
};

/** Specialist room names and current activity destinations are separate labels. */
const ROOM_NAMES: Record<string, string> = {
  jaeger: 'Command HQ',
  chief: 'Command HQ',
  coder: 'Coding Lab',
  ops: 'GPU & Fleet Ops',
  researcher: 'Research Library',
  creator: 'Media Studio',
};
const DESTINATION_NAMES: Record<string, string> = {
  desk: 'Workstation', library: 'Library', lounge: 'Break room', quiet: 'Quiet room',
  meeting: 'Meeting table', front: 'Desk entrance', rest: 'Break room', shelf: 'Library',
};

function relTime(ts?: number): string {
  if (!ts) return '—';
  const diff = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

export function LiveOffice({
  onOpenChat,
  onOpenWork,
  onOpenLogs,
}: {
  onOpenChat: () => void;
  onOpenWork: () => void;
  onOpenLogs: () => void;
}) {
  const [tablePosition, setTablePosition] = useState<TablePosition>(() => {
    try { return localStorage.getItem('jaeger.office.meeting-table') === 'east' ? 'east' : 'center'; }
    catch { return 'center'; }
  });
  const [renderStyle, setRenderStyle] = useState<RenderStyle>(() => {
    try { return renderStyleOf(localStorage.getItem('jaeger.office.render-style')); }
    catch { return 'standard'; }
  });
  const [theme, setTheme] = useState<OfficeTheme>(() => {
    try { return officeThemeOf(localStorage.getItem('jaeger.office.theme')); }
    catch { return 'studio'; }
  });
  const motions = useRef(new Map<string, ActorMotion>());
  const [office, setOffice] = useState<OfficePayload | null>(null);
  const [lastSeen, setLastSeen] = useState(0);
  const [motion, setMotion] = useOfficeMotion();
  const [sysmon, setSysmon] = useState<SysMonSnapshot | null>(null);
  const [selectedId, setSelectedId] = useState<string>(() => {
    try { return localStorage.getItem('jaeger.office.selected-agent') || 'jaeger'; }
    catch { return 'jaeger'; }
  });
  const settings = useRef<HTMLDetailsElement>(null);
  const [zoom, setZoom] = useState<number>(1);
  const [quickTaskOpen, setQuickTaskOpen] = useState<boolean>(false);
  const [quickTaskText, setQuickTaskText] = useState<string>('');
  const [quickTaskBot, setQuickTaskBot] = useState<string>('');
  const [steerText, setSteerText] = useState<string>('');
  const [answerText, setAnswerText] = useState<string>('');
  const [assignText, setAssignText] = useState<string>('');
  const [busy, setBusy] = useState<boolean>(false);
  const [notice, setNotice] = useState<string>('');
  const [refresh, setRefresh] = useState<number>(0);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      const [offRes, monRes] = await Promise.allSettled([
        fetch('/v1/office/state', {
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(6000)]),
          cache: 'no-store',
        }).then((r) => (r.ok ? r.json() : null)),
        fetch('/v1/system/monitor', {
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(6000)]),
          cache: 'no-store',
        }).then((r) => (r.ok ? r.json() : null)),
      ]);
      if (controller.signal.aborted) return;
      if (offRes.status === 'fulfilled' && offRes.value) {
        setOffice(offRes.value as OfficePayload);
        setLastSeen(Date.now());
      } else setLastSeen(0);
      if (monRes.status === 'fulfilled' && monRes.value) setSysmon(monRes.value as SysMonSnapshot);
      timer = setTimeout(poll, 3500);
    };
    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [refresh]);

  const desks = useMemo<RosterDesk[]>(() => office?.rosterDesks || [], [office]);
  const { sceneDesks, connected } = useSceneDesks(desks, office?.agents, lastSeen);
  const config = useOfficeCustomization(office?.activePresetId, connected);
  const rosterKey = JSON.stringify(desks.map((desk) => desk.id).sort());
  const floor = useMemo(() => makeFloor(JSON.parse(rosterKey) as string[], tablePosition), [rosterKey, tablePosition]);
  const handoff = connected ? selectHandoff(sceneDesks, office?.officePresence ?? {}, Date.now() / 1000) : undefined;
  const sceneOptions = { style: renderStyle, theme, rules: config.rules, motions: motions.current, floor, handoff };
  useEffect(() => {
    const activeKeys = new Set(sceneDesks.map(officeActorKey));
    for (const key of motions.current.keys()) if (!activeKeys.has(key)) motions.current.delete(key);
  }, [sceneDesks]);
  const selected = useMemo(() => desks.find((d) => d.id === selectedId) || desks[0] || null, [desks, selectedId]);

  const selectDesk = useCallback((desk: RosterDesk) => {
    setSelectedId(desk.id);
    try { localStorage.setItem('jaeger.office.selected-agent', desk.id); } catch { /* storage unavailable */ }
    setSteerText('');
    setAnswerText('');
    setAssignText('');
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (e.key === 'Escape') {
        if (settings.current?.open) {
          settings.current.open = false;
          settings.current.querySelector('summary')?.focus();
        }
        setQuickTaskOpen(false);
        return;
      }
      const num = Number(e.key);
      if (!e.metaKey && !e.ctrlKey && !e.altKey && num >= 1 && num <= Math.min(desks.length, 9)) selectDesk(desks[num - 1]);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [desks, selectDesk]);

  const workingDesks = sceneDesks.filter((d) => ['typing', 'thinking', 'researching'].includes(d.sceneAction));
  const needsCount = desks.filter((d) => d.state === 'needs_you').length;
  const checkBackCount = desks.filter((d) => d.state === 'check_back').length;
  const chiefDesk = desks.find((d) => d.id === 'jaeger');
  const upNextAll = chiefDesk?.upNext || [];
  const feedItems = office?.activityFeed || [];

  async function toggleAutonomy() {
    if (busy || !office) return;
    setBusy(true);
    try {
      await fetch('/v1/cognition/autonomy', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: !office.autonomyEnabled }),
      });
      setNotice(office.autonomyEnabled ? 'Autonomy paused.' : 'Autonomy resumed.');
      setRefresh((n) => n + 1);
    } finally {
      setBusy(false);
    }
  }

  async function submitTask(title: string, forBot: string) {
    const clean = title.trim();
    if (!clean || busy) return;
    setBusy(true);
    setNotice('');
    try {
      const r = await fetch('/v1/autonomy/board/items', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: clean,
          brief: clean,
          for_bot: forBot,
          priority: 1,
        }),
      });
      const body = await r.json().catch(() => ({}));
      if (!r.ok || !body.ok) throw new Error(body.error || 'Could not queue task');
      setNotice(`Dispatched "${clean.slice(0, 56)}"${forBot ? ` to @${forBot}` : ''}.`);
      setQuickTaskText('');
      setAssignText('');
      setQuickTaskOpen(false);
      setRefresh((n) => n + 1);
    } catch (err) {
      setNotice((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function steerActive(kind: 'steer' | 'abort') {
    if (!selected?.agentId || busy) return;
    if (kind === 'steer' && !steerText.trim()) return;
    setBusy(true);
    try {
      const r = await fetch(`/v1/autonomy/subagents/${encodeURIComponent(selected.agentId)}/message`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          message: kind === 'abort' ? 'Stopped from Live Office' : steerText.trim(),
          kind,
        }),
      });
      if (r.ok) {
        setNotice(kind === 'abort' ? `Stopped ${selected.name}.` : `Sent live instruction to ${selected.name}.`);
        setSteerText('');
        setRefresh((n) => n + 1);
      }
    } finally {
      setBusy(false);
    }
  }

  async function answerBlocked() {
    if (!selected?.boardItemId || !answerText.trim() || busy) return;
    setBusy(true);
    try {
      const r = await fetch(`/v1/autonomy/board/items/${encodeURIComponent(selected.boardItemId)}/move`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ move: 'answer', text: answerText.trim() }),
      });
      if (r.ok) {
        setNotice(`Answered — ${selected.name} resumed immediately.`);
        setAnswerText('');
        setRefresh((n) => n + 1);
      }
    } finally {
      setBusy(false);
    }
  }

  const curSys = sysmon?.current;

  /** Shared floor stays mounted independently of the selected agent. */
  const hqStageWidget = (
    <section className="lo-widget lo-hq-widget" aria-label="Office floor plan">
      <div className="lo-widget-head">
        <div className="lo-widget-title">
          <MapPin size={15} aria-hidden="true" />
          <span>Office floor plan</span>
          <span className="lo-muted-tag">{theme === 'observatory' ? OFFICE_THEMES[theme].label : renderStyle === 'illustrated' ? 'Original room art' : 'Connected floor'}</span>
        </div>
        {renderStyle !== 'illustrated' && <label className="lo-motion">Meeting table
          <select value={tablePosition} onChange={(event) => {
            const next = event.target.value === 'east' ? 'east' : 'center';
            setTablePosition(next);
            try { localStorage.setItem('jaeger.office.meeting-table', next); } catch { /* storage unavailable */ }
          }}>
            <option value="center">Center</option>
            <option value="east">East alcove</option>
          </select>
        </label>}
        {renderStyle !== 'illustrated' && renderStyle !== 'sprites' && <div className="lo-zoom-inline">
          <button
            type="button"
            className="lo-icon-btn"
            aria-label="Zoom out"
            onClick={() => setZoom((z) => Math.max(0.9, Number((z - 0.1).toFixed(2))))}
          >
            <ZoomOut size={14} aria-hidden="true" />
          </button>
          <button type="button" className="lo-zoom-label" onClick={() => setZoom(1)}>
            {Math.round(zoom * 100)}%
          </button>
          <button
            type="button"
            className="lo-icon-btn"
            aria-label="Zoom in"
            onClick={() => setZoom((z) => Math.min(1.3, Number((z + 0.1).toFixed(2))))}
          >
            <ZoomIn size={14} aria-hidden="true" />
          </button>
          <button type="button" className="lo-icon-btn" aria-label="Reset zoom" onClick={() => setZoom(1)}>
            <Maximize2 size={13} aria-hidden="true" />
          </button>
        </div>}
      </div>

      <div className="lo-hq-frame">
        <div className="lo-hq-stage" style={{ transform: ['standard', 'pixel'].includes(renderStyle) && zoom !== 1 ? `scale(${zoom})` : undefined }}>
          <OfficeScene
            {...sceneOptions}
            desks={sceneDesks}
            mode={motion}
            selectedId={selected?.id}
            onSelect={(id) => {
              const desk = desks.find((d) => d.id === id);
              if (desk) selectDesk(desk);
            }}
          />
        </div>
      </div>
    </section>
  );

  const agentStrip = (
    <section className="lo-agents" aria-label="Office agents">
      <h2>Agents</h2>
      <div className="lo-agent-strip">
        {desks.map((desk, idx) => {
          const sceneDesk = sceneDesks.find((item) => item.id === desk.id);
          const action = sceneDesk?.sceneAction ?? 'offline';
          const destination = connected && !['offline', 'stopped'].includes(action) && sceneDesk
            ? DESTINATION_NAMES[orderFor(floor, sceneDesk, config.rules, handoff).destination] : undefined;
          const unread = connected ? office?.officePresence?.unread?.[desk.id] : undefined;
          return (
            <button key={desk.id} type="button" onClick={() => selectDesk(desk)} aria-pressed={desk.id === selected?.id}
              className="lo-agent-choice" data-action={action}>
              <span className="lo-agent-choice-name"><span className={`lo-dot state-${desk.state}`} aria-hidden="true" />
                <strong>{desk.name}</strong>{idx < 9 && <kbd className="lo-kbd" aria-hidden="true">{idx + 1}</kbd>}
              </span>
              <small>{LABELS[action]}</small>
              {(destination || unread) && <small>{[destination, unread ? `${unread} unread` : ''].filter(Boolean).join(' · ')}</small>}
            </button>
          );
        })}
        {!desks.length && <p className="lo-empty">Connecting to the agent roster…</p>}
      </div>
    </section>
  );

  const telemetry = (
    <div className="lo-office-telemetry">
      {/* Live Mac & Fleet Telemetry Widget */}
      <article className="lo-widget lo-sys-widget">
        <div className="lo-widget-head">
          <div className="lo-widget-title">
            <Activity size={15} aria-hidden="true" />
            <span>Host &amp; Fleet Pulse</span>
          </div>
          <span className="lo-muted-tag">{curSys?.pressure_level || 'live'}</span>
        </div>
        <div className="lo-meter-stack">
          <div className="lo-meter-row">
            <span>CPU</span>
            <div className="lo-meter-bar">
              <div
                style={{
                  width: `${Math.min(100, Math.round(curSys?.cpu_pct || 0))}%`,
                }}
              />
            </div>
            <b>{Math.round(curSys?.cpu_pct || 0)}%</b>
          </div>
          <div className="lo-meter-row">
            <span>Apple GPU</span>
            <div className="lo-meter-bar">
              <div
                style={{
                  width: `${Math.min(100, Math.round(curSys?.gpu_utilization_pct || 0))}%`,
                }}
              />
            </div>
            <b>{Math.round(curSys?.gpu_utilization_pct || 0)}%</b>
          </div>
          <div className="lo-meter-row">
            <span>Unified RAM</span>
            <div className="lo-meter-bar">
              <div
                style={{
                  width: `${Math.min(100, Math.round(curSys?.ram_used_pct || 0))}%`,
                }}
              />
            </div>
            <b>{Math.round(curSys?.ram_used_pct || 0)}%</b>
          </div>
        </div>
        <div className="lo-env-row">
          <span className="lo-metric-chip">Droid: {office?.droidAwake ? 'Awake' : 'Parked'}</span>
          <span className="lo-metric-chip">Minecraft: {office?.minecraftConnected ? 'Live' : 'Standby'}</span>
          {curSys?.swap_used_gb !== undefined && (
            <span className="lo-metric-chip">Swap {curSys.swap_used_gb.toFixed(1)}G</span>
          )}
        </div>
      </article>

      {/* Live Queue & Internal Bus Widget */}
      <article className="lo-widget lo-feed-widget">
        <div className="lo-widget-head">
          <div className="lo-widget-title">
            <ScrollText size={15} aria-hidden="true" />
            <span>Live Studio Feed</span>
          </div>
          <button type="button" className="lo-link-btn" onClick={onOpenLogs}>
            All Logs →
          </button>
        </div>
        {feedItems.length === 0 ? (
          <p className="lo-empty">Quiet studio — dispatches and specialist completions stream here.</p>
        ) : (
          <ul className="lo-mini-feed">
            {feedItems.slice(0, 5).map((ev) => (
              <li key={ev.id}>
                <span className="lo-feed-who">{ev.agentName}</span>
                <span className="lo-feed-txt">{ev.summary}</span>
                <time>{relTime(ev.timestamp)}</time>
              </li>
            ))}
          </ul>
        )}
      </article>
    </div>
  );

  const inspectorBody = selected ? (
    <div className="lo-inspector-inner" data-agent={selected.id}>
      <h2 className="lo-inspector-title">Selected agent</h2>
      <div className="lo-detail-card">
        <div className="lo-inspector-hero">
          <OfficeScene
            {...sceneOptions}
            desks={sceneDesks.filter((d) => d.id === selected.id)}
            mode={motion}
            compact
          />
          <div className="lo-lab-scrim" />
          <span className={`lo-pill overlay state-${selected.state}`}>
            <span className={`lo-dot state-${selected.state}`} aria-hidden="true" />
            {LABELS[sceneDesks.find((desk) => desk.id === selected.id)?.sceneAction ?? 'offline']}
          </span>
          <div className="lo-lab-caption">
            <h3>{selected.name}</h3>
            <p>{hasObservatoryOfficer(theme, selected.botId) ? 'Observatory archivist' : ROOM_NAMES[selected.botId] || selected.role}</p>
          </div>
        </div>

        <div className="lo-detail-body">
          {ROOM_NAMES[selected.botId] && selected.role && <p className="lo-selected-role">{selected.role}</p>}
          <div className="lo-meta-chips">
            <span>
              <Cpu size={12} aria-hidden="true" /> {selected.model || 'JEV Hybrid'}
            </span>
            {selected.steps > 0 && <span>{selected.steps} steps</span>}
            {selected.state === 'working' && <span>active {relTime(selected.startedAt)}</span>}
          </div>

          <div className="lo-current-box">
            <span className="lo-eyebrow">Current Focus</span>
            <p>{selected.currentTask || 'No active task'}</p>
          </div>

          {selected.laterNote && (
            <div className="lo-current-box">
              <span className="lo-eyebrow">
                <Clock size={11} aria-hidden="true" /> Scheduled Check-Back
              </span>
              <p>{selected.laterNote}</p>
            </div>
          )}

          {selected.state === 'needs_you' && selected.boardItemId && (
            <form
              className="lo-action-form needs-you"
              onSubmit={(e) => {
                e.preventDefault();
                void answerBlocked();
              }}
            >
              <span className="lo-eyebrow">Question for You</span>
              <p className="lo-question-text">{selected.question || 'Input needed to continue.'}</p>
              <div className="lo-inline-row">
                <input
                  aria-label={`Answer ${selected.name}`}
                  placeholder="Type your answer to resume…"
                  value={answerText}
                  onChange={(e) => setAnswerText(e.target.value)}
                />
                <button type="submit" className="lo-btn primary" disabled={busy || !answerText.trim()}>
                  <Send size={13} aria-hidden="true" /> Answer
                </button>
              </div>
            </form>
          )}

          {selected.state === 'working' && selected.agentId && (
            <form
              className="lo-action-form"
              onSubmit={(e) => {
                e.preventDefault();
                void steerActive('steer');
              }}
            >
              <span className="lo-eyebrow">Live Mid-Run Steering</span>
              <div className="lo-inline-row">
                <input
                  aria-label={`Steer ${selected.name}`}
                  placeholder={`Steer ${selected.name} mid-run…`}
                  value={steerText}
                  onChange={(e) => setSteerText(e.target.value)}
                />
                <button type="submit" className="lo-btn" disabled={busy || !steerText.trim()}>
                  <Send size={13} aria-hidden="true" /> Steer
                </button>
                <button
                  type="button"
                  className="lo-btn danger"
                  aria-label={`Stop ${selected.name}`}
                  onClick={() => void steerActive('abort')}
                >
                  <Square size={12} aria-hidden="true" />
                </button>
              </div>
            </form>
          )}

          {selected.botId !== 'chief' && selected.state !== 'working' && selected.state !== 'needs_you' && (
            <form
              className="lo-action-form"
              onSubmit={(e) => {
                e.preventDefault();
                void submitTask(assignText, selected.botId);
              }}
            >
              <span className="lo-eyebrow">Assign Directly to {selected.name}</span>
              <div className="lo-inline-row">
                <input
                  aria-label={`Assign task to ${selected.name}`}
                  placeholder={`Give ${selected.name} a task…`}
                  value={assignText}
                  onChange={(e) => setAssignText(e.target.value)}
                />
                <button type="submit" className="lo-btn primary" disabled={busy || !assignText.trim()}>
                  <Plus size={13} aria-hidden="true" /> Run
                </button>
              </div>
            </form>
          )}

          <div className="lo-footer-actions">
            {selected.botId === 'chief' ? (
              <button type="button" className="lo-btn primary" onClick={onOpenChat}>
                <MessageSquare size={13} aria-hidden="true" /> Open Chat
              </button>
            ) : (
              <button type="button" className="lo-btn" onClick={onOpenWork}>
                <Bot size={13} aria-hidden="true" /> Full Queue
              </button>
            )}
            <button type="button" className="lo-btn" onClick={onOpenLogs}>
              <ScrollText size={13} aria-hidden="true" /> Agent Logs
            </button>
          </div>
        </div>
      </div>

      {selected.upNext.length > 0 && (
        <div className="lo-sub-list">
          <span className="lo-eyebrow">Up Next ({selected.upNext.length})</span>
          <ul>
            {selected.upNext.map((it) => (
              <li key={it.itemId}>
                <span className="lo-dot state-up_next" aria-hidden="true" />
                <span>{it.title}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {selected.recentOutputs.length > 0 && (
        <div className="lo-sub-list">
          <span className="lo-eyebrow">Recent results</span>
          <ul>
            {selected.recentOutputs.map((out, i) => (
              <li key={i} className="lo-recent-item">
                <div className="lo-recent-top">
                  {out.verification === 'verified' && <CheckCircle2 size={12} aria-hidden="true" />}
                  <strong>{out.title}</strong>
                  <time>{relTime(out.at)}</time>
                </div>
                <p>{out.verification === 'verified' ? 'Files verified'
                  : out.status === 'failed' ? 'Failed'
                  : out.status === 'cancelled' ? 'Cancelled'
                  : 'Not independently verified'}</p>
                {Boolean(out.verifiedFiles?.length) && <p>{out.verifiedFiles?.join(', ')}</p>}
                {out.summary && <p>{out.summary}</p>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  ) : (
    <div className="lo-inspector-inner">
      <p className="lo-empty">Connecting to Live Office…</p>
    </div>
  );

  return (
    <div className="lo-shell">
      <header className="lo-topbar">
        <div className="lo-summary-pills">
          <h1 className="lo-workspace-title">Live Office</h1>
          <span className={`lo-summary-chip${workingDesks.length > 0 ? ' live' : ''}`}>
            <span className={`lo-dot ${workingDesks.length > 0 ? 'state-working' : 'state-idle'}`} aria-hidden="true" />
            {workingDesks.length} working
          </span>
          {needsCount > 0 && <span className="lo-summary-chip warn">{needsCount} needs you</span>}
          {checkBackCount > 0 && <span className="lo-summary-chip">{checkBackCount} check-back</span>}
          <span className="lo-summary-chip">{upNextAll.length} up next</span>
        </div>

        <div className="lo-top-actions">
          <label className="lo-motion">View
            <select aria-label="Render style" value={renderStyle} onChange={(e) => {
              const style = renderStyleOf(e.target.value);
              setRenderStyle(style);
              try { localStorage.setItem('jaeger.office.render-style', style); } catch { /* storage unavailable */ }
            }}>
              <option value="standard">3D</option>
              <option value="sprites">Sprite Floor (2D)</option>
              <option value="illustrated">Illustrated (2D)</option>
              <option value="pixel">Pixel (3D)</option>
            </select>
          </label>
          <label className="lo-motion lo-theme-select">Theme
            <select aria-label="Office theme" value={theme} onChange={(event) => {
              const next = officeThemeOf(event.target.value);
              setTheme(next);
              try { localStorage.setItem('jaeger.office.theme', next); } catch { /* storage unavailable */ }
            }}>
              {Object.entries(OFFICE_THEMES).map(([id, item]) => <option key={id} value={id}>{item.label}</option>)}
            </select>
          </label>
          <details ref={settings} className="lo-office-settings">
            <summary className="lo-btn"><Settings2 size={14} aria-hidden="true" /> Settings</summary>
            <div className="lo-settings-panel">
              <div className="lo-settings-row">
                <label className="lo-motion">Motion
                  <select aria-label="Office motion" value={motion} onChange={(e) => setMotion(e.target.value as MotionMode)}>
                    <option value="auto">Automatic</option>
                    <option value="reduced">Reduced</option>
                    <option value="off">Off</option>
                  </select>
                </label>
                <button type="button" className="lo-btn" disabled={busy || !office} onClick={() => void toggleAutonomy()}>
                  {office?.autonomyEnabled
                    ? <><Pause size={13} aria-hidden="true" /> Pause autonomy</>
                    : <><Play size={13} aria-hidden="true" /> Resume autonomy</>}
                </button>
              </div>
              <OfficeMotionEditor desks={desks} config={config} />
            </div>
          </details>
          <button type="button" className="lo-btn primary" onClick={() => setQuickTaskOpen((v) => !v)}>
            <Plus size={14} aria-hidden="true" /> New Task
          </button>
        </div>
      </header>

      {!connected && office && (
        <p className="lo-connection-note" role="status">
          Office connection lost · showing the last reported state. Scenes are paused.
        </p>
      )}
      {notice && (
        <div className="lo-toast" role="status">
          {notice}
        </div>
      )}

      {quickTaskOpen && (
        <form
          className="lo-quick-bar"
          onSubmit={(e) => {
            e.preventDefault();
            void submitTask(quickTaskText, quickTaskBot);
          }}
        >
          <input
            autoFocus
            aria-label="New task title"
            placeholder="Describe a concrete task — dispatches immediately to a free specialist…"
            value={quickTaskText}
            onChange={(e) => setQuickTaskText(e.target.value)}
            maxLength={300}
          />
          <select aria-label="Target specialist" value={quickTaskBot} onChange={(e) => setQuickTaskBot(e.target.value)}>
            <option value="">Auto specialist</option>
            {desks
              .filter((d) => d.botId !== 'chief')
              .map((d) => (
                <option key={d.botId} value={d.botId}>
                  {d.name}
                </option>
              ))}
          </select>
          <button type="submit" className="lo-btn primary" disabled={busy || !quickTaskText.trim()}>
            Dispatch
          </button>
          <button type="button" className="lo-icon-btn" aria-label="Close" onClick={() => setQuickTaskOpen(false)}>
            <X size={15} aria-hidden="true" />
          </button>
        </form>
      )}

      <div className="lo-main">
        <div className="lo-office-workspace">
          <div className="lo-office-stage">
            {hqStageWidget}
            {agentStrip}
          </div>
          <aside className="lo-inspector lo-widget" aria-label="Selected agent">
            {inspectorBody}
          </aside>
        </div>
        <details className="lo-office-extras lo-widget">
          <summary>Activity &amp; system</summary>
          {telemetry}
        </details>
      </div>
    </div>
  );
}
