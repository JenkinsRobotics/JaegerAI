// Typed Gateway client for Workstream F: Teammates CRUD/permissions/retire,
// Worker history (/v1/assignments*), and Promotion proposals (/v1/workers/promotion-proposals*).
// Kept inside src/gateway/ to preserve the Nexus Lego boundary.

export type AgentLevel = 'lead' | 'teammate' | 'worker';
export type ApprovalLevel = 'ask_on_write' | 'auto_accept_edits' | 'workspace_sandbox' | 'full_access';
export type SendPolicy = 'ask' | 'allow_connected';

export interface TeammateRecord {
  teammate_id: string;
  agent_id: string;
  id: string;
  name: string;
  callsign: string;
  role: string;
  specialty: string;
  description: string;
  instructions: string;
  model_override: string;
  kind: string;
  level: AgentLevel;
  enabled: boolean;
  retired: boolean;
  builtin: boolean;
  aliases: string[];
  approval_level: ApprovalLevel | string;
  send_policy: SendPolicy | string;
  spending_limit_usd: number | null;
  disabled_tools: string[];
  backend: string;
  acp_agent: string;
  use_worktree: boolean;
}

export interface CreateTeammateInput {
  name: string;
  role?: string;
  instructions?: string;
  model?: string;
  approval_level?: ApprovalLevel;
  send_policy?: SendPolicy;
  disabled_tools?: string[];
  spending_limit_usd?: number | null;
}

export interface PatchTeammateInput {
  name?: string;
  role?: string;
  instructions?: string;
  model?: string;
  enabled?: boolean;
}

export interface UpdateTeammatePermissionsInput {
  approval_level?: ApprovalLevel;
  send_policy?: SendPolicy;
  spending_limit_usd?: number | null;
  disabled_tools?: string[];
}

export interface AssignmentSummary {
  assignment_id: string;
  agent_id: string;
  session_id: string;
  parent_agent_id: string;
  project_id: string;
  title: string;
  state: string;
  status?: string;
  role_preset: string;
  batch_id: string;
  updated_at: number;
  evidence_summary: string;
  failure_reason?: string | null;
}

export interface AssignmentHistoryStep {
  step?: string;
  label?: string;
  status?: string;
  detail?: string;
  at?: number;
}

export interface AssignmentHistory {
  assignment_id: string;
  agent_id: string;
  state: string;
  steps: AssignmentHistoryStep[];
  tool_calls: Array<Record<string, unknown>>;
  events: Array<Record<string, unknown>>;
  output: string;
  failure_reason: string | null;
}

export interface PromotionProposal {
  proposal_id: string;
  signature?: string;
  role_preset: string;
  task_class?: string;
  suggested_name?: string;
  passing_count: number;
  distinct_days: number;
  tool_set?: string[];
  assignment_ids?: string[];
  status: string;
  created_at?: number;
  updated_at?: number;
}

async function reqJson<T>(path: string, init?: RequestInit, fetchImpl: typeof fetch = fetch): Promise<T> {
  const res = await fetchImpl(path, {
    ...init,
    cache: 'no-store',
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
  });
  const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  if (!res.ok || body.ok === false) {
    const msg = typeof body.error === 'string' && body.error ? body.error : `Request failed (${res.status})`;
    throw new Error(msg);
  }
  return body as T;
}

export async function listTeammates(
  options?: { includeRunners?: boolean; includeRetired?: boolean },
  fetchImpl?: typeof fetch,
): Promise<TeammateRecord[]> {
  const params = new URLSearchParams();
  if (options?.includeRunners) params.set('include_runners', '1');
  if (options?.includeRetired) params.set('include_retired', '1');
  const qs = params.toString();
  const data = await reqJson<{ teammates?: TeammateRecord[] }>(
    qs ? `/v1/teammates?${qs}` : '/v1/teammates',
    { method: 'GET' },
    fetchImpl,
  );
  return Array.isArray(data.teammates) ? data.teammates : [];
}

export async function createTeammate(
  input: CreateTeammateInput,
  fetchImpl?: typeof fetch,
): Promise<TeammateRecord> {
  const data = await reqJson<{ teammate: TeammateRecord }>(
    '/v1/teammates',
    { method: 'POST', body: JSON.stringify(input) },
    fetchImpl,
  );
  return data.teammate;
}

export async function patchTeammate(
  teammateId: string,
  patch: PatchTeammateInput,
  fetchImpl?: typeof fetch,
): Promise<TeammateRecord> {
  const data = await reqJson<{ teammate: TeammateRecord }>(
    `/v1/teammates/${encodeURIComponent(teammateId)}`,
    { method: 'PATCH', body: JSON.stringify(patch) },
    fetchImpl,
  );
  return data.teammate;
}

