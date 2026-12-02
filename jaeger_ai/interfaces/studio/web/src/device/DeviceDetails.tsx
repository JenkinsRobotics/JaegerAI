import type { Device, State } from "../types";

export function HardwareDetails({ device }: { device: Device }) {
  return (
    <>
      <section className="system-section">
        <h2>Connected hardware</h2>
        <p>Capabilities reported by the robot host.</p>
        {device.capabilities.length ? (
          <div className="device-rows">
            {device.capabilities.map((c) => (
              <div key={c.name}>
                <b>{c.name}</b>
                <span>{c.status}</span>
              </div>
            ))}
          </div>
        ) : (
          <p>No robot hardware is currently reported by the host.</p>
        )}
      </section>
      <section className="system-section">
        <h2>Audio devices</h2>
        <div className="device-rows">
          {device.audio_devices.map((d) => (
            <div key={d.id}>
              <b>{d.name}</b>
              <span>
                {d.inputs} inputs · {d.outputs} outputs
              </span>
            </div>
          ))}
        </div>
        {!device.audio_devices.length && <p>No audio devices reported.</p>}
      </section>
    </>
  );
}

export function RuntimeDetails({
  device,
  state,
}: {
  device: Device;
  state: State;
}) {
  return (
    <>
      <section className="system-section">
        <h2>Primary agent</h2>
        <dl className="device-facts">
          <div>
            <dt>Name</dt>
            <dd>{state.robot_name}</dd>
          </div>
          <div>
            <dt>Model</dt>
            <dd>{state.model || "Not loaded"}</dd>
          </div>
          <div>
            <dt>Provider</dt>
            <dd>{state.provider || "Not configured"}</dd>
          </div>
          <div>
            <dt>State folder</dt>
            <dd>{device.state_dir}</dd>
          </div>
        </dl>
      </section>
      <section className="system-section">
        <h2>Installed modules</h2>
        <p>
          Software installed on this computer. Connected physical hardware is
          listed in the Hardware tab.
        </p>
        <div className="device-rows">
          {device.modules.map((m) => (
            <div key={m.name}>
              <b>{m.name}</b>
              <span>
                {m.installed ? m.version || "Installed" : "Not installed"}
              </span>
            </div>
          ))}
        </div>
      </section>
    </>
  );
}
