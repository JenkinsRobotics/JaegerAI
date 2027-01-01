import { BoardDisabled, dispatcherJobs, workRequest, workSources } from '../gateway/work.ts';
import {InterfaceMode} from '../shell/InterfaceMode.tsx';
import { useContext, useEffect, useState } from 'react';
import { type Goal, type Task, type Workflow, type Job, type BoardCard, type Source, type CognitionState, type AutoDreamState, type SubagentsState, type StandingGrant, type EfficiencyState, type DecisionDigest, type AutonomyBoardState } from './boardRecords.tsx';
export interface WorkProps {
  section: 'mission' | 'autonomy' | 'jobs';
  taskId?: string; taskFilter?: string; focusTask?: number;
  onOpenTask: (id: string, label: string) => void;
  session?: string; canJump: (id: number) => boolean; onJump: (id: number) => void; onCoachDraft: (text: string) => void;
}

function useBoardState({section, taskId, taskFilter, session, canJump, onJump, onCoachDraft}: WorkProps) {
  const advanced = useContext(InterfaceMode)?.mode === 'advanced';
  const queueOnly = !!taskId || taskFilter === 'dependencies' || taskFilter === 'failures' ||
    (!advanced && section === 'mission');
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
  const [subagents, setSubagents] = useState<SubagentsState | null>(null);
  const [boardState, setBoardState] = useState<AutonomyBoardState | null>(null);
  const [boardTitle, setBoardTitle] = useState('');
  const [boardBot, setBoardBot] = useState('');
  const [answerDrafts, setAnswerDrafts] = useState<Record<string, string>>({});
  const [newBotName, setNewBotName] = useState('');
  const [newBotSpec, setNewBotSpec] = useState('');
  const [efficiency, setEfficiency] = useState<EfficiencyState | null>(null);
  const [digest, setDigest] = useState<DecisionDigest | null>(null);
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
  const [jobsPath, setJobsPath] = useState('');
  const [boardStatus, setBoardStatus] = useState<'loading' | 'ready' | 'disabled' | 'error'>('loading');
  const [refresh, setRefresh] = useState(0);

  // Workspace cards have their own lifecycle. A slow workflow, jobs or
  // telemetry request must not block a settled board response or its refresh.
  useEffect(() => {
    if (queueOnly) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const board = await workRequest<{ columns: Record<string, BoardCard[]> }>('/v1/board', { signal: controller.signal });
        if (controller.signal.aborted) return;
        setCards(Object.values(board.columns).flat());
        setBoardStatus('ready');
      } catch (error) {
        if (controller.signal.aborted) return;
        setCards([]);
        setBoardStatus(error instanceof BoardDisabled ? 'disabled' : 'error');
      }
      timer = setTimeout(poll, 4000);
    };
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [refresh, queueOnly]);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const init = { signal: controller.signal };
    const query = session ? '?session_id=' + encodeURIComponent(session) : '';
    const poll = async () => {
      if (queueOnly) {
        try {
          const board = await workRequest<AutonomyBoardState>(workSources.board, init);
          if (controller.signal.aborted) return;
          setBoardState(board);
          setFailures([]);
        } catch {
          if (controller.signal.aborted) return;
          setBoardState(null);
          setFailures(['Specialist queue']);
        }
        setLoaded(true);
        timer = setTimeout(poll, 4000);
        return;
      }
      const [g, t, w, j, cog, dream, subs, eff, dig, dagBoard] = await Promise.allSettled([
        workRequest<{ goals: Goal[] }>(workSources.goals, init),
        workRequest<{ running: Task[]; recent: Task[] }>('/v1/live/tasks' + query, init),
        workRequest<{ workflows: Workflow[] }>('/v1/workflows', init),
        dispatcherJobs(init).then(async path => ({path, ...await workRequest<{jobs: Job[]}>(path, init)})),
        workRequest<CognitionState>('/v1/cognition/state', init),
        workRequest<AutoDreamState>('/v1/cognition/autodream', init),
        workRequest<SubagentsState>(workSources.agents, init),
        workRequest<EfficiencyState>('/v1/system/efficiency', init),
        workRequest<DecisionDigest>(workSources.digest, init),
        workRequest<AutonomyBoardState>(workSources.board, init),
      ]);
      if (controller.signal.aborted) return;
      if (g.status === 'fulfilled') setGoals(g.value.goals);
      if (t.status === 'fulfilled') setTasks([...t.value.running, ...t.value.recent].filter(task => !task.goal_id));
      if (w.status === 'fulfilled') setWorkflows(w.value.workflows);
      setJobsPath(j.status === 'fulfilled' ? j.value.path : '');
      setJobs(j.status === 'fulfilled' ? j.value.jobs.slice().reverse() : []);
      if (cog.status === 'fulfilled') setAutonomy(cog.value.autonomy ?? null);
      if (dream.status === 'fulfilled') setAutodream(dream.value);
      setSubagents(subs.status === 'fulfilled' ? subs.value : null);
      if (eff.status === 'fulfilled') setEfficiency(eff.value);
      if (dig.status === 'fulfilled') setDigest(dig.value);
      setBoardState(dagBoard.status === 'fulfilled' ? dagBoard.value : null);
      setFailures([
        dagBoard.status === 'rejected' ? 'Specialist queue' : '',
        subs.status === 'rejected' ? 'Worker status' : '',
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
  }, [session, refresh, queueOnly]);

  return {
    section, advanced, goals, setGoals, goalFilter, setGoalFilter,
    tasks, setTasks, workflows, setWorkflows,
    failures: !queueOnly && boardStatus === 'error' ? [...failures, 'Task board'] : failures,
    loaded, setLoaded, title, setTitle, domain, setDomain,
    priority, setPriority, saving, setSaving, saveError, setSaveError,
    cards, setCards, jobs, setJobs, autonomy, setAutonomy,
    autodream, setAutodream, subagents, setSubagents, boardState, setBoardState,
    boardTitle, setBoardTitle, boardBot, setBoardBot, answerDrafts, setAnswerDrafts,
    newBotName, setNewBotName, newBotSpec, setNewBotSpec, efficiency, setEfficiency,
    digest, setDigest, autoBusy, setAutoBusy, autoNotice, setAutoNotice,
    dispatchTask, setDispatchTask, dispatchRole, setDispatchRole, dispatchBusy, setDispatchBusy,
    steerDrafts, setSteerDrafts, project, setProject, sources, setSources,
    instruction, setInstruction, jobMode, setJobMode, queueing, setQueueing,
    jobNotice, setJobNotice, jobsPath, setJobsPath, disabledBoard: boardStatus === 'disabled', boardLoaded: boardStatus === 'ready',
    refresh, setRefresh, canJump, onJump, onCoachDraft, session,
  };
}

