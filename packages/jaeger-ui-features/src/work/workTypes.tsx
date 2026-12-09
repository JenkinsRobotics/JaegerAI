import { useRef, useState } from "react";
import { ListChecks, Rocket, ShieldCheck } from "lucide-react";
import type { StandingGrant } from "./WorkGrantsPanel";

export type Goal = {
  goal_id: string;
  title: string;
  domain: string;
  priority: number;
  status: string;
  notes?: string;
  updated_at?: number;
  checkpoint?: {
    message_id?: number;
    session_id?: string;
    last_auto_at?: number;
    needs_owner_decision?: boolean;
    source?: string;
  };
};

export type Task = {
  request_id: string;
  title: string;
  status: string;
  verdict?: string;
  goal_id?: string;
  message_id?: number;
  session_id?: string;
};

export type Workflow = {
  run_id: string;
  name: string;
  status: string;
  context?: { goal_id?: string };
  steps?: { id: string; name: string; record: { status: string } }[];
};

export type Job = { job_id: string; prompt: string; status: string; result_json?: string; cron_expr?: string | null };
export type BoardCard = { card_id: string; title: string; column: string; notes?: string; priority?: number; tags?: string[] };
export type Source = { message_id?: number; session_id?: string };

export type AutonomyConfig = {
  enabled: boolean;
  cooldown_s: number;
  max_actions_per_hour: number;
  active_start_hour: number;
  active_end_hour: number;
  auto_goal_mode?: string;
  auto_goal_cooldown_s?: number;
  max_active_goals?: number;
  maintenance_interval_s?: number;
};

export type InitiativeAction = {
  action_id: string;
  kind: string;
  status: string;
  reason: string;
  summary: string;
  created_at: number;
};

export type CognitionState = {
  ok: boolean;
  autonomy?: {
    config: AutonomyConfig;
    actions_last_hour: number;
    next_eligible_in_s: number;
    recent_actions: InitiativeAction[];
  };
};

export type AutoDreamProposal = {
  proposal_id: string;
  slug: string;
  title: string;
  rationale: string;
  evidence_count: number;
  dry_run_status: string;
  status: string;
};

export type AutoDreamState = {
  ok: boolean;
  heartbeat_open_items?: { section: string; text: string; cadence: string }[];
  pending_proposals?: AutoDreamProposal[];
  recent_runs?: { run_id: string; summary: string; created_at: number }[];
};

export type SubagentRecord = {
  agent_id: string;
  role: string;
  title?: string;
  task: string;
  parent_id?: string;
  goal_id?: string;
  is_autonomous?: boolean;
  status: string;
  started_at?: number;
  finished_at?: number | null;
  steps?: number;
  verdict?: string;
  summary?: string;
  error?: string;
};

export type SubagentInboxItem = {
  id: number;
  sender: string;
  payload: { kind?: string; message?: string; result?: { content?: string; verdict?: string } };
  delivered?: boolean;
  created_at?: number;
};

export type GoalDossier = {
  goal_id: string;
  title?: string;
  verified_facts: string[];
  failed_approaches: string[];
  next_action: string;
  artifacts: string[];
  runs_count: number;
  last_run_at: number;
};

export type SubagentsState = {
  ok: boolean;
  subagents: SubagentRecord[];
  running_count: number;
  inbox: SubagentInboxItem[];
  dossiers: Record<string, GoalDossier>;
};

export type EfficiencyState = {
  ok: boolean;
  jev_active?: boolean;
  routing_mode?: string;
  autonomy_mode?: string;
  is_quiet_hours?: boolean;
  quiet_window?: string;
  cloud_spend_24h_usd?: number;
  daily_cloud_budget_usd?: number;
  autonomous_cloud_budget_usd?: number;
  local_calls_24h?: number;
  cloud_calls_24h?: number;
  local_share_pct?: number;
  ram_used_pct?: number;
  pressure_level?: string;
  fleet_hosts_enabled?: number;
};

export type DecisionDigest = {
  ok: boolean;
  completed_count_24h?: number;
  pending_approvals?: { approval_id: string; tool_name: string; prompt: string }[];
  needs_decision_cards?: { card_id: string; title: string; priority?: number; notes?: string }[];
  trust_ladder_suggestions?: { scope?: string; tool_name?: string; count?: number; suggestion?: string }[];
  standing_grants?: StandingGrant[];
};

export type BoardTaskItem = {
  item_id: string;
  title: string;
  brief: string;
  state: "waiting" | "ready" | "working" | "needs_person" | "done" | "failed" | "cancelled";
  human_status?: string;
  needs?: string[];
  for_bot?: string;
  holder?: string;
  attempts?: number;
  question?: string;
  later_at?: number | null;
  later_note?: string;
  result?: string;
  priority?: number;
  goal_id?: string;
  updated_at?: number;
};

export type SpecialistWorker = {
  bot_id: string;
  name: string;
  specialty: string;
  instructions?: string;
  enabled?: boolean;
  busy?: boolean;
};

export type ScheduledCheckBack = {
  check_id: string;
  when_text: string;
  due_at: number;
  note: string;
  status: string;
};

export type AgentSessionMsg = {
  id?: number;
  content: string;
  metadata?: { sender?: string; kind?: string };
  created_at?: number;
};

export type AutonomyBoardState = {
  ok: boolean;
  items: BoardTaskItem[];
  workers: SpecialistWorker[];
  check_backs: ScheduledCheckBack[];
  agent_session_id?: string;
  agent_messages?: AgentSessionMsg[];
};

