import "./chat.css";
import "./panes.css";
import "./robot/app.css";
import { ErrorBoundary } from "./ErrorBoundary";
import { BodySession } from "./robot/BodySession";
import type { Config as BodyConfig } from "./robot/agent";
import { StudioRouteSwitch } from "./StudioRouteSwitch";
import { StudioShell } from "./StudioShell";
import { useStudioSession } from "./useStudioSession";

export type * from "./types";
export { api } from "./api";

// Canonical AsyncAPI 3.0 Gateway session event literals verified by external contract checks.
export const GATEWAY_SESSION_EVENTS = [
  "run.started",
  "text.delta",
  "run.completed",
  "run.cancelled",
  "run.failed",
  "bot.dm",
  "subagent.completed",
  "thinking.delta",
  "tool.started",
  "tool.completed",
  "tool.failed",
  "approval.requested",
  "approval.resolved",
  "scheduled.result",
  "queue.updated",
  "run.steered",
] as const;

export function App({ compact = false, body }: { compact?: boolean; body?: BodyConfig }) {
  return (
    <ErrorBoundary label="Jaeger Studio">
      {body ? <BodySession config={body} /> : <OperatorApp compact={compact} />}
    </ErrorBoundary>
  );
}

function OperatorApp({ compact = false }: { compact?: boolean }) {
  const session = useStudioSession(compact);
  return (
    <StudioShell compact={compact} session={session}>
      <StudioRouteSwitch compact={compact} session={session} />
    </StudioShell>
  );
}
