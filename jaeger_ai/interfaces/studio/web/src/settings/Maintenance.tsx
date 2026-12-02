import { useEffect, useState } from "react";
import { api } from "../api";
import { LegacyUpgrade } from "./LegacyUpgrade";
import { SettingsPage } from "../SettingsPage";
type Build = {
  version: string;
  repository: string;
  releases: string;
  branch?: string;
  commit?: string;
  dirty?: boolean;
  message?: string;
  compare?: string;
  latest_release?: string;
  release_url?: string;
  update_available?: boolean;
  release_error?: string;
};
type Report = {
  ok: boolean;
  checks: { name: string; ok: boolean; detail: string; count: number }[];
};
export function Maintenance({ page }: { page: "updates" | "diagnostics" }) {
  const [build, setBuild] = useState<Build>(),
    [report, setReport] = useState<Report>(),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  useEffect(() => {
    if (page === "updates")
      api<Build>("/api/updates").then(setBuild, (e) => setError(String(e)));
  }, [page]);
  async function run() {
    setBusy(true);
    setError("");
    try {
      if (page === "updates") setBuild(await api("/api/updates/check", {}));
      else setReport(await api("/api/diagnostics", {}));
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <SettingsPage
      title={page === "updates" ? "Updates" : "Diagnostics"}
      hint={
        page === "updates"
          ? "Installed build and published source."
          : "Run the same model-free health checks as jaeger_agent selfcheck."
      }
    >
      <div className="page-actions">
        <button disabled={busy} onClick={() => void run()}>
          {busy
            ? "Checking…"
            : page === "updates"
              ? "Check for updates"
              : "Run selfcheck"}
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {page === "updates" && build && (
        <section className="settings-section">
          <div className="setting-row">
            <b>Jaeger AI</b>
            <span>{build.version}</span>
          </div>
          <div className="setting-row">
            <b>Channel</b>
            <span>{build.branch || "Installed package"}</span>
          </div>
          <div className="setting-row">
            <b>Commit</b>
            <span>{build.commit?.slice(0, 12) || "Not a source checkout"}</span>
          </div>
          {build.latest_release && (
            <div className="setting-row">
              <b>Latest release</b>
              <a href={build.release_url} target="_blank" rel="noreferrer">
                {build.latest_release}
                {build.update_available ? " · Update available" : ""}
              </a>
            </div>
          )}
          {build.release_error && <p role="status">{build.release_error}</p>}
          {build.dirty && <p>This checkout contains local edits.</p>}
          {build.message && <p role="status">{build.message}</p>}
          <div className="settings-buttons">
            <a href={build.releases} target="_blank" rel="noreferrer">
              Releases ↗
            </a>
            {build.compare && (
              <a href={build.compare} target="_blank" rel="noreferrer">
                Compare upstream ↗
              </a>
            )}
          </div>
          <p>
            Source builds are updated through Git on their current branch, then
            the UI is rebuilt and the app restarted. The update check preserves
            local work and does not switch to a release branch.
          </p>
          <p>Jenkins Robotics · One primary robot agent</p>
        </section>
      )}
      {page === "updates" && <LegacyUpgrade />}
      {page === "diagnostics" && (
        <section className="settings-section">
          <p>
            Checks tool schemas, skill references, adapters and installed
            dependencies. This does not load a model or operate hardware.
          </p>
          {report && (
            <>
              <p role="status">
                {report.ok
                  ? "All checks passed."
                  : "Some checks need attention."}
              </p>
              {report.checks.map((c) => (
                <div key={c.name} className="settings-check">
                  <span>{c.ok ? "✓" : "!"}</span>
                  <div>
                    {c.name}
                    <small>{c.detail}</small>
                  </div>
                </div>
              ))}
            </>
          )}
        </section>
      )}
    </SettingsPage>
  );
}
