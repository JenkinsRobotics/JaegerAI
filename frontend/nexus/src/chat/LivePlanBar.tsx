// Activity only: the composer owns all user steering and queued messages.
import { useState } from 'react';
import { Check, ChevronDown, Loader2, AlertCircle } from 'lucide-react';
import type { LivePlanSummary } from './live-plan.ts';

export type LivePlanBarProps = {
  plan: LivePlanSummary | null;
  estopActive?: boolean;
};

export function LivePlanBar({
  plan,
  estopActive = false,
}: LivePlanBarProps) {
  const [collapsed, setCollapsed] = useState(true);
  if (!plan) return null;

  return (
    <section
      className="jg-plan-dock plan-dock jg-glass-material"
      aria-label="Active execution plan"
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
          <span className="jg-plan-spinner" aria-hidden="true" />
          <span className="jg-plan-summary">{estopActive ? `E-Stop latched · ${plan.headline}` : plan.headline}</span>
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
                  {step.state === 'done' ? <Check size={11} /> : step.state === 'failed' ? <AlertCircle size={11} /> : step.state === 'active' ? <Loader2 size={11} className="jg-spin" /> : index + 1}
                </span>
                <span className="jg-plan-step-title" title={step.title}>{step.title}</span>
              </div>
            </div>
          ))}


        </div>
      )}
    </section>
  );
}
