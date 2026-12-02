import { ToolRow } from "./ToolRow";
import { Code } from "./Details";
import type { Step } from "./model";

/** Both chat and the inspector render the same recorded, redacted steps. */
export function StepList({ steps }: { steps: Step[] }) {
  return (
    <div className="activity-steps">
      {steps.map((step) =>
        step.kind === "tool" ? (
          <ToolRow key={step.id} step={step} />
        ) : (
          <details key={step.id} className="activity-step activity-note">
            <summary>{step.label}</summary>
            <Code label={step.label} value={step.text} />
          </details>
        ),
      )}
    </div>
  );
}
