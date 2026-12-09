import type { RefObject } from "react";
import { Pause, Play, Plus, Settings2 } from "lucide-react";
import { OfficeMotionEditor, type useOfficeCustomization } from "./OfficeCustomization";
import { renderStyleOf, type RenderStyle } from "./illustration";
import { OFFICE_THEMES, officeThemeOf, type OfficeTheme } from "./theme";
import type { MotionMode } from "./useSceneDesks";
import type { RosterDesk } from "./officeTypes";

type Props = {
  workingCount: number;
  needsCount: number;
  checkBackCount: number;
  upNextCount: number;
  renderStyle: RenderStyle;
  setRenderStyle: (next: RenderStyle) => void;
  theme: OfficeTheme;
  setTheme: (next: OfficeTheme) => void;
  settingsRef: RefObject<HTMLDetailsElement | null>;
  motion: MotionMode;
  setMotion: (next: MotionMode) => void;
  busy: boolean;
  stopping: boolean;
  autonomyEnabled?: boolean;
  hasOffice: boolean;
  onToggleAutonomy: () => void;
  desks: RosterDesk[];
  config: ReturnType<typeof useOfficeCustomization>;
  onToggleQuickTask: () => void;
};

export function LiveOfficeTopBar({
  workingCount,
  needsCount,
  checkBackCount,
  upNextCount,
  renderStyle,
  setRenderStyle,
  theme,
  setTheme,
  settingsRef,
  motion,
  setMotion,
  busy,
  stopping,
  autonomyEnabled,
  hasOffice,
  onToggleAutonomy,
  desks,
  config,
  onToggleQuickTask,
}: Props) {
  return (
    <header className="lo-topbar">
      <div className="lo-summary-pills">
        <h1 className="lo-workspace-title">Live Office</h1>
        <span className={`lo-summary-chip${workingCount > 0 ? " live" : ""}`}>
          <span className={`lo-dot ${workingCount > 0 ? "state-working" : "state-idle"}`} aria-hidden="true" />
          {workingCount} working
        </span>
        {needsCount > 0 && <span className="lo-summary-chip warn">{needsCount} needs you</span>}
        {checkBackCount > 0 && <span className="lo-summary-chip">{checkBackCount} check-back</span>}
        <span className="lo-summary-chip">{upNextCount} up next</span>
      </div>

      <div className="lo-top-actions">
        <label className="lo-motion">
          View
          <select
            aria-label="Render style"
            value={renderStyle}
            onChange={(e) => {
              const style = renderStyleOf(e.target.value);
              setRenderStyle(style);
              try {
                localStorage.setItem("jaeger.office.render-style", style);
              } catch {
                /* storage unavailable */
              }
            }}
          >
            <option value="standard">3D</option>
            <option value="sprites">Sprite Floor (2D)</option>
            <option value="illustrated">Illustrated (2D)</option>
            <option value="pixel">Pixel (3D)</option>
          </select>
        </label>
        <label className="lo-motion lo-theme-select">
          Theme
          <select
            aria-label="Office theme"
            value={theme}
            onChange={(event) => {
              const next = officeThemeOf(event.target.value);
              setTheme(next);
              try {
                localStorage.setItem("jaeger.office.theme", next);
              } catch {
                /* storage unavailable */
              }
            }}
          >
            {Object.entries(OFFICE_THEMES).map(([id, item]) => (
              <option key={id} value={id}>
                {item.label}
              </option>
            ))}
          </select>
        </label>
        <details ref={settingsRef} className="lo-office-settings">
          <summary className="lo-btn">
            <Settings2 size={14} aria-hidden="true" /> Settings
          </summary>
          <div className="lo-settings-panel">
            <div className="lo-settings-row">
              <label className="lo-motion">
                Motion
                <select aria-label="Office motion" value={motion} onChange={(e) => setMotion(e.target.value as MotionMode)}>
                  <option value="auto">Automatic</option>
                  <option value="reduced">Reduced</option>
                  <option value="off">Off</option>
                </select>
              </label>
              <button
                type="button"
                className="lo-btn"
                disabled={busy || stopping || !hasOffice}
                onClick={onToggleAutonomy}
              >
                {autonomyEnabled ? (
                  <>
                    <Pause size={13} aria-hidden="true" /> Pause autonomy
                  </>
                ) : (
                  <>
                    <Play size={13} aria-hidden="true" /> Resume autonomy
                  </>
                )}
              </button>
            </div>
            <OfficeMotionEditor desks={desks} config={config} />
          </div>
        </details>
        <button type="button" className="lo-btn primary" onClick={onToggleQuickTask}>
          <Plus size={14} aria-hidden="true" /> New Task
        </button>
      </div>
    </header>
  );
}
