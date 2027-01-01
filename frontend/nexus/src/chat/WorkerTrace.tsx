import { useEffect, useState } from 'react';
import type { Gateway, SubagentRun } from '../gateway/index.ts';
import { workerStage } from './task-roster-model.ts';

const labels: Record<string, string> = {
  'step.model_start': 'Model started', 'turn.complete': 'Turn completed',
  'turn.recovery_wait': 'Waiting to retry', 'turn.cancelled': 'Cancelled', 'turn.aborted': 'Stopped',
};

export function WorkerTrace({ run, gateway }: { run: SubagentRun; gateway?: Gateway }) {
  const [detail, setDetail] = useState<SubagentRun>();
  const [error, setError] = useState(false);
  const live = run.finishedAt ? null : run;
  useEffect(() => {
    if (!gateway?.getSubagent) return;
    let current = true;
    void gateway.getSubagent(run.agentId).then(value => {
      if (current) { setDetail(value); setError(false); }
    }).catch(() => { if (current) setError(true); });
    return () => { current = false; };
  }, [gateway, run.agentId, run.review, live]);
  const worker = detail?.agentId === run.agentId && detail.status === run.status && !error ? detail : run;
  return (
    <div className="nx-task-details" aria-label="Worker activity">
      <strong>{workerStage(worker)}</strong>
      {worker.planner && <div>Planner · {worker.planner}</div>}
      {worker.selectedModel && <div>Executor · {worker.selectedModel}</div>}
      {worker.servedModel && worker.servedModel !== worker.selectedModel && <div>Served by {worker.servedModel}</div>}
      {(!!worker.calls || !!worker.tokens) && <div>{[worker.calls && worker.calls + (worker.calls === 1 ? ' model call' : ' model calls'),
        worker.tokens && worker.tokens.toLocaleString() + ' tokens'].filter(Boolean).join(' · ')}</div>}
      {worker.review && <div>Planner review · {worker.review}</div>}
      {worker.reviewReason && <div>{worker.reviewReason}</div>}
      {worker.contract && <div>Output contract · {worker.contract}</div>}
      {worker.verification && <div>Execution evidence · {worker.verification.replaceAll('_', ' ')}</div>}
      {worker.progress.length > 0 && <ol className="nx-task-progress-list">
        {worker.progress.map((ev, i) => <li key={i}>{ev.tool || labels[ev.event] || ev.event}
          {ev.ok === false ? ' · failed' : ev.ok === true ? ' · succeeded' : ''}</li>)}
      </ol>}
      {worker.report && <div>{worker.report}</div>}
      {error && <div role="alert">Could not load the full activity.</div>}
      <code>{worker.agentId}</code>
    </div>
  );
}

export function WorkerResult({ run, gateway }: { run: SubagentRun; gateway?: Gateway }) {
  const [open, setOpen] = useState(false);
  return (
    <details className="nx-handoff-card" data-worker-result="" onToggle={e => setOpen(e.currentTarget.open)}>
      <summary className="nx-handoff-summary">
        <span className="nx-handoff-label">{workerStage(run)}</span>
        <span className="nx-handoff-preview">{run.title || run.role}</span>
        <span>{open ? 'Hide details' : 'Details'}</span>
      </summary>
      {open && <div className="nx-handoff-body"><WorkerTrace run={run} gateway={gateway} /></div>}
    </details>
  );
}
