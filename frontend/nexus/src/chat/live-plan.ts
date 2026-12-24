// Pure helpers for Delegative UI controls (Live Plan steps, Turn Checkpoints, and Pop-Out targets).
// Kept side-effect-free so every branch is unit-tested under node:test.
import type { SessionDiffInfo, SubagentRun } from '../gateway/index.ts';
import type { ChatRow, ChatState } from './state.ts';
import { summarize } from './format.ts';

export type LivePlanStepState = 'done' | 'active' | 'failed';

export type LivePlanStep = {
  id: string;
  title: string;
  detail?: string;
  state: LivePlanStepState;
  steerable: boolean;
};

export type LivePlanSummary = {
  headline: string;
  completed: number;
  total: number;
  steps: LivePlanStep[];
};

const FILE_TOOL_RE = /^(?:read_file|edit_file|write_file|apply_patch|create_file|delete_file|list_dir|search_files|diff)$/i;

/** Build a live execution checklist strictly from real active-turn tool calls & subagents (null when idle). */
export function buildLivePlan(
  state: Pick<ChatState, 'pending' | 'turnState'>,
  activeSubagents: readonly SubagentRun[] = [],
): LivePlanSummary | null {
  const pending = state.pending;
  if (!pending && activeSubagents.length === 0) return null;

  const steps: LivePlanStep[] = [];
  if (pending) {
    if (pending.tools.length > 0) {
      for (const tool of pending.tools) {
        const argHint = tool.args !== undefined ? summarize(tool.args).slice(0, 72) : '';
        const stepState: LivePlanStepState =
          tool.status === 'complete' ? 'done' : tool.status === 'error' ? 'failed' : 'active';
        steps.push({
          id: `tool:${tool.callId}`,
          title: argHint ? `${tool.tool} · ${argHint}` : tool.tool,
          detail: tool.error || (tool.status === 'complete' && tool.output ? summarize(tool.output).slice(0, 80) : undefined),
          state: stepState,
          steerable: stepState === 'active',
        });
      }
    } else {
      const phase =
        pending.answer ? 'Streaming reply'
          : pending.reasoning ? 'Reasoning through task'
          : state.turnState && state.turnState !== 'idle' ? `Working · ${state.turnState}`
          : 'Thinking';
      steps.push({
        id: `phase:${pending.requestId || 'active'}`,
        title: phase,
        state: 'active',
        steerable: true,
      });
    }
  }

  for (const sub of activeSubagents) {
    const label = (sub.title || sub.role || sub.agentId).trim();
    steps.push({
      id: `sub:${sub.agentId}`,
      title: `Subagent · ${label.slice(0, 72)}`,
      state: 'active',
      steerable: false,
    });
  }

  if (steps.length === 0) return null;
  const completed = steps.filter((s) => s.state === 'done').length;
  const active = steps.find((s) => s.state === 'active') ?? steps[steps.length - 1];
  return {
    headline: active.title,
    completed,
    total: steps.length,
    steps,
  };
}

export type PopOutTarget = {
  panel: 'files' | 'review' | 'terminal';
  revealPath?: string;
};

const SAFE_REL_PATH_RE = /^([A-Za-z0-9_.-]+(?:\/[A-Za-z0-9_.-]+)+)$/;

/** Extract a safe workspace-relative file path from a code block language header or first-line comment. */
export function extractSafeCodePath(lang: string, code: string): string | undefined {
  const cleanLang = (lang || '').trim();
  const colonIdx = cleanLang.indexOf(':');
  if (colonIdx > 0) {
    const candidate = cleanLang.slice(colonIdx + 1).trim();
    if (SAFE_REL_PATH_RE.test(candidate) && !candidate.includes('..')) return candidate;
  }
  if (SAFE_REL_PATH_RE.test(cleanLang) && !cleanLang.includes('..')) return cleanLang;

  const firstLine = (code || '').split('\n', 1)[0]?.trim() ?? '';
  const m = /^(?:\/\/|#|\/\*|<!--)\s*(?:file:\s*)?([A-Za-z0-9_.-]+(?:\/[A-Za-z0-9_.-]+)+)\b/.exec(firstLine);
  if (m && !m[1].includes('..')) return m[1];
  return undefined;
}

/** Decide which Workbench right-side panel a code block should pop out into. */
export function inferPopOutTarget(lang: string, code: string): PopOutTarget {
  const baseLang = (lang || '').trim().toLowerCase().split(/[:\s]/, 1)[0];
  if (baseLang === 'diff' || baseLang === 'patch') {
    return { panel: 'review' };
  }
  if (baseLang === 'bash' || baseLang === 'sh' || baseLang === 'zsh' || baseLang === 'shell' || baseLang === 'console' || baseLang === 'terminal') {
    return { panel: 'terminal' };
  }
  const revealPath = extractSafeCodePath(lang, code);
  return revealPath ? { panel: 'files', revealPath } : { panel: 'files' };
}

/** Whether a tool call relates to workspace files/diffs and merits a "Open in right panel" affordance. */
export function isWorkspaceFileTool(toolName: string): boolean {
  return FILE_TOOL_RE.test((toolName || '').trim());
}

export type TurnCheckpointBadge = {
  checkpointId?: string;
  changedFilesCount: number;
};

/** Return real checkpoint/diff metadata for the latest settled assistant row, or null when none exists. */
export function resolveTurnCheckpointBadge(
  row: ChatRow,
  isLatestAssistant: boolean,
  sessionDiff: SessionDiffInfo | null | undefined,
): TurnCheckpointBadge | null {
  if (!isLatestAssistant || !sessionDiff) return null;
  if (row.kind === 'failed') return null;
  if (row.kind === 'message' && row.role !== 'assistant') return null;
  const changedFilesCount = Array.isArray(sessionDiff.changedFiles) ? sessionDiff.changedFiles.length : 0;
  const latestCp = Array.isArray(sessionDiff.checkpoints) && sessionDiff.checkpoints.length > 0
    ? sessionDiff.checkpoints[sessionDiff.checkpoints.length - 1]
    : null;
  if (changedFilesCount === 0 && !latestCp) return null;
  return {
    ...(latestCp?.checkpointId ? { checkpointId: latestCp.checkpointId } : {}),
    changedFilesCount,
  };
}

/** Real Gateway execution trust tiers mapped strictly to `GET/PUT /v1/execution-mode` autonomy modes. */
export const TRUST_TIERS = [
  { id: 'ask_on_write', label: 'Ask', hint: 'Ask before file edits and shell commands' },
  { id: 'auto_accept_edits', label: 'Edits', hint: 'Auto-accept workspace edits; ask before commands' },
  { id: 'workspace_sandbox', label: 'Auto', hint: 'Autonomous inside the workspace sandbox' },
] as const;

export type SafeTrustTierId = (typeof TRUST_TIERS)[number]['id'];

export function isFullAccessMode(autonomyMode: string | null | undefined): boolean {
  const m = String(autonomyMode || '').trim().toLowerCase();
  return m === 'full_access' || m === 'yolo' || m === 'unattended';
}
