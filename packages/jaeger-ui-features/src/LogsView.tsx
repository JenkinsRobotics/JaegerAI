import { useEffect, useState } from "react";
import { Bot, Clock, RefreshCw, ScrollText, Terminal } from "lucide-react";
import "./work/work.css";

type AgentSessionMsg = {
  id?: number;
  content: string;
  metadata?: { sender?: string; kind?: string; headline?: string };
  created_at?: number;
};

type SubagentRun = {
  agent_id: string;
  role: string;
  title?: string;
  task: string;
  goal_id?: string;
  status: string;
  started_at?: number;
  finished_at?: number | null;
  steps?: number;
  summary?: string;
  error?: string;
};

type JournalAction = {
  action_id?: string;
  kind: string;
  status: string;
  reason?: string;
  summary: string;
  created_at?: number;
};

type CheckBackRow = {
  check_id: string;
  when_text: string;
  due_at: number;
  note: string;
  status: string;
};

type LogFilter = "all" | "agent_bus" | "workers" | "journal" | "check_backs";

function relTime(ts?: number | null): string {
  if (!ts) return "—";
  const diff = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  return `${Math.floor(diff / 86400)}d ago`;
}

function cleanTitle(a: SubagentRun): string {
  if (a.title && a.title.trim()) return a.title.trim();
  const line = (a.task || "").split("\n")[0] || a.role;
  return (
    line
      .replace(/^(?:Autonomous execution burst on [^:]+:\s*|BOARD TASK \[[^\]]+\]:\s*|TASK \[[^\]]+\]:\s*)/i, "")
      .trim()
      .slice(0, 120) || a.role
  );
}

export interface LogsViewProps {
  baseUrl?: string;
  onOpenOfficeWork?: () => void;
}

