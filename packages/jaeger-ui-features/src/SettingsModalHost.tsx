import { lazy, Suspense, type Dispatch, type ReactNode, type SetStateAction } from "react";
import { CommandPalette, type CommandItem } from "@jaeger/ui-kit";
import { savePreference, type WorkspaceView } from "./AppRouter";
import { AwakeningWizard } from "./AwakeningWizard";
import type { LibraryCharacter } from "./characters";
import type { ModelCatalogEntry, ModelRoutingState } from "./pages/ModelsPage";
import type { DroidDevices, IdentitySnapshot, ResourceSnapshot } from "./SessionControllersTypes";

const SettingsWorkspace = lazy(() => import("./SettingsWorkspace").then((m) => ({ default: m.SettingsWorkspace })));

export interface SettingsModalHostProps {
  baseUrl: string;
  paletteOpen: boolean;
  setPaletteOpen: Dispatch<SetStateAction<boolean>>;
  paletteCommands: CommandItem[];
  awakeningOpen: boolean;
  setAwakeningOpen: Dispatch<SetStateAction<boolean>>;
  identity: IdentitySnapshot;
  setIdentity: Dispatch<SetStateAction<IdentitySnapshot>>;
  idAiName: string;
  setIdAiName: Dispatch<SetStateAction<string>>;
  idOwnerName: string;
  setIdOwnerName: Dispatch<SetStateAction<string>>;
  idSavedMsg: string;
  setIdSavedMsg: Dispatch<SetStateAction<string>>;
  models: ModelCatalogEntry[];
  modelRouting: ModelRoutingState;
  setModelRouting: Dispatch<SetStateAction<ModelRoutingState>>;
  onboardingDroidAvailable: boolean;
  droidDevices: DroidDevices;
  wakeDroid: () => Promise<boolean>;
  sleepDroid: () => Promise<boolean>;
  refreshSystem: () => Promise<void>;
}

export function SettingsModalHost({
  baseUrl,
  paletteOpen,
  setPaletteOpen,
  paletteCommands,
  awakeningOpen,
  setAwakeningOpen,
  identity,
  setIdentity,
  setIdAiName,
  setIdOwnerName,
  models,
  modelRouting,
  setModelRouting,
  onboardingDroidAvailable,
  droidDevices,
  wakeDroid,
  sleepDroid,
  refreshSystem,
}: SettingsModalHostProps) {
  return (
    <>
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} items={paletteCommands} />
      <AwakeningWizard
        baseUrl={baseUrl}
        open={awakeningOpen}
        initialOwnerName={identity.owner_name}
        initialAiName={identity.ai_name}
        initialMission={identity.mission}
        models={models}
        initialRouting={modelRouting}
        droidAvailable={onboardingDroidAvailable || Boolean(droidDevices.gimbal_camera || droidDevices.cameras?.length)}
        onWakeDroid={wakeDroid}
        onSleepDroid={sleepDroid}
        onComplete={(data) => {
          if (data.identity) {
            setIdentity(data.identity);
            setIdAiName(data.identity.ai_name ?? "Jaeger");
            setIdOwnerName(data.identity.owner_name ?? "Owner");
          }
          if (data.model_routing) setModelRouting(data.model_routing);
          setAwakeningOpen(false);
          void refreshSystem();
        }}
        onDismiss={() => {
          savePreference("jaeger.onboarding.dismissed", "1");
          setAwakeningOpen(false);
        }}
      />
    </>
  );
}

export interface SettingsPagePanelProps {
  baseUrl: string;
  activeSessionId: string;
  mode: string;
  theme: string;
  setAppearanceMode: (next: string) => void;
  resources: ResourceSnapshot;
  liveCogMode: string;
  estopBusy: boolean;
  idleLifeBusy: boolean;
  toggleEstop: () => Promise<void>;
  toggleIdleLife: () => Promise<void>;
  identity: IdentitySnapshot;
  setIdentity: Dispatch<SetStateAction<IdentitySnapshot>>;
  idAiName: string;
  setIdAiName: Dispatch<SetStateAction<string>>;
  idOwnerName: string;
  setIdOwnerName: Dispatch<SetStateAction<string>>;
  idSavedMsg: string;
  setIdSavedMsg: Dispatch<SetStateAction<string>>;
  setAwakeningOpen: Dispatch<SetStateAction<boolean>>;
  avatarUploadBusy: boolean;
  avatarUploadMsg: string;
  handleAvatarUpload: (file: File) => Promise<void>;
  triggerAvatarVisemeTest: () => Promise<void>;
  modelPanel: ReactNode;
  setDest: (view: WorkspaceView) => void;
  onManageTasks?: () => void;
}

