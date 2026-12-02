import { useEffect, useState } from "react";
import { api } from "../api";
import { WorkTabs } from "./WorkTabs";
import type { BoardData } from "./types";
import "./efficiency.css";
import { categoryNames } from "./categories";
import { CurrentWork, type CurrentStatus } from "./CurrentWork";

type Metrics = {
  current: CurrentStatus;
  hours: number;
  observed_s: number;
  available_s: number;
  productive_s: number;
  idle_s: number;
  unavailable_s: number;
  availability: number | null;
  performance: number | null;
  quality: number | null;
  oee: number | null;
  finished: number;
  successful: number;
  reviewed: number;
  basis: string;
  categories: {
    category: string;
    productive_s: number;
    finished: number;
    successful: number;
    active: number;
  }[];
  waiting: { reason: string; seconds: number }[];
};
const percent = (value: number | null) =>
  value == null ? "—" : `${(value * 100).toFixed(1)}%`;
export const elapsed = (seconds: number) =>
  seconds < 60
    ? `${Math.round(seconds)}s`
    : seconds < 3600
      ? `${Math.round(seconds / 60)}m`
      : `${(seconds / 3600).toFixed(1)}h`;

export function Efficiency() {
  const [hours, setHours] = useState(24),
    [data, setData] = useState<Metrics>(),
    [dispatch, setDispatch] = useState<BoardData["dispatch"]>(),
    [error, setError] = useState("");
  useEffect(() => {
    let live = true,
      loading = false;
    const load = async () => {
      if (loading) return;
      loading = true;
      try {
        const [m, b] = await Promise.all([
          api<Metrics>("/api/work/metrics", { hours }),
          api<BoardData>("/api/work/board"),
        ]);
        if (live) {
          setData(m);
          setDispatch(b.dispatch);
          setError("");
        }
      } catch (e) {
        if (live) setError(String(e));
      } finally {
        loading = false;
      }
    };
    void load();
    const timer = setInterval(load, 3000);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [hours]);
  return (
    <div className="workspace agent-space work-center">
      <header className="space-heading oee-heading">
        <div>
          <h2>Agent OEE</h2>
          <p>Availability, productive utilization and execution quality</p>
        </div>
        <select
          aria-label="OEE time window"
          value={hours}
          onChange={(e) => setHours(Number(e.target.value))}
        >
          <option value={1}>Last hour</option>
          <option value={24}>Last 24 hours</option>
          <option value={168}>Last 7 days</option>
        </select>
      </header>
      <WorkTabs current="efficiency" />
      <CurrentWork current={data?.current} disconnected={!!error} />
      {error && <p role="alert">{error}</p>}
      {!data ? (
        <p>Loading utilization…</p>
      ) : (
        <>
          <div className="oee-scores">
            {[
              ["Agent OEE", data.oee, "Availability × Performance × Quality"],
              [
                "Availability",
                data.availability,
                `${elapsed(data.available_s)} available / ${elapsed(data.observed_s)} observed`,
              ],
              [
                "Performance",
                data.performance,
                `${elapsed(data.productive_s)} productive / ${elapsed(data.available_s)} available`,
              ],
              [
                "Quality",
                data.quality,
                `${data.successful} successful / ${data.finished} finished runs`,
              ],
            ].map(([label, value, hint]) => (
              <article key={String(label)}>
                <h3>{label}</h3>
                <strong>{percent(value as number | null)}</strong>
                <small>{hint}</small>
              </article>
            ))}
          </div>
          <p className="workspace-note">
            This agent adaptation uses productive time, not an ideal cycle-time
            target. {data.basis} {data.reviewed} finished runs have a human
            quality review.
          </p>
          {!data.observed_s && (
            <p role="status">
              Measurement starts when the primary worker is running. Unobserved
              time is excluded.
            </p>
          )}
          <section className="work-section">
            <h3>Work categories</h3>
            <div className="oee-table">
              <table>
                <thead>
                  <tr>
                    <th>Category</th>
                    <th>Primary productive time</th>
                    <th>Active runs</th>
                    <th>Finished</th>
                    <th>Successful</th>
                  </tr>
                </thead>
                <tbody>
                  {data.categories.map((row) => (
                    <tr key={row.category}>
                      <th>{categoryNames[row.category] || row.category}</th>
                      <td>
                        {row.category === "helpers"
                          ? "—"
                          : elapsed(row.productive_s)}
                      </td>
                      <td>{row.active}</td>
                      <td>{row.finished}</td>
                      <td>{row.successful}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {!data.categories.length && (
              <p>No work has been recorded in this period.</p>
            )}
          </section>
          <section className="work-section">
            <h3>Waiting & unavailable time</h3>
            <p>
              {elapsed(data.idle_s)} available but idle ·{" "}
              {elapsed(data.unavailable_s)} unavailable
            </p>
            {data.waiting.map((row) => (
              <div className="oee-wait" key={row.reason}>
                <span>{row.reason}</span>
                <b>{elapsed(row.seconds)}</b>
              </div>
            ))}
          </section>
        </>
      )}
      {dispatch && (
        <section className="work-section">
          <h3>Automatic work</h3>
          <p>
            {dispatch.waiting_for ||
              "Primary agent is available for eligible work."}
          </p>
          <div className="oee-lanes">
            {[
              ["Goals", dispatch.goals_enabled],
              ["Ready cards", dispatch.ready_cards_enabled],
              ["Scheduled work", dispatch.schedules_enabled],
              ["Deep Think", dispatch.deepthink_enabled],
            ].map(([label, on]) => (
              <span key={String(label)}>
                {label} · {on ? "Enabled" : "Paused"}
              </span>
            ))}
          </div>
          <p>{dispatch.policy}</p>
          {dispatch.error && (
            <p role="alert">Last pickup error: {dispatch.error}</p>
          )}
          <a href="#cadence">Configure autonomy</a> ·{" "}
          <a href="#scheduled">Manage schedules</a> ·{" "}
          <a href="#proposals">Deep Think controls</a>
        </section>
      )}
    </div>
  );
}
