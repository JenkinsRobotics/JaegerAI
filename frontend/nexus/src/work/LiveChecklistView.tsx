// Plugin 1: Antigravity-style Live Step & Plan Checklist View.
// Renders strictly from LiveWorkSnapshot — zero fabricated status or placeholder data.

import { useMemo, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Circle,
  FileCode2,
  MessageSquare,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  Wrench,
  XCircle,
} from 'lucide-react';
import type { WorkVerification } from './liveWorkContract.ts';
import type { LiveWorkViewProps } from './liveWorkPlugin.ts';
import { ViewEmptyState, ViewLoadingState } from '../ui/ViewState.tsx';
import { buildChecklistModel } from './liveChecklistModel.ts';
import { LiveArtifactReview } from './LiveArtifactReview.tsx';
import { resolveSafeRunLabels } from './liveWorkSafeLabels.ts';
import './live-work.css';

function verificationBadgeClass(v: WorkVerification): string {
  if (v === 'verified') return 'jg-live-pill jg-live-pill--up';
  if (v === 'failed') return 'jg-live-pill jg-live-pill--down';
  if (v === 'pending') return 'jg-live-pill jg-live-pill--degraded';
  return 'jg-live-pill jg-live-pill--muted';
}

function StepStateIcon({ active, state, verification }: { active: boolean; state: string; verification: WorkVerification }) {
  const st = state.trim().toLowerCase();
  if (verification === 'failed' || st === 'failed') {
    return <XCircle size={15} className="jg-live-pill--down" aria-hidden="true" />;
  }
  if (st === 'done' || st === 'completed') {
    return <CheckCircle2 size={15} className="jg-live-pill--up" aria-hidden="true" />;
  }
  if (active) {
    return <Wrench size={15} style={{ color: 'var(--jg-accent-text)' }} aria-hidden="true" />;
  }
  return <Circle size={15} style={{ color: 'var(--jg-text-secondary)' }} aria-hidden="true" />;
}

