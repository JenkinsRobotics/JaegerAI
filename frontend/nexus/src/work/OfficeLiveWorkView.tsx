// Plugin 2: Real-Context Office Adapter.
// Renders live agent desks with real active runs, safe labels (step title, tool name, file path,
// agent, status), system health strip, and recent verification outcomes.

import { useMemo } from 'react';
import { Activity, AlertTriangle, CheckCircle2, FileCode2, MessageSquare, ShieldAlert, Wrench } from 'lucide-react';
import { ViewEmptyState, ViewLoadingState } from '../ui/ViewState.tsx';
import type { LiveWorkViewProps } from './liveWorkPlugin.ts';
import { buildOfficeModel } from './officeLiveWorkModel.ts';
import './live-work.css';

export function OfficeLiveWorkView({
  snapshot,
  connection,
  onOpenChat,
}: LiveWorkViewProps) {
  const model = useMemo(() => buildOfficeModel(snapshot), [snapshot]);

  if (!snapshot && connection === 'loading') {
    return (
      <ViewLoadingState
        title="Loading Live Office…"
        detail="Connecting to active agents, plan steps, and system health."
      />
    );
  }

  if (!snapshot) {
    return (
      <ViewEmptyState
        title="No live work snapshot available"
        description="Refresh the live feed to load active agents and system health."
      />
    );
  }

  return (
    <div className="jg-live-office-wrap">
      {model.health ? (
        <section className="jg-live-health-bar" aria-label="Office system health">
          <div className="jg-live-health-pills">
            <span className="jg-live-pill jg-live-pill--up">
              <CheckCircle2 size={12} aria-hidden="true" /> {model.health.up} up
            </span>
            <span className="jg-live-pill jg-live-pill--degraded">
              <AlertTriangle size={12} aria-hidden="true" /> {model.health.degraded} degraded
            </span>
            <span className="jg-live-pill jg-live-pill--down">
              <ShieldAlert size={12} aria-hidden="true" /> {model.health.down} down
            </span>
            <span className="jg-live-pill jg-live-pill--neutral">
              {model.health.openDefectCount} open defect{model.health.openDefectCount === 1 ? '' : 's'}
            </span>
          </div>
          {!model.health.enabled ? <span className="jg-live-pill jg-live-pill--muted">Module status disabled</span> : null}
          {model.health.defectiveModules.length > 0 ? (
            <div className="jg-live-muted">
              Defects: {model.health.defectiveModules.map((m) => m.module).join(', ')}
            </div>
          ) : null}
        </section>
      ) : null}

      <section aria-label="Active agents in office">
        <div className="jg-live-panel-head">
          <h3>Active agents ({model.agents.length})</h3>
        </div>
        {model.agents.length === 0 ? (
          <ViewEmptyState
            title="No active runs right now"
            description="When agents or subagents start work, each desk appears here with live step, tool, file, and status."
          />
        ) : (
          <div className="jg-live-agent-grid">
            {model.agents.map((row) => {
              const { safeLabels } = row;
              return (
                <article key={row.run.run_id} className="jg-live-agent-card">
                  <div className="jg-live-agent-head">
                    <div>
                      <strong>{safeLabels.agent}</strong>
                      <span className="jg-live-muted"> · {row.run.kind}</span>
                    </div>
                    <span className={`jg-live-pill jg-live-pill--${safeLabels.statusTone === 'waiting' ? 'degraded' : safeLabels.statusTone === 'active' ? 'up' : 'neutral'}`}>
                      <Activity size={11} aria-hidden="true" /> {safeLabels.statusLabel}
                    </span>
                  </div>

                  <p className="jg-live-agent-step">
                    <strong>Step:</strong> {safeLabels.stepTitle}
                    {row.assignedPlanTitle ? (
                      <span className="jg-live-muted"> ({row.assignedPlanTitle})</span>
                    ) : null}
                  </p>

                  <div className="jg-live-agent-tools" aria-label="Active tool and file">
                    <span className="jg-live-pill jg-live-pill--neutral">
                      <Wrench size={11} aria-hidden="true" /> {safeLabels.toolName}
                    </span>
                    {safeLabels.filePath ? (
                      <span className="jg-live-pill jg-live-pill--neutral jg-live-mono">
                        <FileCode2 size={11} aria-hidden="true" /> {safeLabels.filePath}
                      </span>
                    ) : null}
                  </div>

                  {row.currentTool?.progress ? (
                    <p className="jg-live-muted">{row.currentTool.progress}</p>
                  ) : null}

                  {row.run.session_id ? (
                    <button
                      type="button"
                      className="jg-live-action-btn"
                      onClick={() => onOpenChat(row.run.session_id)}
                    >
                      <MessageSquare size={12} aria-hidden="true" /> Open chat
                    </button>
                  ) : null}
                </article>
              );
            })}
          </div>
        )}
      </section>

      {model.recentOutcomes.length > 0 ? (
        <section aria-label="Recent verification outcomes">
          <div className="jg-live-panel-head">
            <h3>Recent verification receipts ({model.recentOutcomes.length})</h3>
          </div>
          <div className="jg-live-receipt-list">
            {model.recentOutcomes.slice(0, 8).map(({ receipt, checkCount }) => (
              <div key={receipt.receipt_id} className="jg-live-receipt-row">
                <div>
                  <span
                    className={
                      receipt.outcome === 'pass'
                        ? 'jg-live-pill jg-live-pill--up'
                        : 'jg-live-pill jg-live-pill--down'
                    }
                  >
                    {receipt.outcome}
                  </span>{' '}
                  <strong>{receipt.kind}</strong>{' '}
                  <span className="jg-live-mono">{receipt.subject}</span>
                </div>
                <span className="jg-live-muted">
                  {checkCount} check{checkCount === 1 ? '' : 's'}
                  {receipt.verifier ? ` · ${receipt.verifier}` : ''}
                </span>
              </div>
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}
