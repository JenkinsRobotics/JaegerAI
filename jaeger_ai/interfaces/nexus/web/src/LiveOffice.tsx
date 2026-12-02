// High-detail Retina Live Office — adaptive across Mac, iPad, iPad Duo (Split View), and iPhone.
// Zero low-res pixelation, zero clone clutter: 1 persistent desk for Jaeger + each real specialist.
import { useEffect, useMemo, useState } from 'react';
import {
  Bot,
  CheckCircle2,
  Clock,
  Code2,
  Compass,
  Cpu,
  Film,
  Maximize2,
  MessageSquare,
  Pause,
  Play,
  Plus,
  ScrollText,
  Send,
  Server,
  Sparkles,
  Square,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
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

type OfficePayload = {
  rosterDesks?: RosterDesk[];
  activeSubagents?: number;
  pendingApprovals?: number;
  estopActive?: boolean;
  autonomyEnabled?: boolean;
  minecraftConnected?: boolean;
  minecraftSummary?: string;
  droidAwake?: boolean;
  updatedAt?: number;
};

function relTime(ts?: number): string {
  if (!ts) return '—';
  const diff = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

function SpecialistGlyph({ botId, size = 18 }: { botId: string; size?: number }) {
  if (botId === 'chief' || botId === 'jaeger') return <Sparkles size={size} strokeWidth={1.9} aria-hidden="true" />;
  if (botId === 'coder') return <Code2 size={size} strokeWidth={1.9} aria-hidden="true" />;
  if (botId === 'ops') return <Server size={size} strokeWidth={1.9} aria-hidden="true" />;
  if (botId === 'researcher') return <Compass size={size} strokeWidth={1.9} aria-hidden="true" />;
  if (botId === 'creator') return <Film size={size} strokeWidth={1.9} aria-hidden="true" />;
  return <Bot size={size} strokeWidth={1.9} aria-hidden="true" />;
}

/** Crisp Retina vector workstation graphic: dual glass displays, architectural desk, live activity telemetry. */
function WorkstationSvg({ state, botId }: { state: RosterDesk['state']; botId: string }) {
  const active = state === 'working';
  const checkBack = state === 'check_back';
  const needsYou = state === 'needs_you';
  const isChief = botId === 'chief';
  return (
    <svg className="lo-desk-svg" viewBox="0 0 220 92" fill="none" aria-hidden="true">
      {/* Ambient desk halo when active */}
      {(active || needsYou || checkBack) && (
        <ellipse
          cx="110"
          cy="48"
          rx="86"
          ry="34"
          className={`lo-svg-halo state-${state}`}
        />
      )}
      {/* Architectural desk surface */}
      <rect x="20" y="54" width="180" height="28" rx="8" className="lo-svg-desk" />
      <rect x="26" y="59" width="168" height="18" rx="5" className="lo-svg-mat" />

      {/* Left / Primary Monitor */}
      <rect x={isChief ? 44 : 36} y="14" width={isChief ? 132 : 76} height="38" rx="6" className={`lo-svg-screen state-${state}`} />
      <rect x={isChief ? 98 : 68} y="52" width="12" height="5" rx="1.5" className="lo-svg-stand" />
      {/* Right Secondary Monitor (specialists) */}
      {!isChief && (
        <>
          <rect x="118" y="16" width="66" height="36" rx="6" className={`lo-svg-screen state-${state}`} />
          <rect x="145" y="52" width="12" height="5" rx="1.5" className="lo-svg-stand" />
        </>
      )}

      {/* Live vector screen detail: telemetry bars / waveform / check-back arc */}
      {active && (
        <g className="lo-svg-activity">
          <rect x={isChief ? 56 : 45} y="23" width="32" height="3.5" rx="1.75" className="lo-svg-line-accent" />
          <rect x={isChief ? 56 : 45} y="30" width="48" height="3" rx="1.5" className="lo-svg-line-dim" />
          <rect x={isChief ? 56 : 45} y="37" width="38" height="3" rx="1.5" className="lo-svg-line-accent" />
          {!isChief ? (
            <>
              <rect x="127" y="25" width="22" height="3" rx="1.5" className="lo-svg-line-accent" />
              <rect x="127" y="32" width="42" height="3" rx="1.5" className="lo-svg-line-dim" />
              <rect x="127" y="39" width="30" height="3" rx="1.5" className="lo-svg-line-dim" />
            </>
          ) : (
            <>
              <circle cx="144" cy="33" r="9" className="lo-svg-ring" />
              <circle cx="144" cy="33" r="3.5" className="lo-svg-dot-accent" />
            </>
          )}
        </g>
      )}
      {checkBack && (
        <g>
          <circle cx={isChief ? 110 : 74} cy="33" r="8" className="lo-svg-ring" />
          <path d={isChief ? 'M110 28V33L114 35' : 'M74 28V33L78 35'} className="lo-svg-stroke-accent" strokeWidth="2" strokeLinecap="round" />
        </g>
      )}
      {needsYou && (
        <g>
          <circle cx={isChief ? 110 : 74} cy="33" r="8.5" className="lo-svg-ring-warn" />
          <rect x={isChief ? 108.8 : 72.8} y="28" width="2.4" height="6" rx="1.2" className="lo-svg-dot-warn" />
          <circle cx={isChief ? 110 : 74} cy="37.2" r="1.4" className="lo-svg-dot-warn" />
        </g>
      )}
      {state === 'idle' || state === 'up_next' ? (
        <rect x={isChief ? 96 : 62} y="32" width="24" height="2.5" rx="1.25" className="lo-svg-line-idle" />
      ) : null}

      {/* Minimal keyboard + trackpad silhouette */}
      <rect x="78" y="64" width="46" height="8" rx="2.5" className="lo-svg-kbd" />
      <rect x="130" y="64" width="14" height="8" rx="2.5" className="lo-svg-kbd" />
    </svg>
  );
}

const ZONE_META: { id: RosterDesk['zone']; title: string; subtitle: string }[] = [
  { id: 'command', title: 'Command HQ', subtitle: 'Chief of Staff & Dispatch' },
  { id: 'engineering', title: 'Engineering & Fleet', subtitle: 'Code, SSH, GPU & Builds' },
  { id: 'research', title: 'Research Lab', subtitle: 'Analysis, Docs & Audits' },
  { id: 'studio', title: 'Media Studio', subtitle: 'Video Pipelines & Drafts' },
];

export function LiveOffice({
  onOpenChat,
  onOpenWork,
  onOpenLogs,
}: {
  onOpenChat: () => void;
  onOpenWork: () => void;
  onOpenLogs: () => void;
}) {
  const [office, setOffice] = useState<OfficePayload | null>(null);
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
      try {
        const r = await fetch('/v1/office/state', { signal: controller.signal, cache: 'no-store' });
        if (r.ok) {
          const data = (await r.json()) as OfficePayload;
          if (!controller.signal.aborted) setOffice(data);
        }
      } catch {
        // ignore transient poll errors
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 3500);
    };
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [refresh]);

  const desks = useMemo<RosterDesk[]>(() => office?.rosterDesks || [], [office]);
  const selected = useMemo(
    () => desks.find(d => d.id === selectedId) || desks[0] || null,
    [desks, selectedId],
  );

  // Desktop keyboard shortcuts: 1..9 switch specialist, Esc closes drawers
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
      if (num >= 1 && num <= desks.length) {
        setSelectedId(desks[num - 1].id);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [desks]);

  const workingCount = desks.filter(d => d.state === 'working').length;
  const needsCount = desks.filter(d => d.state === 'needs_you').length;
  const checkBackCount = desks.filter(d => d.state === 'check_back').length;
  const upNextCount = desks.reduce((acc, d) => acc + (d.id === 'jaeger' ? d.upNext.length : 0), 0);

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
      setNotice(`Dispatched "${clean.slice(0, 56)}"${forBot ? ` to @${forBot}` : ''}.`);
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

  const inspectorBody = selected ? (
    <div className="lo-inspector-inner">
      <div className="lo-inspector-sheet-handle" aria-hidden="true" />
      <div className="lo-inspector-head">
        <div>
          <span className="lo-eyebrow">Specialist Roster ({desks.length})</span>
        </div>
        <button type="button" className="lo-icon-btn lo-close-drawer" aria-label="Close inspector" onClick={() => setDrawerOpen(false)}>
          <X size={16} aria-hidden="true" />
        </button>
      </div>

      {/* Compact 5-row Roster Rail (zero 23-pill wall) */}
      <div className="lo-roster-list" role="listbox" aria-label="Select agent">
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

      {/* Selected Specialist Detail Card */}
      <div className="lo-detail-card">
        <div className="lo-detail-title-row">
          <div className={`lo-avatar-badge state-${selected.state}`}>
            <SpecialistGlyph botId={selected.botId} size={18} />
          </div>
          <div className="lo-detail-titles">
            <h3>{selected.name}</h3>
            <p>{selected.role}</p>
          </div>
          <span className={`lo-pill state-${selected.state}`}>{selected.statusLabel}</span>
        </div>

        <div className="lo-meta-chips">
          <span><Cpu size={12} aria-hidden="true" /> {selected.model || 'JEV Hybrid'}</span>
          {selected.steps > 0 && <span>{selected.steps} steps</span>}
          {selected.state === 'working' && <span>started {relTime(selected.startedAt)}</span>}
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

        {/* Contextual Action Controls */}
        {selected.state === 'needs_you' && selected.boardItemId && (
          <form
            className="lo-action-form needs-you"
            onSubmit={e => { e.preventDefault(); void answerBlocked(); }}
          >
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
          <form
            className="lo-action-form"
            onSubmit={e => { e.preventDefault(); void steerActive('steer'); }}
          >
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
          <form
            className="lo-action-form"
            onSubmit={e => { e.preventDefault(); void submitTask(assignText, selected.botId); }}
          >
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
              Full Queue
            </button>
          )}
          <button type="button" className="lo-btn" onClick={onOpenLogs}>
            <ScrollText size={13} aria-hidden="true" /> Agent Logs
          </button>
        </div>
      </div>

      {/* Up Next */}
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

      {/* Recent Results */}
      {selected.recentOutputs.length > 0 && (
        <div className="lo-sub-list">
          <span className="lo-eyebrow">Recent Work</span>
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
      {/* Single calm top command strip */}
      <header className="lo-topbar">
        <div className="lo-summary-pills">
          <span className={`lo-summary-chip${workingCount > 0 ? ' live' : ''}`}>
            <span className={`lo-dot ${workingCount > 0 ? 'state-working' : 'state-idle'}`} aria-hidden="true" />
            {workingCount} working
          </span>
          {needsCount > 0 && (
            <span className="lo-summary-chip warn">{needsCount} needs you</span>
          )}
          {checkBackCount > 0 && (
            <span className="lo-summary-chip">{checkBackCount} check-back</span>
          )}
          <span className="lo-summary-chip">{upNextCount} up next</span>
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
        <form
          className="lo-quick-bar"
          onSubmit={e => { e.preventDefault(); void submitTask(quickTaskText, quickTaskBot); }}
        >
          <input
            autoFocus
            aria-label="New task title"
            placeholder="Describe a concrete task — dispatches immediately to a free specialist…"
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
          <button type="submit" className="lo-btn primary" disabled={busy || !quickTaskText.trim()}>Dispatch</button>
          <button type="button" className="lo-icon-btn" aria-label="Close" onClick={() => setQuickTaskOpen(false)}>
            <X size={15} aria-hidden="true" />
          </button>
        </form>
      )}

      {/* Main split: Architectural Floorplan (left) + Responsive Actionable Inspector (right / drawer / bottom sheet) */}
      <div className="lo-main">
        <section className="lo-floor-viewport" aria-label="Live studio floorplan">
          <div
            className="lo-floor-canvas"
            style={{ transform: zoom !== 1 ? `scale(${zoom})` : undefined }}
          >
            <div className="lo-zones-grid">
              {ZONE_META.map(zone => {
                const zoneDesks = desks.filter(d => d.zone === zone.id);
                return (
                  <div key={zone.id} className={`lo-zone zone-${zone.id}`}>
                    <div className="lo-zone-head">
                      <span className="lo-zone-title">{zone.title}</span>
                      <span className="lo-zone-sub">{zone.subtitle}</span>
                    </div>
                    <div className="lo-desks-wrap">
                      {zoneDesks.length === 0 ? (
                        <div className="lo-desk-empty">Open studio bay</div>
                      ) : (
                        zoneDesks.map(desk => (
                          <button
                            key={desk.id}
                            type="button"
                            className={`lo-desk-card state-${desk.state}${selected?.id === desk.id ? ' selected' : ''}`}
                            onClick={() => selectDesk(desk)}
                          >
                            <div className="lo-desk-top">
                              <div className={`lo-avatar-badge sm state-${desk.state}`}>
                                <SpecialistGlyph botId={desk.botId} size={15} />
                              </div>
                              <div className="lo-desk-id">
                                <strong>{desk.name}</strong>
                                <span>{desk.role.split(',')[0]}</span>
                              </div>
                              <span className={`lo-pill sm state-${desk.state}`}>
                                <span className={`lo-dot state-${desk.state}`} aria-hidden="true" />
                                {desk.statusLabel}
                              </span>
                            </div>

                            <WorkstationSvg state={desk.state} botId={desk.botId} />

                            <div className="lo-desk-foot">
                              {desk.currentTask ? (
                                <p className="lo-desk-task">{desk.currentTask}</p>
                              ) : (
                                <p className="lo-desk-task idle">Ready for assignment</p>
                              )}
                            </div>
                          </button>
                        ))
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Floating bottom-left zoom pill & bottom-right hardware telemetry (Mac & iPad) */}
          <div className="lo-floor-controls">
            <div className="lo-zoom-pill">
              <button type="button" className="lo-icon-btn" aria-label="Zoom out" onClick={() => setZoom(z => Math.max(0.8, Number((z - 0.1).toFixed(2))))}>
                <ZoomOut size={14} aria-hidden="true" />
              </button>
              <button type="button" className="lo-zoom-label" onClick={() => setZoom(1)}>
                {Math.round(zoom * 100)}%
              </button>
              <button type="button" className="lo-icon-btn" aria-label="Zoom in" onClick={() => setZoom(z => Math.min(1.25, Number((z + 0.1).toFixed(2))))}>
                <ZoomIn size={14} aria-hidden="true" />
              </button>
              <button type="button" className="lo-icon-btn" aria-label="Fit floorplan" onClick={() => setZoom(1)}>
                <Maximize2 size={13} aria-hidden="true" />
              </button>
            </div>
            <div className="lo-env-pill">
              <span>Droid: {office?.droidAwake ? 'Awake' : 'Parked'}</span>
              <span>·</span>
              <span>Minecraft: {office?.minecraftConnected ? 'Live' : 'Standby'}</span>
            </div>
          </div>
        </section>

        {/* Inspector: Persistent right rail on Mac, slide-over drawer on iPad/iPad Duo, bottom sheet on iPhone */}
        {drawerOpen && <div className="lo-backdrop" onClick={() => setDrawerOpen(false)} aria-hidden="true" />}
        <aside className={`lo-inspector${drawerOpen ? ' open' : ''}`} aria-label="Agent inspector">
          {inspectorBody}
        </aside>
      </div>
    </div>
  );
}