export function LogsView({ baseUrl = "", onOpenOfficeWork = () => {} }: LogsViewProps) {
  const [filter, setFilter] = useState<LogFilter>("all");
  const [agentMsgs, setAgentMsgs] = useState<AgentSessionMsg[]>([]);
  const [workers, setWorkers] = useState<SubagentRun[]>([]);
  const [journal, setJournal] = useState<JournalAction[]>([]);
  const [checkBacks, setCheckBacks] = useState<CheckBackRow[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [cancelling, setCancelling] = useState<string | null>(null);
  const [cancelError, setCancelError] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const init = { signal: controller.signal, cache: "no-store" as RequestCache };

    const poll = async () => {
      if (typeof document !== "undefined" && document.hidden) {
        timer = setTimeout(poll, 4000);
        return;
      }
      const [boardRes, subsRes, actRes] = await Promise.allSettled([
        fetch(`${baseUrl}/v1/autonomy/board`, init).then((r) => r.json()),
        fetch(`${baseUrl}/v1/autonomy/subagents`, init).then((r) => r.json()),
        fetch(`${baseUrl}/v1/cognition/actions?limit=40`, init).then((r) => r.json()),
      ]);
      if (controller.signal.aborted) return;
      if (boardRes.status === "fulfilled" && boardRes.value?.ok) {
        setAgentMsgs(Array.isArray(boardRes.value.agent_messages) ? boardRes.value.agent_messages : []);
        setCheckBacks(Array.isArray(boardRes.value.check_backs) ? boardRes.value.check_backs : []);
      }
      if (subsRes.status === "fulfilled" && subsRes.value?.ok) {
        setWorkers(Array.isArray(subsRes.value.subagents) ? subsRes.value.subagents : []);
      }
      if (actRes.status === "fulfilled" && actRes.value?.ok) {
        setJournal(Array.isArray(actRes.value.actions) ? actRes.value.actions : []);
      }
      setLoaded(true);
      timer = setTimeout(poll, 4000);
    };

    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [baseUrl, refresh]);

  async function cancelCheckBack(id: string) {
    setCancelling(id);
    setCancelError("");
    try {
      const response = await fetch(`${baseUrl}/v1/autonomy/check-backs/${encodeURIComponent(id)}/cancel`, {
        method: "POST",
      });
      const receipt = await response.json().catch(() => null);
      if (!response.ok || receipt?.ok !== true || receipt.check_id !== id) {
        throw new Error(receipt?.error || "Gateway did not confirm this check-back cancellation.");
      }
      setRefresh((n) => n + 1);
    } catch (error) {
      setCancelError(error instanceof Error ? error.message : "Could not cancel this check-back.");
    } finally {
      setCancelling(null);
    }
  }

  const runningCount = workers.filter((w) => w.status === "running").length;

  return (
    <div className="work-view">
      <div className="work-hero">
        <div>
          <h1>Agent Logs &amp; Feeds</h1>
          <p>
            Independent internal Agent-to-Agent session (<code>sess_jaeger_agents</code>), worker transcripts, and
            autonomy journal — kept completely out of Main Chat.
          </p>
        </div>
        <div className="work-actions">
          <button type="button" className="ghost" onClick={onOpenOfficeWork}>
            <Bot size={14} aria-hidden="true" /> Open Office &amp; Queue
          </button>
          <button type="button" className="ghost" onClick={() => setRefresh((n) => n + 1)}>
            <RefreshCw size={14} aria-hidden="true" /> Refresh
          </button>
        </div>
      </div>

      <nav className="work-nav" role="tablist" aria-label="Log feeds">
        {(
          [
            ["all", "All Feeds"],
            ["agent_bus", `Agent-to-Agent (${agentMsgs.length})`],
            ["workers", `Worker Runs (${runningCount} live · ${workers.length})`],
            ["journal", `Autonomy Journal (${journal.length})`],
            ["check_backs", `Check-Backs (${checkBacks.length})`],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={filter === key}
            className={`work-nav-tab${filter === key ? " on" : ""}`}
            onClick={() => setFilter(key)}
          >
            {label}
          </button>
        ))}
      </nav>

      {!loaded && <p role="status" className="work-empty">Loading live agent feeds…</p>}

      {(filter === "all" || filter === "agent_bus") && (
        <section className="work-card work-fleet" aria-labelledby="logs-bus-title">
          <div className="work-section-head">
            <h2 id="logs-bus-title"><ScrollText size={17} aria-hidden="true" /> Internal Agent-to-Agent Session</h2>
            <span className="work-pill">sess_jaeger_agents</span>
          </div>
          {agentMsgs.length === 0 ? (
            <p className="work-empty">
              No internal agent-to-agent messages yet since this session started. Dispatches, steers, and specialist
              updates will stream here.
            </p>
          ) : (
            <div className="work-queue-list">
              {agentMsgs.slice().reverse().map((m, i) => (
                <div key={m.id ?? i} className="work-queue-row">
                  <div className="work-queue-top">
                    <span className="work-pill">{m.metadata?.sender || "agent"}</span>
                    {m.metadata?.kind ? (
                      <span className="work-status" data-status={m.metadata.kind}>
                        {m.metadata.kind.replaceAll("_", " ")}
                      </span>
                    ) : null}
                    <span className="work-act-time" style={{ marginInlineStart: "auto" }}>{relTime(m.created_at)}</span>
                  </div>
                  <p className="work-queue-note">{m.content}</p>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {(filter === "all" || filter === "workers") && (
        <section className="work-card work-fleet" aria-labelledby="logs-workers-title">
          <div className="work-section-head">
            <h2 id="logs-workers-title">
              <Terminal size={17} aria-hidden="true" /> Specialist Worker Runs ({runningCount} running · {workers.length} total)
            </h2>
          </div>
          {workers.length === 0 ? (
            <p className="work-empty">No specialist runs recorded since Gateway boot.</p>
          ) : (
            <div className="work-recent-runs">
              {workers.slice(0, 20).map((w) => (
                <details key={w.agent_id} className="work-run-row" open={w.status === "running"}>
                  <summary>
                    <span className={`work-dot${w.status === "running" || w.status === "completed" ? " live" : ""}`} aria-hidden="true" />
                    <span className="work-run-title">{cleanTitle(w)}</span>
                    <span className="work-pill">{w.role.replaceAll("_", " ")}</span>
                    {w.steps ? <span className="work-act-time">{w.steps} steps</span> : null}
                    <span className="work-act-time">{relTime(w.finished_at || w.started_at)}</span>
                    <span className="work-status" data-status={w.status}>{w.status}</span>
                  </summary>
                  <div className="work-run-detail">
                    {w.summary && <p style={{ whiteSpace: "pre-wrap" }}>{w.summary}</p>}
                    {w.error && <p className="work-flag">{w.error}</p>}
                    {!w.summary && !w.error && (
                      <p className="work-empty">{w.status === "running" ? "Working in background…" : "No output text recorded."}</p>
                    )}
                  </div>
                </details>
              ))}
            </div>
          )}
        </section>
      )}

      {(filter === "all" || filter === "check_backs") && (
        <section className="work-card work-fleet" aria-labelledby="logs-cb-title">
          <div className="work-section-head">
            <h2 id="logs-cb-title"><Clock size={17} aria-hidden="true" /> Scheduled Check-Backs ({checkBacks.length})</h2>
          </div>
          {cancelError && <p className="work-flag" role="alert">{cancelError}</p>}
          {checkBacks.length === 0 ? (
            <p className="work-empty">No pending check-backs.</p>
          ) : (
            <div className="work-queue-list">
              {checkBacks.map((cb) => (
                <div key={cb.check_id} className="work-queue-row">
                  <div className="work-queue-top">
                    <span className="work-pill">{cb.when_text}</span>
                    <strong>{cb.note}</strong>
                    <button
                      type="button"
                      className="work-mini-btn"
                      style={{ marginInlineStart: "auto" }}
                      aria-label={`Cancel check-back: ${cb.note}`}
                      disabled={cancelling !== null}
                      onClick={() => void cancelCheckBack(cb.check_id)}
                    >
                      {cancelling === cb.check_id ? "Cancelling…" : "Cancel"}
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {(filter === "all" || filter === "journal") && (
        <section className="work-card work-fleet" aria-labelledby="logs-journal-title">
          <div className="work-section-head">
            <h2 id="logs-journal-title"><ScrollText size={17} aria-hidden="true" /> Autonomy Journal ({journal.length})</h2>
          </div>
          {journal.length === 0 ? (
            <p className="work-empty">No journal entries yet.</p>
          ) : (
            <div className="work-recent-runs">
              {journal.slice(0, 25).map((act, i) => (
                <details key={act.action_id || i} className="work-run-row">
                  <summary>
                    <span className="work-pill">{act.kind.replaceAll("_", " ")}</span>
                    <span className="work-run-title">{(act.reason || act.summary).slice(0, 110)}</span>
                    <span className="work-act-time">{relTime(act.created_at)}</span>
                    <span className="work-status" data-status={act.status}>{act.status}</span>
                  </summary>
                  <div className="work-run-detail">
                    <p style={{ whiteSpace: "pre-wrap" }}>{act.summary}</p>
                  </div>
                </details>
              ))}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
