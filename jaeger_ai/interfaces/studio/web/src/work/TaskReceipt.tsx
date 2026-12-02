import { TaskRecovery } from "./TaskRecovery";
import { HelperArtifacts } from "./HelperArtifacts";
import { api } from "../api";
import { ReplyMarkdown } from "../ReplyMarkdown";
import { type Task, type Work, type Act, running, when } from "./types";
export function TaskReceipt({
  task,
  work,
  busy,
  act,
  refresh,
}: {
  task: Task;
  work: Work;
  busy: boolean;
  act: Act;
  refresh: () => Promise<void>;
}) {
  return (
    <details className="work-task" id={`work-${task.id}`}>
      <summary>
        <span className="work-task-text">
          <b>{task.task.split("\n")[0]}</b>
          <small>
            {task.kind === "helper"
              ? "Sub-agent"
              : task.kind === "read"
                ? "Speech playback"
                : "Primary agent"}{" "}
            · {when(task.created)}
            {task.goal_id
              ? ` · ${work.goals.find((g) => g.id === task.goal_id)?.title || "Goal"}`
              : ""}
          </small>
        </span>
        <span className="work-status" data-status={task.status}>
          {task.status}
        </span>
      </summary>
      <div className="work-task-detail">
        <p className="work-prompt">{task.task}</p>
        {task.parent_task && (
          <p className="workspace-note">
            Assigned by:{" "}
            {work.tasks
              .find((t) => t.id === task.parent_task)
              ?.task.split("\n")[0] ||
              `Primary task ${task.parent_task.slice(0, 8)}`}
          </p>
        )}
        {task.result ? (
          <ReplyMarkdown text={task.result} streaming={false} />
        ) : (
          <p className="workspace-note">
            {running(task)
              ? "Waiting for a result…"
              : "No result was recorded."}
          </p>
        )}
        {!running(task) && task.kind === "helper" && (
          <HelperArtifacts id={task.id} {...{ busy, act }} />
        )}
        {["failed", "interrupted", "incomplete"].includes(task.status) &&
          ["primary", "scheduled", "helper_followup"].includes(task.kind) && (
            <TaskRecovery id={task.id} {...{ busy, act, refresh }} />
          )}
        <small>
          Task {task.id.slice(0, 8)} · Updated{" "}
          {when(task.updated || task.created)}
        </small>
        <div className="workspace-actions">
          {running(task) && (
            <button
              disabled={busy}
              onClick={() =>
                void act(async () => {
                  await api("/api/tasks/cancel", { id: task.id });
                  await refresh();
                })
              }
            >
              Stop task
            </button>
          )}
          {task.session && !/^(telegram|discord):/.test(task.session) && (
            <button
              disabled={busy || work.tasks.some(running)}
              onClick={() =>
                void act(async () => {
                  await api("/api/conversation/select", {
                    session: task.session,
                  });
                  location.hash = "chat";
                })
              }
            >
              Open conversation
            </button>
          )}
        </div>
      </div>
    </details>
  );
}
