/** Host monitor and robot inventory share one service and one navigation surface. */
import { useState } from "react";
import { api } from "../api";
import type { Device } from "../types";
import { usePageQuery, type PageProps } from "./usePageControls";
import { SystemMonitor } from "../device/SystemMonitor";
import { HardwareDetails, RuntimeDetails } from "../device/DeviceDetails";

const tabs = ["Monitor", "Hardware", "Software & runtime"];
export function DevicePage({ state, act, setError }: PageProps) {
  const [device, setDevice] = useState<Device | null>(null);
  const [tab, setTab] = useState(0);
  usePageQuery("/api/device", setDevice, setError, 3000);
  if (!device) return <p className="dim">Reading device health…</p>;
  const uptime =
    device.uptime_s === undefined
      ? "Unavailable"
      : `${Math.floor(device.uptime_s / 86400)}d ${Math.floor((device.uptime_s % 86400) / 3600)}h ${Math.floor((device.uptime_s % 3600) / 60)}m`;
  return (
    <div className="device-dashboard">
      <header className="device-heading">
        <div>
          <h2>{device.hostname}</h2>
          <p>
            {device.os_name || device.platform} ·{" "}
            {device.cpu_name || device.machine}
            {device.hardware_model ? ` · ${device.hardware_model}` : ""}
          </p>
        </div>
        <span className="device-state">
          {state.robot_name} · {state.status}
        </span>
      </header>
      <div className="device-overview">
        <span>
          System uptime <b>{uptime}</b>
        </span>
        <span>
          Model <b>{state.model || "Not loaded"}</b>
        </span>
        <span>
          Memory pressure estimate{" "}
          <b data-pressure={device.pressure}>{device.pressure || "Unknown"}</b>
        </span>
      </div>
      {device.telemetry_error && <p role="status">{device.telemetry_error}</p>}
      <div className="device-tabs" role="tablist" aria-label="System views">
        {tabs.map((label, i) => (
          <button
            key={label}
            role="tab"
            id={`device-tab-${i}`}
            aria-controls="device-panel"
            aria-selected={tab === i}
            tabIndex={tab === i ? 0 : -1}
            onClick={() => setTab(i)}
            onKeyDown={(e) => {
              if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) {
                e.preventDefault();
                const next =
                  e.key === "Home"
                    ? 0
                    : e.key === "End"
                      ? tabs.length - 1
                      : (i + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) %
                        tabs.length;
                setTab(next);
                document.getElementById(`device-tab-${next}`)?.focus();
              }
            }}
          >
            {label}
          </button>
        ))}
      </div>
      <div
        role="tabpanel"
        id="device-panel"
        aria-labelledby={`device-tab-${tab}`}
      >
        {tab === 0 ? (
          <SystemMonitor device={device} />
        ) : tab === 1 ? (
          <HardwareDetails device={device} />
        ) : (
          <RuntimeDetails device={device} state={state} />
        )}
      </div>
      <section className="system-section device-actions">
        <h2>Agent controls</h2>
        <div>
          <button
            disabled={
              state.status === "starting" ||
              state.status === "working" ||
              state.queued > 0
            }
            onClick={() => act(() => api("/api/start", {}))}
          >
            Start / restart agent
          </button>
          <button
            className="danger"
            onClick={() => act(() => api("/api/stop", {}))}
          >
            Stop agent work
          </button>
        </div>
        <p>
          Stop cancels software work. Physical emergency stops remain on the
          robot.
        </p>
        <p>Pressure is estimated from memory use, swap and thermal readings.</p>
      </section>
    </div>
  );
}