export async function updateTeammatePermissions(
  teammateId: string,
  perms: UpdateTeammatePermissionsInput,
  fetchImpl?: typeof fetch,
): Promise<TeammateRecord> {
  const data = await reqJson<{ teammate: TeammateRecord }>(
    `/v1/teammates/${encodeURIComponent(teammateId)}/permissions`,
    { method: 'PUT', body: JSON.stringify(perms) },
    fetchImpl,
  );
  return data.teammate;
}

export async function retireTeammate(
  teammateId: string,
  fetchImpl?: typeof fetch,
): Promise<TeammateRecord> {
  const data = await reqJson<{ teammate: TeammateRecord }>(
    `/v1/teammates/${encodeURIComponent(teammateId)}/retire`,
    { method: 'POST', body: JSON.stringify({}) },
    fetchImpl,
  );
  return data.teammate;
}

export async function listAssignments(
  filters?: { agentId?: string; sessionId?: string; state?: string; projectId?: string; limit?: number },
  fetchImpl?: typeof fetch,
): Promise<AssignmentSummary[]> {
  const params = new URLSearchParams();
  if (filters?.agentId) params.set('agent_id', filters.agentId);
  if (filters?.sessionId) params.set('session_id', filters.sessionId);
  if (filters?.state) params.set('state', filters.state);
  if (filters?.projectId) params.set('project_id', filters.projectId);
  if (typeof filters?.limit === 'number') params.set('limit', String(filters.limit));
  const qs = params.toString();
  const data = await reqJson<{ assignments?: AssignmentSummary[] }>(
    qs ? `/v1/assignments?${qs}` : '/v1/assignments',
    { method: 'GET' },
    fetchImpl,
  );
  return Array.isArray(data.assignments) ? data.assignments : [];
}

export async function getAssignmentHistory(
  assignmentId: string,
  fetchImpl?: typeof fetch,
): Promise<AssignmentHistory> {
  return reqJson<AssignmentHistory>(
    `/v1/assignments/${encodeURIComponent(assignmentId)}/history`,
    { method: 'GET' },
    fetchImpl,
  );
}

export async function resumeAssignment(
  assignmentId: string,
  note?: string,
  fetchImpl?: typeof fetch,
): Promise<AssignmentSummary> {
  const data = await reqJson<{ assignment: AssignmentSummary }>(
    `/v1/assignments/${encodeURIComponent(assignmentId)}/resume`,
    { method: 'POST', body: JSON.stringify(note ? { note } : {}) },
    fetchImpl,
  );
  return data.assignment;
}

export async function listPromotionProposals(
  status?: string,
  fetchImpl?: typeof fetch,
): Promise<PromotionProposal[]> {
  const qs = status ? `status=${encodeURIComponent(status)}` : '';
  const data = await reqJson<{ proposals?: PromotionProposal[] }>(
    qs ? `/v1/workers/promotion-proposals?${qs}` : '/v1/workers/promotion-proposals',
    { method: 'GET' },
    fetchImpl,
  );
  return Array.isArray(data.proposals) ? data.proposals : [];
}

export async function approvePromotionProposal(
  proposalId: string,
  options?: { name?: string; role?: string },
  fetchImpl?: typeof fetch,
): Promise<Record<string, unknown>> {
  return reqJson<Record<string, unknown>>(
    `/v1/workers/promotion-proposals/${encodeURIComponent(proposalId)}/approve`,
    { method: 'POST', body: JSON.stringify(options ?? {}) },
    fetchImpl,
  );
}

export async function dismissPromotionProposal(
  proposalId: string,
  reason?: string,
  fetchImpl?: typeof fetch,
): Promise<Record<string, unknown>> {
  return reqJson<Record<string, unknown>>(
    `/v1/workers/promotion-proposals/${encodeURIComponent(proposalId)}/dismiss`,
    { method: 'POST', body: JSON.stringify(reason ? { reason } : {}) },
    fetchImpl,
  );
}

export async function manualPromoteAssignment(
  assignmentId: string,
  input: { name: string; role?: string },
  fetchImpl?: typeof fetch,
): Promise<Record<string, unknown>> {
  return reqJson<Record<string, unknown>>(
    `/v1/assignments/${encodeURIComponent(assignmentId)}/promote`,
    { method: 'POST', body: JSON.stringify(input) },
    fetchImpl,
  );
}
