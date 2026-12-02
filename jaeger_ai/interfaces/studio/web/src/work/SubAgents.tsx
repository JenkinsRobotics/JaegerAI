import { useState } from "react";
import { TaskReceipt } from "./TaskReceipt";
import { type Work, type Act, running } from "./types";
export function SubAgents({
  work,
  busy,
  act,
  refresh,
}: {
  work: Work;
  busy: boolean;
  act: Act;
  refresh: () => Promise<void>;
}) {
  const [filter, setFilter] = useState("active");
  const helpers = work.tasks.filter((t) => t.kind === "helper");
  const active = helpers.filter(running),
    queued = active.filter((t) => t.status === "queued").length;
  const shown = helpers.filter(
    (t) =>
      filter === "all" ||
      (filter === "active"
        ? running(t)
        : filter === "completed"
          ? t.status === "completed"
          : !running(t) && t.status !== "completed"),
  );
  return (
    <section className="work-section">
      <div className="work-metrics" aria-label="Sub-agent counts">
        <div>
          <b>{active.length}</b>
          <span>Active sub-agents</span>
        </div>
        <div>
          <b>{active.length - queued}</b>
          <span>Running</span>
        </div>
        <div>
          <b>{queued}</b>
          <span>Queued</span>
        </div>
        <div>
          <b>{work.helper_limit}</b>
          <span>Concurrent limit</span>
        </div>
      </div>
      <div className="workspace-actions">
        <p className="workspace-note">
          {work.helpers_enabled
            ? "The primary agent creates bounded helpers for research and isolated file work."
            : "Sub-agents are disabled in this runtime."}
        </p>
        <a href="#helpers">Sub-agent settings</a>
      </div>
      <p className="workspace-note">
        Assignments and results are real runtime records. Helpers share the
        selected model; their inference calls may wait their turn.
      </p>
      <div className="workspace-actions">
        <h3>Assignments</h3>
        <select
          aria-label="Filter sub-agents"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        >
          <option value="active">Active</option>
          <option value="all">Recent history</option>
          <option value="completed">Completed</option>
          <option value="attention">Needs attention</option>
        </select>
      </div>
      {shown.map((task) => (
        <TaskReceipt key={task.id} {...{ task, work, busy, act, refresh }} />
      ))}
      {!shown.length && (
        <div className="space-empty">
          <h3>
            {filter === "active"
              ? "No sub-agents are working"
              : "No matching sub-agent assignments"}
          </h3>
          <p>
            Ask the primary agent to delegate a research or build task. Enable
            isolated worker files in Sub-agent settings for build tasks. Its
            helpers appear here as they are created.
          </p>
          <a href="#tasks">Assign work to the primary agent</a>
        </div>
      )}
      <p className="workspace-note">
        History shows helpers among the latest 100 task records, plus all active
        tasks.
      </p>
    </section>
  );
}
