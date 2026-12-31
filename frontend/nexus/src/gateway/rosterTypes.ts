// Typed contracts for Workstream D (chat roster), consuming B's session lifecycle routes
// and C's assignment routes without editing shared src/gateway/types.ts.
import type { SessionSummary } from './types.ts';

export type AgentLevel = 'lead' | 'teammate' | 'worker';
export type RosterStatus = 'working' | 'waiting_on_you' | 'stalled' | 'idle';
export type RosterSection = 'lead' | 'active' | 'groups' | 'team' | 'footer';
export type SessionLifecycle = 'active' | 'ended' | 'retired' | 'archived';

export type AssignmentState =
  | 'planned'
  | 'running'
  | 'verifying'
  | 'completed'
  | 'waiting'
  | 'blocked'
  | 'interrupted'
  | 'recovering'
  | 'failed'
  | 'cancelled';

export interface RosterSessionSummary extends SessionSummary {
  lifecycle?: SessionLifecycle;
  parentSessionId?: string | null;
  successorSessionId?: string | null;
  generation?: number;
  startupDefault?: boolean;
  isDispatcher?: boolean;
  isDispatch?: boolean;
  isHome?: boolean;
  worktree?: string | null;
  workspace?: string | null;
  agentId?: string | null;
  projectId?: string | null;
}

export interface AssignmentSummary {
  assignmentId: string;
  agentId: string;
  sessionId: string;
  parentAgentId: string | null;
  projectId: string | null;
  title: string;
  state: AssignmentState | string;
  rolePreset: string | null;
  batchId: string | null;
  updatedAt: number;
  evidenceSummary: string;
  failureReason: string | null;
}

export interface AssignmentQuery {
  agentId?: string;
  sessionId?: string;
  state?: string;
  projectId?: string;
}

export interface AssignmentHistoryStep {
  stepId: string;
  title: string;
  state: string;
  updatedAt: number | null;
  output?: string;
}

export interface AssignmentToolCall {
  callId: string;
  tool: string;
  file?: string;
  summary?: string;
  ok?: boolean;
  outputPreview?: string;
}

export interface AssignmentHistory {
  assignmentId: string;
  steps: AssignmentHistoryStep[];
  toolCalls: AssignmentToolCall[];
  output: string;
  failureReason: string | null;
}

export interface NewConversationResult {
  sessionId: string;
  parentSessionId: string | null;
  agentId: string;
  title: string;
  fresh: boolean;
}

export interface SessionLifecycleEvent {
  sessionId: string;
  lifecycle: SessionLifecycle;
  successorSessionId: string | null;
  generation: number;
}

export type RosterClientResult<T> =
  | { ok: true; data: T }
  | { ok: false; unavailable: boolean; status?: number; error: string };
