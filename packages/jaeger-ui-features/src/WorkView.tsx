import { useEffect, useId, useRef, useState } from "react";
import { Activity, Bot, Cpu, Pause, Play, Sparkles, Target, Zap } from "lucide-react";
import { WorkAutonomySection } from "./work/WorkAutonomySection";
import { type StandingGrant } from "./work/WorkGrantsPanel";
import { WorkMissionSection } from "./work/WorkMissionSection";
import { WorkReviewPanel } from "./work/WorkReviewPanel";
import {
  BackgroundJob,
  usePendingWorkActions,
  workRequest,
  workRows,
  workSections,
  type AutoDreamState,
  type AutonomyBoardState,
  type AutonomyConfig,
  type BoardCard,
  type BoardTaskItem,
  type CognitionState,
  type DecisionDigest,
  type EfficiencyState,
  type Goal,
  type Job,
  type Source,
  type SubagentsState,
  type Task,
  type Workflow,
  type WorkPlan,
} from "./work/workTypes";
import "./work/work.css";

export interface WorkViewProps {
  baseUrl?: string;
  session?: string;
  jobSession?: string;
  canJump?: (id: number) => boolean;
  onJump?: (id: number) => void;
  onCoachDraft?: (text: string) => void;
}

export function WorkView({
  baseUrl = "",
  session = "sess_jaeger_chat",
  jobSession = session,
  canJump = () => false,
  onJump = () => {},
  onCoachDraft = () => {},
}: WorkViewProps) {
  const jobsPath = jobSession ? `${baseUrl}/v1/sessions/${encodeURIComponent(jobSession)}/jobs` : "";
  const [section, setSection] = useState<(typeof workSections)[number]["id"]>("mission");
  const tabsId = useId();
  const [goals, setGoals] = useState<Goal[]>([]);
  const [goalFilter, setGoalFilter] = useState<"active" | "paused" | "completed" | "all">("active");
  const [taskData, setTaskData] = useState({ session, items: [] as Task[] });
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [failures, setFailures] = useState<string[]>([]);
  const [readySources, setReadySources] = useState<ReadonlySet<string>>(() => new Set());
  const [title, setTitle] = useState("");
  const [domain, setDomain] = useState("general");
  const [priority, setPriority] = useState(2);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");
  const [cards, setCards] = useState<BoardCard[]>([]);
  const [jobData, setJobData] = useState({ path: jobsPath, items: [] as Job[] });
  const [autonomy, setAutonomy] = useState<CognitionState["autonomy"] | null>(null);
  const autonomyRevision = useRef(0);
  const [autodream, setAutodream] = useState<AutoDreamState | null>(null);
  const [subagents, setSubagents] = useState<SubagentsState | null>(null);
  const [boardState, setBoardState] = useState<AutonomyBoardState | null>(null);
  const [plans, setPlans] = useState<WorkPlan[]>([]);
  const [planBusy, setPlanBusy] = useState("");
  const [planNotice, setPlanNotice] = useState("");
  const [boardTitle, setBoardTitle] = useState("");
  const [boardBot, setBoardBot] = useState("");
  const [answerDrafts, setAnswerDrafts] = useState<Record<string, string>>({});
  const boardMoves = usePendingWorkActions();
  const actions = usePendingWorkActions();
  const latestWorkerAction = useRef(new Map<string, "steer" | "abort">());
  const [newBotName, setNewBotName] = useState("");
  const [newBotSpec, setNewBotSpec] = useState("");
  const [efficiency, setEfficiency] = useState<EfficiencyState | null>(null);
  const [digest, setDigest] = useState<DecisionDigest | null>(null);
  const grantRevision = useRef(0);
  const [autoBusy, setAutoBusy] = useState(false);
  const [autoNotice, setAutoNotice] = useState("");
  const [dispatchTask, setDispatchTask] = useState("");
  const [dispatchRole, setDispatchRole] = useState("autonomous_worker");
  const [dispatchBusy, setDispatchBusy] = useState(false);
  const [steerDrafts, setSteerDrafts] = useState<Record<string, string>>({});
  const [project, setProject] = useState("");
  const [sources, setSources] = useState("");
  const [instruction, setInstruction] = useState("");
  const [jobMode, setJobMode] = useState("discover");
  const [queueing, setQueueing] = useState(false);
  const [jobNotice, setJobNotice] = useState("");
  const [refresh, setRefresh] = useState(0);
  const tasks = taskData.session === session ? taskData.items : [];
  const jobs = jobData.path === jobsPath ? jobData.items : [];

  useEffect(() => {
    const controller = new AbortController();
    const { signal: closed } = controller;
    const timers = new Map<string, ReturnType<typeof setTimeout>>();
    const autonomyAtStart = autonomyRevision.current;
    const grantsAtStart = grantRevision.current;

    function watch<T>(label: string, path: string, apply: (data: T) => void) {
      async function poll() {
        if (closed.aborted) return;
        if (typeof document !== "undefined" && document.hidden) {
          timers.set(label, setTimeout(poll, 4000));
          return;
        }
        try {
          const signal = AbortSignal.any([closed, AbortSignal.timeout(6000)]);
          const data = await workRequest<T>(`${baseUrl}${path}`, { signal });
          if (closed.aborted) return;
          apply(data);
          setFailures((cur) => (cur.includes(label) ? cur.filter((s) => s !== label) : cur));
        } catch {
          if (closed.aborted) return;
          setFailures((cur) => (cur.includes(label) ? cur : [...cur, label]));
        }
        setReadySources((cur) => (cur.has(label) ? cur : new Set(cur).add(label)));
        timers.set(label, setTimeout(poll, 4000));
      }
      void poll();
    }

    const query = session ? "?session_id=" + encodeURIComponent(session) : "";
    watch<{ goals: Goal[] }>("Goals", "/v1/memory/goals", (d) => setGoals(workRows(d.goals)));
    watch<{ running: Task[]; recent: Task[] }>("Chat tasks", "/v1/live/tasks" + query, (d) =>
      setTaskData({ session, items: [...d.running, ...d.recent].filter((t) => !t.goal_id) }),
    );
    watch<{ workflows: Workflow[] }>("Workflows", "/v1/workflows", (d) => setWorkflows(workRows(d.workflows)));
    if (jobsPath) {
      watch<{ jobs: Job[] }>("Background jobs", jobsPath.slice(baseUrl.length), (d) =>
        setJobData({ path: jobsPath, items: workRows(d.jobs).slice().reverse() }),
      );
    } else {
      setFailures((cur) => (cur.includes("Background jobs") ? cur.filter((s) => s !== "Background jobs") : cur));
    }
    watch<{ columns: Record<string, BoardCard[]> }>("Task board", "/v1/board", (d) => setCards(Object.values(d.columns).flat()));
    watch<CognitionState>("Autonomy settings", "/v1/cognition/state", (d) => {
      if (autonomyAtStart === autonomyRevision.current) setAutonomy(d.autonomy ?? null);
    });
    watch<AutoDreamState>("AutoDream", "/v1/cognition/autodream", setAutodream);
    watch<SubagentsState>("Live workers", "/v1/autonomy/subagents", setSubagents);
    watch<EfficiencyState>("Resource metrics", "/v1/system/efficiency", setEfficiency);
    watch<DecisionDigest>("Decision digest", "/v1/autonomy/digest", (d) =>
      setDigest((cur) => (grantsAtStart === grantRevision.current ? d : { ...d, standing_grants: cur?.standing_grants })),
    );
    watch<AutonomyBoardState>("Specialist queue", "/v1/autonomy/board", setBoardState);
    watch<{ plans: WorkPlan[] }>("Work plans", "/v1/autonomy/board/plans", (d) => {
      const next = workRows(d.plans);
      for (const plan of next) {
        if (!plan.source || !plan.item_states || !Array.isArray(plan.item_ids)) throw new Error("Gateway returned an incomplete work plan");
        if (workRows(plan.items).some((item) => !Array.isArray(item.completion?.artifacts))) throw new Error("Gateway returned an incomplete work plan step");
      }
      setPlans(next);
    });
    return () => {
      controller.abort();
      for (const timer of timers.values()) clearTimeout(timer);
    };
  }, [baseUrl, session, jobsPath, refresh]);

  async function addGoal() {
    if (!title.trim() || saving) return;
    setSaving(true); setSaveError("");
    try {
      const { goal } = await workRequest<{ goal: Goal }>(`${baseUrl}/v1/memory/goals`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title: title.trim(), domain, priority }),
      });
      setGoals((cur) => [goal, ...cur.filter((i) => i.goal_id !== goal.goal_id)]);
      setTitle(""); setRefresh((n) => n + 1);
    } catch (e) { setSaveError((e as Error).message); } finally { setSaving(false); }
  }

  async function setGoalStatus(goal: Goal, status: "active" | "paused" | "completed") {
    const key = `goal:${goal.goal_id}`;
    if (!actions.begin(key)) return;
    setSaveError("");
    try {
      const { goal: updated } = await workRequest<{ goal: Goal }>(`${baseUrl}/v1/memory/goals`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          goal_id: goal.goal_id, title: goal.title, domain: goal.domain, priority: goal.priority, status,
          checkpoint: { ...(goal.checkpoint || {}), ...(status === "active" ? { stagnant_streak: 0, needs_owner_decision: false } : {}) },
          notes: goal.notes || "",
        }),
      });
      setGoals((cur) => cur.map((i) => (i.goal_id === updated.goal_id ? updated : i)));
      setRefresh((n) => n + 1);
    } catch (e) { setSaveError((e as Error).message); } finally { actions.finish(key); }
  }

  async function addBoardTask() {
    const draft = boardTitle;
    const clean = draft.trim();
    if (!clean || dispatchBusy || !actions.begin("queue-task")) return;
    setDispatchBusy(true); setAutoNotice("");
    try {
      const { items } = await workRequest<{ items?: BoardTaskItem[] }>(`${baseUrl}/v1/autonomy/board/items`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title: clean, brief: clean, for_bot: boardBot, priority: 1 }),
      });
      setRefresh((n) => n + 1);
      if (!Array.isArray(items) || !items.some((item) => item?.item_id && item.title === clean)) throw new Error("Gateway did not return a task receipt. Check the queue before retrying.");
      setAutoNotice(`Queued "${clean.slice(0, 60)}" for the dispatcher.`);
      setBoardTitle((cur) => (cur === draft ? "" : cur));
    } catch (e) { setAutoNotice((e as Error).message); } finally { actions.finish("queue-task"); setDispatchBusy(false); }
  }

  async function moveWorkPlan(id: string, move: "run" | "dismiss" | "pause" | "resume") {
    if (planBusy) return;
    setPlanBusy(id); setPlanNotice("");
    try {
      const { plan } = await workRequest<{ plan: WorkPlan }>(`${baseUrl}/v1/autonomy/board/plans/${encodeURIComponent(id)}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ move }),
      });
      setPlans((cur) => cur.map((p) => (p.id === id ? plan : p)));
      setPlanNotice({ run: "Approved and added to the task queue.", dismiss: "Suggestion dismissed.", pause: "Paused. Steps already running can finish.", resume: "Plan resumed." }[move]);
      setRefresh((n) => n + 1);
    } catch (e) { setPlanNotice((e as Error).message); } finally { setPlanBusy(""); }
  }

  async function moveBoardTask(itemId: string, move: string, text?: string) {
    if (!boardMoves.begin(itemId)) return;
    setAutoNotice("");
    try {
      const { item } = await workRequest<{ item: BoardTaskItem }>(`${baseUrl}/v1/autonomy/board/items/${encodeURIComponent(itemId)}/move`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ move, text: text || "" }),
      });
      if (item) setBoardState((cur) => cur && { ...cur, items: cur.items.map((p) => (p.item_id === itemId ? item : p)) });
      if (move === "answer") { setAnswerDrafts((prev) => ({ ...prev, [itemId]: "" })); setAutoNotice("Answered — worker resumed immediately."); }
      setRefresh((n) => n + 1);
    } catch (e) { setAutoNotice((e as Error).message); } finally { boardMoves.finish(itemId); }
  }

  async function addSpecialistBot() {
    if (!newBotName.trim() || !newBotSpec.trim() || !actions.begin("new-specialist")) return;
    setAutoNotice("");
    try {
      await workRequest<{ ok: boolean }>(`${baseUrl}/v1/autonomy/workers`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: newBotName.trim(), specialty: newBotSpec.trim() }),
      });
      setAutoNotice(`Added specialist "${newBotName.trim()}" to Jaeger's roster.`);
      setNewBotName(""); setNewBotSpec(""); setRefresh((n) => n + 1);
    } catch (e) { setAutoNotice((e as Error).message); } finally { actions.finish("new-specialist"); }
  }

  async function cancelCheckBack(checkId: string) {
    const key = `check-back:${checkId}`;
    if (!actions.begin(key)) return;
    setAutoNotice("");
    try {
      await workRequest<{ ok: boolean }>(`${baseUrl}/v1/autonomy/check-backs/${encodeURIComponent(checkId)}/cancel`, { method: "POST" });
      setBoardState((cur) => cur && { ...cur, check_backs: cur.check_backs.filter((cb) => cb.check_id !== checkId) });
      setAutoNotice("Check-back cancelled."); setRefresh((n) => n + 1);
    } catch (e) { setAutoNotice((e as Error).message); } finally { actions.finish(key); }
  }

  async function dispatchWorker(payload: { task?: string; goal_id?: string; card_id?: string; role?: string; priority?: number }, label?: string) {
    if (!actions.begin("dispatch-worker")) return;
    setDispatchBusy(true); setAutoNotice("");
    try {
      const res = await workRequest<{ ok: boolean; agent_id?: string; goal_id?: string; message?: string }>(`${baseUrl}/v1/autonomy/dispatch`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
      });
      if (typeof res.agent_id !== "string" || !res.agent_id.trim() || (payload.goal_id && res.goal_id !== payload.goal_id)) throw new Error("Gateway did not return a worker receipt.");
      setAutoNotice(label ? `Dispatched ${res.agent_id} on "${label}".` : res.message || `Worker ${res.agent_id} started.`);
      if (payload.task) setDispatchTask((cur) => (cur.trim() === payload.task ? "" : cur));
      setRefresh((n) => n + 1);
    } catch (e) { setAutoNotice((e as Error).message); } finally { actions.finish("dispatch-worker"); setDispatchBusy(false); }
  }

  async function steerWorker(agentId: string, kind: "steer" | "abort") {
    const draft = steerDrafts[agentId] || "";
    const text = kind === "abort" ? "Stopped by owner from Work tab" : draft.trim();
    const key = `worker:${agentId}:${kind}`;
    if (!text || actions.isRunning(`worker:${agentId}:abort`) || !actions.begin(key)) return;
    latestWorkerAction.current.set(agentId, kind); setAutoNotice("");
    try {
      const result = await workRequest<{ cancelled?: boolean }>(`${baseUrl}/v1/autonomy/subagents/${encodeURIComponent(agentId)}/message`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text, kind }),
      });
      if (latestWorkerAction.current.get(agentId) !== kind) return;
      setAutoNotice(kind === "abort" ? `Stop signal sent to ${agentId}.` : `Sent live steer message to ${agentId}.`);
      if (kind === "steer") setSteerDrafts((prev) => (prev[agentId] === draft ? { ...prev, [agentId]: "" } : prev));
      if (result.cancelled) {
        setSubagents((cur) => (!cur?.subagents.some((a) => a.agent_id === agentId && a.status === "running") ? cur : {
          ...cur, subagents: cur.subagents.map((a) => (a.agent_id === agentId ? { ...a, status: "cancelled" } : a)), running_count: Math.max(0, cur.running_count - 1),
        }));
      }
      setRefresh((n) => n + 1);
    } catch (e) { if (latestWorkerAction.current.get(agentId) === kind) setAutoNotice((e as Error).message); }
    finally { if (latestWorkerAction.current.get(agentId) === kind) latestWorkerAction.current.delete(agentId); actions.finish(key); }
  }

  async function toggleGrant(grant: StandingGrant) {
    if (autoBusy || !actions.begin("standing-grant")) return;
    const enabled = !grant.enabled;
    setAutoBusy(true); setAutoNotice("");
    try {
      const result = await workRequest<{ grant?: StandingGrant }>(`${baseUrl}/v1/autonomy/grants`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: "set_enabled", scope: grant.scope, enabled }),
      });
      const confirmed = result.grant;
      if (confirmed?.scope !== grant.scope || confirmed.enabled !== enabled) throw new Error("Gateway did not confirm the standing grant change.");
      grantRevision.current++;
      setDigest((cur) => (cur ? { ...cur, standing_grants: cur.standing_grants?.map((e) => (e.scope === grant.scope ? confirmed : e)) } : cur));
      setAutoNotice(`${grant.scope} ${enabled ? "enabled" : "paused"}.`); setRefresh((n) => n + 1);
    } catch (e) { setAutoNotice((e as Error).message); } finally { actions.finish("standing-grant"); setAutoBusy(false); }
  }

  async function updateAutonomy(patch: Record<string, unknown>, message?: string) {
    if (autoBusy || !actions.begin("autonomy-settings")) return;
    setAutoBusy(true); setAutoNotice("");
    try {
      const res = await workRequest<{ status?: CognitionState["autonomy"]; triggered?: { summary?: string; acted?: boolean; reason?: string } }>(
        `${baseUrl}/v1/cognition/autonomy`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch) },
      );
      if (res.status?.config) { autonomyRevision.current++; setAutonomy(res.status); }
      setRefresh((n) => n + 1);
      if (patch.trigger_now) {
        if (!res.triggered) throw new Error("Gateway did not confirm the goal step.");
        setAutoNotice(res.triggered.summary || (res.triggered.acted ? "Autonomous step completed." : `Skipped: ${res.triggered.reason || "nothing due"}`));
      } else {
        const config = res.status?.config;
        if (!config || Object.entries(patch).some(([k, v]) => config[k as keyof AutonomyConfig] !== v)) throw new Error("Gateway did not confirm the requested autonomy settings.");
        if (message) setAutoNotice(message);
      }
    } catch (e) { setAutoNotice((e as Error).message); } finally { actions.finish("autonomy-settings"); setAutoBusy(false); }
  }

  async function runAutoDreamNow() {
    if (autoBusy) return;
    setAutoBusy(true); setAutoNotice("");
    try {
      const res = await workRequest<{ ok: boolean; summary?: string }>(`${baseUrl}/v1/cognition/autodream/run`, { method: "POST" });
      setAutoNotice(res.summary || "AutoDream cycle completed."); setRefresh((n) => n + 1);
    } catch (e) { setAutoNotice((e as Error).message); } finally { setAutoBusy(false); }
  }

  async function decideProposal(proposalId: string, decision: "approve" | "reject") {
    if (autoBusy) return;
    setAutoBusy(true); setAutoNotice("");
    try {
      await workRequest(`${baseUrl}/v1/cognition/autodream/proposals/${encodeURIComponent(proposalId)}/${decision}`, { method: "POST" });
      setAutoNotice(decision === "approve" ? "Skill proposal approved and saved." : "Skill proposal rejected."); setRefresh((n) => n + 1);
    } catch (e) { setAutoNotice((e as Error).message); } finally { setAutoBusy(false); }
  }

  async function moveCard(card: BoardCard, column: "todo" | "in_progress" | "done") {
    try {
      await workRequest(`${baseUrl}/v1/board/cards/${encodeURIComponent(card.card_id)}/move`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ column }),
      });
      setRefresh((n) => n + 1);
    } catch (e) { setSaveError((e as Error).message); }
  }

  async function queueProjectJob() {
    if (!jobsPath || queueing || !project.trim() || !sources.trim()) return;
    const action = jobMode === "discover"
      ? "Find existing project knowledge bases in the named sources. Return a source-linked index in chat, including any sources you could not access. Leave the originals untouched."
      : instruction.trim();
    if (!action) return;
    const promptText = [project.trim(), "Sources in scope: " + sources.trim(), action].join("\n");
    setQueueing(true); setJobNotice("");
    try {
      const { job } = await workRequest<{ job: Job }>(jobsPath, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ prompt: promptText, due_at: Date.now() / 1000 }),
      });
      setJobData((cur) => (cur.path === jobsPath ? { ...cur, items: [job, ...cur.items.filter((i) => i.job_id !== job.job_id)] } : cur));
      setJobNotice("Queued for the Gateway. Open Jobs & Review to follow progress.");
      setInstruction(""); setRefresh((n) => n + 1);
    } catch (e) { setJobNotice((e as Error).message); } finally { setQueueing(false); }
  }

  const chatLink = (source?: Source) =>
    source?.message_id && canJump(source.message_id) ? <button className="work-chat-link" type="button" onClick={() => onJump(source.message_id!)}>Open in chat</button> : null;

  const cfg = autonomy?.config;
  const activeGoalCount = goals.filter((g) => g.status === "active").length;
  const activeCards = cards.filter((c) => c.column !== "done");
  const pendingJobs = jobs.filter((j) => j.status === "pending" || j.status === "running");
  const standalone = workflows.filter((item) => !goals.some((goal) => goal.goal_id === item.context?.goal_id));
  const liveAgents = subagents?.subagents || [];
  const runningWorkers = subagents?.running_count || 0;
  const needsDecisionCount = (digest?.needs_decision_cards?.length || 0) + (digest?.pending_approvals?.length || 0);

  return (
    <div className="work-view">
      <header className="work-hero">
        <div>
          <h1>Work &amp; Autonomy</h1>
          <p>Live subagent fleet, persistent goal dossiers, fair-share rotation, standing grants, and resource governance.</p>
        </div>
        <div className="work-actions">
          {cfg && (
            <button type="button" className="ghost" disabled={autoBusy} onClick={() => void updateAutonomy({ enabled: !cfg.enabled }, cfg.enabled ? "Autonomy paused." : "Autonomy enabled.")}>
              {cfg.enabled ? <><Pause size={13} aria-hidden="true" /> Pause Engine</> : <><Play size={13} aria-hidden="true" /> Resume Engine</>}
            </button>
          )}
          <button type="button" className="ghost" disabled={autoBusy} onClick={() => void updateAutonomy({ trigger_now: true })}><Zap size={13} aria-hidden="true" /> Step Goal Now</button>
          <button type="button" className="ghost" disabled={autoBusy} onClick={() => void runAutoDreamNow()}><Sparkles size={13} aria-hidden="true" /> AutoDream</button>
        </div>
      </header>

      <section className="work-kpi-strip" aria-label="Live autonomy metrics">
        <div className="work-kpi"><div className="work-kpi-label"><Bot size={14} aria-hidden="true" /> Subagent Fleet</div><div className="work-kpi-val"><span className={`work-dot${runningWorkers > 0 ? " live" : ""}`} aria-hidden="true" />{runningWorkers} active</div><div className="work-kpi-sub">{liveAgents.length} recent · max 4 concurrent</div></div>
        <div className="work-kpi"><div className="work-kpi-label"><Activity size={14} aria-hidden="true" /> Runs This Hour</div><div className="work-kpi-val">{autonomy?.actions_last_hour ?? 0} of {cfg?.max_actions_per_hour ?? 10} / hr</div><div className="work-kpi-sub">{cfg?.enabled ? (autonomy?.next_eligible_in_s ? `Next burst in ${Math.ceil(autonomy.next_eligible_in_s / 60)}m` : `Every ${Math.max(1, Math.round((cfg.cooldown_s || 300) / 60))}m · ready now`) : "Paused"}{digest?.completed_count_24h ? ` · ${digest.completed_count_24h} in 24h` : ""}</div></div>
        <div className="work-kpi"><div className="work-kpi-label"><Target size={14} aria-hidden="true" /> Active Workload</div><div className="work-kpi-val">{activeGoalCount} goals · {activeCards.length} tasks</div><div className="work-kpi-sub">{needsDecisionCount > 0 ? `${needsDecisionCount} awaiting your decision` : "All queues unblocked"}</div></div>
        <div className="work-kpi"><div className="work-kpi-label"><Cpu size={14} aria-hidden="true" /> JEV &amp; Resources</div><div className="work-kpi-val">{efficiency?.jev_active ? "JEV Hybrid" : efficiency?.routing_mode || "Manual"}{efficiency?.ram_used_pct ? ` · ${Math.round(efficiency.ram_used_pct)}% RAM` : ""}</div><div className="work-kpi-sub">${(efficiency?.cloud_spend_24h_usd ?? 0).toFixed(2)} 24h · {efficiency?.local_share_pct ?? 0}% local · {efficiency?.fleet_hosts_enabled ?? 0} SSH hosts</div></div>
      </section>

      {autoNotice && <p className="work-banner" role="status">{autoNotice}</p>}
      {readySources.size === 0 && <p role="status">Loading live workspace…</p>}
      {!!failures.length && <div className="work-notice" role="status">{failures.join(", ")} unavailable. <button className="ghost" onClick={() => setRefresh((n) => n + 1)}>Refresh</button></div>}

      <nav className="work-nav" role="tablist" aria-label="Work sections" onKeyDown={(event) => {
        const cur = workSections.findIndex((t) => t.id === section), count = workSections.length;
        const next = ({ ArrowLeft: (cur + count - 1) % count, ArrowRight: (cur + 1) % count, Home: 0, End: count - 1 } as Record<string, number | undefined>)[event.key];
        if (typeof next !== "number") return;
        event.preventDefault(); setSection(workSections[next].id);
        event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
      }}>
        {workSections.map(({ id, label, icon: Icon }) => {
          const count = { mission: runningWorkers, autonomy: needsDecisionCount, jobs: pendingJobs.length }[id];
          return (
            <button key={id} id={`${tabsId}-${id}`} type="button" role="tab" aria-selected={section === id} aria-controls={`${tabsId}-panel`}
              tabIndex={section === id ? 0 : -1} className={`work-nav-tab${section === id ? " on" : ""}`} onClick={() => setSection(id)}>
              <Icon size={14} aria-hidden="true" /> {label}{count > 0 ? <span className="work-badge" aria-hidden="true">{count}</span> : null}
            </button>
          );
        })}
      </nav>

      <div role="tabpanel" id={`${tabsId}-panel`} aria-labelledby={`${tabsId}-${section}`}>
        {section === "mission" && (
          <WorkMissionSection plans={plans} planBusy={planBusy} planNotice={planNotice} readySources={readySources} failures={failures} moveWorkPlan={moveWorkPlan}
            chatLink={chatLink} boardState={boardState} boardTitle={boardTitle} setBoardTitle={setBoardTitle} boardBot={boardBot} setBoardBot={setBoardBot}
            dispatchBusy={dispatchBusy} addBoardTask={addBoardTask} answerDrafts={answerDrafts} setAnswerDrafts={setAnswerDrafts}
            pendingBoardMoves={boardMoves.pending} moveBoardTask={moveBoardTask} actionsPending={actions.pending} cancelCheckBack={cancelCheckBack}
            newBotName={newBotName} setNewBotName={setNewBotName} newBotSpec={newBotSpec} setNewBotSpec={setNewBotSpec} addSpecialistBot={addSpecialistBot}
            runningWorkers={runningWorkers} liveAgents={liveAgents} dispatchTask={dispatchTask} setDispatchTask={setDispatchTask} dispatchRole={dispatchRole}
            setDispatchRole={setDispatchRole} dispatchWorker={dispatchWorker} steerDrafts={steerDrafts} setSteerDrafts={setSteerDrafts} steerWorker={steerWorker}
            workerInbox={subagents?.inbox || []} goals={goals} goalFilter={goalFilter} setGoalFilter={setGoalFilter} title={title} setTitle={setTitle}
            domain={domain} setDomain={setDomain} priority={priority} setPriority={setPriority} saving={saving} saveError={saveError} addGoal={addGoal}
            setGoalStatus={setGoalStatus} dossiers={subagents?.dossiers || {}} workflows={workflows} activeCards={activeCards} moveCard={moveCard}
            tasks={tasks} standalone={standalone} />
        )}
        {section === "autonomy" && (
          <WorkAutonomySection autonomy={autonomy} autodream={autodream} autoBusy={autoBusy} standingGrants={digest?.standing_grants || []}
            digest={digest} needsDecisionCount={needsDecisionCount} updateAutonomy={updateAutonomy} decideProposal={decideProposal}
            toggleGrant={toggleGrant} onCoachDraft={onCoachDraft} />
        )}
        {section === "jobs" && (
          <>
            <section className="work-card" aria-labelledby="project-work-title">
              <h2 id="project-work-title">Background Project Work</h2>
              <form className="work-add" onSubmit={(e) => { e.preventDefault(); void queueProjectJob(); }}>
                <input aria-label="Project" placeholder="Project name" value={project} maxLength={400} required onChange={(e) => setProject(e.target.value)} />
                <input aria-label="Sources in scope" placeholder="Sources, e.g. a project folder or Apple Notes folder" value={sources} maxLength={2000} required onChange={(e) => setSources(e.target.value)} />
                <select aria-label="Project action" value={jobMode} onChange={(e) => setJobMode(e.target.value)}>
                  <option value="discover">Find project knowledge</option><option value="task">Run a project task</option>
                </select>
                {jobMode === "task" && <input aria-label="Task instruction" placeholder="What should Jaeger deliver?" value={instruction} maxLength={12000} required onChange={(e) => setInstruction(e.target.value)} />}
                <button className="ghost" disabled={!jobsPath || queueing || !project.trim() || !sources.trim() || (jobMode === "task" && !instruction.trim())}>Queue job</button>
              </form>
              {jobNotice && <p role="status">{jobNotice}</p>}
              {jobs.length > 0 && <details open={pendingJobs.length > 0}><summary>Scheduled &amp; background jobs ({pendingJobs.length} pending · {jobs.length} total)</summary>{jobs.slice(0, 15).map((job) => <BackgroundJob key={job.job_id} job={job} />)}</details>}
            </section>
            <WorkReviewPanel baseUrl={baseUrl} onCoachDraft={onCoachDraft} sources={[
              ...goals.filter((g) => g.status !== "completed").map((g) => ({ kind: "goal" as const, source_id: g.goal_id, title: g.title })),
              ...tasks.map((t) => ({ kind: "task" as const, source_id: t.request_id, title: t.title })),
              ...workflows.map((pl) => ({ kind: "plan" as const, source_id: pl.run_id, title: pl.name })),
            ]} />
          </>
        )}
      </div>
    </div>
  );
}