function missionActions(state: ReturnType<typeof useBoardState>) {
  const {
    goals, setGoals, title, setTitle, domain, priority,
    saving, setSaving, setSaveError, autonomy, subagents, boardTitle,
    setBoardTitle, boardBot, setAnswerDrafts, newBotName, setNewBotName, newBotSpec,
    setNewBotSpec, setAutoNotice, setDispatchTask, dispatchBusy, setDispatchBusy, steerDrafts,
    setSteerDrafts, setRefresh,
  } = state;
  async function addGoal() {
    if (!title.trim() || saving) return;
    setSaving(true);
    setSaveError('');
    try {
      const { goal } = await workRequest<{ goal: Goal }>(workSources.goals, {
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
      const { goal: updated } = await workRequest<{ goal: Goal }>(workSources.goals, {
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

  async function addBoardTask() {
    if (!boardTitle.trim() || dispatchBusy) return;
    setDispatchBusy(true);
    setAutoNotice('');
    try {
      await workRequest<{ ok: boolean }>('/v1/autonomy/board/items', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: boardTitle.trim(), brief: boardTitle.trim(), for_bot: boardBot, priority: 1 }),
      });
      setAutoNotice(`Queued "${boardTitle.trim().slice(0, 60)}" — dispatcher poked immediately.`);
      setBoardTitle('');
      setRefresh(n => n + 1);
    } catch (error) {
      setAutoNotice((error as Error).message);
    } finally {
      setDispatchBusy(false);
    }
  }

  async function moveBoardTask(itemId: string, move: string, text?: string) {
    setAutoNotice('');
    try {
      await workRequest<{ ok: boolean }>(`/v1/autonomy/board/items/${encodeURIComponent(itemId)}/move`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ move, text: text || '' }),
      });
      if (move === 'answer') {
        setAnswerDrafts(prev => ({ ...prev, [itemId]: '' }));
        setAutoNotice('Answered — worker resumed immediately.');
      }
      setRefresh(n => n + 1);
    } catch (error) {
      setAutoNotice((error as Error).message);
    }
  }

  async function addSpecialistBot() {
    if (!newBotName.trim() || !newBotSpec.trim()) return;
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
    }
  }

  async function cancelCheckBack(checkId: string) {
    try {
      await workRequest<{ ok: boolean }>(`/v1/autonomy/check-backs/${encodeURIComponent(checkId)}/cancel`, { method: 'POST' });
      setRefresh(n => n + 1);
    } catch (error) {
      setAutoNotice((error as Error).message);
    }
  }

  async function dispatchWorker(payload: { task?: string; goal_id?: string; card_id?: string; role?: string; priority?: number }, label?: string) {
    if (dispatchBusy) return;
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
      setAutoNotice(label ? `Dispatched ${res.agent_id || 'worker'} on "${label}".` : (res.message || `Worker ${res.agent_id || ''} started.`));
      if (payload.task) setDispatchTask('');
      setRefresh(n => n + 1);
    } catch (error) {
      setAutoNotice((error as Error).message);
    } finally {
      setDispatchBusy(false);
    }
  }

  async function steerWorker(agentId: string, kind: 'steer' | 'abort') {
    const text = kind === 'abort' ? 'Stopped by owner from Work tab' : (steerDrafts[agentId] || '').trim();
    if (!text) return;
    setAutoNotice('');
    try {
      await workRequest(`/v1/autonomy/subagents/${encodeURIComponent(agentId)}/message`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: text, kind }),
      });
      setAutoNotice(kind === 'abort' ? `Stop signal sent to ${agentId}.` : `Sent live steer message to ${agentId}.`);
      setSteerDrafts(prev => ({ ...prev, [agentId]: '' }));
      setRefresh(n => n + 1);
    } catch (error) {
      setAutoNotice((error as Error).message);
    }
  }

  return {
    addGoal, setGoalStatus, addBoardTask, moveBoardTask, addSpecialistBot, cancelCheckBack,
    dispatchWorker, steerWorker,
  };
}

