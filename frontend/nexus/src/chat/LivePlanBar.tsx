// Activity & executable plan approval dock above the composer.
import { useEffect, useState } from 'react';
import { Check, ChevronDown, Loader2, AlertCircle, Pause, Play, X } from 'lucide-react';
import type { LivePlanSummary } from './live-plan.ts';
import type { WorkPlanProposal } from '../gateway/types.ts';

export type LivePlanBarProps = {
  plan: LivePlanSummary | null;
  proposedPlan?: WorkPlanProposal | null;
  planBusy?: boolean;
  onProceedPlan?: (planId: string) => void;
  onDismissPlan?: (planId: string) => void;
  estopActive?: boolean;
};

export function LivePlanBar({
  plan,
  proposedPlan = null,
  planBusy = false,
  onProceedPlan,
  onDismissPlan,
  estopActive = false,
}: LivePlanBarProps) {
  const [collapsed, setCollapsed] = useState(true);
  const [proposalCollapsed, setProposalCollapsed] = useState(false);

  useEffect(() => {
    if (plan?.explicitChecklist) setCollapsed(false);
  }, [plan?.explicitChecklist]);

  // Background runs already have a dedicated, stoppable transcript card.
  // Only filter the display; native activity reporting still gets all runs.
  if (plan && !estopActive) {
    const steps = plan.steps.filter(step => !step.id.startsWith('sub:'));
    if (steps.length !== plan.steps.length) {
      const current = steps.find(step => step.state === 'paused') ?? steps.find(step => step.state === 'active') ?? steps.find(step => step.state === 'pending');
      plan = steps.length ? { ...plan, steps, total: steps.length,
        headline: current?.title ?? steps[steps.length - 1].title } : null;
    }
  }
  if (!plan && !proposedPlan) return null;
  const running = !estopActive && plan?.steps.some(step => step.state === 'active');
  const status = estopActive ? 'E-Stop latched' : running ? 'Progress'
    : plan?.steps.some(step => step.state === 'failed') ? 'Failed'
    : plan?.steps.some(step => step.state === 'paused') ? 'Paused'
    : plan?.completed === plan?.total ? 'Complete' : 'Pending';

  return (
    <>
      {proposedPlan && (
        <section
          className="jg-plan-dock plan-dock jg-glass-material"
          aria-label="Executable work plan ready for approval"
          data-collapsed={proposalCollapsed ? 'true' : 'false'}
          data-estop={estopActive ? 'true' : undefined}
        >
          <div className="jg-plan-head">
            <button
              type="button"
              className="jg-plan-toggle"
              aria-expanded={!proposalCollapsed}
              onClick={() => setProposalCollapsed((c) => !c)}
            >
              <span className="jg-plan-spinner" aria-hidden="true" />
              <span className="jg-plan-summary">Plan ready · {proposedPlan.title}</span>
              <span className="jg-plan-progress">{proposedPlan.items.length} step{proposedPlan.items.length === 1 ? '' : 's'}</span>
              <ChevronDown size={14} className="jg-plan-caret" aria-hidden="true" />
            </button>
            <div className="jg-plan-head-actions">
              {onProceedPlan && (
                <button
                  type="button"
                  className="jg-plan-step-btn jg-plan-step-accent"
                  disabled={planBusy || estopActive}
                  onClick={() => onProceedPlan(proposedPlan.id)}
                  title="Approve and execute all plan steps continuously"
                >
                  <Play size={11} aria-hidden="true" />
                  <span>{planBusy ? 'Starting…' : 'Proceed'}</span>
                </button>
              )}
              {onDismissPlan && (
                <button
                  type="button"
                  className="jg-plan-step-btn"
                  disabled={planBusy}
                  aria-label="Dismiss plan"
                  title="Dismiss plan"
                  onClick={() => onDismissPlan(proposedPlan.id)}
                >
                  <X size={11} aria-hidden="true" />
                </button>
              )}
            </div>
          </div>

          {!proposalCollapsed && proposedPlan.items.length > 0 && (
            <div className="jg-plan-steps" role="list">
              {proposedPlan.items.map((step, index) => (
                <div key={step.key || index} className="jg-plan-step" data-state="pending" role="listitem">
                  <div className="jg-plan-step-row">
                    <span className="jg-step-badge" aria-hidden="true">{index + 1}</span>
                    <span className="jg-plan-step-title" title={step.brief || step.title}>
                      {step.title}{step.forBot ? ` · ${step.forBot}` : ''}
                    </span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}
      {plan && (
        <section
          className="jg-plan-dock plan-dock jg-glass-material"
          aria-label={`Execution plan: ${status}`}
          data-collapsed={collapsed ? 'true' : 'false'}
          data-estop={estopActive ? 'true' : undefined}
        >
          <div className="jg-plan-head">
            <button
              type="button"
              className="jg-plan-toggle"
              aria-expanded={!collapsed}
              onClick={() => setCollapsed((c) => !c)}
            >
              {running && <span className="jg-plan-spinner" aria-hidden="true" />}
              <span className="jg-plan-summary">{collapsed ? (running ? plan.headline : `${status} · ${plan.headline}`) : status}</span>
              <span className="jg-plan-progress">{plan.completed}/{plan.total}</span>
              <ChevronDown size={14} className="jg-plan-caret" aria-hidden="true" />
            </button>
          </div>

          {!collapsed && (
            <div className="jg-plan-steps" role="list">
              {plan.steps.map((step, index) => (
                <div key={step.id} className="jg-plan-step" data-state={step.state} role="listitem">
                  <div className="jg-plan-step-row">
                    <span className="jg-step-badge" aria-hidden="true">
                      {step.state === 'done' ? <Check size={11} /> : step.state === 'failed' ? <AlertCircle size={11} /> : step.state === 'paused' || (estopActive && step.state === 'active') ? <Pause size={11} /> : step.state === 'active' ? <Loader2 size={11} className="jg-spin" /> : index + 1}
                    </span>
                    <span className="jg-plan-step-title" title={step.title}>{step.title}</span>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}
    </>
  );
}
