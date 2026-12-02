import { api } from "../api";
import { ReplyMarkdown } from "../ReplyMarkdown";
import { TaskReceipt } from "./TaskReceipt";
import {
  columns,
  running,
  when,
  type Card,
  type Work,
  type Task,
  type Act,
} from "./types";

/** Source-aware controls and quality review for the selected work item. */
export function BoardDetails({
  card,
  task,
  work,
  reviews,
  busy,
  active,
  act,
  refresh,
  move,
  onClose,
  onEdit,
}: {
  card: Card;
  task?: Task;
  work: Work;
  reviews?: Record<string, boolean>;
  busy: boolean;
  active: boolean;
  act: Act;
  refresh: () => Promise<void>;
  move: (id: string, column: string) => void;
  onClose: () => void;
  onEdit: () => void;
}) {
  return (
    <section className="board-detail" aria-label="Selected card">
      <header className="workspace-actions">
        <h3>{card.title}</h3>
        <button onClick={() => onClose()}>Close details</button>
      </header>
      <p className="work-prompt">
        {card.description || "No instructions added."}
      </p>
      {card.notes && <p className="work-prompt">{card.notes}</p>}
      <small>
        {card.source} · Updated {when(card.updated_at)} · {card.attempts}{" "}
        assigned runs
      </small>
      {card.readonly ? (
        <div className="workspace-actions">
          <a href={"#" + card.target}>
            Open{" "}
            {card.target === "scheduled"
              ? "schedule controls"
              : card.target === "goals"
                ? "goal controls"
                : "task history"}
          </a>
        </div>
      ) : card.source === "deepthink" ? (
        <a href="#proposals">Review in Proposals</a>
      ) : (
        <div className="workspace-actions">
          <label>
            <input
              type="checkbox"
              checked={!!card.auto_run}
              disabled={busy || active}
              onChange={(e) => {
                const auto_run = e.target.checked;
                void act(async () => {
                  await api("/api/work/cards/save", {
                    id: card.id,
                    updated_at: card.updated_at,
                    auto_run,
                  });
                  await refresh();
                });
              }}
            />{" "}
            Allow automatic pickup when Next
          </label>
          <label>
            Column{" "}
            <select
              aria-label="Move card to"
              value={card.column}
              disabled={busy || active}
              onChange={(e) => move(card.id, e.target.value)}
            >
              {columns.map(([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <button disabled={busy || active} onClick={() => onEdit()}>
            Edit card
          </button>
          <button
            disabled={
              busy ||
              active ||
              card.column === "done" ||
              !["ready", "working"].includes(work.state.status)
            }
            onClick={() =>
              void act(async () => {
                await api("/api/work/cards/run", {
                  id: card.id,
                  session: work.state.session,
                });
                await refresh();
              })
            }
          >
            Assign task
          </button>
          <button
            disabled={busy || active}
            onClick={() => {
              if (
                window.confirm(
                  `Delete “${card.title}”? Task receipts will be kept.`,
                )
              )
                void act(async () => {
                  await api("/api/work/cards/delete", { id: card.id });
                  onClose();
                  await refresh();
                });
            }}
          >
            Delete card
          </button>
        </div>
      )}
      {card.review_required && (
        <p className="workspace-feedback">
          The run ended. Review its result, then move the card to Done or Next.
        </p>
      )}
      {task ? (
        <>
          <TaskReceipt {...{ task, work, busy, act, refresh }} />
          {!running(task) && task.status !== "steered" && (
            <div className="workspace-actions">
              <span>
                Quality review:{" "}
                {reviews?.[task.id] === true
                  ? "Accepted"
                  : reviews?.[task.id] === false
                    ? "Needs rework"
                    : "Not reviewed"}
              </span>
              <button
                disabled={busy}
                onClick={() =>
                  void act(async () => {
                    await api("/api/work/review", {
                      request_id: task.id,
                      accepted: true,
                    });
                    await refresh();
                  })
                }
              >
                Accept result
              </button>
              <button
                disabled={busy}
                onClick={() =>
                  void act(async () => {
                    await api("/api/work/review", {
                      request_id: task.id,
                      accepted: false,
                    });
                    await refresh();
                  })
                }
              >
                Needs rework
              </button>
            </div>
          )}
        </>
      ) : card.result ? (
        <ReplyMarkdown text={card.result} streaming={false} />
      ) : (
        <p className="workspace-note">
          {card.request_id
            ? "Task receipt is outside recent history. The saved card result will appear when available."
            : "No agent task has been assigned to this card."}
        </p>
      )}
    </section>
  );
}
