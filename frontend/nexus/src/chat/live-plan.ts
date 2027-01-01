// Pure helpers for Delegative UI controls (Live Plan steps, Turn Checkpoints, and Pop-Out targets).
// Kept side-effect-free so every branch is unit-tested under node:test.
import type { SessionDiffInfo, SubagentRun } from '../gateway/index.ts';
import type { ChatRow, ChatState } from './state.ts';

export type LivePlanStepState = 'done' | 'active' | 'paused' | 'failed' | 'pending' | 'skipped';

export type LivePlanStep = {
  id: string;
  title: string;
  state: LivePlanStepState;
};

export type LivePlanSummary = {
  headline: string;
  completed: number;
  total: number;
  steps: LivePlanStep[];
  explicitChecklist?: boolean;
  replyPending: boolean;
};

const FILE_TOOL_RE = /^(?:read_file|edit_file|write_file|apply_patch|create_file|delete_file|list_dir|search_files|diff)$/i;

/** Build a live execution checklist from `update_steps` (when active) or real active-turn tool calls & subagents. */
export function buildLivePlan(
  state: Pick<ChatState, 'pending' | 'turnState'> & Partial<Pick<ChatState, 'todoSteps' | 'todoRequestId'>>,
  activeSubagents: readonly SubagentRun[] = [],
): LivePlanSummary | null {
  const pending = state.pending;
  const todoSteps = Array.isArray(state.todoSteps) ? state.todoSteps : [];
  const hasIncompleteTodos = todoSteps.some((s) => s.status === 'in_progress' || s.status === 'pending' || s.status === 'failed');

  // Saved steps describe progress, not liveness. A different reply gets its own activity.
  const ownsChecklist = !pending || state.todoRequestId === undefined || state.todoRequestId === pending.requestId;
  if (ownsChecklist && todoSteps.length > 0 && (pending || activeSubagents.length > 0 || hasIncompleteTodos)) {
    const steps: LivePlanStep[] = todoSteps.map((s) => ({
      id: `todo:${s.id}`,
      title: s.title,
      state:
        s.status === 'done' ? 'done'
        : s.status === 'in_progress' ? (pending ? 'active' : 'paused')
        : s.status === 'failed' ? 'failed'
        : s.status === 'skipped' ? 'skipped'
        : 'pending',
    }));
    for (const sub of activeSubagents) {
      const label = (sub.title || sub.role || sub.agentId).trim();
      steps.push({
        id: `sub:${sub.agentId}`,
        title: `Subagent · ${label.slice(0, 72)}`,
        state: 'active',
      });
    }
    const completed = steps.filter((s) => s.state === 'done' || s.state === 'skipped').length;
    const active = steps.find((s) => s.state === 'paused') ?? steps.find((s) => s.state === 'active') ?? steps.find((s) => s.state === 'pending') ?? steps[steps.length - 1];
    return {
      headline: active.title,
      completed,
      total: steps.length,
      steps,
      explicitChecklist: true,
      replyPending: Boolean(pending),
    };
  }

  if (!pending && activeSubagents.length === 0) return null;

  const steps: LivePlanStep[] = [];
  if (pending) {
    if (pending.tools.length > 0) {
      for (const tool of pending.tools) {
        const stepState: LivePlanStepState =
          tool.status === 'complete' ? 'done' : tool.status === 'error' ? 'failed' : 'active';
        steps.push({
          id: `tool:${tool.callId}`,
          title: tool.tool === 'shell' ? 'Shell command' : tool.tool,
          state: stepState,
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
      });
    }
  }

  for (const sub of activeSubagents) {
    const label = (sub.title || sub.role || sub.agentId).trim();
    steps.push({
      id: `sub:${sub.agentId}`,
      title: `Subagent · ${label.slice(0, 72)}`,
      state: 'active',
    });
  }

  if (steps.length === 0) return null;
  const completed = steps.filter((s) => s.state === 'done').length;
  const active = steps.find((s) => s.state === 'active') ?? steps[steps.length - 1];
  return {
    headline: active.title,
    replyPending: Boolean(pending),
    completed,
    total: steps.length,
    steps,
  };
}

/** Completed steps can still be followed by more tools or a final reply. */
export function planStatus(plan: LivePlanSummary | null, estopActive = false): string {
  if (estopActive) return 'E-Stop latched';
  if (!plan) return 'Pending';
  if (plan.steps.some(step => step.state === 'active')) return 'Progress';
  if (plan.steps.some(step => step.state === 'failed')) return 'Failed';
  if (plan.steps.some(step => step.state === 'paused')) return 'Paused';
  if (plan.completed !== plan.total) return 'Pending';
  return plan.replyPending ? 'Reply in progress' : 'Complete';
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

const editTools = new Set(['write_file', 'edit_file', 'apply_patch', 'delete_file']);

/** The gateway retains a session diff across later read-only and interrupted turns. */
export function latestEditRowId(rows: readonly ChatRow[], diff?: SessionDiffInfo | null): string | null {
  if (!diff?.changedFiles.length) return null;
  const relative = (path: string) => path.startsWith(diff.workspace + '/')
    ? path.slice(diff.workspace.length + 1) : path.replace(/^\.\//, '');
  const changed = new Set(diff.changedFiles.map(relative));
  for (let i = rows.length - 1; i >= 0; i--) {
    const row = rows[i];
    if (row.kind === 'failed' || row.error) continue;
    if (row.kind === 'reply' ? row.status !== 'complete' : row.role !== 'assistant' || row.classification === 'alert') continue;
    const edits = row.tools?.filter(t => editTools.has(t.tool) && t.status === 'complete' && !t.error);
    if (!edits?.length) continue;
    const matches = edits.some(({ args }) => {
      if (!args || typeof args !== 'object' || !('path' in args) || typeof args.path !== 'string') return false;
      return changed.has(relative(args.path));
    });
    return matches ? row.id : null;
  }
  return null;
}

/** Workspace snapshots are newest first and can belong to a different conversation. */
export function resolveTurnCheckpointBadge(
  row: ChatRow,
  isEditRow: boolean,
  sessionDiff: SessionDiffInfo | null | undefined,
): TurnCheckpointBadge | null {
  if (!isEditRow || !sessionDiff) return null;
  if (row.kind === 'failed') return null;
  if (row.kind === 'message' && row.role !== 'assistant') return null;
  const changedFilesCount = Array.isArray(sessionDiff.changedFiles) ? sessionDiff.changedFiles.length : 0;
  const newest = sessionDiff.checkpoints?.[0];
  const latestCp = newest?.label?.startsWith('turn:' + sessionDiff.sessionId + ':step')
    && newest.workspace === sessionDiff.workspace ? newest : null;
  if (!changedFilesCount || (row.kind === 'reply' && row.status !== 'complete')) return null;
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
