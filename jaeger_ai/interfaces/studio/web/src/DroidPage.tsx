import { useCallback, useEffect, useRef, useState } from 'react';

type DroidStatusPayload = {
  awake?: boolean;
  sleeping?: boolean;
  camera?: string;
  estop_latched?: boolean;
  estop_active?: boolean;
  pose?: { pan_deg?: number; tilt_deg?: number; zoom?: number; tracking?: boolean };
};

type WatchStatusPayload = {
  audio_streams?: {
    media_segments_buffered?: number;
    room_bleed_suppressed?: number;
    latest_media_preview?: string;
  };
  world_audiovisual_count?: number;
};

type PersonRecord = {
  person_id: string;
  name: string;
  role: string;
  face_samples?: number;
  notes?: string;
};

type CalibrationPayload = {
  owner_name?: string;
  ai_name?: string;
  voice_engine?: string;
  voice_id?: string;
  calibrated?: boolean;
  calibration?: {
    architecture_mode?: string;
    social_style?: string;
    candor?: string;
    autonomy_posture?: string;
    bond_notes?: string;
  };
};

type SafetyStatus = {
  estop_engaged?: boolean;
  estop_reason?: string;
  armed?: boolean;
  boot_id?: string;
  arm_epoch?: number;
  persisted?: boolean;
  watchdog?: { running?: boolean; tripped?: boolean; timeout_s?: number };
};

