import type { CalibrationForm, PersonRecord } from "./types";

export function DroidCalibrationPanel({
  busy,
  people,
  roomSummary,
  enrollName,
  setEnrollName,
  enrollRole,
  setEnrollRole,
  cal,
  setCal,
  onScanPeople,
  onEnrollPerson,
  onSaveCalibration,
}: {
  busy: boolean;
  people: PersonRecord[];
  roomSummary: string;
  enrollName: string;
  setEnrollName: (value: string) => void;
  enrollRole: string;
  setEnrollRole: (value: string) => void;
  cal: CalibrationForm;
  setCal: (value: CalibrationForm) => void;
  onScanPeople: () => Promise<void>;
  onEnrollPerson: () => Promise<void>;
  onSaveCalibration: () => Promise<void>;
}) {
  return (
    <>
      <section style={{ padding: 16, borderRadius: 12, border: "1px solid var(--border, rgba(255,255,255,0.12))", display: "grid", gap: 10, alignContent: "start" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <strong>People in Room &amp; Face Memory</strong>
          <button type="button" disabled={busy} onClick={() => void onScanPeople()}>
            Identify People
          </button>
        </div>
        <div style={{ fontSize: 12.5, opacity: 0.85 }}>{roomSummary || "Wake the camera and click Identify People to check who is in view."}</div>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
          <input
            type="text"
            aria-label="Name to remember"
            placeholder="Name"
            value={enrollName}
            onChange={e => setEnrollName(e.target.value)}
            style={{ flex: 1, minWidth: 120 }}
          />
          <select aria-label="Role" value={enrollRole} onChange={e => setEnrollRole(e.target.value)}>
            <option value="owner">Owner</option>
            <option value="family">Family</option>
            <option value="friend">Friend</option>
            <option value="colleague">Colleague</option>
            <option value="guest">Guest</option>
          </select>
          <button type="button" disabled={busy || !enrollName.trim()} onClick={() => void onEnrollPerson()}>
            Remember Face
          </button>
        </div>
        <div style={{ fontSize: 12, opacity: 0.78 }}>
          {people.length ? people.map(p => `${p.name} (${p.role}, ${p.face_samples ?? 0} face)`).join(" · ") : "No faces enrolled locally yet."}
        </div>
      </section>

      <section style={{ padding: 16, borderRadius: 12, border: "1px solid var(--border, rgba(255,255,255,0.12))", display: "grid", gap: 10, alignContent: "start" }}>
        <strong>Voice Engine &amp; Her OS1 Calibration</strong>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8, fontSize: 12.5 }}>
          <label style={{ display: "grid", gap: 4 }}>
            <span>Default TTS Engine</span>
            <select value={cal.voice_engine} onChange={e => setCal({ ...cal, voice_engine: e.target.value })}>
              <option value="chatterbox_turbo">Chatterbox Turbo (MLX ★)</option>
              <option value="qwen3_tts">Qwen3-TTS CustomVoice (MLX)</option>
              <option value="dia">Dia 1.6B Dialogue (MLX)</option>
              <option value="kokoro">Kokoro 82M (Fast Fallback)</option>
            </select>
          </label>
          <label style={{ display: "grid", gap: 4 }}>
            <span>Your Name</span>
            <input type="text" value={cal.owner_name} onChange={e => setCal({ ...cal, owner_name: e.target.value })} placeholder="Operator name" />
          </label>
          <label style={{ display: "grid", gap: 4 }}>
            <span>Agent Architecture</span>
            <select value={cal.architecture_mode} onChange={e => setCal({ ...cal, architecture_mode: e.target.value })}>
              <option value="co_builder">Co-Builder</option>
              <option value="proactive_partner">Proactive Partner</option>
              <option value="challenger">Sharp Challenger</option>
              <option value="quiet_specialist">Quiet Specialist</option>
            </select>
          </label>
          <label style={{ display: "grid", gap: 4 }}>
            <span>Social Style</span>
            <select value={cal.social_style} onChange={e => setCal({ ...cal, social_style: e.target.value })}>
              <option value="warm_casual">Warm &amp; Grounded</option>
              <option value="playful_banter">Playful Banter</option>
              <option value="calm_focused">Calm &amp; Focused</option>
              <option value="crisp_direct">Crisp &amp; Direct</option>
            </select>
          </label>
        </div>
        <button type="button" disabled={busy} onClick={() => void onSaveCalibration()}>
          Save OS1 Calibration
        </button>
      </section>
    </>
  );
}
