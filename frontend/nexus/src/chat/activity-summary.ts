import type { ToolStatus } from './state.ts';

export function activitySummary(states: readonly ToolStatus[]) {
  const running = states.filter(s => s === 'running').length;
  const failed = states.filter(s => s === 'error').length;
  if (!running && !failed) return `${states.length} steps completed`;
  return [
    `${states.length - running - failed} of ${states.length} done`,
    running && `${running} running`,
    failed && `${failed} failed`,
  ].filter(Boolean).join(' · ');
}
