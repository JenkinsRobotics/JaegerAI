// Plugin 2: Real-Context Office Adapter.
// Maps LiveWorkViewProps to live agent cards, active tool/file, assigned plan step, health strip, and receipts.

import { useMemo } from 'react';
import {
  AlertTriangle,
  Bot,
  FileCode2,
  ListChecks,
  MessageSquare,
  ShieldAlert,
  ShieldCheck,
  Terminal,
} from 'lucide-react';
import type { LiveWorkViewProps } from './liveWorkPlugin.ts';
import { buildOfficeModel } from './officeLiveWorkModel.ts';
import './live-work.css';

export function OfficeLiveWorkView({
  snapshot,
  connection,
  error,
  onOpenChat,
}: LiveWorkViewProps) {
  const model = useMemo(() => buildOfficeModel(snapshot), [snapshot]);

  if (connection === 'loading' && !snapshot) {
    return <p className="jg-live-muted">Loading active agents…</p>;
  }

  if (!snapshot) {
    return (
      <div className="jg-live-panel" role="status">
        <p className="jg-live-muted">{error || 'No live work snapshot available.'}</p>
      </div>
    );
  }

  return (
    <div className="jg-live-office-wrap">
      {/* Health strip */}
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
          </div>
        </section>
      ) : null}

      {/* Active agent cards */}
      <section className="jg-live-panel" aria-label="Active agents">
        <div className="jg-live-panel-head">
          <h2>
            <Bot size={14} style={{ verticalAlign: '-2px', marginRight: 6 }} aria-hidden="true" />
            Active Agents ({model.agents.length})
          </h2>
        </div>

        {model.agents.length === 0 ? (
          <p className="jg-live-muted">No agents currently running.</p>
        ) : (
          <div className="jg-live-agent-grid">
            {model.agents.map(({ run, currentTool, assignedStep, assignedPlanTitle }) => (
              <article key={run.run_id} className="jg-live-agent-card">
                <div className="jg-live-agent-head">
                  <div>
                    <strong>{run.agent}</strong>{' '}
                    <span className="jg-live-muted">· {run.kind}</span>
                  </div>
                  <span
                    className={
                      run.status === 'waiting_approval'
                        ? 'jg-live-pill jg-live-pill--degraded'
                        : 'jg-live-pill jg-live-pill--accent'
                    }
                  >
                    {run.status}
                  </span>
                </div>

                {run.task ? <p className="jg-live-muted">{run.task}</p> : null}

                {/* Current tool & file */}
                {currentTool ? (
                  <div className="jg-live-run-banner">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <span className="jg-live-pill jg-live-pill--accent">
                        <Terminal size={11} aria-hidden="true" /> {currentTool.tool}
                      </span>
                      {currentTool.file ? (
                        <span className="jg-live-mono" style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                          <FileCode2 size={12} aria-hidden="true" /> {currentTool.file}
                        </span>
                      ) : null}
                    </div>
                    {currentTool.progress ? <span className="jg-live-muted">{currentTool.progress}</span> : null}
                  </div>
                ) : null}

                {/* Assigned step */}
                {assignedStep ? (
                  <div className="jg-live-receipt-row">
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                      <ListChecks size={13} aria-hidden="true" />
                      <strong>{assignedStep.key || assignedStep.step_id}</strong> {assignedStep.title}
                      {assignedPlanTitle ? <span className="jg-live-muted">({assignedPlanTitle})</span> : null}
                    </span>
                    <span className="jg-live-pill jg-live-pill--muted">{assignedStep.verification}</span>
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
            ))}
          </div>
        )}
      </section>

      {/* Recent outcomes (receipts) */}
      <section className="jg-live-panel" aria-label="Recent outcomes">
        <div className="jg-live-panel-head">
          <h2>Recent Outcomes ({model.recentOutcomes.length})</h2>
        </div>

        {model.recentOutcomes.length === 0 ? (
          <p className="jg-live-muted">No verification receipts recorded.</p>
        ) : (
          <div className="jg-live-receipt-list">
            {model.recentOutcomes.map(({ receipt, checkCount }) => (
              <div key={receipt.receipt_id} className="jg-live-receipt-row">
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <span
                    className={
                      receipt.outcome === 'pass'
                        ? 'jg-live-pill jg-live-pill--up'
                        : 'jg-live-pill jg-live-pill--down'
                    }
                  >
                    {receipt.outcome === 'pass' ? (
                      <ShieldCheck size={12} aria-hidden="true" />
                    ) : (
                      <ShieldAlert size={12} aria-hidden="true" />
                    )}
                    {receipt.outcome}
                  </span>
                  <strong>{receipt.kind}</strong>
                  <span className="jg-live-mono">{receipt.subject}</span>
                </div>
                <span className="jg-live-muted">
                  {receipt.verifier ? `Verifier: ${receipt.verifier}` : ''}
                  {receipt.verifier && checkCount > 0 ? ' · ' : ''}
                  {checkCount > 0 ? `${checkCount} checks` : ''}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