export function DroidPage({ onNavigate }: { onNavigate?: (page: string) => void }) {
  const [droid, setDroid] = useState<DroidStatusPayload | null>(null);
  const [watch, setWatch] = useState<WatchStatusPayload | null>(null);
  const [people, setPeople] = useState<PersonRecord[]>([]);
  const [liveObjects, setLiveObjects] = useState<Array<{ label: string; confidence: number; position?: string }>>([]);
  const [liveEvents, setLiveEvents] = useState<Array<{ title: string; detail: string; ts: number }>>([]);
  const [agentPhase, setAgentPhase] = useState<string>('Idle');
  const [roomSummary, setRoomSummary] = useState<string>('');
  const [enrollName, setEnrollName] = useState('');
  const [enrollRole, setEnrollRole] = useState('owner');
  const [cal, setCal] = useState({
    owner_name: '',
    ai_name: 'Jaeger',
    voice_engine: 'kokoro',
    voice_id: 'default',
    architecture_mode: 'co_builder',
    social_style: 'warm_casual',
    candor: 'balanced_direct',
    autonomy_posture: 'draft_and_prep',
  });
  const [lookResult, setLookResult] = useState<string>('');
  const [notice, setNotice] = useState<string>('');
  const [busy, setBusy] = useState(false);
  const [estopNotice, setEstopNotice] = useState('');
  const [estopPending, setEstopPending] = useState(false);
  const estopRequest = useRef(false);
  const safetyRevision = useRef(0);
  const [streamTick, setStreamTick] = useState(0);
  const [safetyState, setSafetyState] = useState<SafetyStatus | null>(null);
  const [powerState, setPowerState] = useState<{
    tier?: string;
    source?: string;
    telemetry_known?: boolean;
    percent?: number | null;
    estimated_runtime_min?: number | null;
    stale?: boolean;
  } | null>(null);
  const [deviceManifest, setDeviceManifest] = useState<{
    device_count?: number;
    ready_count?: number;
    profile?: { profile_name?: string; chassis_class?: string };
    manifest?: { devices?: Array<{ device_id: string; kind: string; label: string; status: string; simulated?: boolean }> };
  } | null>(null);
  const [hiveState, setHiveState] = useState<{
    identity?: { node_id?: string; display_name?: string };
    active_peer_count?: number;
    outbox_count?: number;
    inbox_count?: number;
  } | null>(null);
  const [modState, setModState] = useState<{
    preset?: string;
    presets?: Array<{ id: string; label: string; description: string }>;
    modules?: Record<string, { id: string; kind: string; label: string; description: string; enabled: boolean }>;
  } | null>(null);
  const [deckState, setDeckState] = useState<{
    droid_awake?: boolean;
    eyes_mode?: string;
    screen_input_enabled?: boolean;
    host_duplex_running?: boolean;
    live_vision_running?: boolean;
    watch_live?: { running?: boolean };
    headlights?: { lit?: boolean; enabled?: boolean };
    autonomy?: { score?: number; level?: number; label?: string; mind_mode?: string; active_senses?: number };
    approvals?: { pending_count?: number; items?: Array<{ id: string; tool_name: string; prompt: string }> };
    audio_output?: { default_name?: string; short_label?: string; is_internal?: boolean };
    native_deck?: { hid?: { connected?: boolean } };
  } | null>(null);

  const refresh = useCallback(async () => {
    const revision = safetyRevision.current;
    const refreshStatus = async <T,>(path: string, apply: (status: T) => void) => {
      try {
        const response = await fetch(path, { cache: 'no-store', signal: AbortSignal.timeout(6000) });
        if (!response.ok) return;
        const status = await response.json() as T;
        if (safetyRevision.current === revision) apply(status);
      } catch {
        // Keep the last confirmed status until this read can recover.
      }
    };
    void refreshStatus<DroidStatusPayload>('/v1/droid/status', setDroid);
    void refreshStatus<SafetyStatus>('/v1/safety', setSafetyState);
    try {
      const [wRes, pRes, detRes, mRes, deckRes, pwrRes, devRes, hiveRes] = await Promise.all([
        fetch('/v1/watch/status', { cache: 'no-store' }),
        fetch('/v1/droid/people', { cache: 'no-store' }),
        fetch('/v1/droid/detections', { cache: 'no-store' }),
        fetch('/v1/system/modules', { cache: 'no-store' }),
        fetch('/api/deck/state', { cache: 'no-store' }),
        fetch('/v1/power', { cache: 'no-store' }).catch(() => null),
        fetch('/v1/devices', { cache: 'no-store' }).catch(() => null),
        fetch('/v1/hive/status', { cache: 'no-store' }).catch(() => null),
      ]);
      if (wRes.ok) setWatch(await wRes.json());
      if (pRes.ok) {
        const pj = await pRes.json();
        setPeople(Array.isArray(pj.people) ? pj.people : []);
        if (pj.last_scan?.summary) setRoomSummary(String(pj.last_scan.summary));
      }
      if (detRes.ok) {
        const dj = await detRes.json();
        setLiveObjects(Array.isArray(dj.objects) ? dj.objects : []);
      }
      if (mRes.ok) setModState(await mRes.json());
      if (deckRes.ok) setDeckState(await deckRes.json());
      if (pwrRes?.ok) setPowerState(await pwrRes.json());
      if (devRes?.ok) setDeviceManifest(await devRes.json());
      if (hiveRes?.ok) setHiveState(await hiveRes.json());
    } catch {
      // Gateway offline
    }
  }, []);

  const runDeckAction = async (action: string, args: Record<string, unknown> = {}, label?: string) => {
    setBusy(true);
    setNotice('');
    try {
      const res = await fetch('/api/deck/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Jaeger-Request': '1' },
        body: JSON.stringify({ action, args }),
      });
      const data = await res.json().catch(() => ({ ok: res.ok }));
      if (!res.ok || data.ok === false) {
        setNotice(String(data.error || `${label || action} failed`));
      } else if (label) {
        setNotice(label);
      }
      setStreamTick(t => t + 1);
      await refresh();
    } catch {
      setNotice('Droid controls could not reach the device service.');
    } finally {
      setBusy(false);
    }
  };

  const updateModules = async (payload: Record<string, unknown>, label: string) => {
    setBusy(true);
    setNotice('');
    try {
      const res = await fetch('/v1/system/modules', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({ ok: res.ok }));
      if (data?.ok) {
        setModState(data);
        setNotice(`${label}: ${String(data.preset || 'custom')} mode`);
      } else {
        setNotice(`${label}: ${data?.error || 'failed'}`);
      }
      setStreamTick(t => t + 1);
      await refresh();
    } catch {
      setNotice(`${label}: device service unavailable.`);
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (typeof EventSource === 'undefined') return;
    const es = new EventSource('/v1/sessions/sess_jaeger_chat/events?after_seq=latest');
    const closeEs = () => { es.close(); };
    window.addEventListener('pagehide', closeEs);
    window.addEventListener('beforeunload', closeEs);
    es.onmessage = ev => {
      try {
        const msg = JSON.parse(ev.data);
        const kind = String(msg?.event || msg?.type || '');
        const p = msg?.payload || msg || {};
        if (kind === 'thinking.delta') {
          setAgentPhase('Thinking');
        } else if (kind === 'tool.started' || kind === 'tool.completed') {
          const toolName = String(p.tool || 'tool');
          setAgentPhase(kind === 'tool.started' ? `Running ${toolName}` : 'Reviewing');
          setLiveEvents(prev => [{ title: `${toolName} (${kind.split('.')[1]})`, detail: String(p.summary || p.result || '').slice(0, 140), ts: Date.now() }, ...prev].slice(0, 10));
        } else if (kind === 'vision.observation') {
          setLiveEvents(prev => [{ title: 'Vision identified', detail: String(p.label || '').slice(0, 160), ts: Date.now() }, ...prev].slice(0, 10));
        } else if (kind === 'run.completed') {
          setAgentPhase('Idle');
        }
      } catch {
        // ignore
      }
    };
    return () => {
      window.removeEventListener('pagehide', closeEs);
      window.removeEventListener('beforeunload', closeEs);
      es.close();
    };
  }, []);

  useEffect(() => {
    void refresh();
    fetch('/v1/identity/calibration', { cache: 'no-store' })
      .then(r => (r.ok ? r.json() : null))
      .then((cj: CalibrationPayload | null) => {
        if (!cj) return;
        const sc = cj.calibration || {};
        setCal(prev => ({
          owner_name: cj.owner_name && cj.owner_name !== 'Owner' ? cj.owner_name : prev.owner_name,
          ai_name: cj.ai_name || prev.ai_name,
          voice_engine: cj.voice_engine || prev.voice_engine,
          voice_id: cj.voice_id || prev.voice_id,
          architecture_mode: sc.architecture_mode || prev.architecture_mode,
          social_style: sc.social_style || prev.social_style,
          candor: sc.candor || prev.candor,
          autonomy_posture: sc.autonomy_posture || prev.autonomy_posture,
        }));
      })
      .catch(() => undefined);
    const id = window.setInterval(() => { void refresh(); }, 2500);
    return () => window.clearInterval(id);
  }, [refresh]);

  const act = async (action: string, extra: Record<string, unknown> = {}) => {
    setBusy(true);
    setNotice('');
    try {
      const res = await fetch('/v1/droid/act', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, ...extra }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok === false) {
        setNotice(String(data.error || `Droid ${action} failed`));
      } else {
        setNotice(`Droid ${action} complete.`);
        if (action === 'camera_on' || action === 'wake') setStreamTick(t => t + 1);
      }
      await refresh();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const lookNow = async () => {
    setBusy(true);
    setNotice('');
    try {
      const res = await fetch('/v1/droid/look', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question: 'Briefly describe what is directly visible in front of the camera right now.' }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data.ok === false) {
        setNotice(String(data.error || 'Look failed'));
      } else {
        setLookResult(`${data.observation || ''} (${data.frame_age_ms ?? '?'} ms frame · ${data.vision_ms ?? '?'} ms vision)`);
      }
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const changeEstop = async (active: boolean) => {
    if (estopRequest.current) return;
    estopRequest.current = true;
    setEstopPending(true);
    setEstopNotice('');
    const failureMessage = active ? 'Emergency stop could not be confirmed.' : 'E-Stop release could not be confirmed.';
    try {
      const res = await fetch('/v1/system/estop', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ active, reason: active ? 'studio_droid_tab' : 'studio_operator_release' }),
        signal: AbortSignal.timeout(6000),
      });
      const result: { ok?: boolean; error?: string; resources?: { estop_active?: boolean }; safety?: SafetyStatus } =
        await res.json().catch(() => ({}));
      const reportedLatch = result.resources?.estop_active ?? result.safety?.estop_engaged;
      if (!res.ok || result.ok !== true || (typeof reportedLatch === 'boolean' && reportedLatch !== active)) {
        setEstopNotice(result.error || failureMessage);
        return;
      }
      // Older telemetry must not replace the acknowledged latch state.
      safetyRevision.current++;
      setDroid(current => ({ ...current, estop_latched: active, estop_active: active }));
      setSafetyState(current => ({ ...current, ...result.safety, estop_engaged: active, armed: false }));
      setEstopNotice(active
        ? 'Durable E-Stop latched (persisted across restart). Release & re-arm explicitly to resume motion.'
        : 'E-Stop released. Physical actuators remain DISARMED until explicitly armed.');
    } catch {
      setEstopNotice(failureMessage);
    } finally {
      estopRequest.current = false;
      setEstopPending(false);
      void refresh();
    }
  };

  const toggleArmMotion = async () => {
    if (estop || estopRequest.current) return;
    const revision = safetyRevision.current;
    setBusy(true);
    setEstopNotice('');
    const armed = Boolean(safetyState?.armed);
    try {
      const res = await fetch(armed ? '/v1/safety/disarm' : '/v1/safety/arm', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason: 'studio_operator' }),
      });
      const data = await res.json().catch(() => ({}));
      if (safetyRevision.current === revision && !estopRequest.current) {
        setNotice(res.ok && data.ok !== false ? (armed ? 'Actuators DISARMED.' : 'Actuators ARMED (epoch fenced).') : String(data.error || 'Arm toggle failed'));
      }
      await refresh();
    } catch {
      if (safetyRevision.current === revision && !estopRequest.current) setNotice('Could not reach safety supervisor.');
    } finally {
      setBusy(false);
    }
  };

  const awake = Boolean(droid?.awake);
  const estop = Boolean(safetyState?.estop_engaged || droid?.estop_latched || droid?.estop_active);
  const pose = droid?.pose || {};

  return (
    <div style={{ padding: '20px 24px 36px', maxWidth: 1080, margin: '0 auto', display: 'grid', gap: 16 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
        <div>
          <h2 style={{ margin: 0, fontSize: 20 }}>Droid OS &amp; Embodiment</h2>
          <p style={{ margin: '4px 0 0', opacity: 0.7, fontSize: 13 }}>
            Chassis-independent robotics runtime: local vision, headless voice, durable E-Stop, power &amp; Hive status
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button type="button" disabled={busy} onClick={() => void act(awake ? 'camera_off' : 'camera_on')}>
            {awake ? 'Privacy Park (-85°)' : 'Wake Camera'}
          </button>
          <button type="button" disabled={busy} onClick={() => void lookNow()}>
            What Am I Holding?
          </button>
          <button type="button" disabled={estopPending} onClick={() => void changeEstop(true)}>
            Emergency Stop (Latch)
          </button>
          {estop ? (
            <button type="button" disabled={busy || estopPending} onClick={() => void changeEstop(false)}>
              Release E-Stop
            </button>
          ) : (
            <button type="button" disabled={busy || estopPending} onClick={() => void toggleArmMotion()}>
              {safetyState?.armed ? 'Disarm Motion' : 'Arm Motion'}
            </button>
          )}
          {estop ? <span role="status">Emergency stop latched</span> : null}
          <a href="#stream-deck" style={{ alignSelf: 'center', fontSize: 13, display: 'inline-flex', alignItems: 'center', minHeight: 28, padding: '0 4px' }}>Stream Deck →</a>
          {onNavigate ? <button type="button" onClick={() => onNavigate('chat')}>Back to Chat</button> : null}
        </div>
      </div>

      {(safetyState || powerState || deviceManifest || hiveState) ? (
        <section style={{ padding: 14, borderRadius: 12, border: '1px solid var(--border, rgba(255,255,255,0.12))', display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 10, fontSize: 12.5 }}>
          <div>
            <div style={{ opacity: 0.65, fontSize: 11, textTransform: 'uppercase' }}>Safety Supervisor</div>
            <div>E-Stop: <b>{estop ? 'LATCHED' : 'CLEAR'}</b> · Motion: <b>{safetyState?.armed ? 'ARMED' : 'DISARMED'}</b></div>
            <div style={{ opacity: 0.72 }}>Epoch #{safetyState?.arm_epoch ?? 0} · {safetyState?.persisted ? 'Persisted lock' : 'Volatile'}</div>
          </div>
          <div>
            <div style={{ opacity: 0.65, fontSize: 11, textTransform: 'uppercase' }}>Power &amp; Battery</div>
            <div>Tier: <b>{String(powerState?.tier || 'unknown').toUpperCase()}</b>{powerState?.percent != null ? ` (${powerState.percent}%)` : ''}</div>
            <div style={{ opacity: 0.72 }}>{powerState?.telemetry_known ? `Runtime: ${powerState?.estimated_runtime_min ?? '?'} min` : 'Telemetry unknown (honest fallback)'}</div>
          </div>
          <div>
            <div style={{ opacity: 0.65, fontSize: 11, textTransform: 'uppercase' }}>Device Registry</div>
            <div>Profile: <b>{deviceManifest?.profile?.profile_name || 'default'}</b> ({deviceManifest?.ready_count ?? 0}/{deviceManifest?.device_count ?? 0} ready)</div>
            <div style={{ opacity: 0.72 }}>Chassis: {deviceManifest?.profile?.chassis_class || 'generic'}</div>
          </div>
          <div>
            <div style={{ opacity: 0.65, fontSize: 11, textTransform: 'uppercase' }}>Hive Mind Node</div>
            <div>Node: <b>{hiveState?.identity?.node_id || 'local'}</b></div>
            <div style={{ opacity: 0.72 }}>Peers: {hiveState?.active_peer_count ?? 0} · Outbox: {hiveState?.outbox_count ?? 0} · Inbox: {hiveState?.inbox_count ?? 0}</div>
          </div>
        </section>
      ) : null}

      {estopNotice && (
        <div role="status" style={{ padding: '8px 12px', borderRadius: 8, background: 'rgba(56,189,248,0.12)', fontSize: 13 }}>
          {estopNotice}
        </div>
      )}
      {notice ? (
        <div role="status" style={{ padding: '8px 12px', borderRadius: 8, background: 'rgba(56,189,248,0.12)', fontSize: 13 }}>
          {notice}
        </div>
      ) : null}

      {deckState ? (
        <section style={{ padding: 16, borderRadius: 14, border: '1px solid var(--border, rgba(255,255,255,0.12))', background: 'rgba(255,255,255,0.02)', display: 'grid', gap: 14 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
              <div>
                <div style={{ fontSize: 11, textTransform: 'uppercase', letterSpacing: '0.08em', opacity: 0.65 }}>Autonomy Score</div>
                <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
                  <strong style={{ fontSize: 26, lineHeight: 1.1 }}>{deckState.autonomy?.score ?? 0}</strong>
                  <span style={{ fontSize: 12, opacity: 0.75 }}>/ 100 · L{deckState.autonomy?.level ?? 0} {deckState.autonomy?.label ?? 'STANDBY'}</span>
                </div>
              </div>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {[
                  { lvl: 1, name: 'L1 Passive' },
                  { lvl: 2, name: 'L2 Assist' },
                  { lvl: 3, name: 'L3 Co-Pilot' },
                  { lvl: 4, name: 'L4 Idle Life' },
                ].map(opt => {
                  const active = (deckState.autonomy?.level ?? 0) === opt.lvl;
                  return (
                    <button
                      key={opt.lvl}
                      type="button"
                      disabled={busy}
                      onClick={() => void runDeckAction('autonomy.set', { level: opt.lvl }, `Autonomy set to ${opt.name}`)}
                      style={{
                        fontSize: 12,
                        fontWeight: active ? 700 : 400,
                        borderColor: active ? '#a855f7' : undefined,
                        background: active ? 'rgba(168,85,247,0.18)' : undefined,
                      }}
                    >
                      {opt.name}
                    </button>
                  );
                })}
              </div>
            </div>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              {(deckState.approvals?.pending_count ?? 0) > 0 ? (
                <>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void runDeckAction('approvals.approve_next', {}, 'Approved next pending action.')}
                    style={{ borderColor: '#f59e0b', background: 'rgba(245,158,11,0.18)', fontWeight: 600 }}
                  >
                    Approve ({deckState.approvals?.pending_count})
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void runDeckAction('approvals.deny_next', {}, 'Denied next pending action.')}
                  >
                    Deny
                  </button>
                </>
              ) : (
                <span style={{ fontSize: 12, opacity: 0.65 }}>Approvals: Clear (0)</span>
              )}
              <button
                type="button"
                disabled={busy}
                onClick={() => void runDeckAction(deckState.droid_awake ? 'droid.sleep_mode' : 'droid.wake_ritual', {}, deckState.droid_awake ? 'Droid entering Standby…' : 'Waking Droid…')}
              >
                {deckState.droid_awake ? 'Sleep (Standby)' : 'Wake Droid'}
              </button>
            </div>
          </div>

          <div style={{ display: 'grid', gap: 8 }}>
            <div style={{ fontSize: 11, textTransform: 'uppercase', letterSpacing: '0.08em', opacity: 0.65 }}>
              Sensory Inputs to Droid (Synced 1:1 with Stream Deck)
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button
                type="button"
                disabled={busy}
                onClick={() => void runDeckAction('duplex.toggle', {}, 'Toggled Mic input')}
                style={{
                  borderColor: deckState.host_duplex_running ? '#06b6d4' : undefined,
                  background: deckState.host_duplex_running ? 'rgba(6,182,212,0.16)' : undefined,
                }}
              >
                Mic: <b>{deckState.host_duplex_running ? 'LISTEN' : 'MUTED'}</b>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void runDeckAction('droid.eyes_cycle', {}, 'Cycled Eyes (Camera + Gimbal)')}
                style={{
                  borderColor: deckState.eyes_mode && deckState.eyes_mode !== 'parked' ? '#10b981' : undefined,
                  background: deckState.eyes_mode && deckState.eyes_mode !== 'parked' ? 'rgba(16,185,129,0.16)' : undefined,
                }}
              >
                Eyes (Cam + Gimbal): <b>{String(deckState.eyes_mode || 'parked').toUpperCase()}</b>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void runDeckAction('droid.live_vision_toggle', {}, 'Toggled Gemma Vision')}
                style={{
                  borderColor: deckState.live_vision_running ? '#a855f7' : undefined,
                  background: deckState.live_vision_running ? 'rgba(168,85,247,0.16)' : undefined,
                }}
              >
                Vision: <b>{deckState.live_vision_running ? 'ON' : 'OFF'}</b>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void runDeckAction('screen.toggle', {}, 'Toggled Screen input')}
                style={{
                  borderColor: deckState.screen_input_enabled ? '#38bdf8' : undefined,
                  background: deckState.screen_input_enabled ? 'rgba(56,189,248,0.16)' : undefined,
                }}
              >
                Screen: <b>{deckState.screen_input_enabled ? 'LIVE' : 'OFF'}</b>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void runDeckAction('watch.toggle', {}, 'Toggled Watch-Along')}
                style={{
                  borderColor: deckState.watch_live?.running ? '#ec4899' : undefined,
                  background: deckState.watch_live?.running ? 'rgba(236,72,153,0.16)' : undefined,
                }}
              >
                Watch-Along: <b>{deckState.watch_live?.running ? 'LIVE' : 'OFF'}</b>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void runDeckAction('audio.output_toggle', {}, 'Switched media audio output')}
                title="Voice output stays on the configured host speaker; this switches browser/media output"
              >
                Media Audio: <b>{deckState.audio_output?.default_name || deckState.audio_output?.short_label || 'Monitor'}</b>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void runDeckAction('droid.headlights_toggle', {}, 'Toggled Aux Light')}
                style={{
                  borderColor: deckState.headlights?.lit ? '#fbbf24' : undefined,
                  background: deckState.headlights?.lit ? 'rgba(251,191,36,0.16)' : undefined,
                }}
              >
                Aux Light: <b>{deckState.headlights?.lit ? 'ON' : 'OFF'}</b>
              </button>
            </div>
          </div>
        </section>
      ) : null}

      {modState?.modules ? (
        <section style={{ padding: 14, borderRadius: 12, border: '1px solid var(--border, rgba(255,255,255,0.12))', display: 'grid', gap: 10 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
            <strong>Inputs &amp; Interfaces (Hot Toggles)</strong>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
              {(modState.presets || []).map(p => (
                <button
                  key={p.id}
                  type="button"
                  disabled={busy}
                  title={p.description}
                  onClick={() => void updateModules({ preset: p.id }, `Preset ${p.label}`)}
                  style={{
                    fontWeight: modState.preset === p.id ? 700 : 400,
                    borderColor: modState.preset === p.id ? '#34d399' : undefined,
                  }}
                >
                  {p.label}
                </button>
              ))}
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {Object.values(modState.modules).map(mod => (
              <button
                key={mod.id}
                type="button"
                disabled={busy}
                title={mod.description}
                onClick={() => void updateModules({ module: mod.id, enabled: !mod.enabled }, mod.label)}
                style={{
                  fontSize: 12,
                  borderColor: mod.enabled ? 'rgba(52,211,153,0.45)' : undefined,
                  background: mod.enabled ? 'rgba(52,211,153,0.12)' : undefined,
                }}
              >
                {mod.label}: <b>{mod.enabled ? 'ON' : 'OFF'}</b>
              </button>
            ))}
          </div>
        </section>
      ) : null}

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(320px, 1fr))', gap: 16 }}>
        <section style={{ padding: 16, borderRadius: 12, border: '1px solid var(--border, rgba(255,255,255,0.12))', display: 'grid', gap: 10 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between' }}>
            <strong>Live Camera Feed</strong>
            <span>{awake ? 'LIVE' : 'PARKED'}</span>
          </div>
          <div style={{ aspectRatio: '16 / 9', borderRadius: 10, overflow: 'hidden', background: '#0b0f17', display: 'grid', placeItems: 'center' }}>
            {awake ? (
              <img key={streamTick} src={`/v1/droid/camera-stream?t=${streamTick}`} alt="Live Droid camera" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
            ) : (
              <span style={{ opacity: 0.7, fontSize: 13 }}>Camera parked ({pose.tilt_deg ?? -85}°)</span>
            )}
          </div>
          <div style={{ display: 'flex', gap: 12, fontSize: 12.5, opacity: 0.8 }}>
            <span>Pan: <b>{pose.pan_deg ?? 0}°</b></span>
            <span>Tilt: <b>{pose.tilt_deg ?? 0}°</b></span>
            <span>Zoom: <b>{pose.zoom ?? 1}×</b></span>
            <span>Track: <b>{pose.tracking ? 'ON' : 'OFF'}</b></span>
          </div>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <button type="button" disabled={busy} onClick={() => void act('look_at', { pan_delta: -25 })}>← Left</button>
            <button type="button" disabled={busy} onClick={() => void act('center')}>Center</button>
            <button type="button" disabled={busy} onClick={() => void act('look_at', { pan_delta: 25 })}>Right →</button>
            <button type="button" disabled={busy} onClick={() => void act('track_person', { enabled: !pose.tracking })}>
              {pose.tracking ? 'Stop Track' : 'Track Me'}
            </button>
            <button type="button" disabled={busy} onClick={() => void act('look_around')}>Scan Surroundings</button>
          </div>
          {lookResult ? <div style={{ fontSize: 12.5, padding: 8, borderRadius: 8, background: 'rgba(255,255,255,0.04)' }}>{lookResult}</div> : null}
          {liveObjects.length ? (
            <div style={{ fontSize: 12, opacity: 0.85 }}>
              Live objects: {liveObjects.map(o => `${o.label} ${Math.round(o.confidence * 100)}%`).join(' · ')}
            </div>
          ) : null}
        </section>

        <section style={{ padding: 16, borderRadius: 12, border: '1px solid var(--border, rgba(255,255,255,0.12))', display: 'grid', gap: 10, alignContent: 'start' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <strong>Agent Mind · Thinking, Planning &amp; Doing</strong>
            <span style={{ fontSize: 12, opacity: 0.8 }}>{agentPhase}</span>
          </div>
          {liveEvents.length ? (
            <div style={{ display: 'grid', gap: 6, maxHeight: 160, overflowY: 'auto', fontSize: 12 }}>
              {liveEvents.map((e, i) => (
                <div key={`${e.ts}_${i}`} style={{ padding: '5px 8px', borderRadius: 6, background: 'rgba(255,255,255,0.04)' }}>
                  <b>{e.title}</b>{e.detail ? ` — ${e.detail}` : ''}
                </div>
              ))}
            </div>
          ) : (
            <div style={{ fontSize: 12, opacity: 0.65 }}>Live thinking, tool calls, and visual observations stream here in real time.</div>
          )}
        </section>

        <section style={{ padding: 16, borderRadius: 12, border: '1px solid var(--border, rgba(255,255,255,0.12))', display: 'grid', gap: 10, alignContent: 'start' }}>
          <strong>Watch-Along Memory &amp; Stream Deck</strong>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, fontSize: 13 }}>
            <div>Media Segments: <b>{watch?.audio_streams?.media_segments_buffered ?? 0}</b></div>
            <div>TV Bleed Filtered: <b>{watch?.audio_streams?.room_bleed_suppressed ?? 0}</b></div>
            <div>World AV Events: <b>{watch?.world_audiovisual_count ?? 0}</b></div>
            <div>E-Stop: <b>{estop ? 'LATCHED' : 'SAFE'}</b></div>
          </div>
          {watch?.audio_streams?.latest_media_preview ? (
            <div style={{ fontSize: 12, opacity: 0.85 }}>Latest media: {watch.audio_streams.latest_media_preview}</div>
          ) : null}
          <div style={{ fontSize: 12, opacity: 0.72, lineHeight: 1.5 }}>
            Native Elgato Stream Deck plugin (<code>com.jaegerai.control.sdPlugin</code>) is installed for your 5×3 Stream Deck and 8×4 MCP Deck with 15 zero-popup Jaeger AI keys.
          </div>
        </section>

        <section style={{ padding: 16, borderRadius: 12, border: '1px solid var(--border, rgba(255,255,255,0.12))', display: 'grid', gap: 10, alignContent: 'start' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <strong>People in Room &amp; Face Memory</strong>
            <button
              type="button"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  const r = await fetch('/v1/droid/people/scan', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ center_on_primary: true }) });
                  const j = await r.json().catch(() => ({}));
                  setRoomSummary(String(j.summary || j.error || 'Scanned'));
                  await refresh();
                } catch {
                  setRoomSummary('Room scan could not reach the device service.');
                } finally {
                  setBusy(false);
                }
              }}
            >
              Identify People
            </button>
          </div>
          <div style={{ fontSize: 12.5, opacity: 0.85 }}>{roomSummary || 'Wake the camera and click Identify People to check who is in view.'}</div>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <input type="text" aria-label="Name to remember" placeholder="Name" value={enrollName} onChange={e => setEnrollName(e.target.value)} style={{ flex: 1, minWidth: 120 }} />
            <select aria-label="Role" value={enrollRole} onChange={e => setEnrollRole(e.target.value)}>
              <option value="owner">Owner</option>
              <option value="family">Family</option>
              <option value="friend">Friend</option>
              <option value="colleague">Colleague</option>
              <option value="guest">Guest</option>
            </select>
            <button
              type="button"
              disabled={busy || !enrollName.trim()}
              onClick={async () => {
                setBusy(true);
                try {
                  const r = await fetch('/v1/droid/people/enroll', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ name: enrollName.trim(), role: enrollRole, enroll_camera: true }),
                  });
                  const j = await r.json().catch(() => ({}));
                  setNotice(j.ok ? `Remembered ${enrollName.trim()}` : String(j.error || 'Enroll failed'));
                  if (j.ok) setEnrollName('');
                  await refresh();
                } catch {
                  setNotice('Face enrollment could not reach the device service.');
                } finally {
                  setBusy(false);
                }
              }}
            >
              Remember Face
            </button>
          </div>
          <div style={{ fontSize: 12, opacity: 0.78 }}>
            {people.length ? people.map(p => `${p.name} (${p.role}, ${p.face_samples ?? 0} face)`).join(' · ') : 'No faces enrolled locally yet.'}
          </div>
        </section>

        <section style={{ padding: 16, borderRadius: 12, border: '1px solid var(--border, rgba(255,255,255,0.12))', display: 'grid', gap: 10, alignContent: 'start' }}>
          <strong>Voice Engine &amp; Her OS1 Calibration</strong>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, fontSize: 12.5 }}>
            <label style={{ display: 'grid', gap: 4 }}>
              <span>Default TTS Engine</span>
              <select value={cal.voice_engine} onChange={e => setCal({ ...cal, voice_engine: e.target.value })}>
                <option value="chatterbox_turbo">Chatterbox Turbo (MLX ★)</option>
                <option value="qwen3_tts">Qwen3-TTS CustomVoice (MLX)</option>
                <option value="dia">Dia 1.6B Dialogue (MLX)</option>
                <option value="kokoro">Kokoro 82M (Fast Fallback)</option>
              </select>
            </label>
            <label style={{ display: 'grid', gap: 4 }}>
              <span>Your Name</span>
              <input type="text" value={cal.owner_name} onChange={e => setCal({ ...cal, owner_name: e.target.value })} placeholder="Operator name" />
            </label>
            <label style={{ display: 'grid', gap: 4 }}>
              <span>Agent Architecture</span>
              <select value={cal.architecture_mode} onChange={e => setCal({ ...cal, architecture_mode: e.target.value })}>
                <option value="co_builder">Co-Builder</option>
                <option value="proactive_partner">Proactive Partner</option>
                <option value="challenger">Sharp Challenger</option>
                <option value="quiet_specialist">Quiet Specialist</option>
              </select>
            </label>
            <label style={{ display: 'grid', gap: 4 }}>
              <span>Social Style</span>
              <select value={cal.social_style} onChange={e => setCal({ ...cal, social_style: e.target.value })}>
                <option value="warm_casual">Warm &amp; Grounded</option>
                <option value="playful_banter">Playful Banter</option>
                <option value="calm_focused">Calm &amp; Focused</option>
                <option value="crisp_direct">Crisp &amp; Direct</option>
              </select>
            </label>
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                const r = await fetch('/v1/identity/calibration', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify(cal),
                });
                const j = await r.json().catch(() => ({}));
                setNotice(j.ok ? 'OS1 calibration & voice preference saved.' : String(j.error || 'Calibration failed'));
              } catch {
                setNotice('Calibration could not reach the device service.');
              } finally {
                setBusy(false);
              }
            }}
          >
            Save OS1 Calibration
          </button>
        </section>
      </div>
    </div>
  );
}
