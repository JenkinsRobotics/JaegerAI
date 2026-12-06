import { useMemo } from "react";
import { turns, type ActivityEvent } from "../activity/model";
import { StepList } from "../activity/StepList";

export function InlineActivity({
  events,
  requestId,
}: {
  events: ActivityEvent[];
  requestId?: string;
}) {
  const turn = useMemo(
    () =>
      requestId
        ? turns(events.filter((e) => e.request_id === requestId))[0]
        : undefined,
    [events, requestId],
  );
  if (!turn?.steps.length) return null;
  const tools = turn.steps.filter((step) => step.kind === "tool").length;
  return (
    <details className="inline-activity">
      <summary>
        {tools > 0
          ? `Activity · ${tools} tool ${tools === 1 ? "call" : "calls"} · ${turn.status}`
          : `Activity · Reasoning · ${turn.status}`}
      </summary>
      <StepList steps={turn.steps} />
    </details>
  );
}
