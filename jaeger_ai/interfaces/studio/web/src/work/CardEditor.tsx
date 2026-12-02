import { useState } from "react";
import { api } from "../api";
import type { Card, Goal, Act } from "./types";
const dateInput = (epoch: number | null) => {
  if (!epoch) return "";
  const d = new Date(epoch * 1000);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};
export function CardEditor({
  card,
  goals,
  busy,
  act,
  onSave,
  onCancel,
}: {
  card: Partial<Card>;
  goals: Goal[];
  busy: boolean;
  act: Act;
  onSave: (id: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [title, setTitle] = useState(card.title || ""),
    [description, setDescription] = useState(card.description || ""),
    [priority, setPriority] = useState(card.priority || "med");
  const [goal, setGoal] = useState(card.goal_id || ""),
    [due, setDue] = useState(dateInput(card.due_at ?? null)),
    [notes, setNotes] = useState(card.notes || "");
  const [tags, setTags] = useState((card.tags || []).join(", "));
  return (
    <form
      className="space-goal-form"
      onSubmit={(e) => {
        e.preventDefault();
        void act(async () => {
          const saved = await api<Card>("/api/work/cards/save", {
            id: card.id,
            updated_at: card.updated_at,
            title,
            description,
            priority,
            goal_id: goal,
            notes,
            tags: tags
              .split(",")
              .map((s) => s.trim())
              .filter(Boolean),
            due_at: due ? new Date(`${due}T12:00:00`).getTime() / 1000 : null,
          });
          await onSave(saved.id);
        });
      }}
    >
      <label>
        Card title
        <input
          autoFocus
          required
          maxLength={200}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
      </label>
      <label>
        Instructions
        <textarea
          maxLength={8000}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
      </label>
      <div className="work-form-row">
        <label>
          Priority
          <select
            value={priority}
            onChange={(e) => setPriority(e.target.value)}
          >
            <option value="low">Low</option>
            <option value="med">Normal</option>
            <option value="high">High</option>
          </select>
        </label>
        <label>
          Due date
          <input
            type="date"
            value={due}
            onChange={(e) => setDue(e.target.value)}
          />
        </label>
        <label>
          Linked goal
          <select value={goal} onChange={(e) => setGoal(e.target.value)}>
            <option value="">No goal</option>
            {goals.map((g) => (
              <option key={g.id} value={g.id}>
                {g.title}
              </option>
            ))}
          </select>
        </label>
      </div>
      <label>
        Progress notes
        <textarea
          maxLength={8000}
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
        />
      </label>
      <label>
        Tags
        <input
          maxLength={820}
          placeholder="research, episode, planning"
          value={tags}
          onChange={(e) => setTags(e.target.value)}
        />
      </label>
      <div className="workspace-actions">
        <button type="button" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
        <button disabled={busy || !title.trim()}>Save card</button>
      </div>
    </form>
  );
}
export function ProjectIntake({
  busy,
  act,
  onSave,
  onCancel,
}: {
  busy: boolean;
  act: Act;
  onSave: (id: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [title, setTitle] = useState(""),
    [sources, setSources] = useState(""),
    [objective, setObjective] = useState("");
  return (
    <form
      className="space-goal-form"
      onSubmit={(e) => {
        e.preventDefault();
        void act(async () => {
          const card = await api<Card>("/api/work/project", {
            title,
            sources,
            objective,
          });
          await onSave(card.id);
        });
      }}
    >
      <h3>Project work</h3>
      <label>
        Project name
        <input
          required
          maxLength={200}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
      </label>
      <label>
        Sources
        <textarea
          maxLength={4000}
          placeholder="Workspace file paths or public URLs, one per line"
          value={sources}
          onChange={(e) => setSources(e.target.value)}
        />
      </label>
      <label>
        Desired outcome
        <textarea
          required
          maxLength={3000}
          placeholder="Research, summarize, plan, or create a deliverable…"
          value={objective}
          onChange={(e) => setObjective(e.target.value)}
        />
      </label>
      <small>
        This saves a card in Next. Assign it when ready; source access uses the
        agent’s enabled tools.
      </small>
      <div className="workspace-actions">
        <button type="button" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
        <button disabled={busy || !title.trim() || !objective.trim()}>
          Save project work
        </button>
      </div>
    </form>
  );
}
