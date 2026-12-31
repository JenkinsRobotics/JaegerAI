// Live worker and assignment drill-down for Workstream D ("See work").
// Reads GET /v1/work/live + work.* SSE via useLiveWorkFeed and GET /v1/assignments/{id}/history.
// Reuses liveWorkSafeLabels.ts without modifying Lane E files.
import { useEffect, useMemo, useState } from 'react';
import { Play, Square, X } from 'lucide-react';
import { cancelAssignment, getAssignmentHistory, resumeAssignment } from '../gateway/rosterClient.ts';
import type { AssignmentHistory } from '../gateway/rosterTypes.ts';
import { resolveSafeRunLabels } from './liveWorkSafeLabels.ts';
import { useLiveWorkFeed } from './useLiveWorkFeed.ts';

export interface WorkerDrilldownTarget {
  title: string;
  assignmentId: string | null;
  runId: string | null;
  agentId: string | null;
  failureReason?: string | null;
}

export interface WorkerDrilldownProps {
  target: WorkerDrilldownTarget;
  onClose: () => void;
}

export function WorkerDrilldown({ target, onClose }: WorkerDrilldownProps) {
  const { snapshot, connection } = useLiveWorkFeed();
  const [history, setHistory] = useState<AssignmentHistory | null>(null);
  const [loading, setLoading] = useState(false);
  const [unavailable, setUnavailable] = useState(false);
  const [busy, setBusy] = useState<'cancel' | 'resume' | null>(null);
  const [notice, setNotice] = useState('');

  const lookupId = target.assignmentId || target.runId;

  useEffect(() => {
    if (!lookupId) {
      setHistory(null);
      setUnavailable(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setUnavailable(false);
    void getAssignmentHistory(lookupId).then((res) => {
      if (cancelled) return;
      if (res) {
        setHistory(res);
      } else {
        setHistory(null);
        setUnavailable(true);
      }
      setLoading(false);
    });
    return () => { cancelled = true; };
  }, [lookupId, snapshot?.cursor]);

  const liveRun = useMemo(() => {
    if (!snapshot) return null;
    if (lookupId) {
      const exact = snapshot.runs.find((r) => r.run_id === lookupId);
      if (exact) return exact;
    }
    if (target.agentId) {
      return snapshot.runs.find((r) => r.agent.toLowerCase() === target.agentId!.toLowerCase()) ?? null;
    }
    return null;
  }, [snapshot, lookupId, target.agentId]);

  const safeLabels = useMemo(
    () => (liveRun ? resolveSafeRunLabels(liveRun, snapshot?.plans ?? []) : null),
    [liveRun, snapshot?.plans],
  );

  const failureReason = history?.failureReason ?? target.failureReason ?? null;

  const handleCancel = async () => {
    if (!lookupId) return;
    setBusy('cancel');
    setNotice('');
    const res = await cancelAssignment(lookupId);
    setNotice(res.ok ? 'Cancellation requested.' : res.unavailable ? 'Cancel route not live yet.' : res.error);
    setBusy(null);
  };

  const handleResume = async () => {
    if (!lookupId) return;
    setBusy('resume');
    setNotice('');
    const res = await resumeAssignment(lookupId);
    setNotice(res.ok ? 'Resume requested.' : res.unavailable ? 'Resume route not live yet.' : res.error);
    setBusy(null);
  };

  return (
    <aside className="jg-worker-drilldown" aria-label={'Work details for ' + target.title}>
      <header className="jg-worker-drilldown-head">
        <div>
          <h3 className="jg-worker-drilldown-title">{target.title}</h3>
          <span className="jg-worker-drilldown-sub">
            {safeLabels ? (safeLabels.statusLabel + ' · ' + safeLabels.agent) : ('Feed: ' + connection)}
          </span>
        </div>
        <button type="button" className="jg-roster-icon-btn" aria-label="Close work details" onClick={onClose}>
          <X size={14} aria-hidden="true" />
        </button>
      </header>

      {failureReason ? (
        <p className="jg-worker-drilldown-error" role="alert">Failed: {failureReason}</p>
      ) : null}

      {safeLabels ? (
        <div className="jg-worker-drilldown-live">
          <div><strong>Step:</strong> {safeLabels.stepTitle}</div>
          <div><strong>Tool:</strong> {safeLabels.toolName}{safeLabels.filePath ? (' (' + safeLabels.filePath + ')') : ''}</div>
        </div>
      ) : null}

      {lookupId ? (
        <div className="jg-worker-drilldown-actions" role="group" aria-label="Assignment controls">
          <button type="button" className="jg-roster-chip" disabled={busy !== null} onClick={() => void handleCancel()}>
            <Square size={11} aria-hidden="true" />
            <span>{busy === 'cancel' ? 'Stopping…' : 'Cancel'}</span>
          </button>
          <button type="button" className="jg-roster-chip" disabled={busy !== null} onClick={() => void handleResume()}>
            <Play size={11} aria-hidden="true" />
            <span>{busy === 'resume' ? 'Resuming…' : 'Resume'}</span>
          </button>
        </div>
      ) : null}

      {notice ? <p className="jg-roster-notice" role="status">{notice}</p> : null}

      {loading ? (
        <p className="jg-roster-empty" role="status">Loading work history…</p>
      ) : history ? (
        <div className="jg-worker-drilldown-body">
          {history.steps.length > 0 ? (
            <section>
              <h4>Steps ({history.steps.length})</h4>
              <ul className="jg-worker-step-list">
                {history.steps.map((s) => (
                  <li key={s.stepId}>
                    <span className="jg-worker-step-title">{s.title}</span>
                    <span className="jg-worker-step-state">{s.state}</span>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
          {history.toolCalls.length > 0 ? (
            <section>
              <h4>Tool calls ({history.toolCalls.length})</h4>
              <ul className="jg-worker-step-list">
                {history.toolCalls.map((c) => (
                  <li key={c.callId}>
                    <span className="jg-worker-step-title">{c.tool}{c.file ? (' · ' + c.file) : ''}</span>
                    {c.summary ? <span className="jg-worker-step-state">{c.summary}</span> : null}
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
          {history.output ? (
            <section>
              <h4>Output</h4>
              <pre className="jg-worker-output">{history.output}</pre>
            </section>
          ) : null}
        </div>
      ) : unavailable && !liveRun ? (
        <p className="jg-roster-empty" role="status">Assignment history is unavailable on this Gateway.</p>
      ) : !liveRun ? (
        <p className="jg-roster-empty" role="status">No active work recorded for this item.</p>
      ) : null}
    </aside>
  );
}