export type WorkPlan = {
  id: string;
  title: string;
  reason: string;
  state: "suggested" | "active" | "paused" | "dismissed" | "done" | "blocked";
  source: Source & { kind: "requested" | "inferred" | "legacy_card"; excerpt?: string };
  item_states: Record<string, string>;
  item_ids: string[];
  items: Array<{
    key: string;
    title: string;
    brief: string;
    needs?: string[];
    completion: { artifacts: string[]; checks?: Array<{ path: string; pointer: string; equals: unknown }> };
  }>;
};

export const workSections = [
  { id: "mission", label: "Mission Control", icon: Rocket },
  { id: "autonomy", label: "Autonomy & Grants", icon: ShieldCheck },
  { id: "jobs", label: "Jobs & Review", icon: ListChecks },
] as const;

export async function workRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { ...init, cache: "no-store" });
  const body = await response.json().catch(() => ({}));
  if (!response.ok || body.ok !== true) throw new Error(body.error || "Gateway data unavailable");
  return body as T;
}

export function workRows<T extends object>(rows: T[]): T[] {
  if (!Array.isArray(rows) || rows.some((row) => !row || typeof row !== "object" || Array.isArray(row))) {
    throw new Error("Gateway returned an invalid work list");
  }
  return rows;
}

export function usePendingWorkActions() {
  const running = useRef(new Set<string>());
  const [pending, setPending] = useState<ReadonlySet<string>>(() => new Set());
  function begin(key: string) {
    if (running.current.has(key)) return false;
    running.current.add(key);
    setPending(new Set(running.current));
    return true;
  }
  function finish(key: string) {
    running.current.delete(key);
    setPending(new Set(running.current));
  }
  return { pending, begin, finish, isRunning: (key: string) => running.current.has(key) };
}

export function Status({ value }: { value: string }) {
  return <span className="work-status" data-status={value}>{value.replaceAll("_", " ")}</span>;
}

export function relTime(ts?: number | null): string {
  if (!ts || !Number.isFinite(ts)) return "";
  const diff = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.round(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.round(diff / 3600)}h ago`;
  return `${Math.round(diff / 86400)}d ago`;
}

export function shortAgentTag(agentId: string): string {
  const parts = String(agentId || "").split("_");
  const tail = parts[parts.length - 1] || agentId;
  return "#" + tail.slice(0, 6);
}

export function humanWorkerTitle(agent: SubagentRecord): string {
  if (agent.title && agent.title.trim()) return agent.title.trim();
  const raw = String(agent.task || "").trim();
  const first = raw.split("\n")[0] || "";
  const burst = first.match(/^Autonomous execution burst on [^:]+:\s*(.+)$/i);
  if (burst) return burst[1].trim();
  if (first.startsWith("Immediate autonomous work dispatch")) {
    return (raw.split("\n")[1] || first).trim().slice(0, 120);
  }
  return first.slice(0, 120) || agent.role.replaceAll("_", " ");
}

export function BackgroundJob({ job }: { job: Job }) {
  let outcome = "";
  try {
    const result = JSON.parse(job.result_json || "{}");
    const text = result?.error || result?.content;
    if (typeof text === "string") outcome = text;
  } catch { /* Older records may have no displayable result. */ }
  return (
    <details className="work-card">
      <summary>
        <span>{job.prompt.split("\n")[0]}</span>
        {job.cron_expr ? <span className="work-pill">{job.cron_expr}</span> : null}
        <Status value={job.status} />
      </summary>
      <p style={{ whiteSpace: "pre-wrap" }}>{job.prompt}</p>
      {outcome && <p style={{ whiteSpace: "pre-wrap" }}>{outcome}</p>}
    </details>
  );
}

export function WorkflowRow({ item }: { item: Workflow }) {
  return (
    <details className="work-workflow">
      <summary><span>{item.name}</span><Status value={item.status} /></summary>
      <ul>{item.steps?.map((step) => <li key={step.id}><span>{step.name}</span><Status value={step.record.status} /></li>)}</ul>
    </details>
  );
}

export function DossierPanel({ dossier }: { dossier?: GoalDossier }) {
  if (!dossier) return null;
  const hasAny =
    dossier.verified_facts.length > 0 ||
    dossier.failed_approaches.length > 0 ||
    dossier.artifacts.length > 0 ||
    Boolean(dossier.next_action);
  if (!hasAny) return null;
  return (
    <details className="work-dossier">
      <summary>
        Dossier · {dossier.runs_count} burst{dossier.runs_count === 1 ? "" : "s"}
        {dossier.verified_facts.length ? ` · ${dossier.verified_facts.length} facts` : ""}
        {dossier.artifacts.length ? ` · ${dossier.artifacts.length} artifacts` : ""}
      </summary>
      <div className="work-dossier-body">
        {dossier.next_action && (
          <div className="work-dossier-next">
            <strong>Next action:</strong> {dossier.next_action}
          </div>
        )}
        {dossier.verified_facts.length > 0 && (
          <div>
            <strong>Verified facts</strong>
            <ul>{dossier.verified_facts.slice(-5).map((f, i) => <li key={i}>{f}</li>)}</ul>
          </div>
        )}
        {dossier.failed_approaches.length > 0 && (
          <div>
            <strong>Avoided / failed approaches</strong>
            <ul>{dossier.failed_approaches.slice(-4).map((f, i) => <li key={i}>{f}</li>)}</ul>
          </div>
        )}
        {dossier.artifacts.length > 0 && (
          <div>
            <strong>Artifacts</strong>
            <ul>{dossier.artifacts.slice(-5).map((a, i) => <li key={i}><code>{a}</code></li>)}</ul>
          </div>
        )}
      </div>
    </details>
  );
}
