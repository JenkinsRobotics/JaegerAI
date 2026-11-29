import { useEffect, useState } from 'react';
import { CircleDot, ListChecks, Target } from 'lucide-react';
import { WorkReview } from './WorkReview.tsx';
import './work.css';

type Goal = {
  goal_id: string; title: string; domain: string; priority: number; status: string; notes?: string;
  checkpoint?: {message_id?: number; session_id?: string};
};
type Task = {
  request_id: string; title: string; status: string; verdict?: string;
  goal_id?: string; message_id?: number; session_id?: string;
};
type Workflow = {
  run_id: string; name: string; status: string; context?: {goal_id?: string};
  steps?: {id: string; name: string; record: {status: string}}[];
};
type Source = {message_id?: number; session_id?: string};

async function workRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {...init, cache: 'no-store'});
  const body = await response.json().catch(() => ({}));
  if (!response.ok || body.ok !== true) throw new Error(body.error || 'Gateway data unavailable');
  return body as T;
}

function Status({value}: {value: string}) {
  return <span className="work-status" data-status={value}>{value.replaceAll('_', ' ')}</span>;
}

function WorkflowRow({item}: {item: Workflow}) {
  return <details className="work-workflow">
    <summary><span>{item.name}</span><Status value={item.status} /></summary>
    <ul>{item.steps?.map(step => <li key={step.id}><span>{step.name}</span><Status value={step.record.status} /></li>)}</ul>
  </details>;
}

export function Work({session, canJump, onJump, onCoachDraft}: {
  session?: string; canJump: (id: number) => boolean; onJump: (id: number) => void; onCoachDraft: (text: string) => void;
}) {
  const [goals, setGoals] = useState<Goal[]>([]);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [workflows, setWorkflows] = useState<Workflow[]>([]);
  const [failures, setFailures] = useState<string[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [title, setTitle] = useState('');
  const [domain, setDomain] = useState('general');
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const init = {signal: controller.signal};
    const query = session ? '?session_id=' + encodeURIComponent(session) : '';
    const poll = async () => {
      const [g, t, w] = await Promise.allSettled([
        workRequest<{goals: Goal[]}>('/v1/memory/goals', init),
        workRequest<{running: Task[]; recent: Task[]}>('/v1/live/tasks' + query, init),
        workRequest<{workflows: Workflow[]}>('/v1/workflows', init),
      ]);
      if (controller.signal.aborted) return;
      if (g.status === 'fulfilled') setGoals(g.value.goals);
      if (t.status === 'fulfilled') setTasks([...t.value.running, ...t.value.recent].filter(task => !task.goal_id));
      if (w.status === 'fulfilled') setWorkflows(w.value.workflows);
      setFailures([g.status === 'rejected' ? 'Goals' : '', t.status === 'rejected' ? 'Chat tasks' : '',
        w.status === 'rejected' ? 'Workflows' : ''].filter(Boolean));
      setLoaded(true);
      timer = setTimeout(poll, 3000);
    };
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [session, refresh]);

  async function addGoal() {
    if (!title.trim() || saving) return;
    setSaving(true);
    setSaveError('');
    try {
      const {goal} = await workRequest<{goal: Goal}>('/v1/memory/goals', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({title: title.trim(), domain}),
      });
      setGoals(current => [goal, ...current.filter(item => item.goal_id !== goal.goal_id)]);
      setTitle('');
      setRefresh(n => n + 1);
    } catch (error) { setSaveError((error as Error).message); }
    finally { setSaving(false); }
  }

  function chatLink(source?: Source) {
    const id = source?.message_id;
    return id && canJump(id) ? <button className="work-chat-link" type="button" onClick={() => onJump(id)}>Open in chat</button> : null;
  }

  const standalone = workflows.filter(item => !goals.some(goal => goal.goal_id === item.context?.goal_id));
  return <div className="work-view">
    <header className="work-heading"><h1>Work</h1><p>Saved goals, chat tasks, and workflow progress.</p></header>
    <WorkReview onCoachDraft={onCoachDraft} sources={[
      ...goals.map(goal => ({kind: 'goal' as const, source_id: goal.goal_id, title: goal.title})),
      ...tasks.map(task => ({kind: 'task' as const, source_id: task.request_id, title: task.title})),
      ...workflows.map(plan => ({kind: 'plan' as const, source_id: plan.run_id, title: plan.name})),
    ]} />
    {!loaded && <p role="status">Loading work…</p>}
    {!!failures.length && <div className="work-notice" role="status">
      {failures.join(', ')} unavailable. <button className="ghost" onClick={() => setRefresh(n => n + 1)}>Refresh</button>
    </div>}
    <div className="work-grid">
      <section aria-labelledby="work-goals">
        <h2 id="work-goals"><Target size={18} aria-hidden="true" />Goals</h2>
        <form className="work-add" onSubmit={event => { event.preventDefault(); void addGoal(); }}>
          <input value={title} onChange={event => setTitle(event.target.value)} maxLength={400} placeholder="What should be true when it’s done?" aria-label="Goal outcome" />
          <select value={domain} onChange={event => setDomain(event.target.value)} aria-label="Goal domain">
            <option value="general">General</option><option value="youtube">YouTube</option>
            <option value="business">Business</option><option value="minecraft">Minecraft</option>
          </select>
          <button className="ghost" type="submit" disabled={!title.trim() || saving}>{saving ? 'Saving…' : 'Add goal'}</button>
        </form>
        {saveError && <p role="alert">{saveError}</p>}
        {loaded && !goals.length && !failures.includes('Goals') && <p className="work-empty">Add a goal here, or use <code>/goal</code> in chat.</p>}
        {goals.map(goal => <article className="work-card" key={goal.goal_id}>
          <header><h3>{goal.title}</h3><Status value={goal.status} /></header>
          <div className="work-meta"><span>{goal.domain} · P{goal.priority}</span>{chatLink(goal.checkpoint)}</div>
          {goal.notes && <p>{goal.notes}</p>}
          {workflows.filter(item => item.context?.goal_id === goal.goal_id).map(item => <WorkflowRow key={item.run_id} item={item} />)}
        </article>)}
      </section>
      <section aria-labelledby="work-tasks">
        <h2 id="work-tasks"><ListChecks size={18} aria-hidden="true" />Tasks</h2>
        {loaded && !tasks.length && !standalone.length && failures.length === 0 && <p className="work-empty">No chat tasks or workflows yet.</p>}
        {tasks.map(task => <article className="work-card work-task" key={task.request_id}>
          <header><CircleDot size={14} aria-hidden="true" /><h3>{task.title}</h3>
            <Status value={task.status === 'completed' && task.verdict && task.verdict !== 'complete' ? task.verdict : task.status} />
          </header>
          {chatLink(task)}
        </article>)}
        {standalone.map(item => <div className="work-card" key={item.run_id}><WorkflowRow item={item} /></div>)}
      </section>
    </div>
  </div>;
}
