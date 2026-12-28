// Typed API adapter for /v1/projects and /v1/projects/{id}/plans multi-step plans.

export interface ProjectRecord {
  id: string;
  name: string;
  description?: string;
  root_path?: string;
  status?: string;
  session_ids?: string[];
  created_at?: number;
  updated_at?: number;
}

export interface ProjectPlanStep {
  id: string;
  title: string;
  state: string;
  owner?: string;
  summary?: string;
  deliverables?: string[];
}

export interface ProjectPlanRecord {
  id: string;
  title: string;
  state?: string;
  status?: string;
  owner?: string;
  reason?: string;
  steps?: ProjectPlanStep[];
  progress?: { done?: number; total?: number };
}

export interface ProjectPlansSummary {
  project_id?: string;
  plans?: ProjectPlanRecord[];
  items?: ProjectPlanStep[];
  counts?: Record<string, number>;
  [key: string]: unknown;
}

export interface ProjectPlansResponse {
  ok: boolean;
  summary: ProjectPlansSummary;
  continuation?: Record<string, unknown>;
}

export interface CreateProjectPlanInput {
  title?: string;
  objective?: string;
  roadmap_id?: string;
  steps?: Array<{ title: string; owner?: string; deliverables?: string[] } | string>;
  owner?: string;
  reason?: string;
  auto_run?: boolean;
}

export type ProjectPlanAction = 'approve' | 'run' | 'pause' | 'resume' | 'cancel' | 'complete';

async function jsonReq<T>(path: string, init?: RequestInit, fetchImpl: typeof fetch = fetch): Promise<T> {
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
    throw new Error(typeof body.error === 'string' ? body.error : 'Project request failed (' + res.status + ')');
  }
  return body as T;
}

export async function listProjects(fetchImpl?: typeof fetch): Promise<ProjectRecord[]> {
  const data = await jsonReq<{ projects?: ProjectRecord[] }>('/v1/projects', { method: 'GET' }, fetchImpl);
  return Array.isArray(data.projects) ? data.projects : [];
}

export async function createProject(
  input: { name: string; description?: string; root_path?: string },
  fetchImpl?: typeof fetch,
): Promise<ProjectRecord> {
  const data = await jsonReq<{ project: ProjectRecord }>(
    '/v1/projects',
    { method: 'POST', body: JSON.stringify(input) },
    fetchImpl,
  );
  return data.project;
}

export async function getProjectPlans(
  projectId: string,
  fetchImpl?: typeof fetch,
): Promise<ProjectPlansResponse> {
  return jsonReq<ProjectPlansResponse>(
    '/v1/projects/' + encodeURIComponent(projectId) + '/plans',
    { method: 'GET' },
    fetchImpl,
  );
}

export async function createProjectPlan(
  projectId: string,
  input: CreateProjectPlanInput,
  fetchImpl?: typeof fetch,
): Promise<{ ok: boolean; plan: ProjectPlanRecord }> {
  return jsonReq<{ ok: boolean; plan: ProjectPlanRecord }>(
    '/v1/projects/' + encodeURIComponent(projectId) + '/plans',
    { method: 'POST', body: JSON.stringify(input) },
    fetchImpl,
  );
}

export async function actOnProjectPlan(
  projectId: string,
  planId: string,
  action: ProjectPlanAction,
  fetchImpl?: typeof fetch,
): Promise<{ ok: boolean; plan: ProjectPlanRecord }> {
  return jsonReq<{ ok: boolean; plan: ProjectPlanRecord }>(
    '/v1/projects/' + encodeURIComponent(projectId) + '/plans/' + encodeURIComponent(planId) + '/action',
    { method: 'POST', body: JSON.stringify({ action }) },
    fetchImpl,
  );
}

export async function verifyProjectStep(
  projectId: string,
  itemId: string,
  summary: string,
  fetchImpl?: typeof fetch,
): Promise<Record<string, unknown>> {
  return jsonReq<Record<string, unknown>>(
    '/v1/projects/' + encodeURIComponent(projectId) + '/steps/' + encodeURIComponent(itemId) + '/verify',
    { method: 'POST', body: JSON.stringify({ summary }) },
    fetchImpl,
  );
}

export async function resumeProject(
  projectId: string,
  fetchImpl?: typeof fetch,
): Promise<Record<string, unknown>> {
  return jsonReq<Record<string, unknown>>(
    '/v1/projects/' + encodeURIComponent(projectId) + '/resume',
    { method: 'POST', body: JSON.stringify({}) },
    fetchImpl,
  );
}
