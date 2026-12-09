import type { Dispatch, SetStateAction } from "react";
import type { DroidDevices, DroidPose } from "./SystemControllers";

export interface DroidPanelViewProps {
  baseUrl: string;
  droidSleeping: boolean;
  droidBusy: boolean;
  estopBusy: boolean;
  estopActive: boolean;
  droidPreview: boolean;
  setDroidPreview: Dispatch<SetStateAction<boolean>>;
  droidCameraState: string;
  droidDevices: DroidDevices;
  droidPose: DroidPose;
  setDroidPose: Dispatch<SetStateAction<DroidPose>>;
  droidVoiceEnrolled: boolean | null;
  droidAutoPark: { enabled: boolean; idle_park_s: number };
  setDroidAutoPark: Dispatch<SetStateAction<{ enabled: boolean; idle_park_s: number }>>;
  droidStatusMsg: string;
  setDroidStatusMsg: Dispatch<SetStateAction<string>>;
  setDroidBusy: Dispatch<SetStateAction<boolean>>;
  wakeDroid: () => Promise<boolean>;
  sleepDroid: () => Promise<boolean>;
  toggleEstop: () => Promise<void>;
}

export function DroidPanelView({
  baseUrl,
  droidSleeping,
  droidBusy,
  estopBusy,
  estopActive,
  droidPreview,
  setDroidPreview,
  droidCameraState,
  droidDevices,
  droidPose,
  setDroidPose,
  droidVoiceEnrolled,
  droidAutoPark,
  setDroidAutoPark,
  droidStatusMsg,
  setDroidStatusMsg,
  setDroidBusy,
  wakeDroid,
  sleepDroid,
  toggleEstop,
}: DroidPanelViewProps) {
  return (
    <div className="jg-droid-panel">
      <div className="jg-card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        <div className="jg-droid-header">
          <h3 style={{ margin: 0 }}>Droid Mode — Connected Host Peripherals</h3>
          <button
            type="button"
            role="switch"
            aria-checked={!droidSleeping}
            className={`jg-btn jg-droid-mode-toggle ${droidSleeping ? "is-off" : "is-on"}`}
            disabled={droidBusy || (droidSleeping && estopActive)}
            title={
              droidSleeping
                ? (estopActive ? "Release E-Stop to turn on Droid Mode" : "Turn On Droid Mode")
                : "Turn Off Droid Mode (Sleep & Park Camera)"
            }
            onClick={() => void (droidSleeping ? wakeDroid() : sleepDroid())}
          >
            <span className="jg-droid-mode-indicator" aria-hidden="true" />
            <span className="jg-droid-mode-state">
              {droidSleeping ? "Droid Mode: OFF" : "Droid Mode: ON"}
            </span>
            <span className="jg-droid-mode-action">
              {droidSleeping ? "Turn On Droid Mode" : "Turn Off Droid Mode"}
            </span>
          </button>
          {baseUrl === "/workspace-api" && (
            <button type="button" className="jg-btn jg-btn-danger" disabled={estopBusy} onClick={() => void toggleEstop()}>
              {estopActive ? "Release Emergency Stop" : "Trigger Emergency Stop"}
            </button>
          )}
        </div>
        {droidPreview && !estopActive && !droidSleeping && (
          <img
            className="jg-droid-preview"
            src={`${baseUrl}/v1/droid/camera-stream`}
            alt="Live Droid camera"
            onError={() => {
              setDroidPreview(false);
              setDroidStatusMsg("Could not open the live camera stream.");
            }}
          />
        )}
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <span className={`jg-pill jg-droid-state-pill ${droidSleeping ? "is-asleep" : "is-awake"}`}>
            State: {droidSleeping ? "Asleep (Camera Parked)" : "Awake"}
          </span>
          <span className="jg-pill">Camera: {droidCameraState}</span>
          <span className="jg-pill">Gimbal: {droidDevices.gimbal_camera?.name ?? "None detected"}</span>
          <span className="jg-pill">Cameras: {droidDevices.cameras?.length ?? 0}</span>
          <span className="jg-pill">Mics: {droidDevices.microphones?.length ?? 0}</span>
          <span className="jg-pill">Speakers: {droidDevices.speakers?.length ?? 0}</span>
          <span className="jg-pill">Pose: pan {droidPose.pan_deg ?? "—"}° · tilt {droidPose.tilt_deg ?? "—"}°</span>
          <span className="jg-pill">Face Tracking: {droidPose.tracking ? "ON" : "OFF"}</span>
          {droidVoiceEnrolled !== null && (
            <span className="jg-pill">Voice ID: {droidVoiceEnrolled ? "Enrolled" : "Not enrolled"}</span>
          )}
          <button
            type="button"
            className="jg-pill"
            style={{ cursor: "pointer" }}
            title="Privacy reflex: automatically park camera when idle"
            onClick={async () => {
              const nextEnabled = !droidAutoPark.enabled;
              try {
                const r = await fetch(`${baseUrl}/v1/droid/reflex`, {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ auto_park_enabled: nextEnabled }),
                });
                const d = await r.json();
                if (d.ok && d.reflex) {
                  setDroidAutoPark({
                    enabled: Boolean(d.reflex.auto_park_enabled),
                    idle_park_s: Number(d.reflex.idle_park_s || 600),
                  });
                  setDroidStatusMsg(nextEnabled
                    ? `Privacy auto-park enabled (${Math.round((d.reflex.idle_park_s || 600) / 60)}m idle).`
                    : "Privacy auto-park paused.");
                }
              } catch {
                setDroidStatusMsg("Could not update Droid auto-park reflex.");
              }
            }}
          >
            Auto-Park: {droidAutoPark.enabled ? `${Math.round(droidAutoPark.idle_park_s / 60)}m` : "OFF"}
          </button>
        </div>
        {droidVoiceEnrolled === false && (
          <div className="jg-muted" role="status" style={{ fontSize: 12.5 }}>
            Voice ID not enrolled yet — start Droid Voice below and click Enroll so Jaeger recognizes only your voice.
          </div>
        )}
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <button
            type="button"
            className={`jg-btn ${droidSleeping ? "jg-btn-primary" : ""}`}
            disabled={droidBusy || estopActive}
            onClick={() => void wakeDroid()}
          >
            Wake Droid
          </button>
          <button
            type="button"
            className="jg-btn jg-droid-sleep-btn"
            disabled={droidBusy}
            onClick={() => void sleepDroid()}
          >
            Go to Sleep
          </button>
          {[
            { label: "Look Left", action: "look_at", params: { pan_deg: -35, tilt_deg: 0 } },
            { label: "Center Gimbal", action: "center", params: {} },
            { label: "Look Right", action: "look_at", params: { pan_deg: 35, tilt_deg: 0 } },
          ].map((cmd) => (
            <button
              key={cmd.label}
              type="button"
              className="jg-btn"
              disabled={droidBusy || estopActive || droidSleeping}
              title={droidSleeping ? "Wake Droid first" : undefined}
              onClick={async () => {
                setDroidBusy(true);
                setDroidStatusMsg(`Sending ${cmd.label.toLowerCase()}…`);
                try {
                  const r = await fetch(`${baseUrl}/v1/embodiment/droid/act`, {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ action: cmd.action, params: cmd.params }),
                  });
                  const d = await r.json();
                  if (d.pose) setDroidPose(d.pose);
                  setDroidStatusMsg(d.ok
                    ? d.hardware_dispatched ? `${cmd.label}: command sent to camera` : "No gimbal command reached the camera. Check the controller connection."
                    : d.error || "Gimbal command refused");
                } catch {
                  setDroidStatusMsg("Could not reach the Droid control endpoint.");
                } finally {
                  setDroidBusy(false);
                }
              }}
            >
              {cmd.label}
            </button>
          ))}
          <button
            type="button"
            className="jg-btn"
            aria-pressed={Boolean(droidPose.tracking)}
            disabled={droidBusy || estopActive || droidSleeping}
            title={droidSleeping ? "Wake Droid first" : undefined}
            onClick={async () => {
              const nextTracking = !droidPose.tracking;
              setDroidBusy(true);
              setDroidStatusMsg(nextTracking ? "Enabling face tracking…" : "Stopping face tracking…");
              try {
                const r = await fetch(`${baseUrl}/v1/embodiment/droid/act`, {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ action: "track_person", params: { enabled: nextTracking } }),
                });
                const d = await r.json().catch(() => ({}));
                if (d.pose) setDroidPose(d.pose);
                setDroidStatusMsg(d.ok ? (nextTracking ? "Face tracking enabled." : "Face tracking paused.") : (d.error || "Could not update tracking."));
              } catch {
                setDroidStatusMsg("Could not reach the Droid control endpoint.");
              } finally {
                setDroidBusy(false);
              }
            }}
          >
            {droidPose.tracking ? "Stop Face Tracking" : "Track Face"}
          </button>
          <button
            type="button"
            className="jg-btn"
            aria-pressed={droidPreview}
            disabled={estopActive || droidSleeping}
            title={droidSleeping ? "Wake Droid first" : undefined}
            onClick={() => {
              setDroidStatusMsg("");
              setDroidPreview(!droidPreview);
            }}
          >
            {droidPreview ? "Stop Live Camera" : "Start Live Camera"}
          </button>
          {droidStatusMsg ? (
            <span className="jg-muted" role="status">{droidStatusMsg}</span>
          ) : droidSleeping ? (
            <span className="jg-muted" role="status">Wake Droid first</span>
          ) : null}
        </div>
      </div>
    </div>
  );
}
