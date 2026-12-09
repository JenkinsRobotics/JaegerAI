import { useEffect, useId, useRef, useState } from 'react';
import {
  Activity,
  Bot,
  Check,
  CircleDot,
  Cpu,
  ListChecks,
  Pause,
  Play,
  Rocket,
  Send,
  ShieldCheck,
  Sparkles,
  Square,
  Target,
  Zap,
} from 'lucide-react';
import { WorkGrants, type StandingGrant } from './WorkGrants.tsx';
import { WorkReview } from './WorkReview.tsx';
import './work.css';

type Goal = {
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
type Task = {
  request_id: string;
  title: string;
  status: string;
  verdict?: string;
  goal_id?: string;
  message_id?: number;
  session_id?: string;
};
type Workflow = {
  run_id: string;
  name: string;
  status: string;
  context?: { goal_id?: string };
  steps?: { id: string; name: string; record: { status: string } }[];
};
type Job = { job_id: string; prompt: string; status: string; result_json?: string; cron_expr?: string | null };
type BoardCard = { card_id: string; title: string; column: string; notes?: string; priority?: number; tags?: string[] };
type Source = { message_id?: number; session_id?: string };

type AutonomyConfig = {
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

type InitiativeAction = {
  action_id: string;
  kind: string;
  status: string;
  reason: string;
  summary: string;
  created_at: number;
};

type CognitionState = {
  ok: boolean;
  autonomy?: {
    config: AutonomyConfig;
    actions_last_hour: number;
    next_eligible_in_s: number;
    recent_actions: InitiativeAction[];
  };
};

type AutoDreamProposal = {
  proposal_id: string;
  slug: string;
  title: string;
  rationale: string;
  evidence_count: number;
  dry_run_status: string;
  status: string;
};

type AutoDreamState = {
  ok: boolean;
  heartbeat_open_items?: { section: string; text: string; cadence: string }[];
  pending_proposals?: AutoDreamProposal[];
  recent_runs?: { run_id: string; summary: string; created_at: number }[];
};

type SubagentRecord = {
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

type SubagentInboxItem = {
  id: number;
  sender: string;
  payload: { kind?: string; message?: string; result?: { content?: string; verdict?: string } };
  delivered?: boolean;
  created_at?: number;
};

type GoalDossier = {
  goal_id: string;
  title?: string;
  verified_facts: string[];
  failed_approaches: string[];
  next_action: string;
  artifacts: string[];
  runs_count: number;
  last_run_at: number;
};

type SubagentsState = {
  ok: boolean;
  subagents: SubagentRecord[];
  running_count: number;
  inbox: SubagentInboxItem[];
  dossiers: Record<string, GoalDossier>;
};

type EfficiencyState = {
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

type DecisionDigest = {
  ok: boolean;
  completed_count_24h?: number;
  pending_approvals?: { approval_id: string; tool_name: string; prompt: string }[];
  needs_decision_cards?: { card_id: string; title: string; priority?: number; notes?: string }[];
  trust_ladder_suggestions?: { scope?: string; tool_name?: string; count?: number; suggestion?: string }[];
  standing_grants?: StandingGrant[];
};

type BoardTaskItem = {
  item_id: string;
  title: string;
  brief: string;
  state: 'waiting' | 'ready' | 'working' | 'needs_person' | 'done' | 'failed' | 'cancelled';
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

type SpecialistWorker = {
  bot_id: string;
  name: string;
  specialty: string;
  instructions?: string;
  enabled?: boolean;
  busy?: boolean;
};

type ScheduledCheckBack = {
  check_id: string;
  when_text: string;
  due_at: number;
  note: string;
  status: string;
};

type AgentSessionMsg = {
  id?: number;
  content: string;
  metadata?: { sender?: string; kind?: string };
  created_at?: number;
};

type AutonomyBoardState = {
  ok: boolean;
  items: BoardTaskItem[];
  workers: SpecialistWorker[];
  check_backs: ScheduledCheckBack[];
  agent_session_id?: string;
  agent_messages?: AgentSessionMsg[];
};

type WorkPlan = {
  id: string;
  title: string;
  reason: string;
  state: 'suggested' | 'active' | 'paused' | 'dismissed' | 'done' | 'blocked';
  source: Source & { kind: 'requested' | 'inferred' | 'legacy_card'; excerpt?: string };
  item_states: Record<string, string>;
  item_ids: string[];
  items: Array<{ key: string; title: string; brief: string; needs?: string[];
    completion: { artifacts: string[]; checks?: Array<{ path: string; pointer: string; equals: unknown }> } }>;
};

const workSections = [
  { id: 'mission', label: 'Mission Control', icon: Rocket },
  { id: 'autonomy', label: 'Autonomy & Grants', icon: ShieldCheck },
  { id: 'jobs', label: 'Jobs & Review', icon: ListChecks },
] as const;

async function workRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { ...init, cache: 'no-store' });
  const body = await response.json().catch(() => ({}));
  if (!response.ok || body.ok !== true) throw new Error(body.error || 'Gateway data unavailable');
  return body as T;
}

function workRows<T extends object>(rows: T[]): T[] {
  if (!Array.isArray(rows) || rows.some(row => !row || typeof row !== 'object' || Array.isArray(row))) {
    throw new Error('Gateway returned an invalid work list');
  }
  return rows;
}

function usePendingWorkActions() {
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

function Status({ value }: { value: string }) {
  return <span className="work-status" data-status={value}>{value.replaceAll('_', ' ')}</span>;
}

function relTime(ts?: number | null): string {
  if (!ts || !Number.isFinite(ts)) return '';
  const diff = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.round(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.round(diff / 3600)}h ago`;
  return `${Math.round(diff / 86400)}d ago`;
}

function shortAgentTag(agentId: string): string {
  const parts = String(agentId || '').split('_');
  const tail = parts[parts.length - 1] || agentId;
  return '#' + tail.slice(0, 6);
}

function humanWorkerTitle(agent: SubagentRecord): string {
  if (agent.title && agent.title.trim()) return agent.title.trim();
  const raw = String(agent.task || '').trim();
  const first = raw.split('\n')[0] || '';
  const burst = first.match(/^Autonomous execution burst on [^:]+:\s*(.+)$/i);
  if (burst) return burst[1].trim();
  if (first.startsWith('Immediate autonomous work dispatch')) {
    return (raw.split('\n')[1] || first).trim().slice(0, 120);
  }
  return first.slice(0, 120) || agent.role.replaceAll('_', ' ');
}

function BackgroundJob({ job }: { job: Job }) {
  let outcome = '';
  try {
    const result = JSON.parse(job.result_json || '{}');
    const text = result?.error || result?.content;
    if (typeof text === 'string') outcome = text;
  } catch { /* Older records may have no displayable result. */ }
  return <details className="work-card">
    <summary>
      <span>{job.prompt.split('\n')[0]}</span>
      {job.cron_expr ? <span className="work-pill">{job.cron_expr}</span> : null}
      <Status value={job.status} />
    </summary>
    <p style={{ whiteSpace: 'pre-wrap' }}>{job.prompt}</p>
    {outcome && <p style={{ whiteSpace: 'pre-wrap' }}>{outcome}</p>}
  </details>;
}

function WorkflowRow({ item }: { item: Workflow }) {
  return <details className="work-workflow">
    <summary><span>{item.name}</span><Status value={item.status} /></summary>
    <ul>{item.steps?.map(step => <li key={step.id}><span>{step.name}</span><Status value={step.record.status} /></li>)}</ul>
  </details>;
}

function DossierPanel({ dossier }: { dossier?: GoalDossier }) {
  if (!dossier) return null;
  const hasAny =
    dossier.verified_facts.length > 0 ||
    dossier.failed_approaches.length > 0 ||
    dossier.artifacts.length > 0 ||
    Boolean(dossier.next_action);
  if (!hasAny) return null;
  return <details className="work-dossier">
    <summary>
      Dossier · {dossier.runs_count} burst{dossier.runs_count === 1 ? '' : 's'}
      {dossier.verified_facts.length ? ` · ${dossier.verified_facts.length} facts` : ''}
      {dossier.artifacts.length ? ` · ${dossier.artifacts.length} artifacts` : ''}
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
  </details>;
}

export function Work({ session, jobSession = session, canJump, onJump, onCoachDraft }: {
  session?: string; jobSession?: string; canJump: (id: number) => boolean; onJump: (id: number) => void; onCoachDraft: (text: string) => void;
}) {
  const jobsPath = jobSession ? '/v1/sessions/' + encodeURIComponent(jobSession) + '/jobs' : '';
  const [section, setSection] = useState<(typeof workSections)[number]['id']>('mission');
  const tabsId = useId();
  const [goals, setGoals] = useState<Goal[]>([]);
  const [goalFilter, setGoalFilter] = useState<'active' | 'paused' | 'completed' | 'all'>('active');
  const [taskData, setTaskData] = useState({ session, items: [] as Task[] });
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [failures, setFailures] = useState<string[]>([]);
  const [readySources, setReadySources] = useState<ReadonlySet<string>>(() => new Set());
  const [title, setTitle] = useState('');
  const [domain, setDomain] = useState('general');
  const [priority, setPriority] = useState(2);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [cards, setCards] = useState<BoardCard[]>([]);
  const [jobData, setJobData] = useState({ path: jobsPath, items: [] as Job[] });
  const [autonomy, setAutonomy] = useState<CognitionState['autonomy'] | null>(null);
  const autonomyRevision = useRef(0);
  const [autodream, setAutodream] = useState<AutoDreamState | null>(null);
  const [subagents, setSubagents] = useState<SubagentsState | null>(null);
  const [boardState, setBoardState] = useState<AutonomyBoardState | null>(null);
  const [plans, setPlans] = useState<WorkPlan[]>([]);
  const [planBusy, setPlanBusy] = useState('');
  const [planNotice, setPlanNotice] = useState('');
  const [boardTitle, setBoardTitle] = useState('');
  const [boardBot, setBoardBot] = useState('');
  const [answerDrafts, setAnswerDrafts] = useState<Record<string, string>>({});
  const boardMoves = usePendingWorkActions();
  const pendingBoardMoves = boardMoves.pending;
  const actions = usePendingWorkActions();
  const latestWorkerAction = useRef(new Map<string, 'steer' | 'abort'>());
  const [newBotName, setNewBotName] = useState('');
  const [newBotSpec, setNewBotSpec] = useState('');
  const [efficiency, setEfficiency] = useState<EfficiencyState | null>(null);
  const [digest, setDigest] = useState<DecisionDigest | null>(null);
  const grantRevision = useRef(0);
  const [autoBusy, setAutoBusy] = useState(false);
  const [autoNotice, setAutoNotice] = useState('');
  const [dispatchTask, setDispatchTask] = useState('');
  const [dispatchRole, setDispatchRole] = useState('autonomous_worker');
  const [dispatchBusy, setDispatchBusy] = useState(false);
  const [steerDrafts, setSteerDrafts] = useState<Record<string, string>>({});
  const [project, setProject] = useState('');
  const [sources, setSources] = useState('');
  const [instruction, setInstruction] = useState('');
  const [jobMode, setJobMode] = useState('discover');
  const [queueing, setQueueing] = useState(false);
  const [jobNotice, setJobNotice] = useState('');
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
        try {
          const signal = AbortSignal.any([closed, AbortSignal.timeout(6000)]);
          const data = await workRequest<T>(path, { signal });
          if (closed.aborted) return;
          apply(data);
          setFailures(current => current.includes(label) ? current.filter(source => source !== label) : current);
        } catch {
          if (closed.aborted) return;
          setFailures(current => current.includes(label) ? current : [...current, label]);
        }
        setReadySources(current => current.has(label) ? current : new Set(current).add(label));
        timers.set(label, setTimeout(poll, 4000));
      }
      void poll();
    }

    const query = session ? '?session_id=' + encodeURIComponent(session) : '';
    watch<{ goals: Goal[] }>('Goals', '/v1/memory/goals', data => setGoals(workRows(data.goals)));
    watch<{ running: Task[]; recent: Task[] }>('Chat tasks', '/v1/live/tasks' + query, data => {
      setTaskData({ session, items: [...data.running, ...data.recent].filter(task => !task.goal_id) });
    });
    watch<{ workflows: Workflow[] }>('Workflows', '/v1/workflows', data => setWorkflows(workRows(data.workflows)));
    if (jobsPath) {
      watch<{ jobs: Job[] }>('Background jobs', jobsPath, data => setJobData({ path: jobsPath, items: workRows(data.jobs).slice().reverse() }));
    } else {
      setFailures(current => current.includes('Background jobs') ? current.filter(source => source !== 'Background jobs') : current);
    }
    watch<{ columns: Record<string, BoardCard[]> }>('Task board', '/v1/board', data => setCards(Object.values(data.columns).flat()));
    watch<CognitionState>('Autonomy settings', '/v1/cognition/state', data => {
      if (autonomyAtStart === autonomyRevision.current) setAutonomy(data.autonomy ?? null);
    });
    watch<AutoDreamState>('AutoDream', '/v1/cognition/autodream', setAutodream);
    watch<SubagentsState>('Live workers', '/v1/autonomy/subagents', setSubagents);
    watch<EfficiencyState>('Resource metrics', '/v1/system/efficiency', setEfficiency);
    watch<DecisionDigest>('Decision digest', '/v1/autonomy/digest', data => {
      setDigest(current => grantsAtStart === grantRevision.current ? data : {
        ...data, standing_grants: current?.standing_grants,
      });
    });
    watch<AutonomyBoardState>('Specialist queue', '/v1/autonomy/board', setBoardState);
    watch<{ plans: WorkPlan[] }>('Work plans', '/v1/autonomy/board/plans', data => {
      const next = workRows(data.plans);
      for (const plan of next) {
        if (!plan.source || !plan.item_states || !Array.isArray(plan.item_ids)) {
          throw new Error('Gateway returned an incomplete work plan');
        }
        if (workRows(plan.items).some(item => !Array.isArray(item.completion?.artifacts))) {
          throw new Error('Gateway returned an incomplete work plan step');
        }
      }
      setPlans(next);
    });
    return () => {
      controller.abort();
      for (const timer of timers.values()) clearTimeout(timer);
    };
  }, [session, jobsPath, refresh]);

  async function addGoal() {
    if (!title.trim() || saving) return;
    setSaving(true);
    setSaveError('');
    try {
      const { goal } = await workRequest<{ goal: Goal }>('/v1/memory/goals', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: title.trim(), domain, priority }),
      });
      setGoals(current => [goal, ...current.filter(item => item.goal_id !== goal.goal_id)]);
      setTitle('');
      setRefresh(n => n + 1);
    } catch (error) { setSaveError((error as Error).message); }
    finally { setSaving(false); }
  }

  async function setGoalStatus(goal: Goal, status: 'active' | 'paused' | 'completed') {
    const key = `goal:${goal.goal_id}`;
    if (!actions.begin(key)) return;
    setSaveError('');
    try {
      const { goal: updated } = await workRequest<{ goal: Goal }>('/v1/memory/goals', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          goal_id: goal.goal_id,
          title: goal.title,
          domain: goal.domain,
          priority: goal.priority,
          status,
          checkpoint: {
            ...(goal.checkpoint || {}),
            ...(status === 'active' ? { stagnant_streak: 0, needs_owner_decision: false } : {}),
          },
          notes: goal.notes || '',
        }),
      });
      setGoals(current => current.map(item => (item.goal_id === updated.goal_id ? updated : item)));
      setRefresh(n => n + 1);
    } catch (error) { setSaveError((error as Error).message); }
    finally { actions.finish(key); }
  }

  async function addBoardTask() {
    const draft = boardTitle;
    const title = draft.trim();
    if (!title || dispatchBusy || !actions.begin('queue-task')) return;
    setDispatchBusy(true);
    setAutoNotice('');
    try {
      const { items } = await workRequest<{ items?: BoardTaskItem[] }>('/v1/autonomy/board/items', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title, brief: title, for_bot: boardBot, priority: 1 }),
      });
      setRefresh(n => n + 1);
      if (!Array.isArray(items) || !items.some(item => item?.item_id && item.title === title)) {
        throw new Error('Gateway did not return a task receipt. Check the queue before retrying.');
      }
      setAutoNotice(`Queued "${title.slice(0, 60)}" for the dispatcher.`);
      setBoardTitle(current => current === draft ? '' : current);
    } catch (error) {
      setAutoNotice((error as Error).message);
    } finally {
      actions.finish('queue-task');
      setDispatchBusy(false);
    }
  }

  async function moveWorkPlan(id: string, move: 'run' | 'dismiss' | 'pause' | 'resume') {
    if (planBusy) return;
    setPlanBusy(id);
    setPlanNotice('');
    try {
      const { plan } = await workRequest<{ plan: WorkPlan }>(`/v1/autonomy/board/plans/${encodeURIComponent(id)}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ move }),
      });
      setPlans(current => current.map(p => p.id === id ? plan : p));
      setPlanNotice({ run: 'Approved and added to the task queue.', dismiss: 'Suggestion dismissed.',
        pause: 'Paused. Steps already running can finish.', resume: 'Plan resumed.' }[move]);
      setRefresh(n => n + 1);
    } catch (error) {
      setPlanNotice((error as Error).message);
    } finally {
      setPlanBusy('');
    }
  }

  async function moveBoardTask(itemId: string, move: string, text?: string) {
    if (!boardMoves.begin(itemId)) return;
    setAutoNotice('');
    try {
      const { item } = await workRequest<{ item: BoardTaskItem }>(`/v1/autonomy/board/items/${encodeURIComponent(itemId)}/move`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ move, text: text || '' }),
      });
      if (item) setBoardState(current => current && {
        ...current, items: current.items.map(previous => previous.item_id === itemId ? item : previous),
      });
      if (move === 'answer') {
        setAnswerDrafts(prev => ({ ...prev, [itemId]: '' }));
        setAutoNotice('Answered — worker resumed immediately.');
      }
      setRefresh(n => n + 1);
    } catch (error) {
      setAutoNotice((error as Error).message);
    } finally {
      boardMoves.finish(itemId);
    }
  }

  async function addSpecialistBot() {
    if (!newBotName.trim() || !newBotSpec.trim() || !actions.begin('new-specialist')) return;
    setAutoNotice('');
    try {
      await workRequest<{ ok: boolean }>('/v1/autonomy/workers', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: newBotName.trim(), specialty: newBotSpec.trim() }),
      });
      setAutoNotice(`Added specialist "${newBotName.trim()}" to Jaeger's roster.`);
      setNewBotName('');
      setNewBotSpec('');
      setRefresh(n => n + 1);
    } catch (error) {
      setAutoNotice((error as Error).message);
    } finally {
      actions.finish('new-specialist');
    }
  }

  async function cancelCheckBack(checkId: string) {
    const key = `check-back:${checkId}`;
    if (!actions.begin(key)) return;
    setAutoNotice('');
    try {
      await workRequest<{ ok: boolean }>(`/v1/autonomy/check-backs/${encodeURIComponent(checkId)}/cancel`, { method: 'POST' });
      setBoardState(current => current && {
        ...current, check_backs: current.check_backs.filter(check => check.check_id !== checkId),
      });
      setAutoNotice('Check-back cancelled.');
      setRefresh(n => n + 1);
    } catch (error) {
      setAutoNotice((error as Error).message);
    } finally {
      actions.finish(key);
    }
  }

  async function dispatchWorker(payload: { task?: string; goal_id?: string; card_id?: string; role?: string; priority?: number }, label?: string) {
    const key = 'dispatch-worker';
    if (!actions.begin(key)) return;
    setDispatchBusy(true);
    setAutoNotice('');
    try {
      const res = await workRequest<{ ok: boolean; agent_id?: string; goal_id?: string; message?: string }>(
        '/v1/autonomy/dispatch',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        },
      );
      if (typeof res.agent_id !== 'string' || !res.agent_id.trim()
        || (payload.goal_id && res.goal_id !== payload.goal_id)) {
        throw new Error('Gateway did not return a worker receipt.');
      }
      setAutoNotice(label ? `Dispatched ${res.agent_id} on "${label}".` : (res.message || `Worker ${res.agent_id} started.`));
      if (payload.task) setDispatchTask(current => current.trim() === payload.task ? '' : current);
      setRefresh(n => n + 1);
    } catch (error) {
      setAutoNotice((error as Error).message);
    } finally {
      actions.finish(key);
      setDispatchBusy(false);
    }
  }

  async function steerWorker(agentId: string, kind: 'steer' | 'abort') {
    const draft = steerDrafts[agentId] || '';
    const text = kind === 'abort' ? 'Stopped by owner from Work tab' : draft.trim();
    const key = `worker:${agentId}:${kind}`;
    if (!text || actions.isRunning(`worker:${agentId}:abort`) || !actions.begin(key)) return;
    latestWorkerAction.current.set(agentId, kind);
    setAutoNotice('');
    try {
      const result = await workRequest<{ cancelled?: boolean }>(`/v1/autonomy/subagents/${encodeURIComponent(agentId)}/message`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: text, kind }),
      });
      if (latestWorkerAction.current.get(agentId) !== kind) return;
      setAutoNotice(kind === 'abort' ? `Stop signal sent to ${agentId}.` : `Sent live steer message to ${agentId}.`);
      if (kind === 'steer') {
        setSteerDrafts(prev => prev[agentId] === draft ? { ...prev, [agentId]: '' } : prev);
      }
      if (result.cancelled) {
        setSubagents(current => {
          if (!current?.subagents.some(agent => agent.agent_id === agentId && agent.status === 'running')) return current;
          return {
            ...current,
            subagents: current.subagents.map(agent => agent.agent_id === agentId ? { ...agent, status: 'cancelled' } : agent),
            running_count: Math.max(0, current.running_count - 1),
          };
        });
      }
      setRefresh(n => n + 1);
    } catch (error) {
      if (latestWorkerAction.current.get(agentId) === kind) setAutoNotice((error as Error).message);
    } finally {
      if (latestWorkerAction.current.get(agentId) === kind) latestWorkerAction.current.delete(agentId);
      actions.finish(key);
    }
  }

  async function toggleGrant(grant: StandingGrant) {
    const key = 'standing-grant';
    if (autoBusy || !actions.begin(key)) return;
    const enabled = !grant.enabled;
    setAutoBusy(true);
    setAutoNotice('');
    try {
      const result = await workRequest<{ grant?: StandingGrant }>('/v1/autonomy/grants', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action: 'set_enabled',
          scope: grant.scope,
          enabled,
        }),
      });
      const confirmed = result.grant;
      if (confirmed?.scope !== grant.scope || confirmed.enabled !== enabled) {
        throw new Error('Gateway did not confirm the standing grant change.');
      }
      grantRevision.current++;
      setDigest(current => current ? {
        ...current,
        standing_grants: current.standing_grants?.map(entry => entry.scope === grant.scope ? confirmed : entry),
      } : current);
      setAutoNotice(`${grant.scope} ${enabled ? 'enabled' : 'paused'}.`);
      setRefresh(n => n + 1);
    } catch (error) {
      setAutoNotice((error as Error).message);
    } finally {
      actions.finish(key);
      setAutoBusy(false);
    }
  }

  async function updateAutonomy(patch: Record<string, unknown>, message?: string) {
    if (autoBusy || !actions.begin('autonomy-settings')) return;
    setAutoBusy(true);
    setAutoNotice('');
    try {
      const res = await workRequest<{ status?: CognitionState['autonomy']; triggered?: { summary?: string; acted?: boolean; reason?: string } }>(
        '/v1/cognition/autonomy',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(patch),
        },
      );
      if (res.status?.config) {
        autonomyRevision.current++;
        setAutonomy(res.status);
      }
      setRefresh(n => n + 1);
      if (patch.trigger_now) {
        if (!res.triggered) throw new Error('Gateway did not confirm the goal step.');
        setAutoNotice(res.triggered.summary || (res.triggered.acted ? 'Autonomous step completed.' : `Skipped: ${res.triggered.reason || 'nothing due'}`));
      } else {
        const config = res.status?.config;
        if (!config || Object.entries(patch).some(([key, value]) => config[key as keyof AutonomyConfig] !== value)) {
          throw new Error('Gateway did not confirm the requested autonomy settings.');
        }
        if (message) setAutoNotice(message);
      }
    } catch (error) { setAutoNotice((error as Error).message); }
    finally {
      actions.finish('autonomy-settings');
      setAutoBusy(false);
    }
  }

  async function runAutoDreamNow() {
    if (autoBusy) return;
    setAutoBusy(true);
    setAutoNotice('');
    try {
      const res = await workRequest<{ ok: boolean; summary?: string }>('/v1/cognition/autodream/run', { method: 'POST' });
      setAutoNotice(res.summary || 'AutoDream cycle completed.');
      setRefresh(n => n + 1);
    } catch (error) { setAutoNotice((error as Error).message); }
    finally { setAutoBusy(false); }
  }

  async function decideProposal(proposalId: string, decision: 'approve' | 'reject') {
    if (autoBusy) return;
    setAutoBusy(true);
    setAutoNotice('');
    try {
      await workRequest(`/v1/cognition/autodream/proposals/${encodeURIComponent(proposalId)}/${decision}`, { method: 'POST' });
      setAutoNotice(decision === 'approve' ? 'Skill proposal approved and saved.' : 'Skill proposal rejected.');
      setRefresh(n => n + 1);
    } catch (error) { setAutoNotice((error as Error).message); }
    finally { setAutoBusy(false); }
  }

  async function moveCard(card: BoardCard, column: 'todo' | 'in_progress' | 'done') {
    try {
      await workRequest(`/v1/board/cards/${encodeURIComponent(card.card_id)}/move`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ column }),
      });
      setRefresh(n => n + 1);
    } catch (error) { setSaveError((error as Error).message); }
  }

  async function queueProjectJob() {
    if (!jobsPath || queueing || !project.trim() || !sources.trim()) return;
    const action = jobMode === 'discover'
      ? 'Find existing project knowledge bases in the named sources. Return a source-linked index in chat, including any sources you could not access. Leave the originals untouched.'
      : instruction.trim();
    if (!action) return;
    const prompt = [project.trim(), 'Sources in scope: ' + sources.trim(), action].join('\n');
    setQueueing(true);
    setJobNotice('');
    try {
      const { job } = await workRequest<{ job: Job }>(jobsPath, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prompt, due_at: Date.now() / 1000 }),
      });
      setJobData(current => current.path === jobsPath
        ? { ...current, items: [job, ...current.items.filter(item => item.job_id !== job.job_id)] }
        : current);
      setJobNotice('Queued for the Gateway. Open Jobs & Review to follow progress.');
      setInstruction('');
      setRefresh(n => n + 1);
    } catch (error) { setJobNotice((error as Error).message); }
    finally { setQueueing(false); }
  }

  function chatLink(source?: Source) {
    const id = source?.message_id;
    return id && canJump(id) ? <button className="work-chat-link" type="button" onClick={() => onJump(id)}>Open in chat</button> : null;
  }

  const cfg = autonomy?.config;
  const activeGoalCount = goals.filter(g => g.status === 'active').length;
  const pausedGoalCount = goals.filter(g => g.status === 'paused').length;
  const completedGoalCount = goals.filter(g => g.status === 'completed').length;
  const visibleGoals = goalFilter === 'all' ? goals : goals.filter(g => g.status === goalFilter);
  const activeCards = cards.filter(c => c.column !== 'done');
  const pendingJobs = jobs.filter(j => j.status === 'pending' || j.status === 'running');
  const standalone = workflows.filter(item => !goals.some(goal => goal.goal_id === item.context?.goal_id));
  const liveAgents = subagents?.subagents || [];
  const runningWorkers = subagents?.running_count || 0;
  const dossiers = subagents?.dossiers || {};
  const workerInbox = subagents?.inbox || [];
  const needsDecisionCount = (digest?.needs_decision_cards?.length || 0) + (digest?.pending_approvals?.length || 0);
  const standingGrants = digest?.standing_grants || [];

  return <div className="work-view">
    <header className="work-hero">
      <div>
        <h1>Work &amp; Autonomy</h1>
        <p>Live subagent fleet, persistent goal dossiers, fair-share rotation, standing grants, and resource governance.</p>
      </div>
      <div className="work-actions">
        {cfg && (
          <button
            type="button"
            className="ghost"
            disabled={autoBusy}
            onClick={() => void updateAutonomy({ enabled: !cfg.enabled }, cfg.enabled ? 'Autonomy paused.' : 'Autonomy enabled.')}
          >
            {cfg.enabled ? <><Pause size={13} aria-hidden="true" /> Pause Engine</> : <><Play size={13} aria-hidden="true" /> Resume Engine</>}
          </button>
        )}
        <button
          type="button"
          className="ghost"
          disabled={autoBusy}
          onClick={() => void updateAutonomy({ trigger_now: true })}
        >
          <Zap size={13} aria-hidden="true" /> Step Goal Now
        </button>
        <button
          type="button"
          className="ghost"
          disabled={autoBusy}
          onClick={() => void runAutoDreamNow()}
        >
          <Sparkles size={13} aria-hidden="true" /> AutoDream
        </button>
      </div>
    </header>

    <section className="work-kpi-strip" aria-label="Live autonomy metrics">
      <div className="work-kpi">
        <div className="work-kpi-label"><Bot size={14} aria-hidden="true" /> Subagent Fleet</div>
        <div className="work-kpi-val">
          <span className={`work-dot${runningWorkers > 0 ? ' live' : ''}`} aria-hidden="true" />
          {runningWorkers} active
        </div>
        <div className="work-kpi-sub">{liveAgents.length} recent · max 4 concurrent</div>
      </div>

      <div className="work-kpi">
        <div className="work-kpi-label"><Activity size={14} aria-hidden="true" /> Runs This Hour</div>
        <div className="work-kpi-val">
          {autonomy?.actions_last_hour ?? 0} of {cfg?.max_actions_per_hour ?? 10} / hr
        </div>
        <div className="work-kpi-sub">
          {cfg?.enabled
            ? (autonomy?.next_eligible_in_s
                ? `Next burst in ${Math.ceil(autonomy.next_eligible_in_s / 60)}m`
                : `Every ${Math.max(1, Math.round((cfg.cooldown_s || 300) / 60))}m · ready now`)
            : 'Paused'}
          {digest?.completed_count_24h ? ` · ${digest.completed_count_24h} in 24h` : ''}
        </div>
      </div>

      <div className="work-kpi">
        <div className="work-kpi-label"><Target size={14} aria-hidden="true" /> Active Workload</div>
        <div className="work-kpi-val">{activeGoalCount} goals · {activeCards.length} tasks</div>
        <div className="work-kpi-sub">
          {needsDecisionCount > 0 ? `${needsDecisionCount} awaiting your decision` : 'All queues unblocked'}
        </div>
      </div>

      <div className="work-kpi">
        <div className="work-kpi-label"><Cpu size={14} aria-hidden="true" /> JEV &amp; Resources</div>
        <div className="work-kpi-val">
          {efficiency?.jev_active ? 'JEV Hybrid' : (efficiency?.routing_mode || 'Manual')}
          {efficiency?.ram_used_pct ? ` · ${Math.round(efficiency.ram_used_pct)}% RAM` : ''}
        </div>
        <div className="work-kpi-sub">
          ${(efficiency?.cloud_spend_24h_usd ?? 0).toFixed(2)} 24h · {efficiency?.local_share_pct ?? 0}% local · {efficiency?.fleet_hosts_enabled ?? 0} SSH hosts
        </div>
      </div>
    </section>

    {autoNotice && <p className="work-banner" role="status">{autoNotice}</p>}
    {readySources.size === 0 && <p role="status">Loading live workspace…</p>}
    {!!failures.length && <div className="work-notice" role="status">
      {failures.join(', ')} unavailable. <button className="ghost" onClick={() => setRefresh(n => n + 1)}>Refresh</button>
    </div>}

    <nav className="work-nav" role="tablist" aria-label="Work sections" onKeyDown={event => {
      const current = workSections.findIndex(tab => tab.id === section);
      const count = workSections.length;
      const positions: Record<string, number | undefined> = {
        ArrowLeft: (current + count - 1) % count, ArrowRight: (current + 1) % count, Home: 0, End: count - 1,
      };
      const next = positions[event.key];
      if (typeof next !== 'number') return;
      event.preventDefault();
      setSection(workSections[next].id);
      event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
    }}>
      {workSections.map(({ id, label, icon: Icon }) => {
        const count = { mission: runningWorkers, autonomy: needsDecisionCount, jobs: pendingJobs.length }[id];
        return <button key={id} id={`${tabsId}-${id}`} type="button" role="tab" aria-selected={section === id}
          aria-controls={`${tabsId}-panel`} tabIndex={section === id ? 0 : -1}
          className={`work-nav-tab${section === id ? ' on' : ''}`} onClick={() => setSection(id)}>
          <Icon size={14} aria-hidden="true" /> {label}
          {count > 0 ? <span className="work-badge" aria-hidden="true">{count}</span> : null}
        </button>;
      })}
    </nav>

    <div role="tabpanel" id={`${tabsId}-panel`} aria-labelledby={`${tabsId}-${section}`}>
    {section === 'mission' && <>
      <section className="work-card work-fleet work-plans" aria-labelledby="work-plan-title">
        <div className="work-section-head">
          <h2 id="work-plan-title"><ListChecks size={17} aria-hidden="true" /> Work plans</h2>
          <span className="work-pill">{plans.filter(p => p.state === 'suggested').length} suggested</span>
        </div>
        {planNotice && <p className="work-notice" role="status">{planNotice}</p>}
        <p className="work-plan-help">Review the steps, outputs and checks before approving a plan. Suggested work cannot start on its own.</p>
        {!readySources.has('Work plans') && <p>Loading work plans…</p>}
        {failures.includes('Work plans') && <p>Work plans could not be refreshed.</p>}
        {readySources.has('Work plans') && !failures.includes('Work plans') && !plans.some(p => p.state !== 'dismissed') && <p>No work plans to review yet.</p>}
        {plans.filter(p => p.state !== 'dismissed').map(plan => (
          <details key={plan.id} className="work-card work-plan-detail">
            <summary className="work-card-sum">
              <span className="work-card-title">{plan.title}</span><Status value={plan.state} />
            </summary>
            <p>{plan.reason}</p>
            {plan.source.excerpt && <p className="work-plan-help">
              {plan.source.kind === 'requested' ? 'Requested in chat' : 'Inferred from chat'} · message {plan.source.message_id}
              <br />{plan.source.excerpt}
              {' '}{chatLink(plan.source)}
            </p>}
            <ol className="work-plan-steps">
              {plan.items.map((item, index) => <li key={item.key}>
                <div><strong>{item.title}</strong>{plan.item_states[plan.item_ids[index]] ? <>
                  {' '}<Status value={plan.item_states[plan.item_ids[index]]} />
                </> : null}</div>
                <div>{item.brief}</div>
                {!!item.needs?.length && <small>After {item.needs.map(key => plan.items.find(i => i.key === key)?.title || key).join(', ')}</small>}
                <div>Output {item.completion.artifacts.map(path => <code key={path}>{path}</code>)}</div>
                {item.completion.checks?.length ? <ul>
                  {item.completion.checks.map((check, i) => <li key={i}>
                    Verify <code>{check.path}{check.pointer}</code> equals <code>{JSON.stringify(check.equals)}</code>
                  </li>)}
                </ul> : <small>Gateway checks the file, not the accuracy of its contents.</small>}
              </li>)}
            </ol>
            <div className="work-actions" aria-busy={planBusy === plan.id}>
              {plan.state === 'suggested' && <>
                <button disabled={!!planBusy} onClick={() => void moveWorkPlan(plan.id, 'run')}>Approve &amp; queue</button>
                <button disabled={!!planBusy} onClick={() => void moveWorkPlan(plan.id, 'dismiss')}>Dismiss suggestion</button>
              </>}
              {(plan.state === 'active' || (plan.state === 'blocked' && Object.values(plan.item_states || {}).some(s => !['done', 'failed', 'cancelled'].includes(s)))) && (
                <button disabled={!!planBusy} onClick={() => void moveWorkPlan(plan.id, 'pause')}>Pause new steps</button>
              )}
              {plan.state === 'paused' && <button disabled={!!planBusy} onClick={() => void moveWorkPlan(plan.id, 'resume')}>Resume plan</button>}
            </div>
          </details>
        ))}
      </section>
      <section className="work-card work-fleet" aria-labelledby="work-board-title">
        <div className="work-section-head">
          <h2 id="work-board-title"><ListChecks size={17} aria-hidden="true" /> Specialist Team &amp; Live Task Queue</h2>
          <span className="work-pill">Event-driven · auto-continue · check-back</span>
        </div>

        {(boardState?.workers?.length ?? 0) > 0 && (
          <div className="work-roster-strip">
            {boardState!.workers.map(bot => (
              <div key={bot.bot_id} className={`work-bot-chip${bot.busy ? ' busy' : ''}`} title={bot.specialty}>
                <span className={`work-dot${bot.busy ? ' live' : ''}`} aria-hidden="true" />
                <strong>{bot.name}</strong>
                <span className="work-bot-spec">{bot.busy ? 'Working' : bot.specialty.split(',')[0]}</span>
              </div>
            ))}
          </div>
        )}

        <form
          className="work-dispatch-bar"
          onSubmit={e => {
            e.preventDefault();
            void addBoardTask();
          }}
        >
          <input
            aria-label="Add task to live queue"
            placeholder="Add a concrete task — dispatches immediately to a free specialist (no 5m wait)…"
            value={boardTitle}
            onChange={e => setBoardTitle(e.target.value)}
            maxLength={300}
          />
          <select aria-label="Assign specialist" value={boardBot} onChange={e => setBoardBot(e.target.value)}>
            <option value="">Auto specialist</option>
            {(boardState?.workers || []).map(bot => (
              <option key={bot.bot_id} value={bot.bot_id}>{bot.name}</option>
            ))}
          </select>
          <button type="submit" className="ghost" disabled={dispatchBusy || !boardTitle.trim()}>
            <Rocket size={13} aria-hidden="true" /> Queue &amp; Run
          </button>
        </form>

        {(() => {
          const allItems = boardState?.items || [];
          const needsYou = allItems.filter(it => it.state === 'needs_person');
          const openItems = allItems.filter(it => it.state === 'working' || it.state === 'ready' || it.state === 'waiting');
          const settledItems = allItems.filter(it => it.state === 'done' || it.state === 'failed' || it.state === 'cancelled');
          return (
            <>
              {needsYou.map(it => (
                <article key={it.item_id} className="work-queue-row needs-you">
                  <div className="work-queue-top">
                    <span className="work-status" data-status="needs_person">Needs you</span>
                    <strong>{it.title}</strong>
                    {it.holder ? <span className="work-pill">{it.holder}</span> : null}
                  </div>
                  {it.question && <p className="work-queue-note">{it.question}</p>}
                  <form
                    className="work-steer-bar"
                    onSubmit={e => {
                      e.preventDefault();
                      if ((answerDrafts[it.item_id] || '').trim()) void moveBoardTask(it.item_id, 'answer', answerDrafts[it.item_id]);
                    }}
                  >
                    <input
                      aria-label={`Answer ${it.title}`}
                      placeholder="Reply to unblock and resume this worker immediately…"
                      value={answerDrafts[it.item_id] || ''}
                      onChange={e => setAnswerDrafts(prev => ({ ...prev, [it.item_id]: e.target.value }))}
                    />
                    <button type="submit" className="work-mini-btn" disabled={pendingBoardMoves.has(it.item_id) || !(answerDrafts[it.item_id] || '').trim()}>
                      <Send size={11} aria-hidden="true" /> Answer &amp; Resume
                    </button>
                    <button type="button" className="work-mini-btn" disabled={pendingBoardMoves.has(it.item_id)} onClick={() => void moveBoardTask(it.item_id, 'cancel')}>Cancel</button>
                  </form>
                </article>
              ))}

              {openItems.length > 0 && (
                <div className="work-queue-list">
                  {openItems.map(it => (
                    <div key={it.item_id} className={`work-queue-row${it.state === 'working' && !it.later_at ? ' live' : ''}`}>
                      <div className="work-queue-top">
                        <span className="work-status" data-status={it.state}>{it.human_status || it.state}</span>
                        <strong>{it.title}</strong>
                        {it.for_bot && !it.holder ? <span className="work-pill">{it.for_bot}</span> : null}
                        {(it.needs?.length ?? 0) > 0 && it.state === 'waiting' ? <span className="work-pill">waiting on {it.needs!.length}</span> : null}
                        <div className="work-actions" style={{ marginInlineStart: 'auto' }}>
                          <button type="button" className="work-mini-btn" disabled={pendingBoardMoves.has(it.item_id)} onClick={() => void moveBoardTask(it.item_id, 'done', 'Marked done by owner')}>Done</button>
                          <button type="button" className="work-mini-btn" disabled={pendingBoardMoves.has(it.item_id)} onClick={() => void moveBoardTask(it.item_id, 'cancel')}>Stop</button>
                        </div>
                      </div>
                      {it.later_note && <p className="work-queue-note">Check-back note: {it.later_note}</p>}
                    </div>
                  ))}
                </div>
              )}

              {!boardState && !failures.includes('Specialist queue') && <p className="work-empty">Loading the specialist queue…</p>}
              {boardState && !failures.includes('Specialist queue') && openItems.length === 0 && needsYou.length === 0 && (
                <p className="work-empty" style={{ margin: '4px 0 6px' }}>
                  Queue is clear. Add a task above or tell Jaeger in chat to split a project across specialists.
                </p>
              )}

              {settledItems.length > 0 && (
                <details className="work-subblock" style={{ marginTop: 8 }}>
                  <summary>Settled tasks ({settledItems.length})</summary>
                  <div className="work-queue-list" style={{ marginTop: 6 }}>
                    {settledItems.slice(0, 12).map(it => (
                      <div key={it.item_id} className="work-queue-row">
                        <div className="work-queue-top">
                          <span className="work-status" data-status={it.state}>{it.human_status || it.state}</span>
                          <strong>{it.title}</strong>
                          <button type="button" className="work-mini-btn" disabled={pendingBoardMoves.has(it.item_id)} style={{ marginInlineStart: 'auto' }} onClick={() => void moveBoardTask(it.item_id, 'reopen')}>Reopen</button>
                        </div>
                        {it.result && <p className="work-queue-note">{it.result.slice(0, 260)}</p>}
                      </div>
                    ))}
                  </div>
                </details>
              )}
            </>
          );
        })()}

        {(boardState?.check_backs?.length ?? 0) > 0 && (
          <div className="work-subblock" style={{ marginTop: 8 }}>
            <div className="work-recent-label">Scheduled Check-Backs ({boardState!.check_backs.length})</div>
            {boardState!.check_backs.map(cb => (
              <div key={cb.check_id} className="work-queue-row">
                <div className="work-queue-top">
                  <span className="work-pill">{cb.when_text}</span>
                  <span>{cb.note}</span>
                  <button type="button" className="work-mini-btn" disabled={actions.pending.has(`check-back:${cb.check_id}`)} style={{ marginInlineStart: 'auto' }} onClick={() => void cancelCheckBack(cb.check_id)}>Cancel</button>
                </div>
              </div>
            ))}
          </div>
        )}

        {(boardState?.agent_messages?.length ?? 0) > 0 && (
          <details className="work-subblock" style={{ marginTop: 8 }}>
            <summary>Internal Agent-to-Agent Session ({boardState!.agent_messages!.length}) · kept out of Main Chat</summary>
            <ul className="work-activity-list" style={{ marginTop: 6 }}>
              {boardState!.agent_messages!.slice().reverse().slice(0, 15).map((m, i) => (
                <li key={m.id ?? i}>
                  <span className="work-pill">{m.metadata?.sender || m.metadata?.kind || 'agent'}</span>
                  <span className="work-act-text">{m.content.slice(0, 260)}</span>
                  <span className="work-act-time">{relTime(m.created_at)}</span>
                </li>
              ))}
            </ul>
          </details>
        )}

        <details className="work-subblock" style={{ marginTop: 8 }}>
          <summary>+ Add custom specialist to roster</summary>
          <form
            className="work-dispatch-bar"
            style={{ marginTop: 8 }}
            onSubmit={e => { e.preventDefault(); void addSpecialistBot(); }}
          >
            <input aria-label="Specialist name" placeholder="Name (e.g. Video Engineer)" value={newBotName} onChange={e => setNewBotName(e.target.value)} maxLength={60} disabled={actions.pending.has('new-specialist')} />
            <input aria-label="Specialist specialty" placeholder="Specialty (e.g. Wan 2.1, LTX-2.5 & ComfyUI renders)" value={newBotSpec} onChange={e => setNewBotSpec(e.target.value)} maxLength={200} disabled={actions.pending.has('new-specialist')} />
            <button type="submit" className="ghost" disabled={actions.pending.has('new-specialist') || !newBotName.trim() || !newBotSpec.trim()}>
              {actions.pending.has('new-specialist') ? 'Adding Specialist…' : 'Add Specialist'}
            </button>
          </form>
        </details>
      </section>

      <section className="work-card work-fleet" aria-labelledby="work-fleet-title">
        <div className="work-section-head">
          <h2 id="work-fleet-title"><Bot size={17} aria-hidden="true" /> Live Subagent Workers ({runningWorkers} running · {liveAgents.length} recent)</h2>
          <span className="work-pill">Continuous fleet · live steering</span>
        </div>

        <form
          className="work-dispatch-bar"
          onSubmit={e => {
            e.preventDefault();
            if (dispatchTask.trim()) void dispatchWorker({ task: dispatchTask.trim(), role: dispatchRole, priority: 1 }, dispatchTask.trim().slice(0, 50));
          }}
        >
          <input
            aria-label="Dispatch worker mission"
            placeholder="Spin up a background worker now (e.g. Run LTX-2.5 calibration on Mac Studio & report FPS)…"
            value={dispatchTask}
            onChange={e => setDispatchTask(e.target.value)}
            maxLength={4000}
          />
          <select aria-label="Worker role" value={dispatchRole} onChange={e => setDispatchRole(e.target.value)}>
            <option value="autonomous_worker">Auto Worker</option>
            {(boardState?.workers || []).map(bot => (
              <option key={bot.bot_id} value={bot.bot_id}>{bot.name}</option>
            ))}
          </select>
          <button type="submit" className="ghost" disabled={dispatchBusy || !dispatchTask.trim()}>
            <Rocket size={13} aria-hidden="true" /> {dispatchBusy ? 'Launching…' : 'Dispatch Worker'}
          </button>
        </form>

        {!subagents && !failures.includes('Live workers') && <p className="work-empty">Loading live workers…</p>}
        {liveAgents.length === 0 ? subagents && !failures.includes('Live workers') && (
          <p className="work-empty" style={{ margin: '8px 0 2px' }}>
            No workers spawned yet since Gateway boot. Click <strong>Run Worker</strong> on any Goal or Board card below, or dispatch one above.
          </p>
        ) : (
          <>
            {liveAgents.filter(a => a.status === 'running').length > 0 && (
              <div className="work-fleet-grid">
                {liveAgents.filter(a => a.status === 'running').map(agent => (
                  <article key={agent.agent_id} className="work-worker running">
                    <header>
                      <span className="work-dot live" aria-hidden="true" />
                      <strong className="work-worker-title">{humanWorkerTitle(agent)}</strong>
                      <Status value="running" />
                    </header>
                    <div className="work-meta">
                      <span>
                        {agent.role.replaceAll('_', ' ')} · <code>{shortAgentTag(agent.agent_id)}</code> · started {relTime(agent.started_at)}
                      </span>
                    </div>
                    <form
                      className="work-steer-bar"
                      onSubmit={e => { e.preventDefault(); void steerWorker(agent.agent_id, 'steer'); }}
                    >
                      <input
                        aria-label={`Steer ${agent.agent_id}`}
                        placeholder="Send live mid-run instruction to this worker…"
                        value={steerDrafts[agent.agent_id] || ''}
                        onChange={e => setSteerDrafts(prev => ({ ...prev, [agent.agent_id]: e.target.value }))}
                      />
                      <button type="submit" className="work-mini-btn" disabled={actions.pending.has(`worker:${agent.agent_id}:steer`) || actions.pending.has(`worker:${agent.agent_id}:abort`) || !(steerDrafts[agent.agent_id] || '').trim()}>
                        <Send size={11} aria-hidden="true" /> Steer
                      </button>
                      <button type="button" className="work-mini-btn" disabled={actions.pending.has(`worker:${agent.agent_id}:abort`)} onClick={() => void steerWorker(agent.agent_id, 'abort')}>
                        <Square size={11} aria-hidden="true" /> Stop
                      </button>
                    </form>
                  </article>
                ))}
              </div>
            )}

            {liveAgents.filter(a => a.status !== 'running').length > 0 && (
              <div className="work-recent-runs">
                <div className="work-recent-label">Recent Worker Runs ({liveAgents.filter(a => a.status !== 'running').length})</div>
                {liveAgents.filter(a => a.status !== 'running').slice(0, 6).map(agent => (
                  <details key={agent.agent_id} className="work-run-row">
                    <summary>
                      <span className={`work-dot${agent.status === 'completed' ? ' live' : ''}`} aria-hidden="true" />
                      <span className="work-run-title">{humanWorkerTitle(agent)}</span>
                      <span className="work-pill">{agent.role.replaceAll('_', ' ')}</span>
                      {agent.steps ? <span className="work-act-time">{agent.steps} steps</span> : null}
                      <span className="work-act-time">{relTime(agent.finished_at || agent.started_at)}</span>
                      <Status value={agent.status} />
                    </summary>
                    <div className="work-run-detail">
                      {agent.summary && <p>{agent.summary}</p>}
                      {agent.error && <p className="work-flag">{agent.error}</p>}
                      {!agent.summary && !agent.error && <p className="work-empty">No detailed output recorded.</p>}
                    </div>
                  </details>
                ))}
              </div>
            )}
          </>
        )}

        {workerInbox.length > 0 && (
          <details className="work-subblock">
            <summary>Worker messages &amp; inbox ({workerInbox.length})</summary>
            <ul className="work-activity-list">
              {workerInbox.slice().reverse().slice(0, 10).map(item => {
                const txt = item.payload?.message || item.payload?.result?.content || item.payload?.result?.verdict || '';
                return <li key={item.id}>
                  <span className="work-pill">{item.sender}</span>
                  <span className="work-act-text">{String(txt).slice(0, 220)}</span>
                  <span className="work-act-time">{relTime(item.created_at)}</span>
                </li>;
              })}
            </ul>
          </details>
        )}
      </section>

      <div className="work-grid">
        <section aria-labelledby="work-goals">
          <div className="work-section-head">
            <h2 id="work-goals"><Target size={18} aria-hidden="true" /> Persistent Goals</h2>
            <div className="work-tabs" role="tablist" aria-label="Filter goals">
              {([
                ['active', `Active (${activeGoalCount})`],
                ['paused', `Paused (${pausedGoalCount})`],
                ['completed', `Done (${completedGoalCount})`],
                ['all', `All (${goals.length})`],
              ] as const).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  role="tab"
                  aria-selected={goalFilter === key}
                  className={`work-tab${goalFilter === key ? ' on' : ''}`}
                  onClick={() => setGoalFilter(key)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
          <form className="work-add" onSubmit={event => { event.preventDefault(); void addGoal(); }}>
            <input value={title} onChange={event => setTitle(event.target.value)} maxLength={400} placeholder="Add a persistent autonomous goal…" aria-label="Goal outcome" />
            <select value={domain} onChange={event => setDomain(event.target.value)} aria-label="Goal domain">
              <option value="general">General</option>
              <option value="engineering">Engineering</option>
              <option value="personal">Personal</option>
              <option value="youtube">YouTube</option>
              <option value="business">Business</option>
              <option value="minecraft">Minecraft</option>
            </select>
            <select value={String(priority)} onChange={event => setPriority(Number(event.target.value))} aria-label="Goal priority">
              <option value="1">P1 High</option>
              <option value="2">P2 Normal</option>
              <option value="3">P3 Low</option>
            </select>
            <button className="ghost" type="submit" disabled={!title.trim() || saving}>{saving ? 'Saving…' : 'Add goal'}</button>
          </form>
          {saveError && <p role="alert">{saveError}</p>}
          {readySources.has('Goals') && !visibleGoals.length && !failures.includes('Goals') && (
            <p className="work-empty">No {goalFilter === 'all' ? '' : `${goalFilter} `}goals yet. Add one above or use <code>/goal</code> in chat.</p>
          )}
          {visibleGoals.map(goal => <article className="work-card" key={goal.goal_id}>
            <header>
              <span className="work-prio" data-prio={goal.priority}>P{goal.priority}</span>
              <h3>{goal.title}</h3>
              <Status value={goal.status} />
            </header>
            <div className="work-meta">
              <span>
                {goal.domain}
                {goal.checkpoint?.source === 'auto_promoted' ? ' · Old suggestion, not auto-queued' : ''}
                {goal.checkpoint?.last_auto_at ? ` · stepped ${relTime(goal.checkpoint.last_auto_at)}` : ''}
              </span>
              <div className="work-actions">
                {goal.status !== 'completed' && (
                  <button
                    type="button"
                    className="work-mini-btn work-run-btn"
                    disabled={dispatchBusy || actions.pending.has(`goal:${goal.goal_id}`)}
                    onClick={() => void dispatchWorker({ goal_id: goal.goal_id, priority: goal.priority }, goal.title.slice(0, 50))}
                  >
                    <Rocket size={11} aria-hidden="true" /> Run Worker
                  </button>
                )}
                {chatLink(goal.checkpoint)}
                {goal.status === 'active' ? (
                  <button type="button" className="work-mini-btn" disabled={actions.pending.has(`goal:${goal.goal_id}`)} onClick={() => void setGoalStatus(goal, 'paused')}>Pause</button>
                ) : (
                  <button type="button" className="work-mini-btn" disabled={actions.pending.has(`goal:${goal.goal_id}`)} onClick={() => void setGoalStatus(goal, 'active')}>Resume</button>
                )}
                {goal.status !== 'completed' && (
                  <button type="button" className="work-mini-btn" disabled={actions.pending.has(`goal:${goal.goal_id}`)} onClick={() => void setGoalStatus(goal, 'completed')}>
                    <Check size={12} aria-hidden="true" /> Done
                  </button>
                )}
              </div>
            </div>
            {goal.checkpoint?.needs_owner_decision && (
              <p className="work-flag">Needs your decision or a concrete write step in Chat.</p>
            )}
            {goal.notes && <p>{goal.notes}</p>}
            <DossierPanel dossier={dossiers[goal.goal_id]} />
            {workflows.filter(item => item.context?.goal_id === goal.goal_id).map(item => <WorkflowRow key={item.run_id} item={item} />)}
          </article>)}
        </section>

        <section aria-labelledby="work-tasks">
          <h2 id="work-tasks"><ListChecks size={18} aria-hidden="true" /> Work Board ({activeCards.length} open)</h2>
          {activeCards.map(card => <details key={card.card_id} className="work-card">
            <summary className="work-card-sum">
              {card.priority ? <span className="work-prio" data-prio={card.priority}>P{card.priority}</span> : null}
              <span className="work-card-title">{card.title}</span>
              <Status value={card.column} />
            </summary>
            {card.notes && <p style={{ whiteSpace: 'pre-wrap' }}>{card.notes}</p>}
            <DossierPanel dossier={dossiers[`card:${card.card_id}`]} />
            <div className="work-actions" style={{ marginTop: 8 }}>
              <button
                type="button"
                className="work-mini-btn work-run-btn"
                disabled={dispatchBusy}
                onClick={() => void dispatchWorker({ card_id: card.card_id, priority: card.priority || 1 }, card.title.slice(0, 50))}
              >
                <Rocket size={11} aria-hidden="true" /> Run Worker
              </button>
              {card.column !== 'in_progress' && (
                <button type="button" className="work-mini-btn" onClick={() => void moveCard(card, 'in_progress')}>In progress</button>
              )}
              <button type="button" className="work-mini-btn" onClick={() => void moveCard(card, 'done')}>
                <Check size={12} aria-hidden="true" /> Done
              </button>
            </div>
          </details>)}
          {['Task board', 'Chat tasks', 'Workflows'].every(source => readySources.has(source) && !failures.includes(source)) &&
            !activeCards.length && !tasks.length && !standalone.length && (
            <p className="work-empty">No open tasks or workflows yet.</p>
          )}
          {tasks.slice(0, 8).map(task => <article className="work-card work-task" key={task.request_id}>
            <header>
              <CircleDot size={14} aria-hidden="true" />
              <h3>{task.title}</h3>
              <Status value={task.status === 'completed' && task.verdict && task.verdict !== 'complete' ? task.verdict : task.status} />
            </header>
            {chatLink(task)}
          </article>)}
          {standalone.map(item => <div className="work-card" key={item.run_id}><WorkflowRow item={item} /></div>)}
        </section>
      </div>
    </>}

    {section === 'autonomy' && <>
      {cfg && <section className="work-card work-autonomy" aria-labelledby="autonomy-cadence-title">
        <div className="work-autonomy-head">
          <div className="work-autonomy-title">
            <Bot size={18} aria-hidden="true" />
            <h2 id="autonomy-cadence-title">Autonomy &amp; Fair-Share Cadence</h2>
            <Status value={cfg.enabled ? 'active' : 'paused'} />
          </div>
          <span className="work-pill">Weighted rotation · max 2 consecutive ticks/goal</span>
        </div>

        <div className="work-cadence-grid">
          <label className="work-field">
            <span>Auto-create goals &amp; tasks</span>
            <select
              aria-label="Goal auto-creation frequency"
              disabled={autoBusy}
              value={cfg.auto_goal_mode || 'balanced'}
              onChange={e => void updateAutonomy({ auto_goal_mode: e.target.value }, `Auto-goal mode set to ${e.target.value}.`)}
            >
              <option value="proactive">Proactive (5m cooldown · max 12)</option>
              <option value="balanced">Balanced (10m cooldown · max 8)</option>
              <option value="conservative">Conservative (30m cooldown · max 5)</option>
              <option value="manual">Manual only (/goal or Work tab)</option>
            </select>
          </label>
          <label className="work-field">
            <span>Goal step cooldown</span>
            <select
              aria-label="Autonomous step cooldown"
              disabled={autoBusy}
              value={String(Math.round(cfg.cooldown_s))}
              onChange={e => void updateAutonomy({ cooldown_s: Number(e.target.value) }, 'Step cooldown updated.')}
            >
              <option value="30">Continuous (30 sec)</option>
              <option value="60">Fast (1 min)</option>
              <option value="180">Every 3 min</option>
              <option value="300">Every 5 min</option>
              <option value="600">Every 10 min</option>
              <option value="900">Every 15 min</option>
              <option value="1800">Every 30 min</option>
              <option value="3600">Every 60 min</option>
            </select>
          </label>
          <label className="work-field">
            <span>Max bursts / hour</span>
            <select
              aria-label="Maximum autonomous actions per hour"
              disabled={autoBusy}
              value={String(cfg.max_actions_per_hour)}
              onChange={e => void updateAutonomy({ max_actions_per_hour: Number(e.target.value) }, 'Hourly action budget updated.')}
            >
              <option value="2">2 / hour</option>
              <option value="4">4 / hour</option>
              <option value="6">6 / hour</option>
              <option value="8">8 / hour</option>
              <option value="10">10 / hour</option>
              <option value="12">12 / hour</option>
              <option value="20">20 / hour</option>
              <option value="24">24 / hour</option>
              <option value="30">30 / hour (Zero-Downtime)</option>
            </select>
          </label>
          <label className="work-field">
            <span>AutoDream housekeeping</span>
            <select
              aria-label="AutoDream maintenance interval"
              disabled={autoBusy}
              value={String(Math.round(cfg.maintenance_interval_s || 7200))}
              onChange={e => void updateAutonomy({ maintenance_interval_s: Number(e.target.value) }, 'AutoDream interval updated.')}
            >
              <option value="3600">Every 1 hour</option>
              <option value="7200">Every 2 hours</option>
              <option value="14400">Every 4 hours</option>
              <option value="21600">Every 6 hours</option>
            </select>
          </label>
        </div>

        {(autodream?.pending_proposals?.length ?? 0) > 0 && <div className="work-subblock">
          <h3>Pending AutoDream Skill Proposals ({autodream!.pending_proposals!.length})</h3>
          {autodream!.pending_proposals!.map(prop => <div key={prop.proposal_id} className="work-proposal">
            <div>
              <strong>{prop.title}</strong> <span className="work-pill">{prop.slug}</span>
              <p>{prop.rationale}</p>
            </div>
            <div className="work-actions">
              <button type="button" className="ghost" disabled={autoBusy} onClick={() => void decideProposal(prop.proposal_id, 'approve')}>Approve</button>
              <button type="button" className="ghost" disabled={autoBusy} onClick={() => void decideProposal(prop.proposal_id, 'reject')}>Reject</button>
            </div>
          </div>)}
        </div>}
      </section>}

      <div className="work-grid">
        <WorkGrants grants={standingGrants} busy={autoBusy} onToggle={grant => void toggleGrant(grant)} />

        <section className="work-card" aria-labelledby="work-digest-title">
          <h2 id="work-digest-title"><Activity size={17} aria-hidden="true" /> Owner Decision Digest ({needsDecisionCount})</h2>
          {(digest?.needs_decision_cards?.length ?? 0) > 0 && (
            <div className="work-grant-list">
              {digest!.needs_decision_cards!.map(c => (
                <div key={c.card_id} className="work-proposal">
                  <div>
                    <strong>{c.title}</strong>
                    {c.notes && <p>{c.notes.slice(0, 180)}</p>}
                  </div>
                  <button
                    type="button"
                    className="work-mini-btn"
                    onClick={() => onCoachDraft(`Let's resolve this decision item: "${c.title}"`)}
                  >
                    Decide in Chat
                  </button>
                </div>
              ))}
            </div>
          )}
          {(digest?.needs_decision_cards?.length ?? 0) === 0 && (digest?.pending_approvals?.length ?? 0) === 0 && (
            <p className="work-empty">Nothing blocked on your approval right now.</p>
          )}
          {(autonomy?.recent_actions?.length ?? 0) > 0 && (
            <details className="work-subblock" open>
              <summary>Recent autonomous journal ({autonomy!.recent_actions.length})</summary>
              <ul className="work-activity-list">
                {autonomy!.recent_actions.slice(0, 14).map(act => <li key={act.action_id}>
                  <span className="work-pill">{act.kind.replaceAll('_', ' ')}</span>
                  <span className="work-act-text">{act.summary}</span>
                  <span className="work-act-time">{relTime(act.created_at)}</span>
                </li>)}
              </ul>
            </details>
          )}
        </section>
      </div>
    </>}

    {section === 'jobs' && <>
      <section className="work-card" aria-labelledby="project-work-title">
        <h2 id="project-work-title">Background Project Work</h2>
        <form className="work-add" onSubmit={event => { event.preventDefault(); void queueProjectJob(); }}>
          <input aria-label="Project" placeholder="Project name" value={project} maxLength={400} required onChange={e => setProject(e.target.value)} />
          <input aria-label="Sources in scope" placeholder="Sources, e.g. a project folder or Apple Notes folder" value={sources} maxLength={2000} required onChange={e => setSources(e.target.value)} />
          <select aria-label="Project action" value={jobMode} onChange={e => setJobMode(e.target.value)}>
            <option value="discover">Find project knowledge</option><option value="task">Run a project task</option>
          </select>
          {jobMode === 'task' && <input aria-label="Task instruction" placeholder="What should Jaeger deliver?" value={instruction} maxLength={12000} required onChange={e => setInstruction(e.target.value)} />}
          <button className="ghost" disabled={!jobsPath || queueing || !project.trim() || !sources.trim() || (jobMode === 'task' && !instruction.trim())}>Queue job</button>
        </form>
        {jobNotice && <p role="status">{jobNotice}</p>}
        {jobs.length > 0 && <details open={pendingJobs.length > 0}><summary>Scheduled &amp; background jobs ({pendingJobs.length} pending · {jobs.length} total)</summary>
          {jobs.slice(0, 15).map(job => <BackgroundJob key={job.job_id} job={job} />)}
        </details>}
      </section>

      <WorkReview onCoachDraft={onCoachDraft} sources={[
        ...goals.filter(g => g.status !== 'completed').map(goal => ({ kind: 'goal' as const, source_id: goal.goal_id, title: goal.title })),
        ...tasks.map(task => ({ kind: 'task' as const, source_id: task.request_id, title: task.title })),
        ...workflows.map(plan => ({ kind: 'plan' as const, source_id: plan.run_id, title: plan.name })),
      ]} />
    </>}
    </div>
  </div>;
}
