import type { ToolCall, ToolStatus } from './state.ts';

type ActivityStatus = ToolStatus | 'stopped';

// Keep the Gateway result for inspection, including late completions after Stop.
export function activityStatus(tool: ToolCall): ActivityStatus {
  return tool.stoppedByOwner && tool.status === 'error' &&
    /^(?:stopped by owner|(?:approval )?denied|cancelled|canceled|aborted)\b/i.test(tool.error ?? '')
    ? 'stopped' : tool.status;
}

export function activitySummary(states: readonly ActivityStatus[]) {
  const running = states.filter(s => s === 'running').length;
  const failed = states.filter(s => s === 'error').length;
  const stopped = states.filter(s => s === 'stopped').length;
  if (!running && !failed && !stopped) return `${states.length} steps completed`;
  return [
    `${states.length - running - failed - stopped} of ${states.length} done`,
    running && `${running} running`,
    stopped && `${stopped} stopped`,
    failed && `${failed} failed`,
  ].filter(Boolean).join(' · ');
}
