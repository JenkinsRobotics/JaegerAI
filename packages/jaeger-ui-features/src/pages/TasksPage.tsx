import { useState, type Dispatch, type SetStateAction } from "react";
import { Play, Workflow } from "lucide-react";
import { EmptyState, PageHeader, SectionCard, StatGrid, StatusBadge } from "./WorkspaceChrome";

export interface WorkflowItem {
  run_id: string;
  name: string;
  status: string;
  total_steps: number;
  next_ready: string[];
}

export function TasksPage({
  baseUrl,
  workflows,
  onWorkflowsChange,
}: {
  baseUrl: string;
  workflows: WorkflowItem[];
  onWorkflowsChange: Dispatch<SetStateAction<WorkflowItem[]>>;
}) {
  const [launching, setLaunching] = useState(false);
  const [launchError, setLaunchError] = useState("");
  const runningCount = workflows.filter((w) => w.status === "running" || w.status === "active").length;
  const readyStepCount = workflows.reduce((sum, w) => sum + (w.next_ready?.length ?? 0), 0);

  const launchPipeline = async () => {
    if (launching) return;
    setLaunching(true);
    setLaunchError("");
    const name = "YouTube Channel Production Run";
    const steps = [
      { id: "research", name: "Analyze Playlist & Trends" },
      { id: "script", name: "Draft Video Script", depends_on: ["research"] },
      { id: "publish", name: "Human Approval & Publish", depends_on: ["script"], requires_approval: true },
    ];
    try {
      const response = await fetch(`${baseUrl}/v1/workflows`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, steps }),
      });
      const data = await response.json().catch(() => null) as { ok?: boolean; error?: string; workflow?: WorkflowItem } | null;
      if (!response.ok || data?.ok === false) throw new Error(data?.error || "Could not launch the workflow.");
      const run = data?.workflow;
      if (data?.ok !== true || typeof run?.run_id !== "string" || !run.run_id ||
          run.name !== name || run.total_steps !== steps.length || typeof run.status !== "string" ||
          !Array.isArray(run.next_ready)) {
        throw new Error("Gateway did not confirm the workflow launch.");
      }
      onWorkflowsChange(current => [run, ...current.filter(item => item.run_id !== run.run_id)]);
    } catch (failure) {
      setLaunchError(failure instanceof Error ? failure.message : "Could not launch the workflow.");
    } finally {
      setLaunching(false);
    }
  };

  return (
    <div className="jg-content jg-workspace-page">
      <PageHeader
        eyebrow="Work & Pipelines"
        icon={<Workflow size={14} />}
        title="Durable Business & Engineering Workflows"
        subtitle="Multi-step pipelines with checkpoint durability, dependency resolution, and owner approval gates."
        actions={
          <button type="button" className="jg-btn jg-btn-primary" disabled={launching} onClick={() => void launchPipeline()}>
            <Play size={14} aria-hidden="true" />
            <span>+ Launch YouTube Pipeline</span>
          </button>
        }
      />
      {launchError && <p role="alert">{launchError}</p>}

      <StatGrid
        items={[
          { label: "Total Workflows", value: workflows.length },
          { label: "Active Runs", value: runningCount, tone: runningCount > 0 ? "accent" : "default" },
          { label: "Ready Steps", value: readyStepCount, tone: readyStepCount > 0 ? "ok" : "default" },
        ]}
      />

      {workflows.length === 0 ? (
        <SectionCard>
          <EmptyState
            icon={<Workflow size={22} />}
            title="No active workflow runs yet"
            description="Launch a YouTube pipeline above or run a Safe Dry-Run in Media Studio to preview intercepted side effects."
          />
        </SectionCard>
      ) : (
        <div className="jg-card-stack">
          {workflows.map((w) => {
            const tone =
              w.status === "completed" ? "ok" : w.status === "failed" ? "danger" : w.status === "running" ? "accent" : "default";
            return (
              <SectionCard
                key={w.run_id}
                title={w.name}
                subtitle={`Run ID: ${w.run_id} · Steps: ${w.total_steps} · Ready: ${w.next_ready.join(", ") || "none"}`}
                right={<StatusBadge tone={tone}>{w.status}</StatusBadge>}
              >
                <div className="jg-row-meta">
                  <StatusBadge tone="default">{w.total_steps} steps</StatusBadge>
                  {w.next_ready.map((step) => (
                    <StatusBadge key={step} tone="accent">Next: {step}</StatusBadge>
                  ))}
                </div>
              </SectionCard>
            );
          })}
        </div>
      )}
    </div>
  );
}
