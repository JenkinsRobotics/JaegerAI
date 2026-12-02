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
  useEffect(() => { if (!setup) setDraft(settings); }, [settings, setup]);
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
          <button onClick={() => save(draft)}>Apply avatar</button>
        </fieldset>
      )}
      {view.url && !saving ? (
        <iframe title="Avatar renderer" src={view.renderer_url || view.url} />
      ) : (
        <div className="avatar-empty">
          <p>
            {saving ? "Updating avatar…" : view.error ||
              "Choose your avatar library to show the robot’s face."}
          </p>
          <button onClick={() => setSetup(true)}>Configure avatar</button>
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
