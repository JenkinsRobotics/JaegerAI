import { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  Bot,
  Brain,
  Camera,
  CameraOff,
  Compass,
  Eye,
  ListChecks,
  Mic,
  MicOff,
  Radio,
  RefreshCw,
  Send,
  ShieldAlert,
  Sparkles,
  Square,
  Trash2,
  Tv,
  UserPlus,
  Users,
  Wrench,
} from 'lucide-react';
import { VoiceEnginePanel } from './VoiceEnginePanel.tsx';

type DeckState = {
  ok?: boolean;
  session?: string;
  ready?: boolean;
  camera_awake?: boolean;
  camera_sleeping?: boolean;
  tracking?: boolean;
  estop_latched?: boolean;
  pose?: { pan_deg?: number; tilt_deg?: number; zoom?: number; tracking?: boolean };
  watch_media_segments?: number;
  watch_live?: {
    ok?: boolean;
    running?: boolean;
    awaiting_audio?: boolean;
    windows?: number;
    dropped_windows?: number;
    segments_ingested?: number;
    error?: string;
  };
  room_bleed_suppressed?: number;
  host_duplex_running?: boolean;
  host_duplex_aec?: boolean;
  cancel_generation?: number;
};

type DuplexStatus = {
  ok?: boolean;
  audio?: {
    available?: boolean;
    running?: boolean;
    voice_processing_aec?: boolean;
    aec_error?: string;
    vad_state?: string;
    playing?: boolean;
    hw_sample_rate?: number;
    barge_in_count?: number;
    utterances_emitted?: number;
    mic_vetoes?: number;
    last_rms?: number;
    last_interrupt_ms?: number | null;
    mic_health?: string;
    last_error?: string;
  };
  own_voice_drops?: number;
  media_bleed_drops?: number;
  clauses_spoken?: number;
  last_partial?: string;
  last_heard?: string;
};

type CoreAudioDevice = {
  id: number;
  name: string;
  transport: string;
  is_virtual: boolean;
  has_input: boolean;
  has_output: boolean;
  default_input: boolean;
  default_output: boolean;
};

type WatchProcess = {
  pid: number;
  bundle_id: string;
  running_output: boolean;
};

type DetectedFaceItem = {
  slot: number;
  matched: boolean;
  person_id?: string | null;
  name?: string | null;
  role?: string | null;
  confidence?: number;
  position?: string;
};

type RoomScan = {
  total_faces?: number;
  known_count?: number;
  unknown_count?: number;
  known_names?: string[];
  faces?: DetectedFaceItem[];
  summary?: string;
};

type PersonRecord = {
  person_id: string;
  name: string;
  role: string;
  notes?: string;
  face_samples?: number;
  voice_samples?: number;
  seen_count?: number;
};

type CalibrationState = {
  owner_name: string;
  ai_name: string;
  unit_id: string;
  architecture_mode: string;
  social_style: string;
  candor: string;
  autonomy_posture: string;
  voice_preference: string;
  bond_notes: string;
};

type DetectedObjectItem = {
  label: string;
  confidence: number;
  bbox?: number[];
  position?: string;
};

type SemanticObjectItem = {
  label: string;
  position?: string;
  source?: string;
};

type DetectionsPayload = {
  ts?: number;
  object_detector_ready?: boolean;
  faces?: DetectedFaceItem[];
  objects?: DetectedObjectItem[];
  semantic_ts?: number;
  semantic_scene?: string;
  semantic_objects?: SemanticObjectItem[];
};

type LiveActivityItem = {
  id: string;
  kind: 'tool' | 'vision' | 'state' | 'user' | 'assistant';
  title: string;
  detail?: string;
  status?: 'running' | 'completed' | 'failed' | 'info';
  ts: number;
};

type PlanCardItem = {
  id: string;
  title: string;
  status?: string;
  step?: string;
};

type ModuleEntry = {
  id: string;
  kind: 'input' | 'interface';
  label: string;
  description: string;
  enabled: boolean;
  available?: boolean;
  running?: boolean;
  reason?: string;
};

type ModulesPayload = {
  ok?: boolean;
  preset?: string;
  presets?: Array<{ id: string; label: string; description: string }>;
  modules?: Record<string, ModuleEntry>;
};

async function postDeck(action: string, args: Record<string, unknown> = {}) {
  const res = await fetch('deck/action', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Jaeger': '1' },
    body: JSON.stringify({ action, args }),
  });
  return res.json().catch(() => ({ ok: res.ok }));
}

