// Antigravity-style Artifact Review panel for the Live tab.
// Renders Implementation Plan, Task List, and Walkthrough + Verification Evidence with Approve & Steer actions.

import { useEffect, useMemo, useState } from 'react';
import { CheckCircle2, ClipboardCheck, FileCheck2, ListChecks, Send, ShieldCheck } from 'lucide-react';
import {
  approveWorkPlan,
  fetchLiveWorkArtifacts,
  steerWorkTarget,
  type ArtifactFileSummary,
} from '../gateway/liveWorkActions.ts';
import { ViewEmptyState, ViewErrorState } from '../ui/ViewState.tsx';
import { buildLiveArtifactBundle, type ArtifactTabId } from './artifactReviewModel.ts';
import type { LiveWorkSnapshot } from './liveWorkContract.ts';
import './artifact-review.css';

export interface LiveArtifactReviewProps {
  snapshot: LiveWorkSnapshot | null;
  selectedPlanId: string | null;
}

export function LiveArtifactReview({ snapshot, selectedPlanId }: LiveArtifactReviewProps) {
  const [tab, setTab] = useState<ArtifactTabId>('plan');
  const [files, setFiles] = useState<ArtifactFileSummary[]>([]);
  const [steerPrompt, setSteerPrompt] = useState('');
  const [busyAction, setBusyAction] = useState<'approve' | 'steer' | null>(null);
  const [actionNotice, setActionNotice] = useState('');
  const [actionError, setActionError] = useState('');

  useEffect(() => {
    let active = true;
    void fetchLiveWorkArtifacts().then((list) => {
      if (active) setFiles(list);
    });
    return () => {
      active = false;
    };
  }, [selectedPlanId]);

  const bundle = useMemo(
    () => buildLiveArtifactBundle(snapshot, selectedPlanId, files),
    [snapshot, selectedPlanId, files],
  );

  const handleApprove = async () => {
    if (!bundle.plan) return;
    setBusyAction('approve');
    setActionNotice('');
    setActionError('');
    try {
      const outcome = await approveWorkPlan(
        bundle.plan.project_id,
        bundle.plan.plan_id,
        bundle.plan.state,
      );
      setActionNotice(outcome.message);
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Could not approve plan.');
    } finally {
      setBusyAction(null);
    }
  };

  const handleSteer = async () => {
    if (!steerPrompt.trim()) return;
    setBusyAction('steer');
    setActionNotice('');
    setActionError('');
    try {
      const outcome = await steerWorkTarget(
        {
          sessionId: bundle.linkedSessionId || undefined,
          agentId: bundle.linkedAgentId || undefined,
          projectId: bundle.plan?.project_id || undefined,
          planId: bundle.plan?.plan_id || undefined,
        },
        steerPrompt,
      );
      if (outcome.ok) {
        setActionNotice(outcome.message);
        setSteerPrompt('');
      } else {
        setActionError(outcome.message);
      }
    } catch (err) {
      setActionError(err instanceof Error ? err.message : 'Could not send steering guidance.');
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <section className="jg-artifact-review" aria-label="Artifact review and verification evidence">
      <div className="jg-artifact-head">
        <div className="jg-artifact-title-row">
          <ShieldCheck size={16} aria-hidden="true" />
          <h3>Artifact review</h3>
          <span className="jg-artifact-badge">
            {bundle.receiptSummary.passed}/{bundle.receiptSummary.total} receipts passed
          </span>
          {bundle.receiptSummary.failed > 0 ? (
            <span className="jg-artifact-badge jg-artifact-badge--fail">
              {bundle.receiptSummary.failed} failed
            </span>
          ) : null}
        </div>

        <div className="jg-artifact-tabs" role="tablist" aria-label="Artifact views">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'plan'}
            className={tab === 'plan' ? 'jg-artifact-tab is-active' : 'jg-artifact-tab'}
            onClick={() => setTab('plan')}
          >
            <ClipboardCheck size={13} aria-hidden="true" />
            <span>Plan</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'tasks'}
            className={tab === 'tasks' ? 'jg-artifact-tab is-active' : 'jg-artifact-tab'}
            onClick={() => setTab('tasks')}
          >
            <ListChecks size={13} aria-hidden="true" />
            <span>Task list ({bundle.taskCounts.done}/{bundle.taskCounts.total})</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'walkthrough'}
            className={tab === 'walkthrough' ? 'jg-artifact-tab is-active' : 'jg-artifact-tab'}
            onClick={() => setTab('walkthrough')}
          >
            <FileCheck2 size={13} aria-hidden="true" />
            <span>Walkthrough ({bundle.walkthrough.length})</span>
          </button>
        </div>
      </div>

      {actionNotice ? (
        <p className="jg-artifact-notice" role="status">
          {actionNotice}
        </p>
      ) : null}
      {actionError ? <ViewErrorState compact title="Artifact action" message={actionError} /> : null}

      {tab === 'plan' ? (
        bundle.plan ? (
          <div className="jg-artifact-card">
            <div className="jg-artifact-card-head">
              <div>
                <strong>{bundle.plan.title}</strong>
                <p className="jg-artifact-meta">
                  State: <span>{bundle.plan.state}</span> · Verified {bundle.taskCounts.verified}/
                  {bundle.taskCounts.total} · Done {bundle.taskCounts.done}/{bundle.taskCounts.total}
                </p>
              </div>
              <button
                type="button"
                className="jg-artifact-btn jg-artifact-btn--primary"
                disabled={busyAction !== null || !bundle.canApprove}
                title={
                  bundle.canApprove
                    ? bundle.approveLabel
                    : 'Plan is already ' + bundle.plan.state
                }
                onClick={() => void handleApprove()}
              >
                <CheckCircle2 size={13} aria-hidden="true" />
                <span>{busyAction === 'approve' ? 'Approving…' : bundle.approveLabel}</span>
              </button>
            </div>
            {bundle.files.length > 0 ? (
              <div className="jg-artifact-files">
                <span className="jg-artifact-meta">Linked artifacts:</span>
                {bundle.files.slice(0, 6).map((f) => (
                  <span key={f.path || f.name} className="jg-artifact-chip">
                    {f.name}
                  </span>
                ))}
              </div>
            ) : null}
          </div>
        ) : (
          <ViewEmptyState
            compact
            title="No implementation plan selected"
            description="When an agent creates a project plan, it appears here for review and approval."
          />
        )
      ) : null}

      {tab === 'tasks' ? (
        bundle.plan && bundle.plan.steps.length > 0 ? (
          <ul className="jg-artifact-task-list">
            {bundle.plan.steps.map((step) => (
              <li key={step.step_id} className="jg-artifact-task-row">
                <span className="jg-artifact-task-title">{step.title || step.key}</span>
                <span className="jg-artifact-task-badges">
                  <span className="jg-artifact-chip">{step.owner || step.holder || 'unassigned'}</span>
                  <span className="jg-artifact-chip">{step.state}</span>
                  <span
                    className={
                      step.verification === 'verified'
                        ? 'jg-artifact-badge jg-artifact-badge--pass'
                        : step.verification === 'failed'
                          ? 'jg-artifact-badge jg-artifact-badge--fail'
                          : 'jg-artifact-badge'
                    }
                  >
                    {step.verification}
                  </span>
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <ViewEmptyState
            compact
            title="No task items yet"
            description="Structured plan tasks and their verification status will appear here."
          />
        )
      ) : null}

      {tab === 'walkthrough' ? (
        bundle.walkthrough.length > 0 ? (
          <div className="jg-artifact-grid">
            {bundle.walkthrough.map((entry) => (
              <article key={entry.stepId} className="jg-artifact-card">
                <div className="jg-artifact-card-head">
                  <strong>{entry.stepTitle}</strong>
                  <span
                    className={
                      entry.verification === 'verified'
                        ? 'jg-artifact-badge jg-artifact-badge--pass'
                        : entry.verification === 'failed'
                          ? 'jg-artifact-badge jg-artifact-badge--fail'
                          : 'jg-artifact-badge'
                    }
                  >
                    {entry.verification}
                  </span>
                </div>
                {entry.deliverables.length > 0 ? (
                  <div className="jg-artifact-files">
                    {entry.deliverables.map((d) => (
                      <code key={d} className="jg-artifact-chip">
                        {d}
                      </code>
                    ))}
                  </div>
                ) : null}
                {entry.result ? <pre className="jg-artifact-pre">{entry.result}</pre> : null}
                {entry.receipts.length > 0 ? (
                  <ul className="jg-artifact-receipts">
                    {entry.receipts.map((rc) => (
                      <li key={rc.receipt_id}>
                        <span
                          className={
                            rc.outcome === 'pass'
                              ? 'jg-artifact-badge jg-artifact-badge--pass'
                              : 'jg-artifact-badge jg-artifact-badge--fail'
                          }
                        >
                          {rc.outcome}
                        </span>{' '}
                        <span>{rc.kind}</span>
                        {rc.verifier ? <span className="jg-artifact-meta"> · {rc.verifier}</span> : null}
                      </li>
                    ))}
                  </ul>
                ) : null}
              </article>
            ))}
          </div>
        ) : (
          <ViewEmptyState
            compact
            title="No walkthrough evidence yet"
            description="Completed steps with deliverables, command outputs, or verification receipts will appear here."
          />
        )
      ) : null}

      <form
        className="jg-artifact-steer"
        onSubmit={(e) => {
          e.preventDefault();
          void handleSteer();
        }}
      >
        <input
          type="text"
          className="jg-artifact-input"
          value={steerPrompt}
          onChange={(e) => setSteerPrompt(e.target.value)}
          placeholder="Steer active run or plan (e.g. prioritize tests before refactor)…"
          aria-label="Steer active run or plan"
        />
        <button
          type="submit"
          className="jg-artifact-btn"
          disabled={busyAction !== null || !steerPrompt.trim()}
        >
          <Send size={13} aria-hidden="true" />
          <span>{busyAction === 'steer' ? 'Steering…' : 'Steer'}</span>
        </button>
      </form>
    </section>
  );
}
