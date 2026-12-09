import type {
  DeviceManifest,
  DroidLiveEvent,
  DroidStatusPayload,
  HiveState,
  PowerState,
  SafetyStatus,
  WatchStatusPayload,
} from "./types";

export function DroidSafetyOverview({
  estop,
  safetyState,
  powerState,
  deviceManifest,
  hiveState,
}: {
  estop: boolean;
  safetyState: SafetyStatus | null;
  powerState: PowerState | null;
  deviceManifest: DeviceManifest | null;
  hiveState: HiveState | null;
}) {
  if (!safetyState && !powerState && !deviceManifest && !hiveState) return null;
  return (
    <section
      style={{
        padding: 14,
        borderRadius: 12,
        border: "1px solid var(--border, rgba(255,255,255,0.12))",
        display: "grid",
        gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))",
        gap: 10,
        fontSize: 12.5,
      }}
    >
      <div>
        <div style={{ opacity: 0.65, fontSize: 11, textTransform: "uppercase" }}>Safety Supervisor</div>
        <div>E-Stop: <b>{estop ? "LATCHED" : "CLEAR"}</b> · Motion: <b>{safetyState?.armed ? "ARMED" : "DISARMED"}</b></div>
        <div style={{ opacity: 0.72 }}>Epoch #{safetyState?.arm_epoch ?? 0} · {safetyState?.persisted ? "Persisted lock" : "Volatile"}</div>
      </div>
      <div>
        <div style={{ opacity: 0.65, fontSize: 11, textTransform: "uppercase" }}>Power &amp; Battery</div>
        <div>
          Tier: <b>{String(powerState?.tier || "unknown").toUpperCase()}</b>
          {powerState?.percent != null ? ` (${powerState.percent}%)` : ""}
        </div>
        <div style={{ opacity: 0.72 }}>
          {powerState?.telemetry_known ? `Runtime: ${powerState?.estimated_runtime_min ?? "?"} min` : "Telemetry unknown (honest fallback)"}
        </div>
      </div>
      <div>
        <div style={{ opacity: 0.65, fontSize: 11, textTransform: "uppercase" }}>Device Registry</div>
        <div>Profile: <b>{deviceManifest?.profile?.profile_name || "default"}</b> ({deviceManifest?.ready_count ?? 0}/{deviceManifest?.device_count ?? 0} ready)</div>
        <div style={{ opacity: 0.72 }}>Chassis: {deviceManifest?.profile?.chassis_class || "generic"}</div>
      </div>
      <div>
        <div style={{ opacity: 0.65, fontSize: 11, textTransform: "uppercase" }}>Hive Mind Node</div>
        <div>Node: <b>{hiveState?.identity?.node_id || "local"}</b></div>
        <div style={{ opacity: 0.72 }}>Peers: {hiveState?.active_peer_count ?? 0} · Outbox: {hiveState?.outbox_count ?? 0} · Inbox: {hiveState?.inbox_count ?? 0}</div>
      </div>
    </section>
  );
}

