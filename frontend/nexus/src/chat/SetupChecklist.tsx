import { useState } from 'react';
import { CheckCircle2, Circle, X } from 'lucide-react';
import {
  areRequiredStepsDone,
  countCompletedSteps,
  type SetupStep,
} from './setup-checklist-model.ts';
import './setup-checklist.css';

export type SetupChecklistProps = {
  name: string;
  steps: readonly SetupStep[];
  disabled?: boolean;
  onSendPrompt: (prompt: string) => void;
  onOpenSettings?: (tab?: string) => void;
  onComplete: () => Promise<void>;
  onDismiss: () => void;
};

export function SetupChecklist({
  name,
  steps,
  disabled,
  onSendPrompt,
  onOpenSettings,
  onComplete,
  onDismiss,
}: SetupChecklistProps) {
  const [completing, setCompleting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const counts = countCompletedSteps(steps);
  const allRequiredDone = areRequiredStepsDone(steps);

  async function handleComplete() {
    if (completing) return;
    setCompleting(true);
    setError(null);
    try {
      await onComplete();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not complete setup.');
    } finally {
      setCompleting(false);
    }
  }

  function handleStepAction(step: SetupStep) {
    if (step.action === 'open_settings') {
      onOpenSettings?.(step.settingsTab);
    } else if (step.action === 'send_prompt' && step.prompt && !disabled) {
      onSendPrompt(step.prompt);
    }
  }

  return (
    <section className="nx-setup" aria-label="First-run setup checklist">
      <header className="nx-setup-head">
        <div className="nx-setup-eyebrow">
          <span>First-run setup</span>
          <span className="nx-setup-progress">
            {allRequiredDone
              ? 'Ready to finish'
              : String(counts.requiredDone) + ' of ' + String(counts.requiredTotal) + ' required'}
          </span>
        </div>
        <h1 className="nx-setup-title">Get {name} ready</h1>
        <p className="nx-setup-sub">
          Steps tick off automatically as you try them. Dismiss any time, or reopen from Settings → Advanced.
        </p>
      </header>

      <ul className="nx-setup-list">
        {steps.map((step) => {
          const canAct =
            !step.done &&
            step.action !== 'none' &&
            (step.action === 'open_settings' ? Boolean(onOpenSettings) : Boolean(step.prompt));
          return (
            <li key={step.id} className="nx-setup-item" data-done={step.done ? 'true' : 'false'}>
              <span className="nx-setup-check" aria-hidden="true">
                {step.done ? <CheckCircle2 size={18} /> : <Circle size={18} />}
              </span>
              <div className="nx-setup-copy">
                <span className="nx-setup-item-title">
                  <span>{step.title}</span>
                  {step.optional && <span className="nx-setup-optional">Optional</span>}
                </span>
                <span className="nx-setup-item-desc">{step.description}</span>
              </div>
              {step.done ? (
                <span className="nx-setup-done-tag">Done</span>
              ) : canAct ? (
                <button
                  type="button"
                  className="nx-setup-step-btn"
                  disabled={step.action === 'send_prompt' && disabled}
                  onClick={() => handleStepAction(step)}
                >
                  {step.actionLabel ?? 'Start'}
                </button>
              ) : null}
            </li>
          );
        })}
      </ul>

      <div className="nx-setup-actions">
        <button
          type="button"
          className="nx-setup-complete"
          disabled={completing || disabled}
          onClick={() => void handleComplete()}
        >
          {completing ? 'Saving…' : allRequiredDone ? 'Finish setup' : 'Mark setup complete'}
        </button>
        <button type="button" className="nx-setup-dismiss" onClick={onDismiss}>
          <X size={12} aria-hidden="true" />
          <span>Dismiss</span>
        </button>
      </div>
      {error && (
        <p className="nx-setup-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
