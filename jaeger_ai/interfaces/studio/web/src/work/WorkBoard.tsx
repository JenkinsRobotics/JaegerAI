import { useState } from "react";
import { api } from "../api";
import { CardEditor, ProjectIntake } from "./CardEditor";
import { BoardDetails } from "./BoardDetails";
import { categoryNames } from "./categories";
import {
  columns,
  running,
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
    [category, setCategory] = useState("all"),
    [editing, setEditing] = useState<Partial<Card> | null>(null),
    [project, setProject] = useState(false);
  const end = new Date();
  end.setHours(23, 59, 59, 999);
  const allItems = data.items || data.cards;
  const cards = allItems.filter(
    (c) =>
      (category === "all" ||
        (c.category || (c.source === "deepthink" ? "deepthink" : "board")) ===
          category) &&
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
  const card = allItems.find((c) => c.id === selected),
    task =
      card &&
      (card.receipt || work.tasks.find((t) => t.id === card.request_id));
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
      draggable={!busy && !c.readonly && !active(c) && c.source !== "deepthink"}
      onDragStart={(e) =>
        e.dataTransfer.setData("application/x-jaeger-card", c.id)
      }
    >
      <span className="board-tile-title">{c.title}</span>
      <small>
        {c.category ? `${categoryNames[c.category] || c.category} · ` : ""}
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
        <label>
          Work type{" "}
          <select
            aria-label="Work type"
            value={category}
            onChange={(e) => setCategory(e.target.value)}
          >
            <option value="all">All work</option>
            {Object.entries(categoryNames).map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </label>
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
        Assign task starts work now. Automatic pickup only runs enabled cards in
        Next.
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
        <div className="kanban-board" aria-label="Kanban board" role="region" tabIndex={0}>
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
      <p className="workspace-note">
        Goals, board cards, Deep Think, schedules and active work share this
        view. Run history includes the latest 500 receipts. Each item keeps its
        original controls and source.
      </p>
      {!allItems.length && (
        <p className="workspace-note">
          Capture an idea in Inbox, move planned work to Next, then assign it to
          the primary agent.
        </p>
      )}
      {card && !editing && !project && (
        <BoardDetails
          {...{ card, task, work, busy, act, refresh, move }}
          reviews={data.reviews}
          active={active(card)}
          onClose={() => setSelected("")}
          onEdit={() => setEditing(card)}
        />
      )}
    </section>
  );
}
