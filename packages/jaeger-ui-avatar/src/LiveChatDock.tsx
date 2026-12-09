import { useEffect, useState } from "react";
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
} from "lucide-react";

export type DroidPose = { pan_deg?: number; tilt_deg?: number; zoom?: number; tracking?: boolean; scanning?: boolean };

export type DroidStatus = {
  ok?: boolean;
  awake?: boolean;
  sleeping?: boolean;
  camera?: string;
  estop_latched?: boolean;
  estop_active?: boolean;
  pose?: DroidPose;
  devices?: { gimbal_camera?: { name?: string } | null; cameras?: Array<{ name?: string }> };
};

export type CameraStateEvent = {
  action?: string;
  awake?: boolean | null;
  sleeping?: boolean;
  camera?: string;
  estopLatched?: boolean;
  tracking?: boolean;
  scanning?: boolean;
  liveVision?: boolean;
  pose?: DroidPose;
  ts?: number;
};

export type VisionObservation = { label: string; frameId?: number; question?: string; ts?: number };

export type LiveChatDockProps = {
  open: boolean;
  onClose: () => void;
  apiBase?: string;
  cameraEvent?: CameraStateEvent | null;
  observation?: VisionObservation | null;
  liveVoice: boolean;
  onToggleLiveVoice: () => void;
  mic: boolean;
  onMic: () => void;
  busy: boolean;
};

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((data as { error?: string }).error || `HTTP ${res.status}`);
  return data as T;
}

