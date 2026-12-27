// High-craft 3D Isometric AI Headquarters + Modular Live Widget Dashboard.
// Optimized across Mac, iPad, iPad Duo (Split View / Stage Manager), and iPhone.
import { useEffect, useMemo, useState } from 'react';
import {
  Activity,
  Bot,
  CheckCircle2,
  Clock,
  Cpu,
  Layers,
  LayoutGrid,
  MapPin,
  Maximize2,
  MessageSquare,
  Pause,
  Play,
  Plus,
  ScrollText,
  Send,
  Square,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import { PerformerControls } from './avatar/PerformerControls';
import './live-office.css';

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

type ViewMode = 'hq' | 'widgets' | 'split';

/** Exact pin coordinates over the 16:9 3D isometric AI HQ floorplan (./office/hq-floorplan.jpg). */
const FLOOR_PINS: Record<string, { x: number; y: number; room: string }> = {
  jaeger: { x: 35, y: 24, room: 'Command HQ' },
  chief: { x: 35, y: 24, room: 'Command HQ' },
  coder: { x: 63, y: 21, room: 'Coding Lab' },
  ops: { x: 80, y: 34, room: 'GPU & Fleet Ops' },
  researcher: { x: 34, y: 63, room: 'Research Library' },
  creator: { x: 70, y: 63, room: 'Media Studio' },
};

const ROOM_ART: Record<string, string> = {
  jaeger: './office/room-chief.jpg',
  chief: './office/room-chief.jpg',
  coder: './office/room-coder.jpg',
  ops: './office/room-ops.jpg',
  researcher: './office/room-researcher.jpg',
  creator: './office/room-creator.jpg',
};

function artFor(botId: string): string {
  return ROOM_ART[botId] || './office/room-coder.jpg';
}

function pinFor(desk: RosterDesk, idx: number): { x: number; y: number; room: string } {
  if (FLOOR_PINS[desk.id]) return FLOOR_PINS[desk.id];
  if (FLOOR_PINS[desk.botId]) return FLOOR_PINS[desk.botId];
  const fallback = [
    { x: 52, y: 45, room: 'Studio Bay' },
    { x: 48, y: 78, room: 'Lab Pod' },
    { x: 82, y: 72, room: 'Annex' },
  ];
  return fallback[idx % fallback.length];
}

function relTime(ts?: number): string {
  if (!ts) return '—';
  const diff = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

/** Crisp SVG activity sparkline for specialist widgets (OpenClaw dashboard feel). */
function ActivitySpark({ state, steps, recentCount }: { state: RosterDesk['state']; steps: number; recentCount: number }) {
  const pts = useMemo(() => {
    const base = state === 'working' ? [26, 48, 38, 66, 58, 84, 78, 92] :
      state === 'check_back' ? [34, 52, 46, 50, 44, 56, 48, 52] :
      state === 'needs_you' ? [30, 60, 74, 82, 70, 72, 68, 70] :
      recentCount > 0 ? [18, 42, 60, 48, 30, 22, 18, 16] : [14, 14, 16, 15, 14, 15, 14, 14];
    const bump = Math.min(14, steps);
    return base.map((v, i) => {
      const x = (i / (base.length - 1)) * 100;
      const y = 24 - Math.min(22, ((v + (i === base.length - 1 ? bump : 0)) / 100) * 21);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(' ');
  }, [state, steps, recentCount]);
  return (
    <svg className={`lo-spark state-${state}`} viewBox="0 0 100 26" preserveAspectRatio="none" aria-hidden="true">
      <polygon points={`0,26 ${pts} 100,26`} className="lo-spark-fill" />
      <polyline points={pts} className="lo-spark-line" />
    </svg>
  );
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
  const [viewMode, setViewMode] = useState<ViewMode>('split');
  const [office, setOffice] = useState<OfficePayload | null>(null);
  const [sysmon, setSysmon] = useState<SysMonSnapshot | null>(null);
  const [selectedId, setSelectedId] = useState<string>('jaeger');
  const [drawerOpen, setDrawerOpen] = useState<boolean>(false);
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
        fetch('/v1/office/state', { signal: controller.signal, cache: 'no-store' }).then(r => (r.ok ? r.json() : null)),
        fetch('/v1/system/monitor', { signal: controller.signal, cache: 'no-store' }).then(r => (r.ok ? r.json() : null)),
      ]);
      if (controller.signal.aborted) return;
      if (offRes.status === 'fulfilled' && offRes.value) setOffice(offRes.value as OfficePayload);
      if (monRes.status === 'fulfilled' && monRes.value) setSysmon(monRes.value as SysMonSnapshot);
      timer = setTimeout(poll, 3500);
    };
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [refresh]);

  const desks = useMemo<RosterDesk[]>(() => office?.rosterDesks || [], [office]);
  const selected = useMemo(
    () => desks.find(d => d.id === selectedId) || desks[0] || null,
    [desks, selectedId],
  );

  // Keyboard shortcuts on Mac: 1..5 select specialist, Esc closes sheet/drawer
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (e.key === 'Escape') {
        setDrawerOpen(false);
        setQuickTaskOpen(false);
        return;
      }
      const num = Number(e.key);
      if (num >= 1 && num <= desks.length) setSelectedId(desks[num - 1].id);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [desks]);

  const workingDesks = desks.filter(d => d.state === 'working');
  const needsCount = desks.filter(d => d.state === 'needs_you').length;
  const checkBackCount = desks.filter(d => d.state === 'check_back').length;
  const chiefDesk = desks.find(d => d.id === 'jaeger');
  const upNextAll = chiefDesk?.upNext || [];
  const feedItems = office?.activityFeed || [];

  function selectDesk(desk: RosterDesk) {
    setSelectedId(desk.id);
    setDrawerOpen(true);
    setSteerText('');
    setAnswerText('');
    setAssignText('');
  }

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
      setRefresh(n => n + 1);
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
        body: JSON.stringify({ title: clean, brief: clean, for_bot: forBot, priority: 1 }),
      });
      const body = await r.json().catch(() => ({}));
      if (!r.ok || !body.ok) throw new Error(body.error || 'Could not queue task');
      setNotice(`Queued "${clean.slice(0, 56)}" on Task Board${forBot ? ` for @${forBot}` : ''}.`);
      setQuickTaskText('');
      setAssignText('');
      setQuickTaskOpen(false);
      setRefresh(n => n + 1);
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
        body: JSON.stringify({ message: kind === 'abort' ? 'Stopped from Live Office' : steerText.trim(), kind }),
      });
      if (r.ok) {
        setNotice(kind === 'abort' ? `Stopped ${selected.name}.` : `Sent live instruction to ${selected.name}.`);
        setSteerText('');
        setRefresh(n => n + 1);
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
        setRefresh(n => n + 1);
      }
    } finally {
      setBusy(false);
    }
  }

  const curSys = sysmon?.current;
  const chiefPin = FLOOR_PINS.jaeger;

  /** 3D Isometric HQ Stage Widget with live animated data links & frosted-glass agent pins. */
  const hqStageWidget = (
    <section className="lo-widget lo-hq-widget" aria-label="3D Isometric AI Headquarters">
      <div className="lo-widget-head">
        <div className="lo-widget-title">
          <MapPin size={15} aria-hidden="true" />
          <span>3D Studio HQ</span>
          <span className="lo-muted-tag">Live Isometric Diorama</span>
        </div>
        <div className="lo-zoom-inline">
          <button type="button" className="lo-icon-btn" aria-label="Zoom out" onClick={() => setZoom(z => Math.max(0.9, Number((z - 0.1).toFixed(2))))}>
            <ZoomOut size={14} aria-hidden="true" />
          </button>
          <button type="button" className="lo-zoom-label" onClick={() => setZoom(1)}>{Math.round(zoom * 100)}%</button>
          <button type="button" className="lo-icon-btn" aria-label="Zoom in" onClick={() => setZoom(z => Math.min(1.3, Number((z + 0.1).toFixed(2))))}>
            <ZoomIn size={14} aria-hidden="true" />
          </button>
          <button type="button" className="lo-icon-btn" aria-label="Reset zoom" onClick={() => setZoom(1)}>
            <Maximize2 size={13} aria-hidden="true" />
          </button>
        </div>
      </div>

      <div className="lo-hq-frame">
        <div className="lo-hq-stage" style={{ transform: zoom !== 1 ? `scale(${zoom})` : undefined }}>
          <img
            src="./office/hq-floorplan.jpg"
            alt="Jaeger AI 3D Isometric Robotics and Software Headquarters"
            className="lo-hq-img"
            draggable={false}
          />

          {/* Live animated coordination links from Command HQ (Jaeger) to active specialists */}
          <svg className="lo-hq-links" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
            {desks.map((d, i) => {
              if (d.id === 'jaeger' || (d.state !== 'working' && d.state !== 'needs_you')) return null;
              const p = pinFor(d, i);
              const mx = (chiefPin.x + p.x) / 2;
              const my = Math.min(chiefPin.y, p.y) - 6;
              return (
                <path
                  key={d.id}
                  d={`M ${chiefPin.x} ${chiefPin.y} Q ${mx} ${my} ${p.x} ${p.y}`}
                  className={`lo-hq-beam state-${d.state}`}
                />
              );
            })}
          </svg>

          {/* Interactive Frosted-Glass Floating Desk Pin Widgets */}
          {desks.map((desk, i) => {
            const p = pinFor(desk, i);
            const isSel = selected?.id === desk.id;
            return (
              <button
                key={desk.id}
                type="button"
                style={{ left: `${p.x}%`, top: `${p.y}%` }}
                className={`lo-pin state-${desk.state}${isSel ? ' selected' : ''}`}
                onClick={() => selectDesk(desk)}
              >
                <span className={`lo-dot state-${desk.state}`} aria-hidden="true" />
                <span className="lo-pin-text">
                  <strong>{desk.name}</strong>
                  <span>{desk.statusLabel}</span>
                </span>
                {desk.currentTask && desk.state !== 'idle' && (
                  <span className="lo-pin-task">{desk.currentTask}</span>
                )}
              </button>
            );
          })}
        </div>
      </div>
    </section>
  );

  /** Modular Bento Widget Grid (Specialist 3D Lab Widgets + Telemetry + Queue + Live Bus). */
  const widgetDeck = (
    <section className="lo-bento-grid" aria-label="Live specialist and telemetry widgets">
      {/* 1 Rich 3D Lab Widget per Real Specialist */}
      {desks.map(desk => {
        const isSel = selected?.id === desk.id;
        return (
          <article
            key={desk.id}
            className={`lo-widget lo-agent-widget state-${desk.state}${isSel ? ' selected' : ''}`}
            onClick={() => selectDesk(desk)}
            role="button"
            tabIndex={0}
            onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); selectDesk(desk); } }}
          >
            <div className="lo-lab-hero">
              <img src={artFor(desk.botId)} alt={`${desk.name} 3D workstation`} loading="lazy" />
              <div className="lo-lab-scrim" />
              <span className={`lo-pill overlay state-${desk.state}`}>
                <span className={`lo-dot state-${desk.state}`} aria-hidden="true" />
                {desk.statusLabel}
              </span>
              <div className="lo-lab-caption">
                <strong>{desk.name}</strong>
                <span>{FLOOR_PINS[desk.botId]?.room || desk.role.split(',')[0]}</span>
              </div>
            </div>

            <div className="lo-agent-widget-body">
              <div className="lo-agent-metrics">
                <span className="lo-metric-chip"><Cpu size={11} aria-hidden="true" /> {desk.model || 'JEV'}</span>
                {desk.steps > 0 && <span className="lo-metric-chip">{desk.steps} steps</span>}
                {desk.upNext.length > 0 && <span className="lo-metric-chip">{desk.upNext.length} queued</span>}
              </div>

              <p className={`lo-widget-task${desk.currentTask ? '' : ' idle'}`}>
                {desk.currentTask || 'Standing by — tap to assign a task'}
              </p>

              <ActivitySpark state={desk.state} steps={desk.steps} recentCount={desk.recentOutputs.length} />
            </div>
          </article>
        );
      })}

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
            <div className="lo-meter-bar"><div style={{ width: `${Math.min(100, Math.round(curSys?.cpu_pct || 0))}%` }} /></div>
            <b>{Math.round(curSys?.cpu_pct || 0)}%</b>
          </div>
          <div className="lo-meter-row">
            <span>Apple GPU</span>
            <div className="lo-meter-bar"><div style={{ width: `${Math.min(100, Math.round(curSys?.gpu_utilization_pct || 0))}%` }} /></div>
            <b>{Math.round(curSys?.gpu_utilization_pct || 0)}%</b>
          </div>
          <div className="lo-meter-row">
            <span>Unified RAM</span>
            <div className="lo-meter-bar"><div style={{ width: `${Math.min(100, Math.round(curSys?.ram_used_pct || 0))}%` }} /></div>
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
          <button type="button" className="lo-link-btn" onClick={onOpenLogs}>All Logs →</button>
        </div>
        {feedItems.length === 0 ? (
          <p className="lo-empty">Quiet studio — dispatches and specialist completions stream here.</p>
        ) : (
          <ul className="lo-mini-feed">
            {feedItems.slice(0, 5).map(ev => (
              <li key={ev.id}>
                <span className="lo-feed-who">{ev.agentName}</span>
                <span className="lo-feed-txt">{ev.summary}</span>
                <time>{relTime(ev.timestamp)}</time>
              </li>
            ))}
          </ul>
        )}
      </article>
    </section>
  );

  /** Contextual 3D Lab Inspector (persistent right rail on Mac, slide-over on iPad/iPad Duo, bottom sheet on iPhone). */
  const inspectorBody = selected ? (
    <div className="lo-inspector-inner">
      <div className="lo-inspector-sheet-handle" aria-hidden="true" />
      <div className="lo-inspector-head">
        <span className="lo-eyebrow">Specialist Inspector</span>
        <button type="button" className="lo-icon-btn lo-close-drawer" aria-label="Close inspector" onClick={() => setDrawerOpen(false)}>
          <X size={16} aria-hidden="true" />
        </button>
      </div>

      {/* Compact 5-row Roster Rail */}
      <div className="lo-roster-list" role="listbox" aria-label="Select specialist">
        {desks.map((d, idx) => (
          <button
            key={d.id}
            type="button"
            role="option"
            aria-selected={d.id === selected.id}
            className={`lo-roster-row${d.id === selected.id ? ' on' : ''}`}
            onClick={() => selectDesk(d)}
          >
            <span className={`lo-dot state-${d.state}`} aria-hidden="true" />
            <span className="lo-roster-name">{d.name}</span>
            <span className="lo-roster-state">{d.statusLabel}</span>
            <kbd className="lo-kbd">{idx + 1}</kbd>
          </button>
        ))}
      </div>

      {/* High-Res 3D Lab Hero Card inside Inspector */}
      <div className="lo-detail-card">
        <div className="lo-inspector-hero">
          <img src={artFor(selected.botId)} alt={`${selected.name} lab`} />
          <div className="lo-lab-scrim" />
          <span className={`lo-pill overlay state-${selected.state}`}>
            <span className={`lo-dot state-${selected.state}`} aria-hidden="true" />
            {selected.statusLabel}
          </span>
          <div className="lo-lab-caption">
            <h3>{selected.name}</h3>
            <p>{selected.role}</p>
          </div>
        </div>

        <div className="lo-detail-body">
          <div className="lo-meta-chips">
            <span><Cpu size={12} aria-hidden="true" /> {selected.model || 'JEV Hybrid'}</span>
            {selected.steps > 0 && <span>{selected.steps} steps</span>}
            {selected.state === 'working' && <span>active {relTime(selected.startedAt)}</span>}
          </div>

          {selected.currentTask && (
            <div className="lo-current-box">
              <span className="lo-eyebrow">Current Focus</span>
              <p>{selected.currentTask}</p>
            </div>
          )}

          {selected.laterNote && (
            <div className="lo-current-box">
              <span className="lo-eyebrow"><Clock size={11} aria-hidden="true" /> Scheduled Check-Back</span>
              <p>{selected.laterNote}</p>
            </div>
          )}

          {selected.state === 'needs_you' && selected.boardItemId && (
            <form className="lo-action-form needs-you" onSubmit={e => { e.preventDefault(); void answerBlocked(); }}>
              <span className="lo-eyebrow">Question for You</span>
              <p className="lo-question-text">{selected.question || 'Input needed to continue.'}</p>
              <div className="lo-inline-row">
                <input
                  aria-label={`Answer ${selected.name}`}
                  placeholder="Type your answer to resume…"
                  value={answerText}
                  onChange={e => setAnswerText(e.target.value)}
                />
                <button type="submit" className="lo-btn primary" disabled={busy || !answerText.trim()}>
                  <Send size={13} aria-hidden="true" /> Answer
                </button>
              </div>
            </form>
          )}

          {selected.state === 'working' && selected.agentId && (
            <form className="lo-action-form" onSubmit={e => { e.preventDefault(); void steerActive('steer'); }}>
              <span className="lo-eyebrow">Live Mid-Run Steering</span>
              <div className="lo-inline-row">
                <input
                  aria-label={`Steer ${selected.name}`}
                  placeholder={`Steer ${selected.name} mid-run…`}
                  value={steerText}
                  onChange={e => setSteerText(e.target.value)}
                />
                <button type="submit" className="lo-btn" disabled={busy || !steerText.trim()}>
                  <Send size={13} aria-hidden="true" /> Steer
                </button>
                <button type="button" className="lo-btn danger" aria-label={`Stop ${selected.name}`} onClick={() => void steerActive('abort')}>
                  <Square size={12} aria-hidden="true" />
                </button>
              </div>
            </form>
          )}

          {selected.botId !== 'chief' && selected.state !== 'working' && selected.state !== 'needs_you' && (
            <form className="lo-action-form" onSubmit={e => { e.preventDefault(); void submitTask(assignText, selected.botId); }}>
              <span className="lo-eyebrow">Assign Directly to {selected.name}</span>
              <div className="lo-inline-row">
                <input
                  aria-label={`Assign task to ${selected.name}`}
                  placeholder={`Give ${selected.name} a task…`}
                  value={assignText}
                  onChange={e => setAssignText(e.target.value)}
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
            {selected.upNext.map(it => (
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
          <span className="lo-eyebrow">Recent Verified Work</span>
          <ul>
            {selected.recentOutputs.map((out, i) => (
              <li key={i} className="lo-recent-item">
                <div className="lo-recent-top">
                  <CheckCircle2 size={12} aria-hidden="true" />
                  <strong>{out.title}</strong>
                  <time>{relTime(out.at)}</time>
                </div>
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
      {/* Calm Command Strip with View Switcher (3D HQ · Split · Widgets) */}
      <header className="lo-topbar">
        <div className="lo-summary-pills">
          <div className="lo-seg" role="tablist" aria-label="Office view mode">
            <button type="button" role="tab" aria-selected={viewMode === 'split'} className={viewMode === 'split' ? 'on' : ''} onClick={() => setViewMode('split')}>
              <Layers size={13} aria-hidden="true" /> Studio + Widgets
            </button>
            <button type="button" role="tab" aria-selected={viewMode === 'hq'} className={viewMode === 'hq' ? 'on' : ''} onClick={() => setViewMode('hq')}>
              <MapPin size={13} aria-hidden="true" /> 3D HQ
            </button>
            <button type="button" role="tab" aria-selected={viewMode === 'widgets'} className={viewMode === 'widgets' ? 'on' : ''} onClick={() => setViewMode('widgets')}>
              <LayoutGrid size={13} aria-hidden="true" /> Widgets
            </button>
          </div>
          <span className={`lo-summary-chip${workingDesks.length > 0 ? ' live' : ''}`}>
            <span className={`lo-dot ${workingDesks.length > 0 ? 'state-working' : 'state-idle'}`} aria-hidden="true" />
            {workingDesks.length} working
          </span>
          {needsCount > 0 && <span className="lo-summary-chip warn">{needsCount} needs you</span>}
          {checkBackCount > 0 && <span className="lo-summary-chip">{checkBackCount} check-back</span>}
          <span className="lo-summary-chip">{upNextAll.length} up next</span>
        </div>

        <div className="lo-top-actions">
          <button type="button" className="lo-btn" disabled={busy || !office} onClick={() => void toggleAutonomy()}>
            {office?.autonomyEnabled ? <><Pause size={13} aria-hidden="true" /> Pause</> : <><Play size={13} aria-hidden="true" /> Resume</>}
          </button>
          <button type="button" className="lo-btn primary" onClick={() => setQuickTaskOpen(v => !v)}>
            <Plus size={14} aria-hidden="true" /> New Task
          </button>
        </div>
      </header>

      {notice && <div className="lo-toast" role="status">{notice}</div>}

      {quickTaskOpen && (
        <form className="lo-quick-bar" onSubmit={e => { e.preventDefault(); void submitTask(quickTaskText, quickTaskBot); }}>
          <input
            autoFocus
            aria-label="New task title"
            placeholder="Describe a concrete task — queues on Task Board for the next free specialist…"
            value={quickTaskText}
            onChange={e => setQuickTaskText(e.target.value)}
            maxLength={300}
          />
          <select aria-label="Target specialist" value={quickTaskBot} onChange={e => setQuickTaskBot(e.target.value)}>
            <option value="">Auto specialist</option>
            {desks.filter(d => d.botId !== 'chief').map(d => (
              <option key={d.botId} value={d.botId}>{d.name}</option>
            ))}
          </select>
          <button type="submit" className="lo-btn primary" disabled={busy || !quickTaskText.trim()}>Queue Task</button>
          <button type="button" className="lo-icon-btn" aria-label="Close" onClick={() => setQuickTaskOpen(false)}>
            <X size={15} aria-hidden="true" />
          </button>
        </form>
      )}

      <div className="lo-main">
        <div className="lo-canvas-scroll">
          <PerformerControls />
          {(viewMode === 'hq' || viewMode === 'split') && hqStageWidget}
          {(viewMode === 'widgets' || viewMode === 'split') && widgetDeck}
        </div>

        {drawerOpen && <div className="lo-backdrop" onClick={() => setDrawerOpen(false)} aria-hidden="true" />}
        <aside className={`lo-inspector${drawerOpen ? ' open' : ''}`} aria-label="Specialist inspector">
          {inspectorBody}
        </aside>
      </div>
    </div>
  );
}