export function DroidTelemetryPanel({
  awake,
  estop,
  busy,
  streamTick,
  pose,
  lookResult,
  liveObjects,
  agentPhase,
  liveEvents,
  watch,
  onAct,
}: {
  awake: boolean;
  estop: boolean;
  busy: boolean;
  streamTick: number;
  pose: NonNullable<DroidStatusPayload["pose"]>;
  lookResult: string;
  liveObjects: Array<{ label: string; confidence: number; position?: string }>;
  agentPhase: string;
  liveEvents: DroidLiveEvent[];
  watch: WatchStatusPayload | null;
  onAct: (action: string, extra?: Record<string, unknown>) => Promise<void>;
}) {
  return (
    <>
      <section style={{ padding: 16, borderRadius: 12, border: "1px solid var(--border, rgba(255,255,255,0.12))", display: "grid", gap: 10 }}>
        <div style={{ display: "flex", justifyContent: "space-between" }}>
          <strong>Live Camera Feed</strong>
          <span>{awake ? "LIVE" : "PARKED"}</span>
        </div>
        <div style={{ aspectRatio: "16 / 9", borderRadius: 10, overflow: "hidden", background: "#0b0f17", display: "grid", placeItems: "center" }}>
          {awake ? (
            <img key={streamTick} src={`/v1/droid/camera-stream?t=${streamTick}`} alt="Live Droid camera" style={{ width: "100%", height: "100%", objectFit: "cover" }} />
          ) : (
            <span style={{ opacity: 0.7, fontSize: 13 }}>Camera parked ({pose.tilt_deg ?? -85}°)</span>
          )}
        </div>
        <div style={{ display: "flex", gap: 12, fontSize: 12.5, opacity: 0.8 }}>
          <span>Pan: <b>{pose.pan_deg ?? 0}°</b></span>
          <span>Tilt: <b>{pose.tilt_deg ?? 0}°</b></span>
          <span>Zoom: <b>{pose.zoom ?? 1}×</b></span>
          <span>Track: <b>{pose.tracking ? "ON" : "OFF"}</b></span>
        </div>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          <button type="button" disabled={busy} onClick={() => void onAct("look_at", { pan_delta: -25 })}>← Left</button>
          <button type="button" disabled={busy} onClick={() => void onAct("center")}>Center</button>
          <button type="button" disabled={busy} onClick={() => void onAct("look_at", { pan_delta: 25 })}>Right →</button>
          <button type="button" disabled={busy} onClick={() => void onAct("track_person", { enabled: !pose.tracking })}>
            {pose.tracking ? "Stop Track" : "Track Me"}
          </button>
          <button type="button" disabled={busy} onClick={() => void onAct("look_around")}>Scan Surroundings</button>
        </div>
        {lookResult ? <div style={{ fontSize: 12.5, padding: 8, borderRadius: 8, background: "rgba(255,255,255,0.04)" }}>{lookResult}</div> : null}
        {liveObjects.length ? (
          <div style={{ fontSize: 12, opacity: 0.85 }}>
            Live objects: {liveObjects.map(o => `${o.label} ${Math.round(o.confidence * 100)}%`).join(" · ")}
          </div>
        ) : null}
      </section>

      <section style={{ padding: 16, borderRadius: 12, border: "1px solid var(--border, rgba(255,255,255,0.12))", display: "grid", gap: 10, alignContent: "start" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <strong>Agent Mind · Thinking, Planning &amp; Doing</strong>
          <span style={{ fontSize: 12, opacity: 0.8 }}>{agentPhase}</span>
        </div>
        {liveEvents.length ? (
          <div style={{ display: "grid", gap: 6, maxHeight: 160, overflowY: "auto", fontSize: 12 }}>
            {liveEvents.map((e, i) => (
              <div key={`${e.ts}_${i}`} style={{ padding: "5px 8px", borderRadius: 6, background: "rgba(255,255,255,0.04)" }}>
                <b>{e.title}</b>{e.detail ? ` — ${e.detail}` : ""}
              </div>
            ))}
          </div>
        ) : (
          <div style={{ fontSize: 12, opacity: 0.65 }}>Live thinking, tool calls, and visual observations stream here in real time.</div>
        )}
      </section>

      <section style={{ padding: 16, borderRadius: 12, border: "1px solid var(--border, rgba(255,255,255,0.12))", display: "grid", gap: 10, alignContent: "start" }}>
        <strong>Watch-Along Memory &amp; Stream Deck</strong>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, fontSize: 13 }}>
          <div>Media Segments: <b>{watch?.audio_streams?.media_segments_buffered ?? 0}</b></div>
          <div>TV Bleed Filtered: <b>{watch?.audio_streams?.room_bleed_suppressed ?? 0}</b></div>
          <div>World AV Events: <b>{watch?.world_audiovisual_count ?? 0}</b></div>
          <div>E-Stop: <b>{estop ? "LATCHED" : "SAFE"}</b></div>
        </div>
        {watch?.audio_streams?.latest_media_preview ? (
          <div style={{ fontSize: 12, opacity: 0.85 }}>Latest media: {watch.audio_streams.latest_media_preview}</div>
        ) : null}
        <div style={{ fontSize: 12, opacity: 0.72, lineHeight: 1.5 }}>
          Native Elgato Stream Deck plugin (<code>com.jaegerai.control.sdPlugin</code>) is installed for your 5×3 Stream Deck and 8×4 MCP Deck with 15 zero-popup Jaeger AI keys.
        </div>
      </section>
    </>
  );
}
