import { useState, type Dispatch, type SetStateAction } from "react";
import { Plus, Target } from "lucide-react";
import { EmptyState, PageHeader, SectionCard, StatGrid, StatusBadge } from "./WorkspaceChrome";

export interface GoalItem {
  goal_id: string;
  domain: string;
  title: string;
  status: string;
  priority: number;
  checkpoint?: Record<string, unknown>;
}

export function GoalsPage({
  baseUrl,
  goals,
  onGoalsChange,
}: {
  baseUrl: string;
  goals: GoalItem[];
  onGoalsChange: Dispatch<SetStateAction<GoalItem[]>>;
}) {
  const [newGoalDomain, setNewGoalDomain] = useState<"youtube" | "business" | "minecraft">("youtube");
  const [newGoalTitle, setNewGoalTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const highPriorityCount = goals.filter((g) => g.priority <= 1).length;

  return (
    <div className="jg-content jg-workspace-page">
      <PageHeader
        eyebrow="Continuity & Autonomy"
        icon={<Target size={14} />}
        title="Persistent Multi-Day Goals"
        subtitle="Long-horizon objectives across YouTube, Business, and Idle Minecraft life that survive Gateway restarts."
      />

      <StatGrid
        items={[
          { label: "Total Goals", value: goals.length },
          { label: "Priority P1", value: highPriorityCount, tone: highPriorityCount > 0 ? "accent" : "default" },
        ]}
      />

      <SectionCard title="Active Objective Queue" subtitle="Add milestones Jaeger tracks autonomously across sessions.">
        <form
          className="jg-inline-form"
          onSubmit={async (e) => {
            e.preventDefault();
            const title = newGoalTitle.trim();
            if (!title || busy) return;
            const priority = newGoalDomain === "minecraft" ? 3 : 1;
            setBusy(true);
            setError("");
            try {
              const response = await fetch(`${baseUrl}/v1/memory/goals`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ domain: newGoalDomain, title, priority }),
              });
              const result = await response.json().catch(() => null) as { ok?: boolean; error?: string; goal?: GoalItem } | null;
              if (!response.ok || result?.ok === false) throw new Error(result?.error || "Could not save the goal.");
              const goal = result?.goal;
              if (result?.ok !== true || typeof goal?.goal_id !== "string" || !goal.goal_id ||
                  goal.title !== title || goal.domain !== newGoalDomain || goal.priority !== priority ||
                  typeof goal.status !== "string") {
                throw new Error("Gateway did not confirm the submitted goal.");
              }
              onGoalsChange(current => [goal, ...current.filter(item => item.goal_id !== goal.goal_id)]);
              setNewGoalTitle(current => current === newGoalTitle ? "" : current);
            } catch (failure) {
              setError(failure instanceof Error ? failure.message : "Could not save the goal.");
            } finally {
              setBusy(false);
            }
          }}
        >
          <select
            className="jg-input jg-select-compact"
            aria-label="Goal domain"
            value={newGoalDomain}
            onChange={(e) => setNewGoalDomain(e.target.value as "youtube" | "business" | "minecraft")}
          >
            <option value="youtube">YouTube</option>
            <option value="business">Business</option>
            <option value="minecraft">Minecraft (Idle)</option>
          </select>
          <input
            className="jg-input"
            placeholder="Add persistent goal (survives reboots)..."
            value={newGoalTitle}
            onChange={(e) => setNewGoalTitle(e.target.value)}
          />
          <button type="submit" className="jg-btn jg-btn-primary" disabled={busy || !newGoalTitle.trim()}>
            <Plus size={14} aria-hidden="true" />
            <span>Add Goal</span>
          </button>
        </form>
        {error && <p role="alert">{error}</p>}

        {goals.length === 0 ? (
          <EmptyState
            icon={<Target size={22} />}
            title="No persistent goals yet"
            description="Add a YouTube milestone, engineering objective, or idle Minecraft project above."
          />
        ) : (
          <div className="jg-list-stack">
            {goals.map((g) => (
              <div key={g.goal_id} className="jg-list-row">
                <div className="jg-list-row-copy">
                  <strong>{g.title}</strong>
                  <span className="jg-muted">Domain: {g.domain}</span>
                </div>
                <div className="jg-list-row-actions">
                  <StatusBadge tone={g.priority <= 1 ? "accent" : "default"}>P{g.priority}</StatusBadge>
                  <StatusBadge tone={g.status === "completed" ? "ok" : "default"}>{g.status}</StatusBadge>
                </div>
              </div>
            ))}
          </div>
        )}
      </SectionCard>
    </div>
  );
}