export function useWork(props: WorkProps) {
  const state = useBoardState(props);
  const {
    goals, goalFilter, workflows, setSaveError, cards, jobs,
    setJobs, autonomy, setAutonomy, autodream, subagents, digest,
    autoBusy, setAutoBusy, setAutoNotice, project, sources, instruction,
    setInstruction, jobMode, queueing, setQueueing, setJobNotice, jobsPath,
    setRefresh, canJump, onJump,
  } = state;
  async function toggleGrant(grant: StandingGrant) {
    setAutoBusy(true);
    setAutoNotice('');
    try {
      await workRequest('/v1/autonomy/grants', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action: 'upsert',
          scope: grant.scope,
          description: grant.description,
          enabled: !grant.enabled,
          reversible_only: grant.reversible_only ?? true,
        }),
      });
      setAutoNotice(`${grant.scope} ${!grant.enabled ? 'enabled' : 'paused'}.`);
      setRefresh(n => n + 1);
    } catch (error) {
      setAutoNotice((error as Error).message);
    } finally {
      setAutoBusy(false);
    }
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
  return { ...state, ...missionActions(state),
    toggleGrant, updateAutonomy, runAutoDreamNow, decideProposal, moveCard, queueProjectJob,
    chatLink, cfg, activeGoalCount, pausedGoalCount, completedGoalCount, visibleGoals,
    activeCards, pendingJobs, standalone, liveAgents, runningWorkers, dossiers,
    workerInbox, needsDecisionCount, standingGrants,
  };
}

export type BoardView = ReturnType<typeof useWork>;