export function LiveChatDock({
  open,
  onClose,
  apiBase = "",
  cameraEvent = null,
  observation = null,
  liveVoice,
  onToggleLiveVoice,
  mic,
  onMic,
  busy,
}: LiveChatDockProps) {
  const api = (p: string) => `${apiBase}${p}`;
  const [status, setStatus] = useState<DroidStatus | null>(null);
  const [liveVisionOn, setLiveVisionOn] = useState(false);
  const [streamKey, setStreamKey] = useState(() => Date.now());
  const [streamFailed, setStreamFailed] = useState(false);
  const [acting, setActing] = useState("");
  const [identifying, setIdentifying] = useState(false);
  const [caption, setCaption] = useState("");
  const [error, setError] = useState("");

  const refresh = async () => {
    if (document.hidden) return;
    try {
      const [st, lv] = await Promise.all([
        fetchJson<DroidStatus>(api("/v1/droid/status"), { cache: "no-store" }).catch(() => null),
        fetchJson<{ ok?: boolean; status?: { running?: boolean; last_label?: string } }>(
          api("/v1/droid/live-vision"),
          { cache: "no-store" },
        ).catch(() => null),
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
    const onVis = () => {
      if (!document.hidden) void refresh();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [open, apiBase]);

  useEffect(() => {
    if (!cameraEvent) return;
    setStatus((prev) => ({
      ...(prev ?? {}),
      ...(typeof cameraEvent.awake === "boolean"
        ? { awake: cameraEvent.awake, sleeping: !cameraEvent.awake }
        : {}),
      ...(cameraEvent.camera ? { camera: cameraEvent.camera } : {}),
      ...(typeof cameraEvent.estopLatched === "boolean" ? { estop_latched: cameraEvent.estopLatched } : {}),
      pose: {
        ...(prev?.pose ?? {}),
        ...(cameraEvent.pose ?? {}),
        ...(typeof cameraEvent.tracking === "boolean" ? { tracking: cameraEvent.tracking } : {}),
        ...(typeof cameraEvent.scanning === "boolean" ? { scanning: cameraEvent.scanning } : {}),
      },
    }));
    if (typeof cameraEvent.liveVision === "boolean") setLiveVisionOn(cameraEvent.liveVision);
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
  const camName = status?.devices?.gimbal_camera?.name || status?.devices?.cameras?.[0]?.name || "Host Gimbal Camera";

  const droidAct = (action: string, params: Record<string, unknown> = {}) =>
    fetchJson<Record<string, unknown>>(api("/v1/droid/act"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, ...params }),
    });

  const ensureAwake = async (): Promise<boolean> => {
    if (awake) return true;
    const res = await droidAct("camera_on");
    if (!res.ok) {
      setError(String(res.error || "Could not wake camera"));
      return false;
    }
    setStreamFailed(false);
    setStreamKey(Date.now());
    await refresh();
    return true;
  };

  const runAction = async (label: string, fn: () => Promise<void>) => {
    setError("");
    setActing(label);
    try {
      await fn();
      await refresh();
    } catch (err) {
      setError((err as Error).message || "Camera action failed");
    } finally {
      setActing("");
    }
  };

  const toggleCamera = () =>
    void runAction("camera", async () => {
      if (awake) {
        if (liveVisionOn) {
          await fetchJson(api("/v1/droid/live-vision/stop"), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ reason: "owner_request" }),
          }).catch(() => {});
        }
        await droidAct("camera_off");
      } else {
        await ensureAwake();
      }
    });

  const toggleTracking = () =>
    void runAction("track", async () => {
      if (!(await ensureAwake())) return;
      await droidAct("track_person", { enabled: !tracking });
    });

  const triggerLookAround = () =>
    void runAction("scan", async () => {
      if (!(await ensureAwake())) return;
      await droidAct("look_around", { span_deg: 48, dwell_s: 1.1 });
    });

  const nudgeGimbal = (params: Record<string, unknown>) =>
    void runAction("move", async () => {
      if (!(await ensureAwake())) return;
      if (params.center) await droidAct("center");
      else await droidAct("look_at", params);
    });

  const triggerIdentify = () => {
    if (identifying) return;
    setError("");
    setIdentifying(true);
    void (async () => {
      try {
        if (!(await ensureAwake())) return;
        const res = await fetchJson<{ ok?: boolean; observation?: string; error?: string }>(api("/v1/droid/look"), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            question: "Identify the people count (no names), key objects, and scene right now in 1-2 crisp sentences.",
          }),
        });
        if (res.observation) setCaption(res.observation);
        else if (res.error) setError(res.error);
      } catch (err) {
        setError((err as Error).message || "Identification unavailable");
      } finally {
        setIdentifying(false);
      }
    })();
  };

  const toggleLiveVision = () =>
    void runAction("live_id", async () => {
      if (liveVisionOn) {
        await fetchJson(api("/v1/droid/live-vision/stop"), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ reason: "owner_request" }),
        });
        setLiveVisionOn(false);
      } else {
        if (!(await ensureAwake())) return;
        const res = await fetchJson<{ ok?: boolean }>(api("/v1/droid/live-vision/start"), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ poll_interval_s: 1.0, min_scene_gap_s: 2.5 }),
        });
        if (res.ok) setLiveVisionOn(true);
      }
    });

  return (
    <div className="live-dock" role="region" aria-label="Live Vision and Gimbal Studio">
      <div className="live-dock-head">
        <div className="live-dock-title">
          <span className={`live-dot${awake ? " on" : ""}`} aria-hidden="true" />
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
        <div className={`live-video-frame${awake ? " active" : ""}`}>
          {awake && !estop && !streamFailed ? (
            <img
              key={streamKey}
              className="live-video-img"
              src={api(`/v1/droid/camera-stream?s=${streamKey}`)}
              alt="Live Droid gimbal camera stream"
              onError={() => setStreamFailed(true)}
            />
          ) : (
            <div className="live-video-idle">
              <VideoOff size={24} aria-hidden="true" />
              <span>
                {estop
                  ? "Camera halted by E-Stop"
                  : streamFailed
                    ? "Camera preview busy or unavailable"
                    : "Camera parked in privacy pose (−85°)"}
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
                  <span>{awake ? "Reconnect stream" : "Enable live camera"}</span>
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
              className={`live-pill${awake ? " active" : ""}`}
              disabled={(!awake && estop) || Boolean(acting)}
              onClick={toggleCamera}
            >
              {awake ? <VideoOff size={13} aria-hidden="true" /> : <Video size={13} aria-hidden="true" />}
              <span>{awake ? "Park privacy" : "Camera on"}</span>
            </button>
            <button
              type="button"
              className={`live-pill${tracking ? " active" : ""}`}
              disabled={estop || Boolean(acting)}
              onClick={toggleTracking}
            >
              <UserCheck size={13} aria-hidden="true" />
              <span>{tracking ? "Following" : "Follow me"}</span>
            </button>
            <button
              type="button"
              className={`live-pill${scanning ? " active" : ""}`}
              disabled={estop || Boolean(acting)}
              onClick={triggerLookAround}
            >
              <Compass size={13} aria-hidden="true" />
              <span>Look around</span>
            </button>
            <button
              type="button"
              className="live-pill"
              disabled={estop || identifying}
              onClick={triggerIdentify}
            >
              {identifying ? <Loader2 size={13} aria-hidden="true" /> : <Eye size={13} aria-hidden="true" />}
              <span>{identifying ? "Identifying…" : "Identify"}</span>
            </button>
            <button
              type="button"
              className={`live-pill${liveVisionOn ? " active" : ""}`}
              disabled={estop || Boolean(acting)}
              onClick={toggleLiveVision}
            >
              <Sparkles size={13} aria-hidden="true" />
              <span>{liveVisionOn ? "Live ID: On" : "Live ID"}</span>
            </button>
            <button
              type="button"
              className={`live-pill${liveVoice ? " active" : ""}`}
              onClick={onToggleLiveVoice}
            >
              <Radio size={13} aria-hidden="true" />
              <span>{liveVoice ? "Live Voice: On" : "Live Voice"}</span>
            </button>
            {liveVoice ? (
              <button
                type="button"
                className={`live-pill${mic ? " recording" : ""}`}
                disabled={busy}
                onClick={onMic}
              >
                <Mic size={13} aria-hidden="true" />
                <span>{mic ? "Stop & send" : "Speak"}</span>
              </button>
            ) : null}
          </div>

          <div className="live-gimbal-pad" role="group" aria-label="Gimbal pan and tilt controls">
            <span className="live-pad-label">Gimbal</span>
            <button type="button" className="live-pad-btn" disabled={estop || Boolean(acting)} aria-label="Pan left" onClick={() => nudgeGimbal({ pan_delta: -20 })}>
              <ArrowLeft size={13} aria-hidden="true" />
            </button>
            <button type="button" className="live-pad-btn" disabled={estop || Boolean(acting)} aria-label="Tilt up" onClick={() => nudgeGimbal({ tilt_delta: 12 })}>
              <ArrowUp size={13} aria-hidden="true" />
            </button>
            <button type="button" className="live-pad-btn" disabled={estop || Boolean(acting)} aria-label="Center gimbal" onClick={() => nudgeGimbal({ center: true })}>
              <CircleDot size={13} aria-hidden="true" />
            </button>
            <button type="button" className="live-pad-btn" disabled={estop || Boolean(acting)} aria-label="Tilt down" onClick={() => nudgeGimbal({ tilt_delta: -12 })}>
              <ArrowDown size={13} aria-hidden="true" />
            </button>
            <button type="button" className="live-pad-btn" disabled={estop || Boolean(acting)} aria-label="Pan right" onClick={() => nudgeGimbal({ pan_delta: 20 })}>
              <ArrowRight size={13} aria-hidden="true" />
            </button>
          </div>
          {error ? <div className="live-err" role="alert">{error}</div> : null}
        </div>
      </div>
    </div>
  );
}
