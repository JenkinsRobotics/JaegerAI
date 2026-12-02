import { useState } from "react";
import { api } from "../api";
import { ReplyMarkdown } from "../ReplyMarkdown";
import { CardEditor, ProjectIntake } from "./CardEditor";
import { TaskReceipt } from "./TaskReceipt";
import {
  columns,
  running,
  when,
  type Card,
  type Work,
  type BoardData,
  type Act,
} from "./types";
export function WorkBoard({
  work,
  data,
  busy,
  act,
  refresh,
}: {
  work: Work;
  data: BoardData;
  busy: boolean;
  act: Act;
  refresh: () => Promise<void>;
}) {
  const [view, setView] = useState(
      localStorage.getItem("agent-board-view") || "kanban",
    ),
    [filter, setFilter] = useState("all"),
    [find, setFind] = useState("");
  const [selected, setSelected] = useState(""),
    [editing, setEditing] = useState<Partial<Card> | null>(null),
    [project, setProject] = useState(false);
  const end = new Date();
  end.setHours(23, 59, 59, 999);
  const cards = data.cards.filter(
    (c) =>
      (filter === "all" ||
        (filter === "today"
          ? c.column !== "done" &&
            !!c.due_at &&
            c.due_at <= end.getTime() / 1000
          : c.column === filter)) &&
      `${c.title} ${c.description} ${c.tags.join(" ")}`
        .toLowerCase()
        .includes(find.toLowerCase()),
  );
  const card = data.cards.find((c) => c.id === selected),
    task = card && work.tasks.find((t) => t.id === card.request_id);
  const active = (c: Card) =>
    !!c.request_id &&
    work.tasks.some(
      (t) =>
        (t.id === c.request_id || t.parent_task === c.request_id) && running(t),
    );
  const move = (id: string, column: string) =>
    void act(async () => {
      await api("/api/work/cards/move", { id, column });
      await refresh();
    });
  const saved = async (id: string) => {
    setSelected(id);
    setEditing(null);
    setProject(false);
    await refresh();
  };
  const tile = (c: Card) => (
    <button
      key={c.id}
      className="board-tile"
      aria-pressed={selected === c.id}
      onClick={() => {
        setSelected(c.id);
        setEditing(null);
        setProject(false);
      }}
      draggable={!busy && !active(c) && c.source !== "deepthink"}
      onDragStart={(e) =>
        e.dataTransfer.setData("application/x-jaeger-card", c.id)
      }
    >
      <span className="board-tile-title">{c.title}</span>
      <small>
        {c.priority === "high" ? "High priority · " : ""}
        {c.source === "deepthink"
          ? "Deep Think proposal"
          : c.source === "project"
            ? "Project work"
            : columns.find(([id]) => id === c.column)?.[1]}
      </small>
      {c.due_at && (
        <small>Due {new Date(c.due_at * 1000).toLocaleDateString()}</small>
      )}
      {c.goal_id && (
        <small>
          {work.goals.find((g) => g.id === c.goal_id)?.title || "Linked goal"}
        </small>
      )}
      {c.review_required && <span className="work-status">Review result</span>}
      {active(c) && (
        <span className="work-status" data-status="running">
          Agent working
        </span>
      )}
    </button>
  );
  return (
    <section className="work-section">
      <div className="workspace-actions">
        <input
          type="search"
          aria-label="Search board"
          placeholder="Search work"
          value={find}
          onChange={(e) => setFind(e.target.value)}
        />
        <button
          onClick={() => {
            setEditing({});
            setProject(false);
          }}
        >
          New card
        </button>
        <button
          onClick={() => {
            setProject(true);
            setEditing(null);
          }}
        >
          Project work
        </button>
      </div>
      <div className="work-filters">
        <div role="group" aria-label="Filter board">
          {[
            ["all", "All work"],
            ["today", "Today"],
            ["backlog", "Inbox"],
            ["ready", "Next"],
            ["blocked", "Waiting"],
            ["done", "Done"],
          ].map(([id, label]) => (
            <button
              key={id}
              aria-pressed={filter === id}
              onClick={() => setFilter(id)}
            >
              {label}
            </button>
          ))}
        </div>
        <div role="group" aria-label="Board layout">
          {["kanban", "list"].map((v) => (
            <button
              key={v}
              aria-pressed={view === v}
              onClick={() => {
                setView(v);
                localStorage.setItem("agent-board-view", v);
              }}
            >
              {v === "kanban" ? "Kanban" : "List"}
            </button>
          ))}
        </div>
      </div>
      <p className="workspace-note">
        {data.cards.length} cards ·{" "}
        {data.cards.filter((c) => c.review_required).length} awaiting review.
        Moving a card plans work; Assign task starts the agent.
      </p>
      {editing && (
        <CardEditor
          key={editing.id || "new"}
          card={editing}
          goals={work.goals}
          {...{ busy, act }}
          onSave={saved}
          onCancel={() => setEditing(null)}
        />
      )}
      {project && (
        <ProjectIntake
          {...{ busy, act }}
          onSave={saved}
          onCancel={() => setProject(false)}
        />
      )}
      {view === "kanban" ? (
        <div className="kanban-board" aria-label="Kanban board">
          {columns.map(([id, label]) => (
            <section
              className="kanban-column"
              key={id}
              aria-label={`${label} column`}
              onDragOver={(e) => {
                if (e.dataTransfer.types.includes("application/x-jaeger-card"))
                  e.preventDefault();
              }}
              onDrop={(e) => {
                e.preventDefault();
                const idToMove = e.dataTransfer.getData(
                  "application/x-jaeger-card",
                );
                if (idToMove && !busy) move(idToMove, id);
              }}
            >
              <h3>
                {label}
                <small>{cards.filter((c) => c.column === id).length}</small>
              </h3>
              {cards.filter((c) => c.column === id).map(tile)}
            </section>
          ))}
        </div>
      ) : (
        <div className="board-list">
          {cards.map(tile)}
          {!cards.length && (
            <p className="workspace-note">No matching cards.</p>
          )}
        </div>
      )}
      {!data.cards.length && (
        <p className="workspace-note">
          Capture an idea in Inbox, move planned work to Next, then assign it to
          the primary agent.
        </p>
      )}
      {card && !editing && !project && (
        <section className="board-detail" aria-label="Selected card">
          <header className="workspace-actions">
            <h3>{card.title}</h3>
            <button onClick={() => setSelected("")}>Close details</button>
          </header>
          <p className="work-prompt">
            {card.description || "No instructions added."}
          </p>
          {card.notes && <p className="work-prompt">{card.notes}</p>}
          <small>
            {card.source} · Updated {when(card.updated_at)} · {card.attempts}{" "}
            assigned runs
          </small>
          {card.source === "deepthink" ? (
            <a href="#proposals">Review in Proposals</a>
          ) : (
            <div className="workspace-actions">
              <label>
                Column{" "}
                <select
                  aria-label="Move card to"
                  value={card.column}
                  disabled={busy || active(card)}
                  onChange={(e) => move(card.id, e.target.value)}
                >
                  {columns.map(([id, label]) => (
                    <option key={id} value={id}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <button
                disabled={busy || active(card)}
                onClick={() => setEditing(card)}
              >
                Edit card
              </button>
              <button
                disabled={
                  busy ||
                  active(card) ||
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
                disabled={busy || active(card)}
                onClick={() => {
                  if (
                    window.confirm(
                      `Delete “${card.title}”? Task receipts will be kept.`,
                    )
                  )
                    void act(async () => {
                      await api("/api/work/cards/delete", { id: card.id });
                      setSelected("");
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
              The run ended. Review its result, then move the card to Done or
              Next.
            </p>
          )}
          {task ? (
            <TaskReceipt {...{ task, work, busy, act, refresh }} />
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
      )}
    </section>
  );
}