export function LiveChecklistView({
  snapshot,
  connection,
  error,
  selectedPlanId,
  onSelectPlan,
  onOpenChat,
}: LiveWorkViewProps) {
  const [healthExpanded, setHealthExpanded] = useState(false);
  const [expandedSteps, setExpandedSteps] = useState<Record<string, boolean>>({});

  const model = useMemo(
    () => buildChecklistModel(snapshot, selectedPlanId),
    [snapshot, selectedPlanId],
  );

  const toggleStep = (stepId: string) => {
    setExpandedSteps((prev) => ({ ...prev, [stepId]: !prev[stepId] }));
  };

  if (connection === 'loading' && !snapshot) {
    return <ViewLoadingState title="Loading live work snapshot…" detail="Connecting to active plans, runs, and verification receipts." />;
  }

  if (!snapshot) {
    return (
      <div className="jg-live-panel" role="status">
        <p className="jg-live-muted">{error || 'No live work snapshot available.'}</p>
      </div>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      {/* Compact system-health pill bar */}
      {model.health ? (
        <section className="jg-live-health-bar" aria-label="System health">
          <div className="jg-live-health-row">
            {model.health.enabled ? (
              <div className="jg-live-health-pills">
                <span className="jg-live-pill jg-live-pill--up">Up: {model.health.up}</span>
                <span className="jg-live-pill jg-live-pill--degraded">Degraded: {model.health.degraded}</span>
                <span className="jg-live-pill jg-live-pill--down">Down: {model.health.down}</span>
                {model.health.off > 0 ? (
                  <span className="jg-live-pill jg-live-pill--muted">Off: {model.health.off}</span>
                ) : null}
                <span
                  className={
                    model.health.openDefectCount > 0
                      ? 'jg-live-pill jg-live-pill--down'
                      : 'jg-live-pill jg-live-pill--muted'
                  }
                >
                  <AlertTriangle size={12} aria-hidden="true" />
                  Open defects: {model.health.openDefectCount}
                </span>
              </div>
            ) : (
              <span className="jg-live-pill jg-live-pill--muted">Module status disabled</span>
            )}

            {model.health.enabled && model.health.defectiveModules.length > 0 ? (
              <button
                type="button"
                className="jg-live-health-toggle"
                aria-expanded={healthExpanded}
                onClick={() => setHealthExpanded((v) => !v)}
              >
                {healthExpanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                {model.health.defectiveModules.length} module{model.health.defectiveModules.length === 1 ? '' : 's'} with defects
              </button>
            ) : null}
          </div>

          {healthExpanded && model.health.enabled && model.health.defectiveModules.length > 0 ? (
            <div className="jg-live-defect-list">
              {model.health.defectiveModules.map((mod) => (
                <div key={mod.module} className="jg-live-defect-item">
                  <div>
                    <strong>{mod.module}</strong>{' '}
                    <span className="jg-live-muted">({mod.health} · {mod.maturity})</span>
                  </div>
                  <ul className="jg-live-defect-reasons">
                    {mod.open_defects.map((reason, idx) => (
                      <li key={idx}>{reason}</li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          ) : null}
        </section>
      ) : null}

      {/* Plans rail + ordered checklist */}
      <div className="jg-live-checklist-grid">
        <aside className="jg-live-panel" aria-label="Plans">
          <div className="jg-live-panel-head">
            <h2>Plans ({model.plans.length})</h2>
            <span className="jg-live-pill jg-live-pill--muted">{model.activeRunCount} running</span>
          </div>

          {model.plans.length === 0 ? (
            <p className="jg-live-muted">No active plans in snapshot.</p>
          ) : (
            <div className="jg-live-plan-list">
              {model.plans.map((p) => {
                const isSelected = model.selectedPlan?.plan_id === p.planId;
                return (
                  <button
                    key={p.planId}
                    type="button"
                    className="jg-live-plan-btn"
                    aria-current={isSelected ? 'true' : undefined}
                    onClick={() => onSelectPlan(p.planId)}
                  >
                    <div className="jg-live-plan-title-row">
                      <span>{p.title || p.planId}</span>
                      {p.hasActiveStep ? (
                        <span className="jg-live-pill jg-live-pill--accent">Active</span>
                      ) : null}
                    </div>
                    <div className="jg-live-plan-meta">
                      <span>{p.state}</span>
                      <span>
                        {p.done}/{p.verified}/{p.total} (done/ver/tot)
                      </span>
                    </div>
                    <div className="jg-live-progress-track" aria-hidden="true">
                      <div className="jg-live-progress-fill" style={{ width: `${p.percent}%` }} />
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </aside>

        <section className="jg-live-panel" aria-label="Plan steps">
          {!model.selectedPlan && model.unlinkedRuns.length > 0 ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div className="jg-live-panel-head">
                <h2>Active runs ({model.unlinkedRuns.length})</h2>
                <span className="jg-live-muted">No project plans in snapshot</span>
              </div>
              <div className="jg-live-agent-grid">
                {model.unlinkedRuns.map((run) => {
                  const labels = resolveSafeRunLabels(run, snapshot.plans);
                  return (
                  <article key={run.run_id} className="jg-live-agent-card">
                    <div className="jg-live-agent-head">
                      <div>
                        <strong>{labels.agent}</strong>{' '}
                        <span className="jg-live-muted">· {run.kind}</span>
                      </div>
                      <span
                        className={
                          labels.statusTone === 'waiting'
                            ? 'jg-live-pill jg-live-pill--degraded'
                            : 'jg-live-pill jg-live-pill--accent'
                        }
                      >
                        {labels.statusLabel}
                      </span>
                    </div>
                    <p className="jg-live-muted"><strong>Step:</strong> {labels.stepTitle}</p>
                    {(labels.toolName !== '—' || labels.filePath || run.current_tool) ? (
                      <div className="jg-live-run-banner">
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                          <span className="jg-live-pill jg-live-pill--accent">
                            <Terminal size={11} aria-hidden="true" /> {labels.toolName}
                          </span>
                          {labels.filePath ? (
                            <span className="jg-live-mono" style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                              <FileCode2 size={12} aria-hidden="true" /> {labels.filePath}
                            </span>
                          ) : null}
                          {run.current_tool?.progress ? (
                            <span className="jg-live-muted">{run.current_tool.progress}</span>
                          ) : null}
                        </div>
                      </div>
                    ) : null}
                    {run.session_id ? (
                      <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                        <button
                          type="button"
                          className="jg-live-action-btn"
                          onClick={() => onOpenChat(run.session_id)}
                        >
                          <MessageSquare size={12} /> Open chat
                        </button>
                      </div>
                    ) : null}
                  </article>
                  );
                })}
              </div>
            </div>
          ) : !model.selectedPlan ? (
            <ViewEmptyState title="Select a plan" description="Choose a project plan on the left to inspect live steps, artifacts, and verification receipts." />
          ) : (
            <>
              <div className="jg-live-panel-head">
                <div>
                  <h2>{model.selectedPlan.title || model.selectedPlan.plan_id}</h2>
                  <p className="jg-live-muted">
                    State: {model.selectedPlan.state} · {model.selectedPlan.done}/{model.selectedPlan.total} done ·{' '}
                    {model.selectedPlan.verified} verified
                  </p>
                </div>
              </div>

              {model.steps.length === 0 ? (
                <p className="jg-live-muted">No steps recorded for this plan.</p>
              ) : (
                <ol className="jg-live-step-list">
                  {model.steps.map((row, idx) => {
                    const { step, ownerLabel, isActive, liveRun, activeTool, receipts } = row;
                    const hasDetails = Boolean(step.result) || receipts.length > 0;
                    const isExpanded = Boolean(expandedSteps[step.step_id]);

                    return (
                      <li
                        key={step.step_id}
                        className={
                          isActive
                            ? 'jg-live-step-card jg-live-step-card--active'
                            : 'jg-live-step-card'
                        }
                      >
                        <div className="jg-live-step-head">
                          <div className="jg-live-step-title-wrap">
                            <StepStateIcon active={isActive} state={step.state} verification={step.verification} />
                            <span className="jg-live-step-idx">{step.key || `#${idx + 1}`}</span>
                            <span className="jg-live-step-title">{step.title}</span>
                          </div>

                          <div className="jg-live-step-badges">
                            {isActive ? <span className="jg-live-pill jg-live-pill--accent">Running now</span> : null}
                            {ownerLabel ? <span className="jg-live-pill">{ownerLabel}</span> : null}
                            <span className="jg-live-pill jg-live-pill--muted">{step.state}</span>
                            <span className={verificationBadgeClass(step.verification)}>
                              {step.verification === 'verified' ? (
                                <ShieldCheck size={12} aria-hidden="true" />
                              ) : step.verification === 'failed' ? (
                                <ShieldAlert size={12} aria-hidden="true" />
                              ) : null}
                              {step.verification}
                            </span>
                          </div>
                        </div>

                        {/* Live run + active tool & file context (safe labels) */}
                        {liveRun ? (() => { const runLabels = resolveSafeRunLabels(liveRun, snapshot.plans); return (
                          <div className="jg-live-run-banner">
                            <div className="jg-live-run-top">
                              <span>
                                <strong>{runLabels.agent}</strong>{' '}
                                <span className="jg-live-muted">
                                  ({liveRun.kind} · {runLabels.statusLabel} · {runLabels.stepTitle} · <span className="jg-live-mono">{liveRun.run_id}</span>)
                                </span>
                              </span>
                              {liveRun.session_id ? (
                                <button
                                  type="button"
                                  className="jg-live-action-btn"
                                  onClick={() => onOpenChat(liveRun.session_id)}
                                >
                                  <MessageSquare size={12} /> Open chat
                                </button>
                              ) : null}
                            </div>

                            {(activeTool || runLabels.toolName !== '—' || runLabels.filePath) ? (
                              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                                  <span className="jg-live-pill jg-live-pill--accent">
                                    <Terminal size={11} aria-hidden="true" /> {runLabels.toolName}
                                  </span>
                                  {runLabels.filePath ? (
                                    <span className="jg-live-mono" style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                                      <FileCode2 size={12} aria-hidden="true" /> {runLabels.filePath}
                                    </span>
                                  ) : null}
                                  {activeTool?.progress ? (
                                    <span className="jg-live-muted">{activeTool.progress}</span>
                                  ) : null}
                                </div>
                                {typeof activeTool?.fraction === 'number' ? (
                                  <div className="jg-live-progress-track" aria-label="Tool progress">
                                    <div
                                      className="jg-live-progress-fill"
                                      style={{ width: `${Math.max(0, Math.min(100, Math.round(activeTool.fraction * 100)))}%` }}
                                    />
                                  </div>
                                ) : null}
                              </div>
                            ) : null}
                          </div>
                        ); })() : null}

                        {/* Deliverables */}
                        {step.deliverables.length > 0 ? (
                          <div className="jg-live-deliverables">
                            <span className="jg-live-muted">Deliverables:</span>
                            {step.deliverables.map((d, di) => (
                              <span key={di} className="jg-live-deliverable-chip">{d}</span>
                            ))}
                          </div>
                        ) : null}

                        {/* Expandable output & verification receipts */}
                        {hasDetails ? (
                          <>
                            <button
                              type="button"
                              className="jg-live-step-expand"
                              aria-expanded={isExpanded}
                              onClick={() => toggleStep(step.step_id)}
                            >
                              {isExpanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                              {step.result ? 'Output' : ''}
                              {step.result && receipts.length > 0 ? ' & ' : ''}
                              {receipts.length > 0 ? `Receipts (${receipts.length})` : ''}
                            </button>

                            {isExpanded ? (
                              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                                {step.result ? <pre className="jg-live-output-pre">{step.result}</pre> : null}
                                {receipts.length > 0 ? (
                                  <div className="jg-live-receipt-list">
                                    {receipts.map((rc) => (
                                      <div key={rc.receipt_id} className="jg-live-receipt-row">
                                        <div>
                                          <span
                                            className={
                                              rc.outcome === 'pass'
                                                ? 'jg-live-pill jg-live-pill--up'
                                                : 'jg-live-pill jg-live-pill--down'
                                            }
                                          >
                                            {rc.outcome}
                                          </span>{' '}
                                          <strong>{rc.kind}</strong>{' '}
                                          <span className="jg-live-mono">{rc.subject}</span>
                                        </div>
                                        <span className="jg-live-muted">
                                          {rc.verifier ? `Verifier: ${rc.verifier}` : rc.receipt_id}
                                        </span>
                                      </div>
                                    ))}
                                  </div>
                                ) : null}
                              </div>
                            ) : null}
                          </>
                        ) : null}
                      </li>
                    );
                  })}
                </ol>
              )}
            </>
          )}
        </section>
      </div>

      <LiveArtifactReview snapshot={snapshot} selectedPlanId={model.selectedPlan?.plan_id ?? selectedPlanId} />
    </div>
  );
}
