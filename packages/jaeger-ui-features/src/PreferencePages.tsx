import { resolveSafeThemeColors, useSetting } from "./userPreferences";
import { VoiceDeviceSettings } from "./ConnectedSettings";
import { useState, type ReactNode } from "react";
import { Copy, Download } from "lucide-react";
import { Card } from "./PersonalSettings";
import { Row, Switch } from "./BrowserSettings";
import { DroidReflexControls } from "./GatewaySettingsPages";

export function AppearanceSettings({ children }: { children?: ReactNode }) {
  const [mode, setMode] = useSetting("mode");
  const [bg, setBg] = useSetting("background");
  const [fg, setFg] = useSetting("foreground");
  const isDark =
    mode === "Dark" ||
    (mode === "System" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-color-scheme: dark)").matches);
  const activeTheme = isDark ? "dark" : "light";
  const safe = resolveSafeThemeColors(activeTheme, bg, fg);
  const defaultBg = isDark ? "#0b0e14" : "#eef0f4";
  const defaultFg = isDark ? "#eef2f8" : "#111827";
  const colors = [safe.bg || defaultBg, safe.fg || defaultFg];
  const [accent, setAccent] = useSetting("accent");
  const [font, setFont] = useSetting("font");
  const [status, setStatus] = useState("");
  const json = JSON.stringify(
    { mode, theme: "Jaeger", accent, background: colors[0], foreground: colors[1], font },
    null,
    2,
  );
  const restoreDefaults = () => {
    setMode("System");
    setBg("");
    setFg("");
    setAccent("Theme default");
    setFont("System");
    setStatus("Restored readable theme defaults.");
  };

  return (
    <div className="jg-browser-settings">
      <header className="jg-browser-intro">
        <h1>Appearance</h1>
        <p>Saved on this device with automatic WCAG 4.5:1 contrast protection so text stays readable in both Light and Dark modes.</p>
      </header>
      <Card title="Visual style">
        <Row
          title="Mode"
          description="Switching System / Light / Dark resets custom color overrides automatically."
        >
          <div className="jg-mode-options">
            {["System", "Light", "Dark"].map((m) => (
              <button
                key={m}
                type="button"
                title={m}
                aria-label={m + " mode"}
                aria-pressed={mode === m}
                data-mode={m}
                onClick={() => {
                  setMode(m);
                  setBg("");
                  setFg("");
                  setStatus(`Switched to ${m} mode.`);
                }}
              >
                <span />
                <i />
                <i />
                <i />
              </button>
            ))}
          </div>
        </Row>
      </Card>
      {safe.contrastBlocked && (
        <p role="status" className="jg-risk">
          Low-contrast custom colors were detected and auto-corrected so text stays readable. Click Restore theme defaults below to clear saved overrides.
        </p>
      )}
      <section className="jg-browser-card">
        <Row title="Theme" description="">
          <div className="jg-personal-actions">
            <a
              aria-label="Download theme"
              download="jaeger-theme.json"
              href={"data:application/json;charset=utf-8," + encodeURIComponent(json)}
            >
              <Download size={16} />
            </a>
            <button
              type="button"
              aria-label="Copy theme"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(json);
                  setStatus("Theme copied");
                } catch {
                  setStatus("Clipboard unavailable");
                }
              }}
            >
              <Copy size={16} />
            </button>
            <button type="button" onClick={restoreDefaults}>
              Restore theme defaults
            </button>
          </div>
        </Row>
        <Row title="Accent" description="">
          <select aria-label="Accent" value={accent} onChange={(e) => setAccent(e.target.value)}>
            {["Theme default", "White", "Blue", "Green"].map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </Row>
        {["Background", "Foreground"].map((label, i) => (
          <Row key={label} title={label} description="">
            <label className="jg-color-chip">
              <input
                type="color"
                aria-label={label}
                value={colors[i]}
                onChange={(e) => (i === 0 ? setBg : setFg)(e.target.value)}
              />
              {colors[i].toUpperCase()}
            </label>
          </Row>
        ))}
        <Row title="Font" description="">
          <select aria-label="Font" value={font} onChange={(e) => setFont(e.target.value)}>
            {["System", "Serif", "Monospace"].map((f) => (
              <option key={f}>{f}</option>
            ))}
          </select>
        </Row>
      </section>
      {status && <p role="status">{status}</p>}
      {children && (
        <section>
          <details>
            <summary>Advanced</summary>
            {children}
          </details>
        </section>
      )}
    </div>
  );
}

export function VoiceSettings({ baseUrl }: { baseUrl: string }) {
  const [language, setLanguage] = useSetting("speechLanguage");
  const [voiceEnabled, setVoiceEnabled] = useSetting("voiceEnabled");

  return (
    <div className="jg-browser-settings">
      <header className="jg-browser-intro">
        <h1>Voice &amp; Droid Reflex</h1>
        <p>Live audio device preferences for Droid voice sessions plus real hardware camera auto-park controls.</p>
      </header>
      <Card title="Audio &amp; Speech">
        <Row title="Enable Droid Voice" description="Allow voice listening and spoken replies in Droid sessions.">
          <Switch
            name="Enable Droid Voice"
            value={voiceEnabled === "on"}
            onChange={() => setVoiceEnabled(voiceEnabled === "on" ? "off" : "on")}
          />
        </Row>
        <VoiceDeviceSettings kind="microphone" />
        <VoiceDeviceSettings kind="voice" />
        <Row title="Spoken reply language" description="Preferred language for TTS replies.">
          <select aria-label="Voice language" value={language} onChange={(e) => setLanguage(e.target.value)}>
            <option value="">System default</option>
            <option value="en-US">English</option>
            <option value="es-ES">Español</option>
            <option value="fr-FR">Français</option>
          </select>
        </Row>
      </Card>
      <DroidReflexControls baseUrl={baseUrl} />
    </div>
  );
}
