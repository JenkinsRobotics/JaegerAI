import { Activity, ScrollText } from "lucide-react";
import { relTime, type ActivityItem, type OfficePayload, type SysMonSnapshot } from "./officeTypes";

export function LiveOfficeTelemetry({
  curSys,
  office,
  feedItems,
  onOpenLogs,
}: {
  curSys: SysMonSnapshot["current"];
  office: OfficePayload | null;
  feedItems: ActivityItem[];
  onOpenLogs: () => void;
}) {
  return (
    <details className="lo-office-extras lo-widget">
      <summary>Activity &amp; system</summary>
      <div className="lo-office-telemetry">
        <article className="lo-widget lo-sys-widget">
          <div className="lo-widget-head">
            <div className="lo-widget-title">
              <Activity size={15} aria-hidden="true" />
              <span>Host &amp; Fleet Pulse</span>
            </div>
            <span className="lo-muted-tag">{curSys?.pressure_level || "live"}</span>
          </div>
          <div className="lo-meter-stack">
            <div className="lo-meter-row">
              <span>CPU</span>
              <div className="lo-meter-bar">
                <div style={{ width: `${Math.min(100, Math.round(curSys?.cpu_pct || 0))}%` }} />
              </div>
              <b>{Math.round(curSys?.cpu_pct || 0)}%</b>
            </div>
            <div className="lo-meter-row">
              <span>Apple GPU</span>
              <div className="lo-meter-bar">
                <div style={{ width: `${Math.min(100, Math.round(curSys?.gpu_utilization_pct || 0))}%` }} />
              </div>
              <b>{Math.round(curSys?.gpu_utilization_pct || 0)}%</b>
            </div>
            <div className="lo-meter-row">
              <span>Unified RAM</span>
              <div className="lo-meter-bar">
                <div style={{ width: `${Math.min(100, Math.round(curSys?.ram_used_pct || 0))}%` }} />
              </div>
              <b>{Math.round(curSys?.ram_used_pct || 0)}%</b>
            </div>
          </div>
          <div className="lo-env-row">
            <span className="lo-metric-chip">Droid: {office?.droidAwake ? "Awake" : "Parked"}</span>
            <span className="lo-metric-chip">Minecraft: {office?.minecraftConnected ? "Live" : "Standby"}</span>
            {curSys?.swap_used_gb !== undefined && (
              <span className="lo-metric-chip">Swap {curSys.swap_used_gb.toFixed(1)}G</span>
            )}
          </div>
        </article>

        <article className="lo-widget lo-feed-widget">
          <div className="lo-widget-head">
            <div className="lo-widget-title">
              <ScrollText size={15} aria-hidden="true" />
              <span>Live Studio Feed</span>
            </div>
            <button type="button" className="lo-link-btn" onClick={onOpenLogs}>
              All Logs →
            </button>
          </div>
          {feedItems.length === 0 ? (
            <p className="lo-empty">Quiet studio — dispatches and specialist completions stream here.</p>
          ) : (
            <ul className="lo-mini-feed">
              {feedItems.slice(0, 5).map((ev) => (
                <li key={ev.id}>
                  <span className="lo-feed-who">{ev.agentName}</span>
                  <span className="lo-feed-txt">{ev.summary}</span>
                  <time>{relTime(ev.timestamp)}</time>
                </li>
              ))}
            </ul>
          )}
        </article>
      </div>
    </details>
  );
}