export function Droid({ onOpenChat }: { onOpenChat?: () => void }) {
  const [deck, setDeck] = useState<DeckState | null>(null);
  const [duplex, setDuplex] = useState<DuplexStatus | null>(null);
  const [devices, setDevices] = useState<CoreAudioDevice[]>([]);
  const [watchProcs, setWatchProcs] = useState<WatchProcess[]>([]);
  const [selectedPid, setSelectedPid] = useState<string>('');
  const [busy, setBusy] = useState<string>('');
  const [notice, setNotice] = useState<string>('');
  const [lookObs, setLookObs] = useState<string>('');
  const [streamKey, setStreamKey] = useState(0);
  const [people, setPeople] = useState<PersonRecord[]>([]);
  const [roomScan, setRoomScan] = useState<RoomScan | null>(null);
  const [enrollName, setEnrollName] = useState('');
  const [enrollRole, setEnrollRole] = useState('owner');
  const [enrollPos, setEnrollPos] = useState('auto');
  const [enrollNotes, setEnrollNotes] = useState('');
  const [cal, setCal] = useState<CalibrationState>({
    owner_name: '',
    ai_name: '',
    unit_id: '',
    architecture_mode: 'co_builder',
    social_style: 'warm_casual',
    candor: 'balanced_direct',
    autonomy_posture: 'draft_and_prep',
    voice_preference: 'warm_natural',
    bond_notes: '',
  });
  const [calSaved, setCalSaved] = useState(false);
  const [detections, setDetections] = useState<DetectionsPayload | null>(null);
  const [liveVisionOn, setLiveVisionOn] = useState(false);
  const [agentState, setAgentState] = useState<string>('Idle');
  const [thinkingText, setThinkingText] = useState<string>('');
  const [replyStream, setReplyStream] = useState<string>('');
  const [activityLog, setActivityLog] = useState<LiveActivityItem[]>([]);
  const [plans, setPlans] = useState<PlanCardItem[]>([]);
  const [quickPrompt, setQuickPrompt] = useState<string>('');
  const [modState, setModState] = useState<ModulesPayload | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [dRes, xRes, detRes, lvRes, mRes] = await Promise.all([
        fetch('deck/state', { cache: 'no-store' }),
        fetch('duplex/status', { cache: 'no-store' }),
        fetch('/v1/droid/detections', { cache: 'no-store' }),
        fetch('/v1/droid/live-vision', { cache: 'no-store' }),
        fetch('api/modules', { cache: 'no-store' }),
      ]);
      if (dRes.ok) setDeck(await dRes.json());
      if (xRes.ok) setDuplex(await xRes.json());
      if (detRes.ok) setDetections(await detRes.json());
      if (lvRes.ok) {
        const lj = await lvRes.json();
        setLiveVisionOn(Boolean(lj?.status?.running));
      }
      if (mRes.ok) setModState(await mRes.json());
    } catch {
      // keep last known snapshot
    }
  }, []);

  const updateModules = useCallback(async (payload: Record<string, unknown>, label: string) => {
    setBusy(label);
    setNotice('');
    try {
      const res = await fetch('api/modules', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jaeger': '1' },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({ ok: res.ok }));
      if (data?.ok) {
        setModState(data);
        setNotice(`${label}: updated (${String(data.preset || 'custom')} mode)`);
      } else {
        setNotice(`${label}: ${data?.error || 'failed'}`);
      }
      setStreamKey(k => k + 1);
      await refresh();
    } catch (err) {
      setNotice(`${label}: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setBusy('');
    }
  }, [refresh]);

  const refreshPlans = useCallback(async () => {
    try {
      const [shRes, plRes] = await Promise.all([
        fetch('shell/status', { cache: 'no-store' }),
        fetch('/v1/autonomy/board/plans', { cache: 'no-store' }),
      ]);
      const next: PlanCardItem[] = [];
      if (shRes.ok) {
        const sh = await shRes.json();
        for (const t of (sh?.tasks?.running || [])) {
          next.push({ id: `task_${t.request_id}`, title: String(t.title || 'Running task'), status: 'running', step: String(t.step || '') });
        }
      }
      if (plRes.ok) {
        const pj = await plRes.json();
        const rawPlans = Array.isArray(pj?.plans) ? pj.plans : (Array.isArray(pj) ? pj : []);
        for (const p of rawPlans.slice(0, 6)) {
          next.push({
            id: String(p.plan_id || p.id || Math.random()),
            title: String(p.title || p.goal || p.summary || 'Active plan'),
            status: String(p.status || p.stage || 'planned'),
            step: String(p.current_step || p.next_step || ''),
          });
        }
      }
      setPlans(next);
    } catch {
      // optional
    }
  }, []);

  const refreshLists = useCallback(async () => {
    try {
      const [devRes, procRes, pplRes, calRes] = await Promise.all([
        fetch('duplex/devices', { cache: 'no-store' }),
        fetch('watch/processes', { cache: 'no-store' }),
        fetch('/v1/droid/people', { cache: 'no-store' }),
        fetch('/v1/identity/calibration', { cache: 'no-store' }),
      ]);
      if (devRes.ok) {
        const dj = await devRes.json();
        setDevices(Array.isArray(dj.devices) ? dj.devices : []);
      }
      if (procRes.ok) {
        const pj = await procRes.json();
        const list: WatchProcess[] = Array.isArray(pj.processes) ? pj.processes : [];
        setWatchProcs(list);
        if (!selectedPid) {
          const active = list.find(p => p.running_output && p.pid > 1) || list.find(p => p.bundle_id && p.pid > 1);
          if (active) setSelectedPid(String(active.pid));
        }
      }
      if (pplRes.ok) {
        const pj = await pplRes.json();
        setPeople(Array.isArray(pj.people) ? pj.people : []);
        if (pj.last_scan) setRoomScan(pj.last_scan);
      }
      if (calRes.ok) {
        const cj = await calRes.json();
        const savedCal = cj.calibration || {};
        setCalSaved(Boolean(cj.calibrated));
        setCal(prev => ({
          owner_name: cj.owner_name && cj.owner_name !== 'Owner' ? cj.owner_name : prev.owner_name,
          ai_name: typeof cj.ai_name === 'string' ? cj.ai_name : prev.ai_name,
          unit_id: typeof cj.unit_id === 'string' ? cj.unit_id : prev.unit_id,
          architecture_mode: savedCal.architecture_mode || prev.architecture_mode,
          social_style: savedCal.social_style || prev.social_style,
          candor: savedCal.candor || prev.candor,
          autonomy_posture: savedCal.autonomy_posture || prev.autonomy_posture,
          voice_preference: savedCal.voice_preference || prev.voice_preference,
          bond_notes: savedCal.bond_notes || prev.bond_notes,
        }));
      }
    } catch {
      // optional lists
    }
  }, [selectedPid]);

  useEffect(() => {
    void refresh();
    void refreshLists();
    void refreshPlans();
    const id = window.setInterval(() => { void refresh(); }, 1400);
    const pid = window.setInterval(() => { void refreshPlans(); }, 5000);
    return () => {
      window.clearInterval(id);
      window.clearInterval(pid);
    };
  }, [refresh, refreshLists, refreshPlans]);

  // Subscribe live to /agent/events SSE so the Droid tab shows Thinking, Planning, Tools & Vision in real time
  useEffect(() => {
    const es = new EventSource('agent/events');
    const closeEs = () => { es.close(); };
    window.addEventListener('pagehide', closeEs);
    window.addEventListener('beforeunload', closeEs);
    const pushLog = (item: LiveActivityItem) => {
      setActivityLog(prev => {
        const idx = prev.findIndex(x => x.id === item.id);
        if (idx >= 0) {
          const copy = [...prev];
          copy[idx] = { ...copy[idx], ...item };
          return copy;
        }
        return [item, ...prev].slice(0, 24);
      });
    };
    es.onmessage = ev => {
      try {
        const e = JSON.parse(ev.data);
        if (!e || e.event === 'ping') return;
        const now = Date.now();
        if (e.event === 'state') {
          setAgentState(String(e.text || 'Idle'));
        } else if (e.event === 'thinking') {
          setAgentState('Thinking');
          setThinkingText(prev => (prev + String(e.text || '')).slice(-1400));
        } else if (e.event === 'user') {
          setThinkingText('');
          setReplyStream('');
          setAgentState('Thinking');
          pushLog({ id: `u_${now}`, kind: 'user', title: 'Operator', detail: String(e.text || '').slice(0, 220), status: 'info', ts: now });
        } else if (e.event === 'delta') {
          setAgentState('Responding');
          setReplyStream(prev => (prev + String(e.text || '')).slice(-1200));
        } else if (e.event === 'assistant') {
          setAgentState('Idle');
          const txt = String(e.text || '').trim();
          if (txt) {
            setReplyStream(txt.slice(-1200));
            pushLog({ id: `a_${now}`, kind: 'assistant', title: 'Jaeger replied', detail: txt.slice(0, 240), status: 'completed', ts: now });
          }
        } else if (e.event === 'done') {
          setAgentState('Idle');
        } else if (e.event === 'tool') {
          const phase = (e.phase === 'failed' ? 'failed' : e.phase === 'completed' ? 'completed' : 'running') as 'running' | 'completed' | 'failed';
          const toolName = String(e.text || 'tool');
          setAgentState(phase === 'running' ? `Running ${toolName}` : 'Reviewing tool output');
          const detail = String(e.detail || e.summary || e.result || '').slice(0, 220);
          pushLog({
            id: `tool_${e.callId || `${toolName}_${now}`}`,
            kind: 'tool',
            title: toolName,
            detail: detail || (phase === 'running' ? 'executing…' : phase),
            status: phase,
            ts: now,
          });
        } else if (e.event === 'vision_obs') {
          const lbl = String(e.label || '').trim();
          if (lbl) {
            setLookObs(lbl);
            pushLog({ id: `vis_${e.frameId || now}`, kind: 'vision', title: 'Vision identified', detail: lbl.slice(0, 260), status: 'completed', ts: now });
          }
        } else if (e.event === 'camera_state' && typeof e.liveVision === 'boolean') {
          setLiveVisionOn(e.liveVision);
        }
      } catch {
        // ignore malformed SSE chunk
      }
    };
    return () => {
      window.removeEventListener('pagehide', closeEs);
      window.removeEventListener('beforeunload', closeEs);
      es.close();
    };
  }, []);

  const runAction = async (action: string, args: Record<string, unknown> = {}, label?: string) => {
    setBusy(action);
    setNotice('');
    try {
      const res = await postDeck(action, args);
      if (res?.ok === false) {
        setNotice(String(res.error || `${label || action} failed`));
      } else {
        setNotice(`${label || action} sent.`);
      }
      if (action === 'droid.camera_on' || action === 'droid.camera_toggle' || action === 'droid.wake_ritual') {
        setStreamKey(k => k + 1);
        window.setTimeout(() => { void identifyObjects(); }, 1600);
      }
      await refresh();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy('');
    }
  };

  const identifyObjects = async () => {
    setBusy('look');
    setNotice('');
    try {
      const res = await fetch('/v1/droid/identify-objects', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jaeger': '1' },
        body: '{}',
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok === false) {
        setNotice(String(data.error || 'Object identification failed'));
      } else {
        if (data.detections) setDetections(data.detections);
        setLookObs(`${data.scene || ''} (${(data.objects || []).length} objects · ${data.vision_ms ?? '?'} ms Gemma Vision)`);
      }
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy('');
    }
  };

  const toggleLiveVision = async () => {
    setBusy('live_vision');
    setNotice('');
    try {
      const endpoint = liveVisionOn ? '/v1/droid/live-vision/stop' : '/v1/droid/live-vision/start';
      const res = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ interval_s: 4.0 }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok === false) {
        setNotice(String(data.error || 'Live Vision toggle failed'));
      } else {
        setLiveVisionOn(!liveVisionOn);
        setNotice(!liveVisionOn ? 'Continuous Live Vision started (Gemma 4 E4B Slot 1).' : 'Continuous Live Vision stopped.');
      }
      await refresh();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy('');
    }
  };

  const sendDirectPrompt = async () => {
    const clean = quickPrompt.trim();
    if (!clean) return;
    setQuickPrompt('');
    setThinkingText('');
    setReplyStream('');
    setAgentState('Thinking');
    try {
      await fetch('agent/text', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jaeger': '1' },
        body: JSON.stringify({ text: clean }),
      });
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    }
  };

  const scanRoom = async () => {
    setBusy('people_scan');
    setNotice('');
    try {
      const res = await fetch('/v1/droid/people/scan', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ center_on_primary: true }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok === false) {
        setNotice(String(data.error || 'Room scan failed — wake the camera first.'));
      } else {
        setRoomScan(data);
        setNotice(String(data.summary || `Detected ${data.total_faces ?? 0} face(s).`));
        await refreshLists();
      }
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy('');
    }
  };

  const enrollPerson = async () => {
    const clean = enrollName.trim();
    if (!clean) {
      setNotice('Enter a name first.');
      return;
    }
    setBusy('people_enroll');
    setNotice('');
    try {
      const res = await fetch('/v1/droid/people/enroll', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: clean,
          role: enrollRole,
          position: enrollPos,
          notes: enrollNotes.trim(),
          enroll_camera: true,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok === false) {
        setNotice(String(data.error || 'Could not remember face — check that the person is visible in frame.'));
      } else {
        setEnrollName('');
        setEnrollNotes('');
        if (data.scan) setRoomScan(data.scan);
        setNotice(`Remembered ${clean} (${enrollRole}) · ${data.person?.face_samples ?? 0} face sample(s).`);
        await refreshLists();
      }
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy('');
    }
  };

  const forgetPerson = async (pid: string, name: string) => {
    setBusy(`forget_${pid}`);
    try {
      await fetch(`/v1/droid/people/${encodeURIComponent(pid)}`, { method: 'DELETE' });
      setNotice(`Removed ${name} from local face memory.`);
      await refreshLists();
    } finally {
      setBusy('');
    }
  };

  const saveCalibration = async () => {
    setBusy('calibration');
    setNotice('');
    try {
      const res = await fetch('/v1/identity/calibration', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(cal),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok === false) {
        setNotice(String(data.error || 'Failed to save OS1 calibration'));
      } else {
        setCalSaved(true);
        setNotice(`OS1 operator calibration saved for ${data.identity?.owner_name || cal.owner_name || 'operator'}.`);
        await refreshLists();
      }
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy('');
    }
  };

  const awake = Boolean(deck?.camera_awake);
  const estop = Boolean(deck?.estop_latched);
  const duplexOn = Boolean(duplex?.audio?.running);
  const aecOn = Boolean(duplex?.audio?.voice_processing_aec);
  const watchOn = Boolean(deck?.watch_live?.running);
  const pose = deck?.pose || {};

  return (
    <div style={{ padding: '20px 24px 40px', maxWidth: 1120, margin: '0 auto', display: 'grid', gap: 16 }}>
      <header style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
        <div>
          <h2 style={{ margin: 0, display: 'flex', alignItems: 'center', gap: 8, fontSize: 20 }}>
            <Bot size={20} /> Droid Control & Live Multimodal
          </h2>
          <p style={{ margin: '4px 0 0', opacity: 0.72, fontSize: 13 }}>
            Insta360 Link 2 gimbal · Apple AEC Full-Duplex · Core Audio Watch With Me · Stream Deck sync
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button type="button" className="primary" disabled={Boolean(busy)} onClick={() => void runAction('droid.wake_ritual', {}, 'Wake Jaeger')}>
            <Sparkles size={14} /> Wake
          </button>
          <button type="button" className="ghost" disabled={Boolean(busy)} onClick={() => void runAction('droid.wake_ritual', { first_boot: true }, 'First Boot')}>
            First Boot
          </button>
          <button type="button" className="ghost" disabled={Boolean(busy)} onClick={() => void runAction('droid.sleep_mode', {}, 'Sleep & Park')}>
            <CameraOff size={14} /> Sleep / Park
          </button>
          <button type="button" className="ghost" disabled={Boolean(busy)} onClick={() => void runAction('voice.interrupt', {}, 'Barge-In Stop')}>
            <Square size={14} /> Stop Speaking
          </button>
          <button
            type="button"
            className="ghost"
            style={{ borderColor: estop ? '#ef4444' : undefined, color: estop ? '#f87171' : undefined }}
            disabled={Boolean(busy)}
            onClick={() => void runAction('estop.toggle', {}, estop ? 'Release E-Stop' : 'Latch E-Stop')}
          >
            <ShieldAlert size={14} /> {estop ? 'Release E-Stop' : 'E-Stop'}
          </button>
          {onOpenChat ? (
            <button type="button" className="ghost" onClick={onOpenChat}>
              Open Chat
            </button>
          ) : null}
        </div>
      </header>

      {notice ? (
        <div style={{ padding: '8px 12px', borderRadius: 10, background: 'rgba(56,189,248,0.12)', border: '1px solid rgba(56,189,248,0.3)', fontSize: 13 }}>
          {notice}
        </div>
      ) : null}

      {modState?.modules ? (
        <section style={{ padding: 14, borderRadius: 14, border: '1px solid var(--line, rgba(255,255,255,0.1))', background: 'var(--panel, rgba(255,255,255,0.03))', display: 'grid', gap: 10 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <strong style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 14 }}>
              <Wrench size={15} /> Inputs &amp; Interfaces (Hot Toggles · No Restart)
            </strong>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {(modState.presets || []).map(p => {
                const active = modState.preset === p.id;
                return (
                  <button
                    key={p.id}
                    type="button"
                    className={active ? 'primary' : 'ghost'}
                    disabled={Boolean(busy)}
                    title={p.description}
                    onClick={() => void updateModules({ preset: p.id }, `Preset ${p.label}`)}
                    style={{ fontSize: 12, padding: '4px 10px' }}
                  >
                    {p.label}
                  </button>
                );
              })}
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {Object.values(modState.modules).map(mod => (
              <button
                key={mod.id}
                type="button"
                className="ghost"
                disabled={Boolean(busy)}
                title={mod.description}
                onClick={() => void updateModules({ module: mod.id, enabled: !mod.enabled }, mod.label)}
                style={{
                  fontSize: 12,
                  padding: '5px 10px',
                  borderColor: mod.enabled ? 'rgba(52,211,153,0.45)' : 'rgba(148,163,184,0.22)',
                  background: mod.enabled ? 'rgba(52,211,153,0.12)' : 'transparent',
                  color: mod.enabled ? '#6ee7b7' : undefined,
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 6,
                }}
              >
                <span style={{ opacity: 0.65, fontSize: 10, textTransform: 'uppercase' }}>{mod.kind === 'input' ? 'IN' : 'UI'}</span>
                <span>{mod.label}</span>
                <strong>{mod.enabled ? 'ON' : 'OFF'}</strong>
              </button>
            ))}
          </div>
        </section>
      ) : null}

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(420px, 1fr))', gap: 16 }}>
        {/* Gimbal Camera, Live Object Detection & Vision Card */}
        <section style={{ padding: 16, borderRadius: 14, border: '1px solid var(--line, rgba(255,255,255,0.1))', background: 'var(--panel, rgba(255,255,255,0.03))', display: 'grid', gap: 12, alignContent: 'start' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <strong style={{ display: 'flex', alignItems: 'center', gap: 6 }}><Camera size={16} /> Live Stream · Face &amp; Object ID</strong>
            <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
              {detections?.object_detector_ready ? (
                <span style={{ fontSize: 11, padding: '2px 7px', borderRadius: 999, background: 'rgba(245,190,66,0.16)', color: '#fbbf24' }}>
                  YOLO11n ON
                </span>
              ) : null}
              {liveVisionOn ? (
                <span style={{ fontSize: 11, padding: '2px 7px', borderRadius: 999, background: 'rgba(168,85,247,0.2)', color: '#c084fc' }}>
                  LIVE VISION
                </span>
              ) : null}
              <span style={{ fontSize: 12, padding: '2px 8px', borderRadius: 999, background: awake ? 'rgba(52,211,153,0.18)' : 'rgba(148,163,184,0.18)', color: awake ? '#34d399' : '#94a3b8' }}>
                {awake ? 'LIVE' : 'PARKED (-85°)'}
              </span>
            </div>
          </div>

          <div style={{ position: 'relative', borderRadius: 10, overflow: 'hidden', background: '#0b0f17', aspectRatio: '16 / 9', display: 'grid', placeItems: 'center', border: '1px solid rgba(255,255,255,0.08)' }}>
            {awake ? (
              <img
                key={streamKey}
                src={`/v1/droid/camera-stream?k=${streamKey}`}
                alt="Live Droid Gimbal Feed with Face & Object Identification"
                style={{ width: '100%', height: '100%', objectFit: 'cover' }}
              />
            ) : (
              <div style={{ textAlign: 'center', opacity: 0.7, padding: 16, fontSize: 13 }}>
                <CameraOff size={28} style={{ marginBottom: 6 }} />
                <div>Camera parked for privacy ({pose.tilt_deg ?? -85}°). Click Wake or Camera On to start live view.</div>
              </div>
            )}
          </div>

          {/* Live Detected Objects & Faces Strip */}
          <div style={{ display: 'grid', gap: 6, padding: '8px 10px', borderRadius: 10, background: 'rgba(255,255,255,0.03)', border: '1px solid rgba(255,255,255,0.06)' }}>
            <div style={{ fontSize: 11.5, opacity: 0.72, display: 'flex', justifyContent: 'space-between' }}>
              <span>Live Detected Objects &amp; Faces (YOLO boxes + Gemma Vision)</span>
              <span>{(detections?.objects?.length ?? 0) + (detections?.semantic_objects?.length ?? 0)} obj · {(detections?.faces?.length ?? 0)} face</span>
            </div>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {(detections?.faces || []).map(f => (
                <span
                  key={`f_${f.slot}`}
                  style={{
                    fontSize: 12,
                    padding: '2px 8px',
                    borderRadius: 999,
                    background: f.matched ? 'rgba(52,211,153,0.18)' : 'rgba(56,189,248,0.18)',
                    color: f.matched ? '#34d399' : '#38bdf8',
                  }}
                >
                  {f.matched ? `${f.name} ${Math.round((f.confidence || 0) * 100)}%` : `New #${f.slot}`} · {f.position || 'center'}
                </span>
              ))}
              {(detections?.objects || []).filter(o => !(o.label === 'person' && (detections?.faces?.length || 0) > 0)).map((o, idx) => (
                <span
                  key={`o_${o.label}_${idx}`}
                  style={{
                    fontSize: 12,
                    padding: '2px 8px',
                    borderRadius: 999,
                    background: 'rgba(251,191,36,0.16)',
                    color: '#fbbf24',
                  }}
                >
                  {o.label} {Math.round(o.confidence * 100)}% · {o.position || 'center'}
                </span>
              ))}
              {(detections?.semantic_objects || []).map((s, idx) => (
                <span
                  key={`s_${s.label}_${idx}`}
                  style={{
                    fontSize: 12,
                    padding: '2px 8px',
                    borderRadius: 999,
                    background: 'rgba(192,132,252,0.16)',
                    color: '#d8b4fe',
                  }}
                >
                  {s.label}{s.position ? ` · ${s.position}` : ''}
                </span>
              ))}
              {!(detections?.faces?.length) && !(detections?.objects?.length) && !(detections?.semantic_objects?.length) ? (
                <span style={{ fontSize: 12, opacity: 0.6 }}>
                  {awake ? 'Click Identify Objects (Gemma) or toggle Continuous Live Vision to label every object in view.' : 'Wake camera to start live object & face detection.'}
                </span>
              ) : null}
            </div>
          </div>

          <div style={{ fontSize: 12, opacity: 0.8, display: 'flex', gap: 12, flexWrap: 'wrap' }}>
            <span>Pan: <b>{pose.pan_deg ?? 0}°</b></span>
            <span>Tilt: <b>{pose.tilt_deg ?? 0}°</b></span>
            <span>Zoom: <b>{pose.zoom ?? 1}×</b></span>
            <span>Track: <b>{deck?.tracking ? 'ON' : 'OFF'}</b></span>
          </div>

          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <button type="button" className="ghost" disabled={Boolean(busy)} onClick={() => void runAction('droid.camera_toggle', {}, 'Camera Toggle')}>
              {awake ? 'Park Privacy' : 'Camera On'}
            </button>
            <button type="button" className="ghost" disabled={Boolean(busy)} onClick={() => void runAction('droid.look_left', {}, 'Look Left')}>← Left</button>
            <button type="button" className="ghost" disabled={Boolean(busy)} onClick={() => void runAction('droid.center', {}, 'Center')}>Center</button>
            <button type="button" className="ghost" disabled={Boolean(busy)} onClick={() => void runAction('droid.look_right', {}, 'Look Right')}>Right →</button>
            <button type="button" className="ghost" disabled={Boolean(busy)} onClick={() => void runAction('droid.track_toggle', {}, 'Track Toggle')}>
              <Compass size={13} /> {deck?.tracking ? 'Stop Track' : 'Track Me'}
            </button>
            <button type="button" className="ghost" disabled={Boolean(busy)} onClick={() => void runAction('droid.look_around', {}, 'Scan Room')}>Scan</button>
          </div>

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button type="button" className="primary" disabled={Boolean(busy)} onClick={() => void identifyObjects()}>
              <Eye size={14} /> Identify Objects (Gemma)
            </button>
            <button type="button" className="ghost" disabled={Boolean(busy)} onClick={() => void toggleLiveVision()}>
              <Activity size={14} /> {liveVisionOn ? 'Stop Live Vision' : 'Continuous Live Vision'}
            </button>
            <button type="button" className="ghost" disabled={Boolean(busy)} onClick={() => void runAction('droid.snap_note', {}, 'Snap -> Notes')}>
              Snap -&gt; Notes
            </button>
          </div>

          {lookObs ? (
            <div style={{ fontSize: 12.5, padding: '8px 10px', borderRadius: 8, background: 'rgba(168,85,247,0.09)', border: '1px solid rgba(168,85,247,0.25)', lineHeight: 1.45 }}>
              <b>Vision scene:</b> {lookObs}
            </div>
          ) : null}
        </section>

        {/* Live Agent Mind: Thinking, Planning & Doing Card */}
        <section style={{ padding: 16, borderRadius: 14, border: '1px solid var(--line, rgba(255,255,255,0.1))', background: 'var(--panel, rgba(255,255,255,0.03))', display: 'grid', gap: 12, alignContent: 'start' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
            <strong style={{ display: 'flex', alignItems: 'center', gap: 6 }}><Brain size={16} /> Agent Mind · Thinking, Planning &amp; Doing</strong>
            <span
              style={{
                fontSize: 11.5,
                padding: '2px 9px',
                borderRadius: 999,
                background: agentState === 'Idle' ? 'rgba(148,163,184,0.18)' : 'rgba(56,189,248,0.2)',
                color: agentState === 'Idle' ? '#94a3b8' : '#38bdf8',
              }}
            >
              {duplex?.audio?.playing ? 'SPEAKING' : duplex?.audio?.vad_state === 'speech' ? 'LISTENING' : agentState.toUpperCase()}
            </span>
          </div>

          {/* Live Thinking / Reasoning Trace */}
          <div style={{ padding: '8px 10px', borderRadius: 10, background: 'rgba(255,255,255,0.03)', border: '1px solid rgba(255,255,255,0.06)', display: 'grid', gap: 4 }}>
            <div style={{ fontSize: 11.5, opacity: 0.72, display: 'flex', justifyContent: 'space-between' }}>
              <span>Thinking &amp; Live Response</span>
              {duplex?.last_partial ? <span style={{ color: '#38bdf8' }}>Hearing: "{duplex.last_partial}"</span> : null}
            </div>
            {thinkingText ? (
              <div style={{ fontSize: 12, fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace', opacity: 0.82, maxHeight: 84, overflowY: 'auto', whiteSpace: 'pre-wrap' }}>
                {thinkingText}
              </div>
            ) : null}
            <div style={{ fontSize: 12.5, lineHeight: 1.45, maxHeight: 100, overflowY: 'auto' }}>
              {replyStream || (duplex?.last_heard ? `Last heard: "${duplex.last_heard}"` : 'Waiting for voice or prompt — live thoughts, tool calls, and replies stream here.')}
            </div>
          </div>

          {/* Planning & Active Tasks */}
          <div style={{ padding: '8px 10px', borderRadius: 10, background: 'rgba(255,255,255,0.03)', border: '1px solid rgba(255,255,255,0.06)', display: 'grid', gap: 6 }}>
            <div style={{ fontSize: 11.5, opacity: 0.75, display: 'flex', alignItems: 'center', gap: 5 }}>
              <ListChecks size={13} /> Planning &amp; Active Tasks ({plans.length})
            </div>
            {plans.length ? (
              <div style={{ display: 'grid', gap: 4, maxHeight: 90, overflowY: 'auto' }}>
                {plans.map(p => (
                  <div key={p.id} style={{ fontSize: 12, display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                    <span><b>{p.title}</b>{p.step ? ` — ${p.step}` : ''}</span>
                    <span style={{ opacity: 0.7 }}>{p.status}</span>
                  </div>
                ))}
              </div>
            ) : (
              <div style={{ fontSize: 12, opacity: 0.6 }}>No active multi-step plan queued right now.</div>
            )}
          </div>

          {/* Doing Right Now: Live Tool Calls & Vision Feed */}
          <div style={{ display: 'grid', gap: 6 }}>
            <div style={{ fontSize: 11.5, opacity: 0.75, display: 'flex', alignItems: 'center', gap: 5 }}>
              <Wrench size={13} /> Live Actions, Tools &amp; Observations ({activityLog.length})
            </div>
            <div style={{ display: 'grid', gap: 5, maxHeight: 190, overflowY: 'auto' }}>
              {activityLog.length ? activityLog.map(item => (
                <div
                  key={item.id}
                  style={{
                    fontSize: 12,
                    padding: '6px 9px',
                    borderRadius: 8,
                    background: item.kind === 'tool' ? 'rgba(56,189,248,0.08)' : item.kind === 'vision' ? 'rgba(168,85,247,0.08)' : 'rgba(255,255,255,0.03)',
                    border: '1px solid rgba(255,255,255,0.06)',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                    <b>{item.title}</b>
                    <span style={{ fontSize: 11, opacity: 0.7 }}>
                      {item.status === 'running' ? '● running' : item.status === 'failed' ? '✕ failed' : new Date(item.ts).toLocaleTimeString()}
                    </span>
                  </div>
                  {item.detail ? <div style={{ opacity: 0.82, marginTop: 2 }}>{item.detail}</div> : null}
                </div>
              )) : (
                <div style={{ fontSize: 12, opacity: 0.6 }}>Tool calls (`droid_look`, `identify_room_people`, `remember_person`, etc.) appear here live as Jaeger runs them.</div>
              )}
            </div>
          </div>

          {/* Direct Test Prompt right inside Droid tab */}
          <div style={{ display: 'flex', gap: 8 }}>
            <input
              type="text"
              value={quickPrompt}
              onChange={e => setQuickPrompt(e.target.value)}
              onKeyDown={e => { if (e.key === 'Enter') void sendDirectPrompt(); }}
              placeholder="Ask Jaeger right here (e.g. 'What objects are on my desk?')"
              style={{ flex: 1, padding: '7px 10px', borderRadius: 8 }}
            />
            <button type="button" className="primary" onClick={() => void sendDirectPrompt()}>
              <Send size={14} /> Ask
            </button>
          </div>
        </section>

        {/* Native Full-Duplex & Hardware AEC Card */}
        <section style={{ padding: 16, borderRadius: 14, border: '1px solid var(--line, rgba(255,255,255,0.1))', background: 'var(--panel, rgba(255,255,255,0.03))', display: 'grid', gap: 12, alignContent: 'start' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <strong style={{ display: 'flex', alignItems: 'center', gap: 6 }}><Radio size={16} /> Native Full-Duplex Audio</strong>
            <span style={{ fontSize: 12, padding: '2px 8px', borderRadius: 999, background: duplexOn ? 'rgba(52,211,153,0.18)' : 'rgba(148,163,184,0.18)', color: duplexOn ? '#34d399' : '#94a3b8' }}>
              {duplexOn ? (aecOn ? 'LIVE · APPLE AEC ON' : 'LIVE · SW GUARD') : 'OFF'}
            </span>
          </div>

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <button type="button" className="primary" disabled={Boolean(busy)} onClick={() => void runAction('duplex.toggle', {}, 'Full-Duplex Toggle')}>
              {duplexOn ? <><MicOff size={14} /> Stop Full-Duplex</> : <><Mic size={14} /> Start Full-Duplex</>}
            </button>
            <button type="button" className="ghost" disabled={Boolean(busy)} onClick={() => void runAction('daily.brief', {}, 'Daily Brief')}>
              Daily Brief Aloud
            </button>
            <button type="button" className="ghost" onClick={() => { void refresh(); void refreshLists(); }}>
              <RefreshCw size={13} /> Refresh
            </button>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, fontSize: 12.5 }}>
            <div>Hardware AEC: <b>{aecOn ? 'Active (VoiceProcessingIO)' : 'Inactive'}</b></div>
            <div>VAD State: <b>{duplex?.audio?.vad_state || 'off'}</b></div>
            <div>Mic Health: <b>{duplex?.audio?.mic_health || 'init'}</b></div>
            <div>Mic RMS: <b>{duplex?.audio?.last_rms ?? 0}</b></div>
            <div>Barge-ins: <b>{duplex?.audio?.barge_in_count ?? 0}</b></div>
            <div>Last Cut-Off: <b>{duplex?.audio?.last_interrupt_ms != null ? `${duplex.audio.last_interrupt_ms} ms` : '—'}</b></div>
            <div>Own-Voice Drops: <b>{duplex?.own_voice_drops ?? 0}</b></div>
            <div>Media Bleed Drops: <b>{duplex?.media_bleed_drops ?? 0}</b></div>
          </div>

          {duplex?.last_heard ? (
            <div style={{ fontSize: 12, padding: '6px 10px', borderRadius: 8, background: 'rgba(255,255,255,0.04)' }}>
              Last heard: <i>"{duplex.last_heard}"</i>
            </div>
          ) : null}

          {duplex?.audio?.aec_error ? (
            <div style={{ fontSize: 11.5, color: '#fbbf24', opacity: 0.9 }}>
              AEC note: {duplex.audio.aec_error}
            </div>
          ) : null}

          <div style={{ borderTop: '1px solid rgba(255,255,255,0.08)', paddingTop: 10 }}>
            <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>macOS Core Audio Hardware</div>
            <div style={{ display: 'grid', gap: 4, fontSize: 12, maxHeight: 140, overflowY: 'auto' }}>
              {devices.map(d => (
                <div key={d.id} style={{ display: 'flex', justifyContent: 'space-between', opacity: d.is_virtual ? 0.55 : 0.95 }}>
                  <span>
                    #{d.id} {d.name} {d.default_input ? '(Default IN)' : ''} {d.default_output ? '(Default OUT)' : ''}
                  </span>
                  <span style={{ opacity: 0.65 }}>{d.transport || 'audio'}</span>
                </div>
              ))}
              {!devices.length ? <span style={{ opacity: 0.6 }}>No Core Audio device list available.</span> : null}
            </div>
          </div>
        </section>

        {/* Watch With Me (Core Audio Media Tap) Card */}
        <section style={{ padding: 16, borderRadius: 14, border: '1px solid var(--line, rgba(255,255,255,0.1))', background: 'var(--panel, rgba(255,255,255,0.03))', display: 'grid', gap: 12, alignContent: 'start' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <strong style={{ display: 'flex', alignItems: 'center', gap: 6 }}><Tv size={16} /> Watch With Me (Separate Media Audio)</strong>
            <span style={{ fontSize: 12, padding: '2px 8px', borderRadius: 999, background: watchOn ? 'rgba(192,132,252,0.2)' : 'rgba(148,163,184,0.18)', color: watchOn ? '#c084fc' : '#94a3b8' }}>
              {watchOn ? (deck?.watch_live?.awaiting_audio ? 'AWAITING AUDIO / TCC' : 'WATCHING') : 'IDLE'}
            </span>
          </div>

          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <select
              aria-label="Mac playback app"
              value={selectedPid}
              onChange={e => setSelectedPid(e.target.value)}
              style={{ flex: '1 1 200px', padding: '6px 8px', borderRadius: 8 }}
            >
              <option value="">Auto-detect active playback app</option>
              {watchProcs.filter(p => p.pid > 1).map(p => (
                <option key={p.pid} value={String(p.pid)}>
                  {p.running_output ? '▶ ' : ''}{p.bundle_id || `PID ${p.pid}`} (PID {p.pid})
                </option>
              ))}
            </select>
            <button
              type="button"
              className="primary"
              disabled={Boolean(busy)}
              onClick={() => void runAction(watchOn ? 'watch.stop' : (selectedPid ? 'watch.start' : 'watch.toggle'), selectedPid ? { pid: Number(selectedPid) } : {}, watchOn ? 'Stop Watch' : 'Start Watch')}
            >
              {watchOn ? 'Stop Watching' : 'Start Watch With Me'}
            </button>
            <button type="button" className="ghost" disabled={Boolean(busy)} onClick={() => void runAction('watch.recap', {}, 'Watch Recap')}>
              Quick Recap
            </button>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, fontSize: 12.5 }}>
            <div>Buffered Segments: <b>{deck?.watch_media_segments ?? 0}</b></div>
            <div>Live Ingested: <b>{deck?.watch_live?.segments_ingested ?? 0}</b></div>
            <div>Audio Windows: <b>{deck?.watch_live?.windows ?? 0}</b></div>
            <div>TV Bleed Filtered: <b>{deck?.room_bleed_suppressed ?? 0}</b></div>
          </div>

          {deck?.watch_live?.error ? (
            <div style={{ fontSize: 12, color: '#f87171' }}>{deck.watch_live.error}</div>
          ) : null}
        </section>

        {/* Multi-Engine Voice Switcher Card */}
        <VoiceEnginePanel compact />

        {/* People in Room & Multi-Person Face Memory Card */}
        <section style={{ padding: 16, borderRadius: 14, border: '1px solid var(--line, rgba(255,255,255,0.1))', background: 'var(--panel, rgba(255,255,255,0.03))', display: 'grid', gap: 12 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <strong style={{ display: 'flex', alignItems: 'center', gap: 6 }}><Users size={16} /> People in Room &amp; Face Memory</strong>
            <button type="button" className="ghost" disabled={Boolean(busy)} onClick={() => void scanRoom()}>
              <RefreshCw size={13} /> Scan Room
            </button>
          </div>

          <div style={{ fontSize: 12.5, opacity: 0.85 }}>
            {roomScan?.summary || 'Click Scan Room (or wake Jaeger) to detect and identify everyone in frame.'}
          </div>

          {roomScan?.faces?.length ? (
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {roomScan.faces.map(f => (
                <span
                  key={f.slot}
                  style={{
                    fontSize: 12,
                    padding: '3px 9px',
                    borderRadius: 999,
                    background: f.matched ? 'rgba(52,211,153,0.16)' : 'rgba(56,189,248,0.16)',
                    color: f.matched ? '#34d399' : '#38bdf8',
                  }}
                >
                  {f.matched ? `${f.name} (${f.role || 'known'})` : `New #${f.slot}`} · {f.position || 'center'}
                </span>
              ))}
            </div>
          ) : null}

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 110px 100px', gap: 6 }}>
            <input
              type="text"
              placeholder="Name (e.g. Alex)"
              value={enrollName}
              onChange={e => setEnrollName(e.target.value)}
              style={{ padding: '6px 8px', borderRadius: 8 }}
            />
            <select aria-label="Person role" value={enrollRole} onChange={e => setEnrollRole(e.target.value)} style={{ padding: '6px 8px', borderRadius: 8 }}>
              <option value="owner">Owner</option>
              <option value="family">Family</option>
              <option value="friend">Friend</option>
              <option value="colleague">Colleague</option>
              <option value="guest">Guest</option>
            </select>
            <select aria-label="Position in frame" value={enrollPos} onChange={e => setEnrollPos(e.target.value)} style={{ padding: '6px 8px', borderRadius: 8 }}>
              <option value="auto">Auto</option>
              <option value="left">Left</option>
              <option value="center">Center</option>
              <option value="right">Right</option>
            </select>
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <input
              type="text"
              placeholder="Optional note (e.g. coworker on robotics project)"
              value={enrollNotes}
              onChange={e => setEnrollNotes(e.target.value)}
              style={{ flex: 1, padding: '6px 8px', borderRadius: 8 }}
            />
            <button type="button" className="primary" disabled={Boolean(busy)} onClick={() => void enrollPerson()}>
              <UserPlus size={14} /> Remember
            </button>
          </div>

          {people.length ? (
            <div style={{ display: 'grid', gap: 6, maxHeight: 160, overflowY: 'auto' }}>
              {people.map(p => (
                <div
                  key={p.person_id}
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    padding: '6px 10px',
                    borderRadius: 8,
                    background: 'rgba(255,255,255,0.03)',
                    fontSize: 12.5,
                  }}
                >
                  <div>
                    <b>{p.name}</b> <span style={{ opacity: 0.65 }}>({p.role})</span>
                    <div style={{ fontSize: 11.5, opacity: 0.65 }}>
                      {p.face_samples ?? 0} face · {p.voice_samples ?? 0} voice{p.notes ? ` · ${p.notes}` : ''}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="ghost"
                    disabled={Boolean(busy)}
                    onClick={() => void forgetPerson(p.person_id, p.name)}
                    title={`Forget ${p.name}`}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <div style={{ fontSize: 12, opacity: 0.65 }}>No faces enrolled locally yet. Introduce yourself by voice or use Remember above.</div>
          )}
        </section>

        {/* Her OS1 + B-Bot Operator Calibration Card */}
        <section style={{ padding: 16, borderRadius: 14, border: '1px solid var(--line, rgba(255,255,255,0.1))', background: 'var(--panel, rgba(255,255,255,0.03))', display: 'grid', gap: 10, gridColumn: '1 / -1' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
            <div>
              <strong>OS1 Operator Calibration (Her / B-Bot Registration)</strong>
              <div style={{ fontSize: 12, opacity: 0.72 }}>
                Registers you with Jaeger and shapes his default agent architecture, voice vibe, candor, and autonomy.
              </div>
            </div>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <span style={{ fontSize: 12, padding: '2px 8px', borderRadius: 999, background: calSaved ? 'rgba(52,211,153,0.18)' : 'rgba(250,204,21,0.18)', color: calSaved ? '#34d399' : '#facc15' }}>
                {calSaved ? 'CALIBRATED' : 'NOT CALIBRATED'}
              </span>
              <button
                type="button"
                className="ghost"
                disabled={Boolean(busy)}
                onClick={() => void runAction('droid.os1_calibration_start', {}, 'Live Voice OS1 Calibration')}
              >
                <Sparkles size={14} /> Run Live Voice Setup
              </button>
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(210px, 1fr))', gap: 10, fontSize: 12.5 }}>
            <label style={{ display: 'grid', gap: 4 }}>
              <span>Your Name (Primary Operator)</span>
              <input
                type="text"
                value={cal.owner_name}
                onChange={e => setCal({ ...cal, owner_name: e.target.value })}
                placeholder="What should Jaeger call you?"
                style={{ padding: '6px 8px', borderRadius: 8 }}
              />
            </label>
            <label style={{ display: 'grid', gap: 4 }}>
              <span>Agent Name (blank = he chooses his own!)</span>
              <input
                type="text"
                value={cal.ai_name}
                onChange={e => setCal({ ...cal, ai_name: e.target.value })}
                placeholder="Unnamed — let him think & pick one"
                style={{ padding: '6px 8px', borderRadius: 8 }}
              />
            </label>
            <label style={{ display: 'grid', gap: 4 }}>
              <span>Unit Designation (optional)</span>
              <input
                type="text"
                value={cal.unit_id}
                onChange={e => setCal({ ...cal, unit_id: e.target.value })}
                placeholder="e.g. JAEGER-01"
                style={{ padding: '6px 8px', borderRadius: 8 }}
              />
            </label>
            <label style={{ display: 'grid', gap: 4 }}>
              <span>Default Agent Architecture</span>
              <select
                value={cal.architecture_mode}
                onChange={e => setCal({ ...cal, architecture_mode: e.target.value })}
                style={{ padding: '6px 8px', borderRadius: 8 }}
              >
                <option value="co_builder">Co-Builder (build, test &amp; challenge together)</option>
                <option value="proactive_partner">Proactive Partner (checks in &amp; anticipates)</option>
                <option value="challenger">Sharp Challenger (debates &amp; pressure-tests ideas)</option>
                <option value="quiet_specialist">Quiet Specialist (calm, speaks when asked)</option>
              </select>
            </label>
            <label style={{ display: 'grid', gap: 4 }}>
              <span>Social Style</span>
              <select
                value={cal.social_style}
                onChange={e => setCal({ ...cal, social_style: e.target.value })}
                style={{ padding: '6px 8px', borderRadius: 8 }}
              >
                <option value="warm_casual">Warm &amp; Grounded (Her OS1 feel)</option>
                <option value="playful_banter">Playful Banter &amp; Dry Wit</option>
                <option value="calm_focused">Calm &amp; Focused</option>
                <option value="crisp_direct">Crisp &amp; Direct</option>
              </select>
            </label>
            <label style={{ display: 'grid', gap: 4 }}>
              <span>Honesty &amp; Pushback</span>
              <select
                value={cal.candor}
                onChange={e => setCal({ ...cal, candor: e.target.value })}
                style={{ padding: '6px 8px', borderRadius: 8 }}
              >
                <option value="brutally_honest">Brutally Honest (tell me when I am wrong)</option>
                <option value="balanced_direct">Direct &amp; Constructive</option>
                <option value="encouraging">Warm &amp; Encouraging</option>
              </select>
            </label>
            <label style={{ display: 'grid', gap: 4 }}>
              <span>Autonomy Posture</span>
              <select
                value={cal.autonomy_posture}
                onChange={e => setCal({ ...cal, autonomy_posture: e.target.value })}
                style={{ padding: '6px 8px', borderRadius: 8 }}
              >
                <option value="draft_and_prep">Draft &amp; Prep (ask before external side effects)</option>
                <option value="high_trust_copilot">High-Trust Co-Pilot (act freely inside safety rails)</option>
                <option value="ask_first">Ask First (confirm before major steps)</option>
              </select>
            </label>
          </div>

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <input
              type="text"
              placeholder="Optional bond notes (what you're building, pet peeves, how you like to be tested)…"
              value={cal.bond_notes}
              onChange={e => setCal({ ...cal, bond_notes: e.target.value })}
              style={{ flex: '1 1 320px', padding: '7px 10px', borderRadius: 8 }}
            />
            <button type="button" className="primary" disabled={Boolean(busy)} onClick={() => void saveCalibration()}>
              Save OS1 Calibration
            </button>
          </div>
        </section>
      </div>
    </div>
  );
}
