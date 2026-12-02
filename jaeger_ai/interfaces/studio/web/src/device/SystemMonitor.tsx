import { useEffect, useState } from "react";
import type { Device } from "../types";
export const percent = (n?: number | null) =>
  typeof n === "number" && Number.isFinite(n)
    ? `${n.toFixed(1)}%`
    : "Unavailable";
export const gb = (n?: number) =>
  typeof n === "number" ? `${n.toFixed(1)} GB` : "Unavailable";

function Trend({ values }: { values: (number | undefined)[] }) {
  const points = values.map((v, i) =>
    typeof v === "number" && Number.isFinite(v)
      ? `${values.length === 1 ? 180 : (i / (values.length - 1)) * 180},${40 - Math.min(100, Math.max(0, v)) * 0.38}`
      : null,
  );
  const segments: string[][] = [[]];
  for (const point of points) {
    if (point) segments.at(-1)!.push(point);
    else segments.push([]);
  }
  return (
    <svg
      className="system-trend"
      viewBox="0 0 180 44"
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      {segments.map((s, i) =>
        s.length > 1 ? (
          <polyline
            key={i}
            points={s.join(" ")}
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
          />
        ) : s.length === 1 ? (
          <circle
            key={i}
            cx={s[0].split(",")[0]}
            cy={s[0].split(",")[1]}
            r="2"
            fill="currentColor"
          />
        ) : null,
      )}
    </svg>
  );
}

export function SystemMonitor({ device }: { device: Device }) {
  const [samples, setSamples] = useState<Device[]>([]);
  useEffect(() => {
    setSamples((old) =>
      old.at(-1)?.sampled_at === device.sampled_at
        ? old
        : [...old.slice(-39), device],
    );
  }, [device]);
  const metrics = [
    {
      title: "CPU",
      value: percent(device.cpu_percent),
      detail: `${device.cpu_cores ?? "—"} cores · ${device.cpu_threads ?? "—"} threads`,
      key: "cpu_percent" as const,
    },
    {
      title: "GPU",
      value: percent(device.gpu_percent),
      detail:
        device.gpu_percent === undefined
          ? "No supported GPU reading"
          : "Device utilization",
      key: "gpu_percent" as const,
    },
    {
      title: "Memory",
      value: percent(device.ram_percent),
      detail: `${gb(device.ram_used_gb)} used / ${gb(device.ram_total_gb)}`,
      key: "ram_percent" as const,
    },
    {
      title: "Storage",
      value: percent(device.disk_percent),
      detail: `${gb(device.disk_free_gb)} free / ${gb(device.disk_total_gb)}`,
      key: "disk_percent" as const,
    },
  ];
  return (
    <>
      <div className="system-metrics">
        {metrics.map((m) => (
          <article className="system-metric" key={m.title}>
            <header>
              <span>{m.title}</span>
              <strong>{m.value}</strong>
            </header>
            <Trend values={samples.map((s) => s[m.key])} />
            <small>{m.detail}</small>
          </article>
        ))}
      </div>
      <div className="system-facts">
        <span>
          Available memory <b>{gb(device.ram_available_gb)}</b>
        </span>
        <span>
          Swap{" "}
          <b>
            {gb(device.swap_used_gb)} / {gb(device.swap_total_gb)}
          </b>
        </span>
        <span>
          Thermal <b>{device.thermal || "Unavailable"}</b>
        </span>
        <span>
          Load average{" "}
          <b>{device.load_average?.join(" / ") || "Unavailable"}</b>
        </span>
      </div>
      <section className="system-section" aria-labelledby="system-processes">
        <h2 id="system-processes">Processes</h2>
        <p>
          The agent service and largest processes by memory. CPU is measured per
          core; the first sample is unavailable.
        </p>
        {device.monitor_error && <p role="status">{device.monitor_error}</p>}
        <div className="system-table-wrap">
          <table>
            <thead>
              <tr>
                <th>Process</th>
                <th>PID</th>
                <th>CPU</th>
                <th>Memory</th>
              </tr>
            </thead>
            <tbody>
              {(device.processes || []).map((p) => (
                <tr key={p.pid}>
                  <td>
                    {p.name}
                    {p.role && <small>{p.role}</small>}
                  </td>
                  <td>{p.pid}</td>
                  <td>{percent(p.cpu_percent)}</td>
                  <td>
                    {p.memory_mb >= 1024
                      ? gb(p.memory_mb / 1024)
                      : `${Math.round(p.memory_mb)} MB`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!device.processes?.length && <p>No process readings available.</p>}
        <p className="system-footnote">
          Live readings refresh every 3 seconds. Charts show samples collected
          while this page is open.
        </p>
      </section>
    </>
  );
}
