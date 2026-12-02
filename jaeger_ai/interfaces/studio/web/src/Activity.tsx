import { useMemo, useState } from "react";
import { ToolRow } from "./activity/ToolRow";
import { Code } from "./activity/Details";
import {
  matches,
  turns,
  type ActivityEvent,
  type Filter,
  type ToolStep,
} from "./activity/model";
export type { ActivityEvent } from "./activity/model";

export function Activity({ events }: { events: ActivityEvent[] }) {
  const [filter, setFilter] = useState<Filter>("All"),
    [query, setQuery] = useState("");
  const groups = useMemo(() => turns(events), [events]);
  const filtered = filter !== "All" || Boolean(query.trim());
  const visible = groups
    .map((turn) => ({
      ...turn,
      visible: turn.steps.filter((step) => matches(step, filter, query.trim())),
    }))
    .filter((turn) => !filtered || turn.visible.length > 0);
  return (
    <section className="card activity">
      <h2>Activity</h2>
      <p className="dim">Tools, commands, file changes and helper work</p>
      <div className="activity-filters">
        <input
          type="search"
          aria-label="Search activity"
          placeholder="Search activity…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <select
          aria-label="Activity filter"
          value={filter}
          onChange={(e) => setFilter(e.target.value as Filter)}
        >
          {["All", "Tools", "Files", "Commands", "Errors"].map((value) => (
            <option key={value}>{value}</option>
          ))}
        </select>
      </div>
      <div className="activity-tree" aria-label="Agent activity">
        {!visible.length && (
          <p className="dim">
            {groups.length
              ? "No activity matches these filters."
              : "Activity appears when the agent starts a task."}
          </p>
        )}
        {visible.map((turn, index) => {
          const tools = turn.steps.filter(
            (step): step is ToolStep => step.kind === "tool",
          );
          const files = new Set(
            tools.flatMap((step) => step.files.map((file) => file.path)),
          ).size;
          return (
            <details
              className="activity-turn"
              key={turn.id}
              open={index === 0 || filtered}
            >
              <summary>
                <span>{turn.title}</span>
                <small>
                  {turn.status}
                  {tools.length
                    ? ` · ${tools.length} tool ${tools.length === 1 ? "call" : "calls"}`
                    : ""}
                  {files ? ` · ${files} ${files === 1 ? "file" : "files"}` : ""}
                </small>
              </summary>
              <div className="activity-steps">
                {turn.visible.map((step) =>
                  step.kind === "tool" ? (
                    <ToolRow key={step.id} step={step} />
                  ) : (
                    <details
                      className="activity-step activity-note"
                      key={step.id}
                    >
                      <summary>{step.label}</summary>
                      <Code label={step.label} value={step.text} />
                    </details>
                  ),
                )}
                {!turn.steps.length && (
                  <p className="dim">
                    {turn.status === "In progress"
                      ? "Waiting for the first recorded step…"
                      : "No detailed steps were recorded for this turn."}
                  </p>
                )}
              </div>
            </details>
          );
        })}
      </div>
    </section>
  );
}
