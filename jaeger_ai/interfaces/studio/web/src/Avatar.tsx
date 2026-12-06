import { popOutAvatar } from "./robot/pages/outputs/virtualDisplays";
import { useEffect, useState, type ReactNode } from "react";
import { flushSync } from "react-dom";
import { Icon } from "./app-shell/AppShell";
import { AvatarTools } from "./AvatarTools";
import { api } from "./api";
export type AvatarSettings = {
  enabled: boolean;
  library_dir: string;
  pack: string;
  representation: string;
  accent: string;
  width: number;
  height: number;
  fps?: number;
  gpu?: "webgpu" | "webgl";
};
type Snapshot = {
  url: string;
  renderer_url?: string;
  stream_url?: string;
  error: string;
  status: string;
  catalog: {
    id: string;
    name: string;
    representations: string[];
    labels?: Record<string, string>;
    default_representation: string;
  }[];
};
export function Avatar({
  settings,
  onSettings,
  onClose,
  popped = false,
  extra,
}: {
  /** True in a display window: the view is already in a window of its own. */
  popped?: boolean;
  /** More buttons for the floating bar. */
  extra?: ReactNode;
  settings: AvatarSettings;
  onSettings: (s: AvatarSettings) => void;
  onClose?: () => void;
}) {
  const [view, setView] = useState<Snapshot>({
    url: "",
    error: "",
    status: "",
    catalog: [],
  });
  const [draft, setDraft] = useState(settings);
  const [saving, setSaving] = useState(false);
  const [setup, setSetup] = useState(false);
  const [error, setError] = useState("");
  const [droidAsleep, setDroidAsleep] = useState(true);
  useEffect(() => { if (!setup) setDraft(settings); }, [settings, setup]);
  useEffect(() => {
    let active = true;
    let prevAsleep: boolean | null = null;
    const syncSleep = async () => {
      try {
        const res = await fetch("/v1/system/modules");
        if (!res.ok || !active) return;
        const data = await res.json();
        const m = data?.modules || {};
        const asleep = !(Boolean(m.voice_duplex?.enabled) || Boolean(m.camera_gimbal?.enabled));
        setDroidAsleep(asleep);
        if (asleep !== prevAsleep) {
          prevAsleep = asleep;
          if (!asleep) {
            void api("/api/avatar/act", { op: "emotion", value: "neutral" }).catch(() => undefined);
          }
        }
      } catch {
        /* best effort */
      }
    };
    void syncSleep();
    const timer = setInterval(() => { void syncSleep(); }, 2000);
    return () => { active = false; clearInterval(timer); };
  }, [view.url]);
  useEffect(() => {
    let active = true;
    let retry: ReturnType<typeof setTimeout>;
    const load = () => api<Snapshot>("/api/avatar")
      .then(next => { if (active) {setView(next);setError("");} })
      .catch(e => {
        if (active) {setError(String(e));retry=setTimeout(load,2500);}
      });
    void load();
    return () => {active=false;clearTimeout(retry);};
  }, [
    settings.pack,
    settings.representation,
    settings.library_dir,
    settings.enabled,
    settings.accent,
    settings.width,
    settings.height,
    settings.fps,
    settings.gpu,
  ]);
  async function save(next: AvatarSettings) {
    try {
      setError("");
      // Detach the old renderer before its server is retired by the update.
      flushSync(() => setSaving(true));
      const result = await api<Snapshot>("/api/avatar/settings", next);
      onSettings(next);
      setView(result);
      setSetup(false);
    } catch (e) {
      setError(String(e));
    } finally { setSaving(false); }
  }
  return (
    <section className="avatar-panel" aria-label="Avatar view">
      {setup && (
        <fieldset disabled={saving} className="avatar-setup" style={{border:0, margin:0}}>
          <label>
            Avatar library folder
            <input
              aria-label="Avatar library folder"
              value={draft.library_dir}
              onChange={(e) =>
                setDraft({ ...draft, library_dir: e.target.value })
              }
            />
          </label>
          <label>
            Representation
            <select
              aria-label="Avatar representation"
              value={draft.representation}
              onChange={(e) =>
                setDraft({ ...draft, representation: e.target.value })
              }
            >
              <option value="">Pack default</option>
              {view.catalog.find((p) => p.id === draft.pack)?.representations.map((r) => (
                  <option key={r} value={r}>{view.catalog.find(p => p.id === draft.pack)?.labels?.[r] || r}</option>
                ))}
            </select>
          </label>
          <label>Accent color
            <input aria-label="Avatar accent color" type="color" value={draft.accent || "#5b8fff"}
              onChange={(e) => setDraft({ ...draft, accent: e.target.value })} />
          </label>
          <label>Output size
            <select aria-label="Avatar output resolution" value={`${draft.width}x${draft.height}`}
              onChange={(e) => { const [width,height] = e.target.value.split("x").map(Number); setDraft({ ...draft, width, height }); }}>
              {["64x64","128x128","256x256","512x512","480x320","640x480","1280x720"].map(size => <option key={size} value={size}>{size.replace("x", " × ")}</option>)}
              <option value={`${draft.width}x${draft.height}`}>Current: {draft.width} × {draft.height}</option>
            </select>
          </label>
          <label>Width (px)<input aria-label="Avatar output width" type="number" min={16} max={2048} value={draft.width}
            onChange={e => setDraft({ ...draft, width: Number(e.target.value) })} /></label>
          <label>Height (px)<input aria-label="Avatar output height" type="number" min={16} max={2048} value={draft.height}
            onChange={e => setDraft({ ...draft, height: Number(e.target.value) })} /></label>
          {view.stream_url && <button onClick={() => navigator.clipboard.writeText(view.stream_url!).catch(e => setError(String(e)))}>Copy local stream URL</button>}
          <button onClick={() => save({ ...draft, enabled: true })}>Apply avatar</button>
        </fieldset>
      )}
      {view.url && !saving ? (
        droidAsleep ? (
          <div
            aria-label="Avatar asleep"
            style={{
              position: "relative",
              width: "100%",
              height: "100%",
              flex: 1,
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              justifyContent: "center",
              paddingBottom: 68,
              boxSizing: "border-box",
              background: "radial-gradient(circle at 50% 46%, #0c1428 0%, #050811 58%, #020308 100%)",
              overflow: "hidden",
              userSelect: "none",
            }}
          >
            <style>{`
              @keyframes jaegerSleepBreath {
                0%, 100% { transform: scale(1); opacity: 0.86; }
                50% { transform: scale(1.018); opacity: 1; }
              }
              @keyframes jaegerSleepZ1 {
                0%, 100% { transform: translate(0px, 0px); opacity: 0.25; }
                50% { transform: translate(4px, -7px); opacity: 0.78; }
              }
              @keyframes jaegerSleepZ2 {
                0%, 100% { transform: translate(0px, 0px); opacity: 0.15; }
                50% { transform: translate(6px, -11px); opacity: 0.55; }
              }
            `}</style>
            <svg
              viewBox="0 0 320 340"
              style={{
                width: "min(76%, 300px)",
                height: "auto",
                animation: "jaegerSleepBreath 5.2s ease-in-out infinite",
                filter: "drop-shadow(0 0 28px rgba(72, 114, 214, 0.22))",
              }}
            >
              <defs>
                <radialGradient id="jaegerPillBody" cx="46%" cy="30%" r="72%">
                  <stop offset="0%" stopColor="#1b263b" />
                  <stop offset="55%" stopColor="#0f172a" />
                  <stop offset="100%" stopColor="#070c17" />
                </radialGradient>
                <linearGradient id="jaegerPillRim" x1="0%" y1="0%" x2="0%" y2="100%">
                  <stop offset="0%" stopColor="rgba(122, 162, 247, 0.45)" />
                  <stop offset="100%" stopColor="rgba(71, 102, 179, 0.18)" />
                </linearGradient>
              </defs>
              {/* Obsidian Pill-Bot silhouette */}
              <rect x="64" y="42" width="192" height="236" rx="96" fill="url(#jaegerPillBody)" stroke="url(#jaegerPillRim)" strokeWidth="2.5" />
              {/* Soft specular sheen */}
              <ellipse cx="122" cy="82" rx="34" ry="13" transform="rotate(-14 122 82)" fill="rgba(255,255,255,0.05)" />
              {/* Closed sleeping eyes (curved resting lids, zero looking around) */}
              <path d="M 106 148 Q 122 159 138 148" fill="none" stroke="#6f96e8" strokeWidth="6.5" strokeLinecap="round" opacity="0.82" />
              <path d="M 182 148 Q 198 159 214 148" fill="none" stroke="#6f96e8" strokeWidth="6.5" strokeLinecap="round" opacity="0.82" />
              {/* Quiet resting mouth */}
              <line x1="147" y1="169" x2="173" y2="169" stroke="#5b82d6" strokeWidth="4.5" strokeLinecap="round" opacity="0.62" />
              {/* Dim standby indicator dot */}
              <circle cx="160" cy="240" r="3" fill="#4f74c7" opacity="0.45" />
              {/* Flat silent baseline */}
              <line x1="48" y1="306" x2="272" y2="306" stroke="rgba(91, 143, 255, 0.28)" strokeWidth="2.2" strokeLinecap="round" />
              {/* Gentle floating z z z */}
              <text x="234" y="96" fill="#7aa2f7" fontSize="22" fontFamily="ui-rounded, system-ui, sans-serif" fontWeight="600" style={{ animation: "jaegerSleepZ1 4.2s ease-in-out infinite" }}>z</text>
              <text x="252" y="72" fill="#7aa2f7" fontSize="15" fontFamily="ui-rounded, system-ui, sans-serif" fontWeight="600" style={{ animation: "jaegerSleepZ2 4.2s ease-in-out infinite 0.7s" }}>z</text>
            </svg>
            <div
              style={{
                marginTop: 8,
                padding: "4px 12px",
                borderRadius: 999,
                background: "rgba(9, 13, 24, 0.75)",
                border: "1px solid rgba(148, 163, 184, 0.2)",
                color: "#94a3b8",
                fontSize: 11,
                fontWeight: 600,
                letterSpacing: "0.05em",
              }}
            >
              ASLEEP · TAP WAKE ON STREAM DECK
            </div>
          </div>
        ) : (
          <iframe title="Avatar renderer" src={view.renderer_url || view.url} />
        )
      ) : (
        <div className="avatar-empty">
          <p>
            {saving ? "Updating avatar…" : view.error ||
              "Choose your avatar library to show the robot’s face."}
          </p>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {!saving && !settings.enabled && view.catalog.length > 0 ? (
              <button onClick={() => save({ ...settings, enabled: true, pack: settings.pack || "pill_bot" })}>Enable avatar</button>
            ) : null}
            <button onClick={() => setSetup(true)}>Configure avatar</button>
          </div>
        </div>
      )}
      {(error || view.status) && <p role="alert">{error || view.status}</p>}
      {/* Floating over the foot of the avatar: its output in a window of its own, its settings, and closing the view. */}
      <div className="avatar-float" role="toolbar" aria-label="Avatar view controls">
        {view.url && !popped ? <button type="button" aria-label="Pop out the avatar as a display window" title="Pop out as a display window"
          onClick={() => void popOutAvatar()}><Icon name="window" /></button> : null}
        <AvatarTools look={`${settings.pack}/${settings.representation}/${view.url}`} />
        {extra}
        <button type="button" aria-label="Configure avatar" title="Avatar settings" aria-expanded={setup} disabled={saving} onClick={() => {setDraft(settings); setSetup(!setup);}}><Icon name="settings" /></button>
        {onClose ? <button type="button" aria-label="Close the avatar view" title="Close the avatar view" onClick={onClose}><Icon name="close" /></button> : null}
      </div>
    </section>
  );
}
