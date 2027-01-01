import { workRequest, workSources } from './work.ts';

export type AgentSessionMsg = {
  id?: number;
  content: string;
  metadata?: { sender?: string; kind?: string; headline?: string };
  created_at?: number;
};

export type SubagentRun = {
  agent_id: string;
  role: string;
  title?: string;
  task: string;
  goal_id?: string;
  status: string;
  started_at?: number;
  finished_at?: number | null;
  steps?: number;
  summary?: string;
  error?: string;
};

export type JournalAction = {
  action_id?: string;
  kind: string;
  status: string;
  reason?: string;
  summary: string;
  created_at?: number;
};

export type CheckBackRow = {
  check_id: string;
  when_text: string;
  due_at: number;
  note: string;
  status: string;
};

export function readActivityLogs(signal: AbortSignal) {
  const init = { signal };
  return Promise.allSettled([
    workRequest<{ok: true; agent_messages: AgentSessionMsg[]; check_backs: CheckBackRow[]}>(workSources.board, init),
    workRequest<{ok: true; subagents: SubagentRun[]}>(workSources.agents, init),
    workRequest<{ok: true; actions: JournalAction[]}>('/v1/cognition/actions?limit=40', init),
  ]);
}

export async function cancelScheduledCheck(id: string) {
  const response = await fetch('/v1/autonomy/check-backs/' + encodeURIComponent(id) + '/cancel', { method: 'POST' });
  if (!response.ok) throw new Error('Cancel failed');
}
