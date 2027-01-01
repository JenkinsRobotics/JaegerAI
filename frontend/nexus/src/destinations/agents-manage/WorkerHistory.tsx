import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  getAssignmentHistory,
  listAssignments,
  resumeAssignment,
  type AssignmentHistory,
  type AssignmentSummary,
} from '../../gateway/agentsManageClient.ts';
import { useLiveWorkFeed } from '../../work/useLiveWorkFeed.ts';
import { ViewEmptyState, ViewErrorState, ViewLoadingState } from '../../ui/ViewState.tsx';
import {
  computeWorkerCounts,
  filterWorkers,
  mergeWorkersWithLiveWork,
  normalizeWorkerState,
  type WorkerStateFilter,
} from './agentsManageModel.ts';

export type { WorkerStateFilter };

export interface WorkerHistoryProps {
  initialAssignmentId?: string; running?: boolean;
}

export function WorkerHistory({ initialAssignmentId, running }: WorkerHistoryProps) {
  const [assignments, setAssignments] = useState<AssignmentSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [stateFilter, setStateFilter] = useState<WorkerStateFilter>(running ? 'running' : 'all');
  const [projectFilter, setProjectFilter] = useState<string>('all');
  const [selectedId, setSelectedId] = useState<string>(initialAssignmentId || '');
  const [history, setHistory] = useState<AssignmentHistory | null>(null);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [resumingId, setResumingId] = useState('');

  // Single live-work SSE stream (ADR 0005), no polling timers.
  const { snapshot: liveWork } = useLiveWorkFeed();

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const rows = await listAssignments({ limit: 100 });
      setAssignments(rows);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not load Worker history.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // Overlay live SSE run state updates onto assignments without polling.
  const mergedAssignments = useMemo(
    () => mergeWorkersWithLiveWork(assignments, liveWork),
    [assignments, liveWork],
  );

  const projects = useMemo(() => {
    const set = new Set<string>();
    for (const a of mergedAssignments) {
      if (a.project_id) set.add(a.project_id);
    }
    return Array.from(set).sort();
  }, [mergedAssignments]);

  const projectScoped = useMemo(
    () => filterWorkers(mergedAssignments, 'all', projectFilter),
    [mergedAssignments, projectFilter],
  );

  const counts = useMemo(() => computeWorkerCounts(projectScoped), [projectScoped]);

  const visible = useMemo(
    () => filterWorkers(mergedAssignments, stateFilter, projectFilter),
    [mergedAssignments, stateFilter, projectFilter],
  );

  useEffect(() => {
    if (!selectedId) {
      setHistory(null);
      return;
    }
    let active = true;
    setHistoryLoading(true);
    getAssignmentHistory(selectedId)
      .then((h) => {
        if (active) setHistory(h);
      })
      .catch(() => {
        if (active) setHistory(null);
      })
      .finally(() => {
        if (active) setHistoryLoading(false);
      });
    return () => {
      active = false;
    };
  }, [selectedId]);

  async function handleResume(assignmentId: string) {
    setResumingId(assignmentId);
    setError('');
    setNotice('');
    try {
      const updated = await resumeAssignment(assignmentId);
      setAssignments((prev) =>
        prev.map((a) => (a.assignment_id === assignmentId ? { ...a, ...updated } : a)),
      );
      setNotice(`Resumed Worker ${assignmentId}.`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not resume Worker.');
    } finally {
      setResumingId('');
    }
  }

  const selectedAssignment = mergedAssignments.find((a) => a.assignment_id === selectedId) || null;

  return (
    <div className="jg-agents-form">
      <div className="jg-agents-toolbar">
        <div className="jg-agents-chips" role="group" aria-label="Filter workers by state">
          {(['all', 'running', 'completed', 'failed'] as const).map((key) => {
            const label =
              key === 'all'
                ? 'All'
                : key === 'running'
                  ? 'Running'
                  : key === 'completed'
                    ? 'Completed'
                    : 'Failed';
            return (
              <button
                key={key}
                type="button"
                className="jg-agents-chip"
                aria-pressed={stateFilter === key}
                onClick={() => setStateFilter(key)}
              >
                <span>{label}</span>
                <span data-testid={`worker-count-${key}`}>{counts[key]}</span>
              </button>
            );
          })}
        </div>

        <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12 }}>
          <span>Project</span>
          <select
            aria-label="Filter by project"
            value={projectFilter}
            onChange={(e) => setProjectFilter(e.target.value)}
          >
            <option value="all">All projects</option>
            {projects.map((p) => (
              <option key={p} value={p}>
                {p}
              </option>
            ))}
          </select>
        </label>
      </div>

      {notice ? <p role="status">{notice}</p> : null}
      {error ? <ViewErrorState compact title="Worker history" message={error} onRetry={() => void load()} /> : null}
      {loading ? <ViewLoadingState compact title="Loading Worker history…" /> : null}

      {!loading && visible.length === 0 ? (
        <ViewEmptyState
          compact
          title="No Worker runs match"
          description="Finished and failed Worker runs appear here with steps, output, failure reasons, and resume controls."
        />
      ) : (
        <div className="jg-agents-split">
          <div className="jg-agents-list" data-testid="worker-history-list">
            {visible.map((a) => {
              const bucket = normalizeWorkerState(a.state, a.status);
              const badgeStatus = bucket === 'running' ? 'working' : bucket;
              return (
                <article
                  key={a.assignment_id}
                  className="jg-worker-card"
                  data-worker-id={a.assignment_id}
                  data-worker-state={bucket}
                >
                  <div className="jg-teammate-card-top">
                    <button
                      type="button"
                      className="jg-agents-btn"
                      style={{ flex: 1, justifyContent: 'space-between', textAlign: 'left' }}
                      onClick={() => setSelectedId(a.assignment_id)}
                    >
                      <span className="jg-teammate-name">{a.title || a.assignment_id}</span>
                      <span className="jg-status-badge" data-status={badgeStatus}>
                        {bucket === 'running' ? 'Running' : bucket === 'completed' ? 'Completed' : bucket === 'failed' ? 'Failed' : a.state}
                      </span>
                    </button>
                  </div>
                  <div className="jg-teammate-role">
                    {a.role_preset || a.agent_id}
                    {a.project_id ? ` · ${a.project_id}` : ''}
                  </div>
                  {a.failure_reason ? (
                    <div className="jg-worker-failure">Failure reason: {a.failure_reason}</div>
                  ) : null}
                  {a.evidence_summary ? (
                    <div className="jg-teammate-preview">{a.evidence_summary}</div>
                  ) : null}
                  <div className="jg-agents-actions">
                    <button
                      type="button"
                      className="jg-agents-btn"
                      onClick={() => setSelectedId(a.assignment_id)}
                    >
                      Inspect steps
                    </button>
                    <button
                      type="button"
                      className="jg-agents-btn"
                      disabled={resumingId === a.assignment_id}
                      onClick={() => void handleResume(a.assignment_id)}
                    >
                      {resumingId === a.assignment_id ? 'Resuming…' : 'Resume'}
                    </button>
                  </div>
                </article>
              );
            })}
          </div>

          <section className="jg-agents-detail" aria-label="Worker detail">
            {!selectedAssignment ? (
              <ViewEmptyState
                compact
                title="Select a Worker"
                description="Choose a Worker run to view its steps, output, and failure details."
              />
            ) : (
              <>
                <div className="jg-agents-detail-head">
                  <div>
                    <h3>{selectedAssignment.title || selectedAssignment.assignment_id}</h3>
                    <div className="jg-agents-subtitle">
                      {selectedAssignment.role_preset || selectedAssignment.agent_id} · State: {selectedAssignment.state}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="jg-agents-btn"
                    disabled={resumingId === selectedAssignment.assignment_id}
                    onClick={() => void handleResume(selectedAssignment.assignment_id)}
                  >
                    {resumingId === selectedAssignment.assignment_id ? 'Resuming…' : 'Resume Worker'}
                  </button>
                </div>

                {historyLoading ? <ViewLoadingState compact title="Loading Worker steps…" /> : null}

                {(history?.failure_reason || selectedAssignment.failure_reason) ? (
                  <div className="jg-worker-failure">
                    <strong>Failure reason:</strong> {history?.failure_reason || selectedAssignment.failure_reason}
                  </div>
                ) : null}

                {history?.output ? (
                  <div>
                    <h4>Result</h4>
                    <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', margin: 0 }}>{history.output}</pre>
                  </div>
                ) : null}

                <div>
                  <h4>Steps ({history?.steps?.length ?? 0})</h4>
                  {history?.steps && history.steps.length > 0 ? (
                    <ol style={{ margin: 0, paddingLeft: 18 }}>
                      {history.steps.map((step, idx) => (
                        <li key={idx}>
                          <strong>{step.label || step.step || `Step ${idx + 1}`}</strong>
                          {step.status ? ` (${step.status})` : ''}
                          {step.detail ? ` — ${step.detail}` : ''}
                        </li>
                      ))}
                    </ol>
                  ) : (
                    <p className="jg-agents-subtitle">No step log recorded for this Worker.</p>
                  )}
                </div>
              </>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
