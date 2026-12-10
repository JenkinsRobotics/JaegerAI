import { useCallback, useEffect, useState } from "react";
import { BotCustomizeCard } from "./BotCustomizeCard";
import {
  teamApi,
  type AcpAgentInfo,
  type BotProfile,
  type BotRoutine,
  type FollowUpItem,
  type ModelOption,
  type ProviderRestEntry,
} from "./teamApi";
import "./teamViews.css";

export function RoutinesAcpView({ onOpenBot }: { onOpenBot?: (botId: string) => void } = {}) {
  const [bots, setBots] = useState<BotProfile[]>([]);
  const [models, setModels] = useState<ModelOption[]>([]);
  const [routines, setRoutines] = useState<BotRoutine[]>([]);
  const [followUps, setFollowUps] = useState<FollowUpItem[]>([]);
  const [acpAgents, setAcpAgents] = useState<AcpAgentInfo[]>([]);
  const [rests, setRests] = useState<ProviderRestEntry[]>([]);
  const [showNew, setShowNew] = useState(false);
  const [botId, setBotId] = useState("coder");
  const [name, setName] = useState("");
  const [cronExpr, setCronExpr] = useState("0 9 * * *");
  const [instruction, setInstruction] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const loadAll = useCallback(async (signal?: AbortSignal) => {
    setError("");
    const [r, f, a, pr, b, m] = await Promise.allSettled([
      teamApi.listRoutines(signal),
      teamApi.listFollowUps(signal),
      teamApi.listAcpAgents(signal),
      teamApi.listProviderRests(signal),
      teamApi.listBots(true, signal),
      teamApi.listModels(signal),
    ]);
    if (r.status === "fulfilled") setRoutines(r.value.routines || []);
    if (f.status === "fulfilled") setFollowUps(f.value.follow_ups || []);
    if (a.status === "fulfilled") setAcpAgents(a.value.agents || []);
    if (pr.status === "fulfilled") setRests(pr.value.rests || []);
    if (b.status === "fulfilled") setBots(b.value.bots || []);
    if (m.status === "fulfilled") {
      const seen = new Set<string>();
      const opts: ModelOption[] = [];
      for (const row of [...(m.value.omlx_models || []), ...(m.value.models || [])]) {
        const id = String(row.id || row.name || "").trim();
        if (!id || seen.has(id)) continue;
        seen.add(id);
        opts.push({ id, label: String(row.label || id), provider: row.provider });
      }
      setModels(opts);
    }
  }, []);

  useEffect(() => {
    const ac = new AbortController();
    void loadAll(ac.signal);
    return () => ac.abort();
  }, [loadAll]);

  const handleCreateRoutine = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !instruction.trim()) return;
    setBusy(true);
    setError("");
    try {
      await teamApi.saveRoutine({
        bot_id: botId,
        name: name.trim(),
        instruction: instruction.trim(),
        trigger_type: "cron",
        cron_expr: cronExpr.trim(),
        deliver_to: "main_chat",
      });
      setName("");
      setInstruction("");
      setShowNew(false);
      await loadAll();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleToggle = async (rt: BotRoutine) => {
    setBusy(true);
    try {
      await teamApi.toggleRoutine(rt.routine_id, !rt.enabled);
      await loadAll();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleRunNow = async (rt: BotRoutine) => {
    setBusy(true);
    setError("");
    try {
      await teamApi.runRoutineNow(rt.routine_id);
      await loadAll();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleCancelFollowUp = async (id: string) => {
    setBusy(true);
    try {
      await teamApi.cancelFollowUp(id);
      await loadAll();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleScanAcp = async () => {
    setBusy(true);
    try {
      const res = await teamApi.discoverAcpAgents();
      setAcpAgents(res.agents || []);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="jg-team-page" aria-label="Bot routines and ACP agents">
      <header className="jg-team-head">
        <div>
          <h2>Bot Routines, Silent Follow-Ups &amp; ACP Agents</h2>
          <p>Stateful per-bot schedules with durable Progress Notes, shared provider rests, and external CLI coding agents.</p>
        </div>
        <div className="jg-team-actions">
          <button type="button" className="jg-team-btn primary" onClick={() => setShowNew((v) => !v)}>
            {showNew ? "Close" : "+ New Routine"}
          </button>
          <button type="button" className="jg-team-btn" disabled={busy} onClick={() => void handleScanAcp()}>
            Scan Local ACP CLIs
          </button>
          <button type="button" className="jg-team-btn" onClick={() => void loadAll()}>
            Refresh
          </button>
        </div>
      </header>

      {error ? <div className="banner error" role="alert">{error}</div> : null}

      <BotCustomizeCard
        bots={bots}
        acpAgents={acpAgents}
        models={models}
        busy={busy}
        onBusy={setBusy}
        onReload={() => loadAll()}
        onError={setError}
        onOpenBot={onOpenBot}
      />

      {showNew && (
        <form className="jg-team-form" onSubmit={(e) => void handleCreateRoutine(e)}>
          <select aria-label="Owning bot" value={botId} onChange={(e) => setBotId(e.target.value)}>
            {Array.from(new Set(["coder", "ops", "researcher", "creator", "chief", ...bots.map((b) => b.bot_id)])).map((id) => (
              <option key={id} value={id}>@{id}</option>
            ))}
          </select>
          <input aria-label="Routine name" placeholder="Routine name (e.g. Morning PR Sweep)" value={name} onChange={(e) => setName(e.target.value)} required />
          <input aria-label="Cron expression" placeholder="Cron (e.g. 0 9 * * *)" value={cronExpr} onChange={(e) => setCronExpr(e.target.value)} required />
          <textarea aria-label="Routine instruction" rows={3} placeholder="What should this bot check and record in save_progress?" value={instruction} onChange={(e) => setInstruction(e.target.value)} required />
          <button type="submit" className="jg-team-btn primary" disabled={busy}>
            Save Routine
          </button>
        </form>
      )}

      <div className="jg-team-grid">
        <div className="jg-team-card">
          <h3>Per-Bot Routines ({routines.length})</h3>
          {routines.length === 0 ? (
            <p className="dim">No stateful bot routines configured yet.</p>
          ) : (
            routines.map((rt) => (
              <div key={rt.routine_id} className="jg-room-msg">
                <div className="jg-room-msg-head">
                  <strong>{rt.name} · @{rt.bot_id}</strong>
                  <div className="jg-team-actions">
                    <button type="button" className="jg-rx-chip" disabled={busy} onClick={() => void handleRunNow(rt)}>
                      Run Now
                    </button>
                    <button type="button" className="jg-rx-chip" disabled={busy} onClick={() => void handleToggle(rt)}>
                      {rt.enabled ? "Pause" : "Resume"}
                    </button>
                  </div>
                </div>
                <small>
                  {rt.trigger_type} {rt.cron_expr || (rt.interval_s ? `every ${rt.interval_s}s` : "")}
                  {rt.next_run_at ? ` · next ${new Date(rt.next_run_at * 1000).toLocaleString()}` : ""}
                  {` · ${rt.deliver_to || "bot_dm"} · ${rt.last_status || "idle"}`}
                </small>
                {rt.progress_note ? <div className="jg-room-quote">Progress: {rt.progress_note.slice(0, 180)}</div> : null}
              </div>
            ))
          )}
        </div>

        <div className="jg-team-card">
          <h3>Pending Follow-Ups ({followUps.length})</h3>
          {followUps.length === 0 ? (
            <p className="dim">No pending silent follow-up timers.</p>
          ) : (
            followUps.map((fu) => (
              <div key={fu.follow_up_id} className="jg-room-msg">
                <div className="jg-room-msg-head">
                  <strong>@{fu.bot_id}</strong>
                  <button type="button" className="jg-rx-chip" disabled={busy} onClick={() => void handleCancelFollowUp(fu.follow_up_id)}>
                    Cancel
                  </button>
                </div>
                <div>{fu.note}</div>
                <small>Due {new Date(fu.due_at * 1000).toLocaleTimeString()} · chain {fu.chain}</small>
              </div>
            ))
          )}
        </div>

        <div className="jg-team-card">
          <h3>ACP Coding Agents ({acpAgents.filter((a) => a.available).length}/{acpAgents.length} ready)</h3>
          {acpAgents.map((ag) => (
            <div key={ag.agent_id} className="jg-room-msg">
              <div className="jg-room-msg-head">
                <strong>{ag.display_name}</strong>
                <span className={`jg-team-pill ${ag.available ? "ok" : ""}`}>
                  {ag.available ? "Installed" : "Not found"}
                </span>
              </div>
              <small>{ag.available ? ag.executable : ag.install_hint}</small>
            </div>
          ))}
        </div>

        <div className="jg-team-card">
          <h3>Shared Provider Rests ({rests.length})</h3>
          {rests.length === 0 ? (
            <p className="dim">All model providers healthy — zero active cooldown rests.</p>
          ) : (
            rests.map((rs) => (
              <div key={rs.provider_key} className="jg-room-msg">
                <div className="jg-room-msg-head">
                  <strong>{rs.provider_key}</strong>
                  <span className="jg-team-pill warn">{rs.reason}</span>
                </div>
                <small>Resting until {new Date(rs.until * 1000).toLocaleTimeString()} (streak {rs.streak})</small>
              </div>
            ))
          )}
        </div>
      </div>
    </section>
  );
}
