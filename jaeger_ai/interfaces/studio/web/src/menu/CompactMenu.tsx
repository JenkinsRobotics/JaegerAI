/** Lilith's compact avatar/status/action arrangement, using the shared UI contracts. */
import { useState } from "react";
import { AgentIcon } from "../AgentIcon";
import { Icon } from "../app-shell/AppShell";
import { menuBridge, openFloating, openPage } from "../desktopBridge";
import type { Settings, State } from "../types";
import "./compact.css";

export function CompactMenu({
  state,
  settings,
  offline,
  pending,
  action,
}: {
  state: State;
  settings: Settings | null;
  offline: boolean;
  pending: boolean;
  action: (path: string) => Promise<boolean>;
}) {
  const [power, setPower] = useState(false);
  const status = offline
    ? "Disconnected"
    : state.status === "ready"
      ? "Standing by"
      : state.status === "working"
        ? state.phase || "Working"
        : state.status;
  const button = (label: string, icon: string, run: () => unknown) => (
    <button type="button" title={label} aria-label={label} onClick={run}>
      <Icon name={icon} />
    </button>
  );
  return (
    <>
      <header className="compact-head">
        <AgentIcon
          name={state.robot_name}
          avatar={settings?.avatar}
          pack={settings?.appearance.agent_icon_pack}
        />
        <div className="compact-identity">
          <strong>{state.robot_name || "Jaeger"}</strong>
          <small role="status">
            <i
              className={`control-dot ${!offline && state.ready ? "online" : ""}`}
            />
            {status}
            {state.queued > 0 ? ` · ${state.queued} queued` : ""}
          </small>
        </div>
        {button("Settings", "settings", () => void openPage("settings-home"))}
        <button
          type="button"
          title="Power controls"
          aria-label="Power controls"
          aria-expanded={power}
          onClick={() => setPower(!power)}
        >
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.7"
          >
            <path d="M12 2v10M7 5a8 8 0 1 0 10 0" />
          </svg>
        </button>
      </header>
      <nav className="compact-actions" aria-label="Agent shortcuts">
        {button("Open chat", "comment", () => void openPage("chat"))}
        {button("Avatar", "character", () => void openPage("avatars"))}
        {button("Agent space", "folder", () => void openPage("workspace"))}
        <span />
        {button("Floating Input", "sparkles", () => void openFloating())}
      </nav>
      {power && (
        <div className="compact-power" aria-label="Power controls">
          <button
            disabled={
              pending ||
              ["starting", "working", "switching"].includes(state.status)
            }
            onClick={() => void action("/api/start")}
          >
            Start / reload agent
          </button>
          <button disabled={pending} onClick={() => void action("/api/stop")}>
            Stop agent work
          </button>
          {menuBridge() && (
            <button
              onClick={() => menuBridge()!.postMessage({ action: "quit" })}
            >
              Quit Jaeger AI
            </button>
          )}
        </div>
      )}
    </>
  );
}