export function SettingsPageHost({
  baseUrl,
  activeSessionId,
  mode,
  theme,
  setAppearanceMode,
  resources,
  liveCogMode,
  estopBusy,
  idleLifeBusy,
  toggleEstop,
  toggleIdleLife,
  identity,
  setIdentity,
  idAiName,
  setIdAiName,
  idOwnerName,
  setIdOwnerName,
  idSavedMsg,
  setIdSavedMsg,
  setAwakeningOpen,
  avatarUploadBusy,
  avatarUploadMsg,
  handleAvatarUpload,
  triggerAvatarVisemeTest,
  modelPanel,
  setDest,
  onManageTasks,
}: SettingsPagePanelProps) {
  return (
    <Suspense fallback={<div className="jg-content jg-muted" role="status">Loading settings…</div>}>
      <SettingsWorkspace
        baseUrl={baseUrl}
        sessionId={activeSessionId}
        appearance={{ mode, theme, setMode: setAppearanceMode }}
        estop={{ active: Boolean(resources.estop_active), busy: estopBusy, toggle: toggleEstop }}
        idleLife={{ active: Boolean(resources.idle_life_enabled), busy: idleLifeBusy, toggle: toggleIdleLife }}
        onManageTasks={onManageTasks}
        panels={{
          General: (
            <div className="jg-card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <h3 style={{ margin: 0 }}>32 GB Apple Silicon Governor & Body Controls</h3>
              <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
                <span className="jg-pill">Host: {resources.host_available_gb ?? "?"} / {resources.host_total_gb ?? 32} GB free</span>
                <span className="jg-pill">Idle Minecraft: {resources.idle_life_status ?? "ready"}</span>
                <span className="jg-pill">Cognitive Mode: {liveCogMode}</span>
              </div>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                <button type="button" className="jg-btn" disabled={idleLifeBusy} onClick={() => void toggleIdleLife()}>
                  {resources.idle_life_enabled ? "Pause Idle Minecraft Life" : "Allow Idle Minecraft Life"}
                </button>
                <button
                  type="button"
                  className={`jg-btn ${resources.estop_active ? "jg-btn-danger" : ""}`}
                  disabled={estopBusy}
                  onClick={() => void toggleEstop()}
                >
                  {resources.estop_active ? "Release Emergency Stop" : "Trigger Emergency Stop"}
                </button>
              </div>
            </div>
          ),
          Profile: (
            <div className="jg-card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <h3 style={{ margin: 0 }}>Digital Counterpart Identity (User-Owned)</h3>
              <form
                style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}
                onSubmit={async (e) => {
                  e.preventDefault();
                  const r = await fetch(`${baseUrl}/v1/identity`, {
                    method: "PUT",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ ai_name: idAiName.trim() || "Jaeger", owner_name: idOwnerName.trim() || "Owner" }),
                  });
                  if (r.ok) {
                    const d = await r.json();
                    setIdentity(d.identity ?? {});
                    setIdSavedMsg(`Saved (${d.identity?.ai_name} · ${d.identity?.owner_name})`);
                  }
                }}
              >
                <input className="jg-input" style={{ maxWidth: 200 }} placeholder="AI Name (e.g. ARES)" value={idAiName} onChange={(e) => setIdAiName(e.target.value)} />
                <input className="jg-input" style={{ maxWidth: 200 }} placeholder="Owner Name" value={idOwnerName} onChange={(e) => setIdOwnerName(e.target.value)} />
                <button type="submit" className="jg-btn jg-btn-primary">Save Identity</button>
                <button type="button" className="jg-btn" onClick={() => setAwakeningOpen(true)}>Run Day-1 Setup Wizard</button>
                {identity.active_character_id && <span className="jg-pill">Character: {identity.active_character_id}</span>}
                {idSavedMsg && <span className="jg-muted">{idSavedMsg}</span>}
              </form>
            </div>
          ),
          Avatar: (
            <div className="jg-card" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <h3 style={{ margin: 0 }}>VR Avatar Studio (VRM 0.x / 1.0, GLB, 2D Character)</h3>
              <p className="jg-muted" style={{ margin: 0 }}>
                Upload a <code>.vrm</code>, <code>.glb</code>, or 2D character portrait. 3D VRM models automatically use studio 3-point lighting, relaxed stance, auto-blink, eye-tracking saccades, and Kokoro lip-sync.
              </p>
              <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                <input
                  type="file"
                  aria-label="Upload avatar VRM, GLB, or portrait image"
                  accept=".vrm,.glb,.png,.webp,.jpg,.jpeg"
                  disabled={avatarUploadBusy}
                  onChange={(e) => {
                    const f = e.currentTarget.files?.[0];
                    e.currentTarget.value = "";
                    if (f) void handleAvatarUpload(f);
                  }}
                />
                <button type="button" className="jg-btn" onClick={() => void triggerAvatarVisemeTest()}>
                  Test Kokoro Viseme Sync
                </button>
                {avatarUploadMsg && <span className="jg-muted" role="status">{avatarUploadMsg}</span>}
              </div>
            </div>
          ),
          Appearance: (
            <div className="jg-card jg-settings-row">
              <label htmlFor="jg-settings-theme">Color theme</label>
              <select className="jg-input" id="jg-settings-theme" value={theme} onChange={(e) => setAppearanceMode(e.target.value === "dark" ? "Dark" : "Light")}>
                <option value="light">Light</option>
                <option value="dark">Dark</option>
              </select>
            </div>
          ),
          Models: modelPanel,
          Connections: (
            <div className="jg-card jg-settings-row">
              <span>Connected tools and MCP servers</span>
              <button type="button" className="jg-btn" onClick={() => setDest("integrations")}>Manage connections</button>
            </div>
          ),
        }}
      />
    </Suspense>
  );
}
export type { LibraryCharacter };
