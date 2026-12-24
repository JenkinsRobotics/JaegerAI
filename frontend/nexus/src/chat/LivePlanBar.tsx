// Pinned Live Plan & Mid-Flight Steering Bar docked cleanly above the floating Liquid Glass Composer Lens.
// Renders strictly from real active-turn streaming tool calls and subagents — never synthetic steps.
import { useState, type FormEvent } from 'react';
import { Check, ChevronDown, CornerUpRight, Loader2, AlertCircle } from 'lucide-react';
import type { LivePlanSummary } from './live-plan.ts';

export type LivePlanBarProps = {
  plan: LivePlanSummary | null;
  estopActive?: boolean;
  canDirectSteer?: boolean;
  onSteer: (note: string) => Promise<boolean> | void;
  onPrefillSteer: (prefix: string) => void;
};

export function LivePlanBar({
  plan,
  estopActive = false,
  canDirectSteer = false,
  onSteer,
  onPrefillSteer,
}: LivePlanBarProps) {
  const [collapsed, setCollapsed] = useState(true);
  const [steeringStep, setSteeringStep] = useState<string | null>(null);
  const [steerDraft, setSteerDraft] = useState('');
  const [busy, setBusy] = useState(false);

  if (!plan) return null;

  async function submitSteer(e: FormEvent) {
    e.preventDefault();
    const clean = steerDraft.trim();
    if (!clean || busy) return;
    if (!canDirectSteer) {
      onPrefillSteer(clean);
      setSteerDraft('');
      setSteeringStep(null);
      return;
    }
    setBusy(true);
    try {
      const ok = (await onSteer(clean)) !== false;
      if (ok) {
        setSteerDraft('');
        setSteeringStep(null);
      }
    } finally {
      setBusy(false);
    }
  }

  function openStepSteer(stepTitle: string) {
    if (!canDirectSteer) {
      onPrefillSteer(`Regarding "${stepTitle}": `);
      return;
    }
    setCollapsed(false);
    setSteeringStep(stepTitle);
  }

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
        <div className="jg-plan-head-actions">
          <button
            type="button"
            className="jg-plan-step-btn jg-plan-step-accent"
            aria-label="Steer active turn"
            onClick={() => {
              if (canDirectSteer) {
                setCollapsed(false);
                setSteeringStep((prev) => (prev ? null : plan.headline));
              } else {
                onPrefillSteer('');
              }
            }}
          >
            <CornerUpRight size={12} aria-hidden="true" />
            <span>Steer</span>
          </button>
        </div>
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
                {step.steerable && (
                  <button
                    type="button"
                    className="jg-steer-trigger"
                    onClick={() => openStepSteer(step.title)}
                  >
                    Steer step
                  </button>
                )}
              </div>
              {step.detail && <div className="jg-plan-step-detail">{step.detail}</div>}
            </div>
          ))}

          {steeringStep !== null && (
            <form className="jg-steer-form" onSubmit={(e) => void submitSteer(e)}>
              <input
                type="text"
                className="jg-steer-input"
                aria-label="Mid-flight steering note"
                placeholder={`Steer "${steeringStep.slice(0, 42)}" without cancelling…`}
                value={steerDraft}
                disabled={busy}
                autoFocus
                onChange={(e) => setSteerDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Escape') {
                    e.stopPropagation();
                    setSteeringStep(null);
                  }
                }}
              />
              <button type="submit" className="jg-steer-submit" disabled={busy || !steerDraft.trim()}>
                Send steer
              </button>
            </form>
          )}
        </div>
      )}
    </section>
  );
}
