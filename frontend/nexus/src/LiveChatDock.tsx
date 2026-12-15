import { useEffect, useState } from 'react';
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  CircleDot,
  Compass,
  Eye,
  Loader2,
  Mic,
  Radio,
  Sparkles,
  UserCheck,
  Video,
  VideoOff,
  X,
} from 'lucide-react';
import {
  droidAct,
  droidLook,
  droidStatus,
  liveVisionStart,
  liveVisionStatus,
  liveVisionStop,
  type CameraStateEvent,
  type DroidStatus,
  type VisionObservation,
} from './agent.ts';

type Props = {
  open: boolean;
  onClose: () => void;
  cameraEvent: CameraStateEvent | null;
  observation: VisionObservation | null;
  liveVoice: boolean;
  onToggleLiveVoice: () => void;
  mic: boolean;
  onMic: () => void;
  busy: boolean;
};

export function LiveChatDock({
  open,
  onClose,
  cameraEvent,
  observation,
  liveVoice,
  onToggleLiveVoice,
  mic,
  onMic,
  busy,
}: Props) {
  const [status, setStatus] = useState<DroidStatus | null>(null);
  const [liveVisionOn, setLiveVisionOn] = useState(false);
  const [streamKey, setStreamKey] = useState(() => Date.now());
  const [streamFailed, setStreamFailed] = useState(false);
  const [acting, setActing] = useState('');
  const [identifying, setIdentifying] = useState(false);
  const [caption, setCaption] = useState('');
  const [error, setError] = useState('');

  const refresh = async () => {
    try {
      const [st, lv] = await Promise.all([
        droidStatus().catch(() => null),
        liveVisionStatus().catch(() => null),
      ]);
      if (st) setStatus(st);
      if (lv?.status) {
        setLiveVisionOn(Boolean(lv.status.running));
        if (lv.status.last_label && !caption) setCaption(lv.status.last_label);
      }
    } catch {
      /* ignore transient poll error */
    }
  };

  useEffect(() => {
    if (!open) return;
    void refresh();
    const id = window.setInterval(() => void refresh(), 3000);
    return () => window.clearInterval(id);
  }, [open]);

  // Apply real-time agent camera/gimbal events immediately
  useEffect(() => {
    if (!cameraEvent) return;
    setStatus(prev => ({
      ...(prev ?? {}),
      ...(typeof cameraEvent.awake === 'boolean' ? { awake: cameraEvent.awake, sleeping: !cameraEvent.awake } : {}),
      ...(cameraEvent.camera ? { camera: cameraEvent.camera } : {}),
      ...(typeof cameraEvent.estopLatched === 'boolean' ? { estop_latched: cameraEvent.estopLatched } : {}),
      pose: {
        ...(prev?.pose ?? {}),
        ...(cameraEvent.pose ?? {}),
        ...(typeof cameraEvent.tracking === 'boolean' ? { tracking: cameraEvent.tracking } : {}),
        ...(typeof cameraEvent.scanning === 'boolean' ? { scanning: cameraEvent.scanning } : {}),
      },
    }));
    if (typeof cameraEvent.liveVision === 'boolean') setLiveVisionOn(cameraEvent.liveVision);
    if (cameraEvent.awake) {
      setStreamFailed(false);
      setStreamKey(Date.now());
    }
  }, [cameraEvent]);

  useEffect(() => {
    if (observation?.label) setCaption(observation.label);
  }, [observation]);

  if (!open) return null;

  const estop = Boolean(status?.estop_latched || status?.estop_active);
  const awake = Boolean(status?.awake && !status?.sleeping);
  const pose = status?.pose ?? {};
  const tracking = Boolean(pose.tracking);
  const scanning = Boolean(pose.scanning);
  const camName = status?.devices?.gimbal_camera?.name || status?.devices?.cameras?.[0]?.name || 'Host Gimbal Camera';

  const ensureAwake = async (): Promise<boolean> => {
    if (awake) return true;
    const res = await droidAct('camera_on');
    if (!res.ok) {
      setError(String(res.error || 'Could not wake camera'));
      return false;
    }
    setStreamFailed(false);
    setStreamKey(Date.now());
    await refresh();
    return true;
  };

  const runAction = async (label: string, fn: () => Promise<void>) => {
    setError('');
    setActing(label);
    try {
      await fn();
      await refresh();
    } catch (err) {
      setError((err as Error).message || 'Camera action failed');
    } finally {
      setActing('');
    }
  };

  const toggleCamera = () =>
    void runAction('camera', async () => {
      if (awake) {
        if (liveVisionOn) await liveVisionStop().catch(() => {});
        await droidAct('camera_off');
      } else {
        await ensureAwake();
      }
    });

  const toggleTracking = () =>
    void runAction('track', async () => {
      if (!(await ensureAwake())) return;
      await droidAct('track_person', { enabled: !tracking });
    });

  const triggerLookAround = () =>
    void runAction('scan', async () => {
      if (!(await ensureAwake())) return;
      await droidAct('look_around', { span_deg: 48, dwell_s: 1.1 });
    });

  const nudgeGimbal = (params: Record<string, unknown>) =>
    void runAction('move', async () => {
      if (!(await ensureAwake())) return;
      if (params.center) await droidAct('center');
      else await droidAct('look_at', params);
    });

  const triggerIdentify = () => {
    if (identifying) return;
    setError('');
    setIdentifying(true);
    void (async () => {
      try {
        if (!(await ensureAwake())) return;
        const res = await droidLook('Identify the people count (no names), key objects, and scene right now in 1-2 crisp sentences.');
        if (res.observation) setCaption(res.observation);
        else if (res.error) setError(res.error);
      } catch (err) {
        setError((err as Error).message || 'Identification unavailable');
      } finally {
        setIdentifying(false);
      }
    })();
  };

  const toggleLiveVision = () =>
    void runAction('live_id', async () => {
      if (liveVisionOn) {
        await liveVisionStop();
        setLiveVisionOn(false);
      } else {
        if (!(await ensureAwake())) return;
        const res = await liveVisionStart({ poll_interval_s: 1.0, min_scene_gap_s: 2.5 });
        if (res.ok) setLiveVisionOn(true);
      }
    });

  return (
    <div className="live-dock" role="region" aria-label="Live Vision and Gimbal Studio">
      <div className="live-dock-head">
        <div className="live-dock-title">
          <span className={`live-dot${awake ? ' on' : ''}`} aria-hidden="true" />
          <strong>Live Chat &amp; Vision</strong>
          <span className="live-cam-name">{camName}</span>
          {tracking ? <span className="live-badge accent">Following</span> : null}
          {scanning ? <span className="live-badge accent">Looking around</span> : null}
          {liveVisionOn ? <span className="live-badge ok">Live ID</span> : null}
          {liveVoice ? <span className="live-badge ok">Live Voice</span> : null}
          {estop ? <span className="live-badge err">E-Stop</span> : null}
        </div>
        <button type="button" className="live-close" aria-label="Close live dock" onClick={onClose}>
          <X size={15} aria-hidden="true" />
        </button>
      </div>

      <div className="live-dock-body">
        <div className={`live-video-frame${awake ? ' active' : ''}`}>
          {awake && !estop && !streamFailed ? (
            <img
              key={streamKey}
              className="live-video-img"
              src={`/v1/droid/camera-stream?s=${streamKey}`}
              alt="Live Droid gimbal camera stream"
              onError={() => setStreamFailed(true)}
            />
          ) : (
            <div className="live-video-idle">
              <VideoOff size={24} aria-hidden="true" />
              <span>
                {estop
                  ? 'Camera halted by E-Stop'
                  : streamFailed
                    ? 'Camera preview busy or unavailable'
                    : 'Camera parked in privacy pose (−85°)'}
              </span>
              {!estop ? (
                <button
                  type="button"
                  className="live-pill primary"
                  disabled={Boolean(acting)}
                  onClick={() => {
                    if (awake) {
                      setStreamFailed(false);
                      setStreamKey(Date.now());
                    } else {
                      toggleCamera();
                    }
                  }}
                >
                  <Video size={13} aria-hidden="true" />
                  <span>{awake ? 'Reconnect stream' : 'Enable live camera'}</span>
                </button>
              ) : null}
            </div>
          )}
          <div className="live-pose-hud" aria-hidden="true">
            Pan {Math.round(pose.pan_deg ?? 0)}° · Tilt {Math.round(pose.tilt_deg ?? 0)}° · {(pose.zoom ?? 1).toFixed(1)}×
          </div>
          {caption ? (
            <div className="live-caption" role="status" aria-live="polite">
              <Sparkles size={12} aria-hidden="true" />
              <span>{caption}</span>
            </div>
          ) : null}
        </div>

        <div className="live-controls">
          <div className="live-btn-row">
            <button
              type="button"
              className={`live-pill${awake ? ' active' : ''}`}
              disabled={(!awake && estop) || Boolean(acting)}
              onClick={toggleCamera}
              title={awake ? 'Stop live stream and park lens downward for privacy' : 'Wake gimbal and start live stream'}
            >
              {awake ? <VideoOff size={13} aria-hidden="true" /> : <Video size={13} aria-hidden="true" />}
              <span>{awake ? 'Park privacy' : 'Camera on'}</span>
            </button>

            <button
              type="button"
              className={`live-pill${tracking ? ' active' : ''}`}
              disabled={estop || Boolean(acting)}
              onClick={toggleTracking}
              title="Automatically pan & tilt the gimbal to follow you"
            >
              <UserCheck size={13} aria-hidden="true" />
              <span>{tracking ? 'Following' : 'Follow me'}</span>
            </button>

            <button
              type="button"
              className={`live-pill${scanning ? ' active' : ''}`}
              disabled={estop || Boolean(acting)}
              onClick={triggerLookAround}
              title="Sweep the gimbal across the room to look around"
            >
              <Compass size={13} aria-hidden="true" />
              <span>Look around</span>
            </button>

            <button
              type="button"
              className="live-pill"
              disabled={estop || identifying}
              onClick={triggerIdentify}
              title="Identify objects & scene in the live camera right now"
            >
              {identifying ? <Loader2 size={13} className="spin" aria-hidden="true" /> : <Eye size={13} aria-hidden="true" />}
              <span>{identifying ? 'Identifying…' : 'Identify'}</span>
            </button>

            <button
              type="button"
              className={`live-pill${liveVisionOn ? ' active' : ''}`}
              disabled={estop || Boolean(acting)}
              onClick={toggleLiveVision}
              title="Continuously identify scene changes in real time"
            >
              <Sparkles size={13} aria-hidden="true" />
              <span>{liveVisionOn ? 'Live ID: On' : 'Live ID'}</span>
            </button>

            <button
              type="button"
              className={`live-pill${liveVoice ? ' active' : ''}`}
              onClick={onToggleLiveVoice}
              title="Hands-free Live Voice mode: speaks replies aloud with Kokoro & Pill-Bot lip-sync"
            >
              <Radio size={13} aria-hidden="true" />
              <span>{liveVoice ? 'Live Voice: On' : 'Live Voice'}</span>
            </button>

            {liveVoice ? (
              <button
                type="button"
                className={`live-pill${mic ? ' recording' : ''}`}
                disabled={busy}
                onClick={onMic}
                title={mic ? 'Stop recording and send to Jaeger' : 'Speak now'}
              >
                <Mic size={13} aria-hidden="true" />
                <span>{mic ? 'Stop & send' : 'Speak'}</span>
              </button>
            ) : null}
          </div>

          <div className="live-gimbal-pad" role="group" aria-label="Gimbal pan and tilt controls">
            <span className="live-pad-label">Gimbal</span>
            <button type="button" className="live-pad-btn" disabled={estop || Boolean(acting)} title="Pan left" aria-label="Pan left" onClick={() => nudgeGimbal({ pan_delta: -20 })}>
              <ArrowLeft size={13} aria-hidden="true" />
            </button>
            <button type="button" className="live-pad-btn" disabled={estop || Boolean(acting)} title="Tilt up" aria-label="Tilt up" onClick={() => nudgeGimbal({ tilt_delta: 12 })}>
              <ArrowUp size={13} aria-hidden="true" />
            </button>
            <button type="button" className="live-pad-btn" disabled={estop || Boolean(acting)} title="Center gimbal" aria-label="Center gimbal" onClick={() => nudgeGimbal({ center: true })}>
              <CircleDot size={13} aria-hidden="true" />
            </button>
            <button type="button" className="live-pad-btn" disabled={estop || Boolean(acting)} title="Tilt down" aria-label="Tilt down" onClick={() => nudgeGimbal({ tilt_delta: -12 })}>
              <ArrowDown size={13} aria-hidden="true" />
            </button>
            <button type="button" className="live-pad-btn" disabled={estop || Boolean(acting)} title="Pan right" aria-label="Pan right" onClick={() => nudgeGimbal({ pan_delta: 20 })}>
              <ArrowRight size={13} aria-hidden="true" />
            </button>
          </div>

          {error ? <div className="live-err" role="alert">{error}</div> : null}
        </div>
      </div>
    </div>
  );
}
