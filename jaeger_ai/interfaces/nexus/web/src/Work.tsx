import { useEffect, useState } from 'react';
import { Bot, Check, CircleDot, ListChecks, Pause, Play, Sparkles, Target } from 'lucide-react';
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
type BoardCard = { card_id: string; title: string; column: string; notes?: string; priority?: number };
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

async function workRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { ...init, cache: 'no-store' });
  const body = await response.json().catch(() => ({}));
  if (!response.ok || body.ok !== true) throw new Error(body.error || 'Gateway data unavailable');
  return body as T;
}

function Status({ value }: { value: string }) {
  return <span className="work-status" data-status={value}>{value.replaceAll('_', ' ')}</span>;
}

function relTime(ts?: number): string {
  if (!ts || !Number.isFinite(ts)) return '';
  const diff = Math.max(0, Math.round(Date.now() / 1000 - ts));
  if (diff < 60) return `${diff}s ago`;
  if (diff < 3600) return `${Math.round(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.round(diff / 3600)}h ago`;
  return `${Math.round(diff / 86400)}d ago`;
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

export function Work({ session, canJump, onJump, onCoachDraft }: {
  session?: string; canJump: (id: number) => boolean; onJump: (id: number) => void; onCoachDraft: (text: string) => void;
}) {
  const [goals, setGoals] = useState<Goal[]>([]);
  const [goalFilter, setGoalFilter] = useState<'active' | 'paused' | 'completed' | 'all'>('active');
  const [tasks, setTasks] = useState<Task[]>([]);
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [failures, setFailures] = useState<string[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [title, setTitle] = useState('');
  const [domain, setDomain] = useState('general');
  const [priority, setPriority] = useState(2);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [cards, setCards] = useState<BoardCard[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [autonomy, setAutonomy] = useState<CognitionState['autonomy'] | null>(null);
  const [autodream, setAutodream] = useState<AutoDreamState | null>(null);
  const [autoBusy, setAutoBusy] = useState(false);
  const [autoNotice, setAutoNotice] = useState('');
  const [project, setProject] = useState('');
  const [sources, setSources] = useState('');
  const [instruction, setInstruction] = useState('');
  const [jobMode, setJobMode] = useState('discover');
  const [queueing, setQueueing] = useState(false);
  const [jobNotice, setJobNotice] = useState('');
  const jobsPath = session ? '/v1/sessions/' + encodeURIComponent(session) + '/jobs' : '';
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const init = { signal: controller.signal };
    const query = session ? '?session_id=' + encodeURIComponent(session) : '';
    const poll = async () => {
      const [g, t, w, j, board, cog, dream] = await Promise.allSettled([
        workRequest<{ goals: Goal[] }>('/v1/memory/goals', init),
        workRequest<{ running: Task[]; recent: Task[] }>('/v1/live/tasks' + query, init),
        workRequest<{ workflows: Workflow[] }>('/v1/workflows', init),
        jobsPath ? workRequest<{ jobs: Job[] }>(jobsPath, init) : Promise.resolve({ jobs: [] as Job[] }),
        workRequest<{ columns: Record<string, BoardCard[]> }>('/v1/board', init),
        workRequest<CognitionState>('/v1/cognition/state', init),
        workRequest<AutoDreamState>('/v1/cognition/autodream', init),
      ]);
      if (controller.signal.aborted) return;
      if (g.status === 'fulfilled') setGoals(g.value.goals);
      if (t.status === 'fulfilled') setTasks([...t.value.running, ...t.value.recent].filter(task => !task.goal_id));
      if (w.status === 'fulfilled') setWorkflows(w.value.workflows);
      if (board.status === 'fulfilled') setCards(Object.values(board.value.columns).flat());
      if (j.status === 'fulfilled') setJobs(j.value.jobs.slice().reverse());
      if (cog.status === 'fulfilled') setAutonomy(cog.value.autonomy ?? null);
      if (dream.status === 'fulfilled') setAutodream(dream.value);
      setFailures([
        board.status === 'rejected' ? 'Task board' : '',
        g.status === 'rejected' ? 'Goals' : '',
        t.status === 'rejected' ? 'Chat tasks' : '',
        w.status === 'rejected' ? 'Workflows' : '',
        j.status === 'rejected' ? 'Background jobs' : '',
      ].filter(Boolean));
      setLoaded(true);
      timer = setTimeout(poll, 4000);
    };
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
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
  }

  async function updateAutonomy(patch: Record<string, unknown>, message?: string) {
    if (autoBusy) return;
    setAutoBusy(true);
    setAutoNotice('');
    try {
      const res = await workRequest<{ ok: boolean; autonomy?: CognitionState['autonomy']; triggered?: { summary?: string; acted?: boolean; reason?: string } }>(
        '/v1/cognition/autonomy',
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(patch),
        },
      );
      if (res.autonomy) setAutonomy(res.autonomy);
      if (res.triggered) {
        setAutoNotice(res.triggered.summary || (res.triggered.acted ? 'Autonomous step completed.' : `Skipped: ${res.triggered.reason || 'nothing due'}`));
      } else if (message) {
        setAutoNotice(message);
      }
      setRefresh(n => n + 1);
    } catch (error) { setAutoNotice((error as Error).message); }
    finally { setAutoBusy(false); }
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
      setJobs(current => [job, ...current.filter(item => item.job_id !== job.job_id)]);
      setJobNotice('Queued for the Gateway. Open Background jobs to follow progress.');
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

  return <div className="work-view">
    <header className="work-heading">
      <h1>Work</h1>
      <p>Persistent goals, autonomous cadence, AutoDream self-improvement, and background jobs.</p>
    </header>

    {cfg && <section className="work-card work-autonomy" aria-labelledby="autonomy-cadence-title">
      <div className="work-autonomy-head">
        <div className="work-autonomy-title">
          <Bot size={18} aria-hidden="true" />
          <h2 id="autonomy-cadence-title">Autonomy &amp; Goal Cadence</h2>
          <Status value={cfg.enabled ? 'active' : 'paused'} />
        </div>
        <div className="work-actions">
          <button
            type="button"
            className="ghost"
            disabled={autoBusy}
            onClick={() => void updateAutonomy({ enabled: !cfg.enabled }, cfg.enabled ? 'Autonomy paused.' : 'Autonomy enabled.')}
          >
            {cfg.enabled ? <><Pause size={13} aria-hidden="true" /> Pause</> : <><Play size={13} aria-hidden="true" /> Resume</>}
          </button>
          <button
            type="button"
            className="ghost"
            disabled={autoBusy}
            onClick={() => void updateAutonomy({ trigger_now: true })}
          >
            <Play size={13} aria-hidden="true" /> Step goal now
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
            <option value="300">Every 5 min</option>
            <option value="600">Every 10 min</option>
            <option value="900">Every 15 min</option>
            <option value="1800">Every 30 min</option>
            <option value="3600">Every 60 min</option>
          </select>
        </label>
        <label className="work-field">
          <span>Max actions / hour</span>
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
            <option value="12">12 / hour</option>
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

      <div className="work-meta work-stats-line">
        <span>Active goals: <strong>{activeGoalCount}</strong> / {cfg.max_active_goals || 8}</span>
        <span>Hourly budget: <strong>{autonomy?.actions_last_hour ?? 0}</strong> / {cfg.max_actions_per_hour}</span>
        <span>Next tick: <strong>{autonomy?.next_eligible_in_s ? `${Math.ceil(autonomy.next_eligible_in_s / 60)}m` : 'ready'}</strong></span>
        <span>Pending jobs: <strong>{pendingJobs.length}</strong></span>
      </div>
      {autoNotice && <p className="work-status-note" role="status">{autoNotice}</p>}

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

      {(autonomy?.recent_actions?.length ?? 0) > 0 && <details className="work-subblock">
        <summary>Recent autonomous log ({autonomy!.recent_actions.length})</summary>
        <ul className="work-activity-list">
          {autonomy!.recent_actions.map(act => <li key={act.action_id}>
            <span className="work-pill">{act.kind.replaceAll('_', ' ')}</span>
            <span className="work-act-text">{act.summary}</span>
            <span className="work-act-time">{relTime(act.created_at)}</span>
          </li>)}
        </ul>
      </details>}
    </section>}

    <section className="work-card" aria-labelledby="project-work-title">
      <h2 id="project-work-title">Background project work</h2>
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

    {!loaded && <p role="status">Loading work…</p>}
    {!!failures.length && <div className="work-notice" role="status">
      {failures.join(', ')} unavailable. <button className="ghost" onClick={() => setRefresh(n => n + 1)}>Refresh</button>
    </div>}

    <div className="work-grid">
      <section aria-labelledby="work-goals">
        <div className="work-section-head">
          <h2 id="work-goals"><Target size={18} aria-hidden="true" />Persistent Goals</h2>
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
          <input value={title} onChange={event => setTitle(event.target.value)} maxLength={400} placeholder="What should be true when it’s done?" aria-label="Goal outcome" />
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
        {loaded && !visibleGoals.length && !failures.includes('Goals') && (
          <p className="work-empty">No {goalFilter === 'all' ? '' : `${goalFilter} `}goals yet. Add one above or use <code>/goal</code> in chat.</p>
        )}
        {visibleGoals.map(goal => <article className="work-card" key={goal.goal_id}>
          <header>
            <h3>{goal.title}</h3>
            <Status value={goal.status} />
          </header>
          <div className="work-meta">
            <span>
              {goal.domain} · P{goal.priority}
              {goal.checkpoint?.source === 'auto_promoted' ? ' · Auto' : ''}
              {goal.checkpoint?.last_auto_at ? ` · stepped ${relTime(goal.checkpoint.last_auto_at)}` : ''}
            </span>
            <div className="work-actions">
              {chatLink(goal.checkpoint)}
              {goal.status === 'active' ? (
                <button type="button" className="work-mini-btn" onClick={() => void setGoalStatus(goal, 'paused')}>Pause</button>
              ) : (
                <button type="button" className="work-mini-btn" onClick={() => void setGoalStatus(goal, 'active')}>Resume</button>
              )}
              {goal.status !== 'completed' && (
                <button type="button" className="work-mini-btn" onClick={() => void setGoalStatus(goal, 'completed')}>
                  <Check size={12} aria-hidden="true" /> Done
                </button>
              )}
            </div>
          </div>
          {goal.checkpoint?.needs_owner_decision && (
            <p className="work-flag">Needs your decision or a concrete write step in Chat.</p>
          )}
          {goal.notes && <p>{goal.notes}</p>}
          {workflows.filter(item => item.context?.goal_id === goal.goal_id).map(item => <WorkflowRow key={item.run_id} item={item} />)}
        </article>)}
      </section>

      <section aria-labelledby="work-tasks">
        <h2 id="work-tasks"><ListChecks size={18} aria-hidden="true" />Tasks &amp; Board ({activeCards.length} open)</h2>
        {activeCards.map(card => <details key={card.card_id} className="work-card">
          <summary>
            <span>{card.title}</span>
            <Status value={card.column} />
          </summary>
          {card.notes && <p style={{ whiteSpace: 'pre-wrap' }}>{card.notes}</p>}
          <div className="work-actions" style={{ marginTop: 8 }}>
            {card.column !== 'in_progress' && (
              <button type="button" className="work-mini-btn" onClick={() => void moveCard(card, 'in_progress')}>In progress</button>
            )}
            <button type="button" className="work-mini-btn" onClick={() => void moveCard(card, 'done')}>
              <Check size={12} aria-hidden="true" /> Done
            </button>
          </div>
        </details>)}
        {loaded && !activeCards.length && !tasks.length && !standalone.length && failures.length === 0 && (
          <p className="work-empty">No open tasks or workflows yet.</p>
        )}
        {tasks.map(task => <article className="work-card work-task" key={task.request_id}>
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
  </div>;
}
